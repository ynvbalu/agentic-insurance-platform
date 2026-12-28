"""Mistral-only provider checks without external requests."""

import asyncio

import pytest
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from insurance_claim_agent.model import claims_model


async def turn():
    request = LlmRequest(model="gemini-override")
    return [r async for r in claims_model().generate_content_async(request)]


def test_missing_mistral_key(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "unused")
    with pytest.raises(RuntimeError, match="MISTRAL_API_KEY"):
        asyncio.run(turn())


def test_only_mistral(monkeypatch):
    async def send(self, request, stream=False):
        yield request.model

    monkeypatch.setenv("MISTRAL_API_KEY", "test")
    monkeypatch.delenv("MISTRAL_MODEL", raising=False)
    monkeypatch.setattr(LiteLlm, "generate_content_async", send)
    assert asyncio.run(turn()) == ["mistral/mistral-small-latest"]


def test_cloud_image_is_inlined_for_mistral_only(monkeypatch):
    from google.genai import types
    from insurance_claim_agent import model

    uri = "gs://demo/photos/session/0.webp"
    image = types.Part.from_uri(file_uri=uri, mime_type="image/webp")
    request = LlmRequest(contents=[types.Content(role="user", parts=[image])])
    monkeypatch.setenv("MISTRAL_API_KEY", "test")
    monkeypatch.setattr(model, "load_photo", lambda ref: b"demo" if ref == uri else None)

    async def send(self, req, stream=False):
        yield req.contents[0].parts[0].inline_data.data

    monkeypatch.setattr(LiteLlm, "generate_content_async", send)

    async def run():
        return [r async for r in claims_model().generate_content_async(request)]

    assert asyncio.run(run()) == [b"demo"]
    assert request.contents[0].parts[0].file_data.file_uri == uri
