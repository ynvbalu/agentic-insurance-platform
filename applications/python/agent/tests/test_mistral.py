"""Mistral-only provider checks without external requests."""

import asyncio
import json
import socket
from pathlib import Path

import httpx
import litellm
import pytest
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_request import LlmRequest
from google.genai import types
from insurance_claim_agent.model import ModelBusy, claims_model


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
    assert asyncio.run(turn()) == ["mistral/mistral-medium-3-5"]


def test_cloud_image_is_inlined_for_mistral_only(monkeypatch):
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


PROFILE = json.loads(
    (Path(__file__).resolve().parents[4] / "shared/contracts/mistral-v1.json").read_text()
)


def test_model_override_rejected(monkeypatch):
    monkeypatch.setenv("MISTRAL_MODEL", "other")
    with pytest.raises(RuntimeError, match="MISTRAL_MODEL must be"):
        claims_model()


@pytest.mark.parametrize("kind", ["text", "photo", "tool", "retry", "timeout"])
def test_mistral_wire_settings(monkeypatch, kind):
    """Exercise ADK and LiteLLM serialization, intercepting HTTP before any network I/O."""
    monkeypatch.setenv("MISTRAL_API_KEY", "offline")
    monkeypatch.delenv("MISTRAL_MODEL", raising=False)
    monkeypatch.setattr(litellm, "disable_aiohttp_transport", True)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("Unexpected DNS"))
    captured = []

    async def intercept(self, request, **kwargs):
        assert request.url.host == "api.mistral.ai"
        assert request.url.path == "/v1/chat/completions"
        captured.append(json.loads(request.content))
        if len(captured) == 1:
            if kind == "retry":
                return httpx.Response(503, request=request, json={"message": "offline"})
            if kind == "timeout":
                raise httpx.ReadTimeout("offline", request=request)
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "offline",
                "object": "chat.completion",
                "created": 1,
                "model": PROFILE["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "READY"},
                    }
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", intercept)
    config = types.GenerateContentConfig(
        temperature=0.9, seed=5, top_p=0.6, top_k=5, max_output_tokens=8
    )
    parts = [types.Part.from_text(text="test")]
    if kind == "tool":
        config.tools = [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(name="check_policy", description="Check policy")
                ]
            )
        ]
    if kind == "photo":
        parts.append(types.Part.from_bytes(data=b"offline", mime_type="image/webp"))
    request = LlmRequest(
        model="override", contents=[types.Content(role="user", parts=parts)], config=config
    )
    model = claims_model()
    assert model._additional_args["timeout"] == PROFILE["timeout_seconds"]

    async def run():
        return [r async for r in model.generate_content_async(request)]

    assert asyncio.run(run())
    assert config.temperature == 0.9
    if kind in ("retry", "timeout"):
        assert len(captured) == 1 + PROFILE["transient_retries"]
        assert captured[0] == captured[1]
    else:
        assert len(captured) == 1
    body = captured[0]
    for name in ("model", "temperature", "random_seed", "parallel_tool_calls"):
        assert body[name] == PROFILE[name]
    assert body.get("stream", False) is PROFILE["stream"]
    assert not {"top_p", "top_k", "max_tokens", "max_completion_tokens", "seed"} & body.keys()
    if kind == "tool":
        assert body["tools"][0]["function"]["name"] == "check_policy"
    if kind == "photo":
        assert "data:image/webp;base64," in json.dumps(body["messages"])


@pytest.mark.parametrize("status", [400, 401, 429, 502, 503, 504])
def test_bounded_retry_stays_on_medium(monkeypatch, status):
    monkeypatch.setenv("MISTRAL_API_KEY", "offline")
    attempts = []

    async def fail(self, request, stream=False):
        attempts.append(request.model)
        error = RuntimeError("sensitive")
        error.status_code = status
        raise error
        yield

    monkeypatch.setattr(LiteLlm, "generate_content_async", fail)
    with pytest.raises(ModelBusy if status >= 429 else RuntimeError) as error:
        asyncio.run(turn())
    assert "sensitive" not in str(error.value)
    retries = PROFILE["transient_retries"] if status >= 500 else 0
    assert attempts == [f"mistral/{PROFILE['model']}"] * (1 + retries)


def test_no_retry_after_output(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "offline")
    emitted = []

    async def partial(self, request, stream=False):
        emitted.append("tool")
        yield "tool"
        raise TimeoutError()

    monkeypatch.setattr(LiteLlm, "generate_content_async", partial)
    with pytest.raises(ModelBusy):
        asyncio.run(turn())
    assert emitted == ["tool"]
