"""Run customer turns locally, through AgentCore or through Vertex AI Agent Engine."""

import asyncio
import json
import os
import re
import uuid

from claims_core import aws
from claims_core.config import evidence_bucket
from claims_core.evidence import load_photo
from google.genai import types
from google.genai.errors import ClientError

MAX_ATTEMPTS = 3
INITIAL_BACKOFF_SECONDS = 2
APP_NAME = "insurance_claim_agent"
LOCAL_SESSION_INSTANCE = uuid.uuid4().hex

_remote_agent = None
_local_runner = None


class AgentTurnError(RuntimeError):
    """The agent reported a failure event instead of completing the turn."""


def selected_backend() -> str:
    backend = os.environ.get("AGENT_BACKEND", "local").strip().lower()
    if backend not in {"local", "vertex", "agentcore"}:
        raise ValueError("AGENT_BACKEND must be local or vertex or agentcore.")
    return backend


def _get_remote_agent():
    global _remote_agent
    if _remote_agent is None:
        agent_engine_id = os.environ.get("AGENT_ENGINE_ID")
        if not agent_engine_id:
            raise RuntimeError("Set AGENT_ENGINE_ID when AGENT_BACKEND=vertex.")
        if os.environ.get("CLAIMS_STORE", "local").lower() != "firestore" or not evidence_bucket():
            raise RuntimeError(
                "Vertex chat requires CLAIMS_STORE=firestore and CLAIMS_EVIDENCE_BUCKET "
                "pointing to the same database and evidence bucket as the deployed agent."
            )
        missing = [
            name
            for name in ("GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION")
            if not os.environ.get(name)
        ]
        if missing:
            raise RuntimeError(f"Vertex chat requires {', '.join(missing)}.")
        import vertexai
        from vertexai import agent_engines

        vertexai.init(
            project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            location=os.environ.get("GOOGLE_CLOUD_LOCATION"),
        )
        _remote_agent = agent_engines.get(agent_engine_id)
    return _remote_agent


def _get_local_runner():
    global _local_runner
    if _local_runner is None:
        try:
            from google.adk.runners import Runner
            from google.adk.sessions import InMemorySessionService
            from insurance_claim_agent.agent import root_agent
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Local chat requires the agent extra: "
                "uv sync --package claims-local-apps --extra local-agent"
            ) from exc
        _local_runner = Runner(
            app_name=APP_NAME,
            agent=root_agent,
            session_service=InMemorySessionService(),
        )
    return _local_runner


def claim_id(session_id: str) -> str:
    return "CLM-" + uuid.uuid5(uuid.UUID(session_id), "claim").hex[:16].upper()


def new_user_id() -> str:
    return uuid.uuid4().hex


async def start_session(user_id: str) -> str:
    if selected_backend() == "agentcore":
        return str(uuid.uuid4())
    if selected_backend() == "vertex":
        session = await _get_remote_agent().async_create_session(user_id=user_id)
        return session["id"]
    session = await _get_local_runner().session_service.create_session(
        app_name=APP_NAME, user_id=user_id
    )
    return session.id


def _message_content(text: str, images: list[tuple[str, str]], backend: str) -> types.Content:
    parts = [types.Part(text=text)] if text else []
    vertex_model = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").upper() == "TRUE"
    for ref, mime_type in images:
        if backend == "agentcore" or (
            ref.startswith("gs://") and (backend == "vertex" or vertex_model)
        ):
            parts.append(types.Part.from_uri(file_uri=ref, mime_type=mime_type))
        else:
            parts.append(types.Part.from_bytes(data=load_photo(ref), mime_type=mime_type))
    return types.Content(role="user", parts=parts)


async def send_turn(
    user_id: str,
    session_id: str,
    text: str,
    images: list[tuple[str, str]],
    *,
    turn_id: str | None = None,
) -> dict:
    """Send text and saved photo references; retry transient model throttling."""
    backend = selected_backend()
    if backend == "agentcore":
        aws.validate_application()
        return await _send_agentcore(
            user_id, session_id, turn_id or str(uuid.uuid4()), text, images
        )
    content = _message_content(text, images, backend)
    backoff = INITIAL_BACKOFF_SECONDS
    for attempt in range(MAX_ATTEMPTS):
        try:
            return await _run_once(backend, user_id, session_id, content)
        except ClientError as exc:
            if exc.code != 429:
                raise
            if attempt == MAX_ATTEMPTS - 1:
                return _empty_result(rate_limited=True)
            await asyncio.sleep(backoff)
            backoff *= 2
    return _empty_result(rate_limited=True)


def _empty_result(*, rate_limited: bool = False) -> dict:
    return {
        "reply_text": "",
        "claim_id": None,
        "needs_more_photos": None,
        "outcome": None,
        "rate_limited": rate_limited,
    }


async def _events(backend: str, user_id: str, session_id: str, content: types.Content):
    if backend == "vertex":
        message = content.model_dump(mode="json", exclude_none=True)
        async for event in _get_remote_agent().async_stream_query(
            message=message, user_id=user_id, session_id=session_id
        ):
            yield event
    else:
        async for event in _get_local_runner().run_async(
            user_id=user_id, session_id=session_id, new_message=content
        ):
            yield event.model_dump(mode="json", exclude_none=True)


async def _run_once(backend: str, user_id: str, session_id: str, content: types.Content) -> dict:
    return await collect_result(_events(backend, user_id, session_id, content))


# Treat model prose as untrusted, even after the user supplied a VIN.
_VIN = re.compile(r"(?<![A-Z0-9])(?=[A-Z0-9]{0,16}\d)[A-Z0-9]{17}(?![A-Z0-9])", re.I)
_LABELED_VIN = re.compile(
    r"\bVIN\b(?:\s+(?:is|number|was|provided|reported))*[\s:=(#*`-]+([A-Z0-9-]{4,32})\b", re.I
)


def safe_reply(text: str, messages=()) -> str:
    """Remove standard VINs and shorter customer-provided demo identifiers."""
    text = _VIN.sub("[VIN withheld]", text)
    for message in messages:
        for vin in _LABELED_VIN.findall(message):
            if any(c.isdigit() for c in vin):
                text = re.sub(
                    r"(?<![A-Z0-9])" + re.escape(vin) + r"(?![A-Z0-9])",
                    "[VIN withheld]",
                    text,
                    flags=re.I,
                )
    return text


async def collect_result(events) -> dict:
    result = _empty_result()
    reply_chunks = []
    async for event in events:
        if event.get("error_code") or event.get("error_message"):
            raise AgentTurnError(
                f"{event.get('error_code') or 'AGENT_ERROR'}: "
                f"{event.get('error_message') or 'the agent returned an error event'}"
            )
        if event.get("partial"):
            continue
        parts = (event.get("content") or {}).get("parts") or []
        if event.get("author") in {"intake_agent", "reply_agent"}:
            reply_chunks.extend(
                part["text"] for part in parts if part.get("text") and not part.get("thought")
            )
        for part in parts:
            response = part.get("function_response") or {}
            payload = response.get("response") or {}
            if response.get("name") == "start_claim_intake":
                result["claim_id"] = payload.get("claim_id", result["claim_id"])
            elif response.get("name") == "record_damage_evidence" and payload.get("error"):
                result["needs_more_photos"] = payload["error"]
            elif response.get("name") == "package_for_adjuster" and payload:
                result["outcome"] = payload
    result["reply_text"] = safe_reply("\n\n".join(reply_chunks))
    outcome = result["outcome"] or {}
    if outcome.get("status") == "pending_review":
        # A recommendation is internal. Never present it as a final decision.
        result["reply_text"] = (
            "Your claim is with the claims team for review. "
            "An adjuster will review the evidence and any reported damage. "
            "No final decision has been made."
        )
        result["outcome"] = {"status": "pending_review"}
        if outcome.get("claim_id"):
            result["claim_id"] = outcome["claim_id"]
    elif outcome:
        # Auto-decisions also carry a private adjuster package in the tool event.
        allowed = {
            "status",
            "claim_id",
            "auto_approved",
            "auto_denied",
            "approved_amount",
            "deductible",
            "denial_reason",
        }
        result["outcome"] = {k: v for k, v in outcome.items() if k in allowed}
        if result["outcome"].get("denial_reason"):
            result["outcome"]["denial_reason"] = safe_reply(result["outcome"]["denial_reason"])
    return result


def _invoke(session_id, payload):
    from botocore.config import Config

    # SigV4 via the customer task role. Keep the SDK retry budget inside our turn budget.
    client = aws.client(
        "bedrock-agentcore",
        config=Config(
            connect_timeout=5,
            read_timeout=300,
            retries={"total_max_attempts": 1},
        ),
    )
    response = client.invoke_agent_runtime(
        agentRuntimeArn=aws.required("AGENTCORE_RUNTIME_ARN"),
        runtimeSessionId=session_id,
        contentType="application/json",
        accept="application/json",
        payload=payload,
    )
    stream = response["response"]
    try:
        return json.loads(stream.read())
    finally:
        stream.close()


async def _send_agentcore(user_id, session_id, turn_id, text, images):
    from botocore.exceptions import BotoCoreError, ReadTimeoutError
    from botocore.exceptions import ClientError as AWSClientError

    payload = json.dumps(
        dict(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            text=text,
            images=images,
        )
    ).encode()
    for attempt in range(MAX_ATTEMPTS):
        try:
            result = await asyncio.to_thread(_invoke, session_id, payload)
            if not result.get("rate_limited"):
                return result
        except (ReadTimeoutError, TimeoutError):
            pass
        except AWSClientError as exc:
            if exc.response["Error"]["Code"] not in (
                "ThrottlingException",
                "ServiceUnavailableException",
                "RequestTimeout",
            ):
                raise AgentTurnError("AgentCore invocation failed") from None
        except (BotoCoreError, ValueError):
            raise AgentTurnError("AgentCore invocation failed") from None
        if attempt + 1 < MAX_ATTEMPTS:
            await asyncio.sleep(INITIAL_BACKOFF_SECONDS * 2**attempt)
    return _empty_result(rate_limited=True)
