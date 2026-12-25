"""AgentCore HTTP entry point. One durable ADK checkpoint per completed turn."""

import asyncio
import hashlib
import os
import re
import time
import uuid
from contextlib import aclosing, asynccontextmanager
from functools import lru_cache

from claims_core import aws
from claims_core.evidence import s3_photo_key
from claims_core.storage import get_store
from fastapi import FastAPI, Header, HTTPException
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService, Session
from insurance_claim_agent.agent import root_agent
from insurance_claim_agent.model import ModelBusy
from pydantic import BaseModel, ConfigDict, Field

from . import runner_service as runner
from .schemas import MessageResponse

TURN_TIMEOUT = 240


@asynccontextmanager
async def lifespan(app):
    aws.validate_application()
    if not re.fullmatch(
        r"arn:aws:secretsmanager:us-east-2:\d{12}:secret:[\w/+=.@-]+",
        aws.required("MISTRAL_SECRET_ARN"),
    ):
        raise RuntimeError("Invalid MISTRAL_SECRET_ARN")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    session_id: uuid.UUID
    turn_id: uuid.UUID
    text: str = Field(max_length=8000)
    images: list[tuple[str, str]]


@app.get("/ping")
async def ping():
    return {"status": "Healthy"}


def _session(tx, turn):
    state = tx.get("client_sessions", str(turn.session_id))
    if not state or state.get("backend") != "agentcore" or state.get("user_id") != turn.user_id:
        raise HTTPException(404, "Session not found")
    return state


def _reserve(tx, turn, key, fingerprint, lease):
    state = _session(tx, turn)
    previous = tx.get("agent_turns", key)
    if previous:
        if previous["fingerprint"] != fingerprint:
            raise HTTPException(409, "Turn ID already used")
        return previous["result"]
    if state["photo_count"] + len(turn.images) > 6:
        raise HTTPException(400, "At most six photos allowed")
    if state.get("outcome"):
        raise HTTPException(409, "Claim already submitted")
    if state.get("lease_until", 0) > time.time():
        return runner._empty_result(rate_limited=True)
    tx.set(
        "client_sessions",
        str(turn.session_id),
        {"lease": lease, "lease_until": time.time() + TURN_TIMEOUT + 30},
        merge=True,
    )
    return None


def _finish(tx, turn, key, fingerprint, lease, result=None, snapshot=None):
    state = _session(tx, turn)
    if state.get("lease") != lease:
        raise HTTPException(409, "Turn superseded")
    state.pop("lease")
    state.pop("lease_until")
    sid = str(turn.session_id)
    if result is not None:
        if result["claim_id"] and result["claim_id"] != runner.claim_id(sid):
            raise ValueError("Unexpected claim ID")
        if str(turn.turn_id) != sid:
            state["transcript"].append(
                {"role": "customer", "text": turn.text, "photo_count": len(turn.images)}
            )
        state["photo_count"] += len(turn.images)
        if result["reply_text"]:
            state["transcript"].append({"role": "assistant", "text": result["reply_text"]})
        state["claim_id"] = result["claim_id"] or state["claim_id"]
        state["outcome"] = result["outcome"]
        tx.set("adk_sessions", sid, {"snapshot": snapshot})
        tx.set("agent_turns", key, {"fingerprint": fingerprint, "result": result})
    tx.set("client_sessions", sid, state)


@lru_cache(maxsize=1)
def _load_runtime_secret():
    value = (
        aws.client("secretsmanager")
        .get_secret_value(SecretId=aws.required("MISTRAL_SECRET_ARN"))["SecretString"]
        .strip()
    )
    if not value:
        raise RuntimeError("Missing Mistral secret")
    os.environ["MISTRAL_API_KEY"] = value


async def _run(turn, checkpoint):
    await asyncio.to_thread(_load_runtime_secret)
    # Rebuild a turn-scoped runner even on a warm worker. No process affinity required.
    sessions = InMemorySessionService()
    sid = str(turn.session_id)
    identity = dict(app_name=runner.APP_NAME, user_id=turn.user_id, session_id=sid)
    if checkpoint:
        session = Session.model_validate_json(checkpoint["snapshot"])
        if (session.app_name, session.user_id, session.id) != (runner.APP_NAME, turn.user_id, sid):
            raise ValueError("Invalid checkpoint owner")
        sessions.sessions[runner.APP_NAME] = {turn.user_id: {sid: session}}
    else:
        await sessions.create_session(
            **identity, state={"_reserved_claim_id": runner.claim_id(sid)}
        )
    workflow = Runner(app_name=runner.APP_NAME, agent=root_agent, session_service=sessions)

    async def events():
        content = runner._message_content(turn.text, turn.images, "agentcore")
        stream = workflow.run_async(user_id=turn.user_id, session_id=sid, new_message=content)
        async with aclosing(stream):
            async for event in stream:
                # ADK wraps node exceptions in error events.
                if event.error_code == ModelBusy.__name__:
                    raise ModelBusy("Model temporarily unavailable")
                yield event.model_dump(mode="json", exclude_none=True)

    try:
        async with aclosing(events()) as stream:
            result = await runner.collect_result(stream)
        session = await sessions.get_session(**identity)
        # User events contain file_data references. Only a copy sent to Mistral is inlined.
        snapshot = session.model_dump_json(exclude_none=True)
        if '"inline_data":' in snapshot or '"inlineData":' in snapshot:
            raise ValueError("Inline images cannot be checkpointed")
        if result["outcome"]:
            allowed = {
                "status",
                "claim_id",
                "auto_approved",
                "auto_denied",
                "approved_amount",
                "deductible",
                "denial_reason",
            }
            result["outcome"] = {k: v for k, v in result["outcome"].items() if k in allowed}
        return result, snapshot
    finally:
        await workflow.close()


@app.post("/invocations", response_model=MessageResponse)
async def invoke(
    turn: Turn,
    session_header: str | None = Header(None, alias="X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"),
):
    sid = str(turn.session_id)
    if session_header is not None and session_header != sid:
        raise HTTPException(400, "Session mismatch")
    for ref, mime in turn.images:
        try:
            s3_photo_key(ref, sid, mime)
        except ValueError:
            raise HTTPException(400, "Invalid evidence") from None
    key = f"{sid}:{turn.turn_id}"
    fingerprint = hashlib.sha256(turn.model_dump_json().encode()).hexdigest()
    lease = uuid.uuid4().hex
    store = get_store()

    def commit(result=None, snapshot=None):
        store.atomic(lambda tx: _finish(tx, turn, key, fingerprint, lease, result, snapshot))

    cached = await asyncio.to_thread(
        store.atomic, lambda tx: _reserve(tx, turn, key, fingerprint, lease)
    )
    if cached is not None:
        return cached
    try:
        checkpoint = await asyncio.to_thread(store.read, "adk_sessions", sid)
        async with asyncio.timeout(TURN_TIMEOUT):
            result, snapshot = await _run(turn, checkpoint)
        await asyncio.to_thread(commit, result, snapshot)
        return result
    except (TimeoutError, ModelBusy):
        await asyncio.to_thread(commit)
        return runner._empty_result(rate_limited=True)
    except Exception:
        await asyncio.to_thread(commit)
        raise HTTPException(502, "Claims workflow failed") from None
