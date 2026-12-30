"""Mistral is the only model provider for the claims workflow."""

import asyncio
import os

from claims_core.config import MISTRAL_MODEL
from claims_core.evidence import load_photo
from google.adk.models.lite_llm import LiteLlm
from google.genai import types
from litellm.exceptions import Timeout as MistralTimeout

TEMPERATURE = 0.0
SEED = 42
TIMEOUT_SECONDS = 60


class ModelBusy(RuntimeError):
    """A transient failure that can retry the same turn."""


class ClaimsMistral(LiteLlm):
    async def generate_content_async(self, llm_request, stream=False):
        if not os.getenv("MISTRAL_API_KEY", "").strip():
            raise RuntimeError("MISTRAL_API_KEY is required for the claims agent")
        # ADK prioritizes per-turn generation and HTTP options over LiteLLM defaults.
        # Preserve instructions and tools without mutating the caller's configuration.
        config = llm_request.config.model_copy(
            update={
                "temperature": TEMPERATURE,
                "seed": SEED,
                "top_p": None,
                "top_k": None,
                "max_output_tokens": None,
                "http_options": None,
            }
        )
        request = llm_request.model_copy(
            update={
                "model": self.model,
                "config": config,
                "contents": [content.model_copy(deep=True) for content in llm_request.contents],
            }
        )
        # Keep storage references for ADK evidence tools. Mistral receives image bytes.
        # Task-mode ADK can prepend the current upload before replaying history.
        # Keep the last occurrence of each S3 reference in its original turn.
        seen = set()
        for content in reversed(request.contents):
            for index in reversed(range(len(content.parts or []))):
                part = content.parts[index]
                file = part.file_data
                if file and (file.file_uri or "").startswith("s3://"):
                    if file.file_uri in seen:
                        del content.parts[index]
                        continue
                    seen.add(file.file_uri)
        request.contents = [content for content in request.contents if content.parts]
        for content in request.contents:
            for index, part in enumerate(content.parts):
                file = part.file_data
                if file and (file.file_uri or "").startswith(("gs://", "s3://")):
                    data = await asyncio.to_thread(load_photo, file.file_uri)
                    content.parts[index] = types.Part.from_bytes(
                        data=data, mime_type=file.mime_type
                    )
        # Retry only before any output. Never repeat an emitted tool call.
        emitted = False
        for attempt in range(2):
            try:
                async for response in super().generate_content_async(request, stream=False):
                    emitted = True
                    yield response
                return
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                transient = isinstance(exc, (TimeoutError, MistralTimeout)) or (
                    isinstance(status, int) and 500 <= status < 600
                )
                if transient and not attempt and not emitted:
                    continue
                if transient or status in (408, 429):
                    raise ModelBusy("Model temporarily unavailable") from None
                # Keep provider diagnostics and credentials out of customer responses.
                code = status if isinstance(status, int) else "unknown"
                raise RuntimeError(f"Mistral request failed (status {code})") from None


def claims_model() -> ClaimsMistral:
    if (os.getenv("MISTRAL_MODEL") or "").strip() not in ("", MISTRAL_MODEL):
        raise RuntimeError(f"MISTRAL_MODEL must be {MISTRAL_MODEL}")
    return ClaimsMistral(
        model=f"mistral/{MISTRAL_MODEL}",
        parallel_tool_calls=False,
        num_retries=0,
        timeout=TIMEOUT_SECONDS,
    )
