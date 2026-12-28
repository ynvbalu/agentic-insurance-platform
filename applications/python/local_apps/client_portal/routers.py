"""Customer sessions, chat history, and image uploads."""

import asyncio
import hashlib
import uuid
from io import BytesIO

from claims_core.evidence import save_customer_photo
from claims_core.storage import get_store
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from PIL import Image

from . import runner_service
from .schemas import MessageResponse, StartSessionRequest, StartSessionResponse

router = APIRouter(prefix="/api")

MAX_IMAGE_BYTES = 10 * 1024 * 1024

_SESSION_COLLECTION = "client_sessions"


def validate_photo(data: bytes, mime: str | None):
    formats = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
    if mime not in formats or not data:
        raise HTTPException(400, "Unsupported photo")
    try:
        with Image.open(BytesIO(data), formats=[formats[mime]]) as photo:
            if photo.width * photo.height > 20_000_000 or getattr(photo, "is_animated", False):
                raise ValueError
            if mime == "image/webp" and int.from_bytes(data[4:8], "little") + 8 != len(data):
                raise ValueError
            if mime == "image/jpeg" and not data.endswith(b"\xff\xd9"):
                raise ValueError
            if mime == "image/png" and not data.endswith(b"IEND\xaeB`\x82"):
                raise ValueError
            photo.verify()
        with Image.open(BytesIO(data), formats=[formats[mime]]) as photo:
            photo.load()
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        EOFError,
        OverflowError,
    ) as exc:
        raise HTTPException(400, "Invalid photo") from exc


def _turn_id(request: Request) -> str:
    key = request.headers.get("Idempotency-Key")
    try:
        return str(uuid.UUID(key)) if key else str(uuid.uuid4())
    except ValueError:
        raise HTTPException(400, "Invalid request ID") from None


def _subject(request: Request) -> str:
    user_id = getattr(request.state, "subject", None)
    if not user_id:
        raise HTTPException(401, "Sign-in required")
    return user_id


def _load_session(request: Request, session_id: str) -> dict | None:
    snapshot = get_store().collection(_SESSION_COLLECTION).document(session_id).get()
    if not snapshot.exists:
        return None
    state = snapshot.to_dict()
    backend = runner_service.selected_backend()
    if state.get("backend", "vertex") != backend:
        return None
    if backend == "agentcore" and state.get("user_id") != _subject(request):
        return None
    # Local ADK sessions expire when this process restarts.
    if backend == "local" and state.get("local_instance") != runner_service.LOCAL_SESSION_INSTANCE:
        return None
    return state


def _save_session(session_id: str, state: dict) -> None:
    get_store().collection(_SESSION_COLLECTION).document(session_id).set(state)


async def _send_turn(user_id: str, session_id: str, text: str, images: list, **kwargs) -> dict:
    # Surface agent failures (e.g. an unavailable model) instead of an empty reply.
    try:
        return await runner_service.send_turn(user_id, session_id, text, images, **kwargs)
    except runner_service.AgentTurnError as exc:
        raise HTTPException(status_code=502, detail="Claims assistant unavailable") from exc


@router.post("/session", response_model=StartSessionResponse)
async def create_session(body: StartSessionRequest, request: Request):
    remote = runner_service.selected_backend() == "agentcore"
    user_id = _subject(request) if remote else runner_service.new_user_id()
    if remote and request.headers.get("Idempotency-Key"):
        session_id = str(uuid.uuid5(uuid.UUID(_turn_id(request)), user_id))
    else:
        session_id = await runner_service.start_session(user_id)
    state = {
        "user_id": user_id,
        "policy_number": body.policy_number,
        "claim_id": None,
        "transcript": [],
        "outcome": None,
        "photo_count": 0,
        "backend": runner_service.selected_backend(),
        "local_instance": runner_service.LOCAL_SESSION_INSTANCE,
    }
    if remote:
        state.pop("local_instance")

        def create_once(tx):
            original = tx.get(_SESSION_COLLECTION, session_id)
            if original is None:
                tx.set(_SESSION_COLLECTION, session_id, state)
            elif original["user_id"] != user_id or original["policy_number"] != body.policy_number:
                raise HTTPException(409, "Request ID already used")
            else:
                return bool(original["transcript"])

        if await asyncio.to_thread(get_store().atomic, create_once):
            return {"session_id": session_id, "policy_number": body.policy_number}
    else:
        _save_session(session_id, state)

    # Prompt the greeting without adding synthetic customer text to the history.
    opening = "Hi, I'd like to file a claim."
    if body.policy_number.strip():
        opening += f" My policy number is {body.policy_number.strip()}."
    kwargs = {"turn_id": session_id} if remote else {}
    result = await _send_turn(user_id, session_id, opening, [], **kwargs)
    if remote and result["rate_limited"]:
        raise HTTPException(503, "Claims assistant is busy. Retry this session.")
    if not remote and not result["rate_limited"] and result["reply_text"]:
        state["transcript"].append({"role": "assistant", "text": result["reply_text"]})
        _save_session(session_id, state)

    return {"session_id": session_id, "policy_number": body.policy_number}


@router.get("/session/{session_id}/history")
def get_history(request: Request, session_id: str):
    state = _load_session(request, session_id)
    if not state:
        raise HTTPException(status_code=404, detail="session not found")
    if state.get("backend") == "agentcore" and state.get("claim_id") not in (
        None,
        runner_service.claim_id(session_id),
    ):
        raise HTTPException(404, "Claim not found")
    claim_id = state.get("claim_id")
    if claim_id and (state.get("outcome") or {}).get("status") == "pending_review":
        store = get_store()
        package = store.read("escalations", claim_id)
        if package and package.get("status") == "resolved":
            record = store.read("claims_log", claim_id) or {}
            decision = record.get("final_decision", "")
            if decision.startswith("approved:"):
                state["outcome"] = {
                    "status": "approved",
                    "approved_amount": float(decision.split(":")[1]),
                }
            elif decision == "denied":
                state["outcome"] = {"status": "denied"}
    messages = [row["text"] for row in state["transcript"] if row["role"] == "customer"]
    for row in state["transcript"]:
        if row["role"] == "assistant":
            row["text"] = runner_service.safe_reply(row["text"], messages)
    visible = {"policy_number", "claim_id", "transcript", "outcome", "photo_count"}
    return {k: v for k, v in state.items() if k in visible}


@router.post("/session/{session_id}/message", response_model=MessageResponse)
async def post_message(
    request: Request,
    session_id: str,
    text: str = Form("", max_length=8000),
    images: list[UploadFile] = File(default=[]),
):
    state = await asyncio.to_thread(_load_session, request, session_id)
    if not state:
        raise HTTPException(status_code=404, detail="session not found")

    remote = state.get("backend") == "agentcore"
    turn_id = _turn_id(request) if remote else None
    image_refs = []
    if len(images) > 6:
        raise HTTPException(400, "At most six photos allowed")
    if (
        images
        and state["photo_count"] + len(images) > 6
        and not (
            remote
            and await asyncio.to_thread(get_store().read, "agent_turns", f"{session_id}:{turn_id}")
        )
    ):
        raise HTTPException(400, "At most six photos allowed")
    batch = []
    for image in images:
        data = await image.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "Photo exceeds the 10 MB limit")
        await asyncio.to_thread(validate_photo, data, image.content_type)
        batch.append((data, image.content_type))
    for index, (data, mime_type) in enumerate(batch):
        try:
            photo_id = state["photo_count"]
            if remote:
                photo_id = f"{turn_id}-{index}-{hashlib.sha256(data).hexdigest()}"
            ref = await asyncio.to_thread(
                save_customer_photo, session_id, photo_id, data, mime_type
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid photo") from exc
        state["photo_count"] += 1
        image_refs.append((ref, mime_type))

    if remote:
        # The runtime commits both the visible conversation and the private checkpoint.
        return await _send_turn(state["user_id"], session_id, text, image_refs, turn_id=turn_id)

    state["transcript"].append({"role": "customer", "text": text, "photo_count": len(image_refs)})
    _save_session(session_id, state)
    result = await _send_turn(state["user_id"], session_id, text, image_refs)

    if result["rate_limited"]:
        return result

    result["reply_text"] = runner_service.safe_reply(
        result["reply_text"],
        [row["text"] for row in state["transcript"] if row["role"] == "customer"],
    )
    if result["claim_id"]:
        state["claim_id"] = result["claim_id"]
    if result["outcome"]:
        state["outcome"] = result["outcome"]
    state["transcript"].append({"role": "assistant", "text": result["reply_text"]})
    _save_session(session_id, state)
    return result
