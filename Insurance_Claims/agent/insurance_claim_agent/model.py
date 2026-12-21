"""Mistral is the only model provider for the claims workflow."""

import asyncio
import os

from claims_core.evidence import load_photo
from google.adk.models.lite_llm import LiteLlm
from google.genai import types


class ClaimsMistral(LiteLlm):
    async def generate_content_async(self, llm_request, stream=False):
        if not os.getenv("MISTRAL_API_KEY", "").strip():
            raise RuntimeError("MISTRAL_API_KEY is required for the claims agent")
        # ADK can pass a model override. Keep all four stages on Mistral.
        request = llm_request.model_copy(
            update={
                "model": self.model,
                "contents": [content.model_copy(deep=True) for content in llm_request.contents],
            }
        )
        # Keep GCS references for ADK evidence tools. Mistral receives image bytes.
        for content in request.contents:
            for index, part in enumerate(content.parts or []):
                file = part.file_data
                if file and (file.file_uri or "").startswith("gs://"):
                    data = await asyncio.to_thread(load_photo, file.file_uri)
                    content.parts[index] = types.Part.from_bytes(
                        data=data, mime_type=file.mime_type
                    )
        try:
            async for response in super().generate_content_async(request, stream=stream):
                yield response
        except Exception as exc:
            # Keep provider diagnostics and credentials out of customer responses.
            status = getattr(exc, "status_code", None) or "unknown"
            raise RuntimeError(f"Mistral request failed (status {status})") from None


def claims_model() -> ClaimsMistral:
    name = os.getenv("MISTRAL_MODEL") or "mistral-small-latest"
    return ClaimsMistral(
        model=f"mistral/{name}", parallel_tool_calls=False, num_retries=1, timeout=60
    )
