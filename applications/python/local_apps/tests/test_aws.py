"""Exercise the AWS application boundary with no cloud credentials or network."""

import asyncio
import io
import json
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from adjuster_portal import routers as adjuster
from claims_core import aws
from claims_core.evidence import load_photo, s3_photo_key, save_customer_photo
from claims_core.storage import ArrayUnion, get_store
from client_portal import agentcore_runtime as runtime
from client_portal import routers as customer
from client_portal import runner_service
from client_portal.agentcore_startup import create_app
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from google.adk.models.lite_llm import LiteLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from moto import mock_aws
from portal_auth import TOKEN, Cognito, create_portal

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "https://demo.example.org"
BUCKET = "offline-claims-evidence"
ARN = "arn:aws:bedrock-agentcore:us-east-2:000000000000:runtime/claims-abcdefghij"
ISSUER = "https://cognito-idp.us-east-2.amazonaws.com/us-east-2_Test"


@pytest.fixture
def demo(monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected network connection")

    monkeypatch.setattr(socket.socket, "connect", offline)
    for key, value in {
        "AWS_REGION": "us-east-2",
        "AWS_EC2_METADATA_DISABLED": "true",
        "CLAIMS_STORE": "dynamodb",
        "CLAIMS_AWS_TABLE": "claims",
        "CLAIMS_EVIDENCE_BUCKET": BUCKET,
        "CLAIMS_EVIDENCE_PREFIX": "demo",
        "AGENT_BACKEND": "agentcore",
        "AGENTCORE_RUNTIME_ARN": ARN,
        "COGNITO_CLIENT_ID": "demo",
        "COGNITO_USER_POOL_ID": "us-east-2_Test",
        "COGNITO_DOMAIN": "https://demo.auth.us-east-2.amazoncognito.com",
        "PORTAL_ORIGIN": ORIGIN,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    get_store.cache_clear()
    runtime._load_runtime_secret.cache_clear()
    with mock_aws():
        aws.client("dynamodb").create_table(
            TableName="claims",
            AttributeDefinitions=[
                {"AttributeName": k, "AttributeType": "S"} for k in ("collection", "id")
            ],
            KeySchema=[
                {"AttributeName": "collection", "KeyType": "HASH"},
                {"AttributeName": "id", "KeyType": "RANGE"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        aws.client("s3").create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": aws.region()}
        )
        secret = aws.client("secretsmanager").create_secret(Name="demo", SecretString="offline")
        monkeypatch.setenv("MISTRAL_SECRET_ARN", secret["ARN"])
        get_store().collection("demo_identity").document("customer").set({"subject": "taylor"})
        yield get_store()
    get_store.cache_clear()
    runtime._load_runtime_secret.cache_clear()


@pytest.fixture
def sign(demo, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda self, token: SimpleNamespace(key=key.public_key()),
    )

    def token(role="customer", user="taylor", **changes):
        claims = {
            "iss": ISSUER,
            "sub": user,
            "aud": "demo",
            "exp": int(time.time()) + 600,
            "iat": int(time.time()),
            "token_use": "id",
            "cognito:groups": [role],
        }
        return jwt.encode({**claims, **changes}, key, algorithm="RS256")

    return token


def portal(role, token=None):
    module = customer if role == "customer" else adjuster
    app = create_portal(role, role, module.router)
    client = TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}, follow_redirects=False)
    if token:
        client.cookies.set(TOKEN, token)
    return client


def test_dynamo_query_merge_and_transaction_conflict(demo):
    items = demo.collection("docs")
    items.document("one").set({"nested": {"cost": 1.25}, "flags": ["x"]})
    items.document("one").set({"nested": {"n": 4}, "flags": ArrayUnion(["x", "y"])}, merge=True)
    items.document("two").set({"nested": {"cost": 3.25}})
    assert items.document("one").get().to_dict() == {
        "nested": {"cost": 1.25, "n": 4},
        "flags": ["x", "y"],
    }
    assert list(items.query([("nested.cost", ">", 1)], "-nested.cost", 1)) == ["two"]
    calls = []

    def update(tx):
        calls.append(tx.get("docs", "one")["flags"])
        if len(calls) == 1:
            items.document("one").set({"flags": ["concurrent"]}, merge=True)
        tx.set("docs", "two", {"seen": calls[-1]})

    demo.atomic(update)
    assert calls == [["x", "y"], ["concurrent"]]
    assert demo.read("docs", "two") == {"seen": ["concurrent"]}


def test_photo_honors_bucket_encryption(demo):
    s3 = aws.client("s3")
    key_id = "arn:aws:kms:us-east-2:" + "0" * 12 + ":key/" + "a" * 36
    s3.put_bucket_encryption(
        Bucket=BUCKET,
        ServerSideEncryptionConfiguration={
            "Rules": [
                {
                    "ApplyServerSideEncryptionByDefault": {
                        "SSEAlgorithm": "aws:kms",
                        "KMSMasterKeyID": key_id,
                    }
                }
            ]
        },
    )
    ref = save_customer_photo("sid", 0, b"photo", "image/webp")
    obj = s3.head_object(Bucket=BUCKET, Key=s3_photo_key(ref, "sid"))
    assert obj["ServerSideEncryption"] == "aws:kms"
    assert obj["SSEKMSKeyId"] == key_id


def test_restricted_photo_references(demo):
    ref = save_customer_photo("sid", 0, b"photo", "image/webp")
    assert load_photo(ref) == b"photo"
    for bad in (ref.replace(BUCKET, "other"), ref.replace("demo/", "../"), "/tmp/x", ref + "/.."):
        with pytest.raises(ValueError):
            load_photo(bad)
    with pytest.raises(ValueError):
        s3_photo_key(ref, "other-session")
    with pytest.raises(ValueError):
        save_customer_photo("sid", 1, b"x", "image/svg+xml")


@pytest.mark.parametrize(
    "missing",
    [
        "CLAIMS_STORE",
        "AWS_REGION",
        "CLAIMS_AWS_TABLE",
        "AGENTCORE_RUNTIME_ARN",
        "CLAIMS_EVIDENCE_BUCKET",
        "COGNITO_CLIENT_ID",
        "PORTAL_ORIGIN",
        "AGENT_BACKEND",
    ],
)
def test_missing_settings_block_aws_startup(demo, monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        Cognito("customer")


def test_runtime_rejects_missing_region_before_importing_agents():
    # Use a fresh interpreter because the rest of this suite already imported ADK.
    probe = """
import sys
from client_portal.agentcore_startup import create_app

try:
    create_app()
except RuntimeError as error:
    assert "AWS_REGION is required" in str(error)
else:
    raise AssertionError("Missing region accepted")
for module in ("client_portal.agentcore_runtime", "google.adk", "insurance_claim_agent", "boto3"):
    assert module not in sys.modules, module
"""
    subprocess.run(
        [sys.executable, "-IB", "-c", probe],
        env={"CLAIMS_AWS_IMAGE": "1", "AGENT_BACKEND": "agentcore", "CLAIMS_STORE": "dynamodb"},
        check=True,
        timeout=10,
    )


def test_runtime_factory_and_direct_launch_enforce_same_settings(demo, monkeypatch):
    assert create_app() is runtime.app
    with TestClient(create_app()) as worker:
        assert worker.get("/ping").json() == {"status": "Healthy"}
        assert worker.post("/invocations", json={}).status_code == 422
    monkeypatch.setenv("MISTRAL_SECRET_ARN", "invalid")
    with pytest.raises(RuntimeError, match="Invalid MISTRAL_SECRET_ARN"):
        create_app()
    with pytest.raises(RuntimeError, match="Invalid MISTRAL_SECRET_ARN"):
        with TestClient(runtime.app):
            pytest.fail("Direct launch accepted an invalid secret reference")


def test_roles_ownership_and_photos(demo, sign):
    staff = portal("adjuster")
    for path in ("/api/queue", "/api/history", "/api/policies", "/api/claims/a/photos/0"):
        assert staff.get(path).status_code == 401
    staff.cookies.set(TOKEN, sign())
    assert staff.get("/api/claims/a/photos/0").status_code == 403
    assert staff.post("/api/claims/a/decision", json={"action": "deny"}).status_code == 403
    assert portal("customer", sign("adjuster")).post("/api/session", json={}).status_code == 403
    assert portal("customer").get("/api/session/a/history").status_code == 401
    demo.collection("client_sessions").document("private").set(
        {"user_id": "other", "backend": "agentcore"}
    )
    client = portal("customer", sign())
    assert client.get("/api/session/private/history").status_code == 404
    assert client.post("/api/session/private/message", data={"text": "hello"}).status_code == 404
    assert (
        client.post(
            "/api/session", json={}, headers={"Origin": "https://other.example"}
        ).status_code
        == 403
    )
    for bad in [
        sign(aud="other"),
        sign(iss="other"),
        sign(token_use="access"),
        sign(exp=1),
        "invalid",
    ]:
        client.cookies.set(TOKEN, bad)
        assert client.get("/api/identity").status_code == 401


def test_cognito_callback_binds_browser_and_nonce(sign, monkeypatch):
    client = portal("customer")
    response = client.get("/")
    params = parse_qs(urlsplit(response.headers["location"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert client.get("/auth/callback?code=x&state=wrong").status_code == 400

    async def exchange(self, url, data):
        assert data["code_verifier"] and data["redirect_uri"] == ORIGIN + "/auth/callback"
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"id_token": sign(nonce=params["nonce"][0])},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", exchange)
    response = client.get("/auth/callback", params={"code": "x", "state": params["state"][0]})
    assert response.status_code == 303
    assert (
        "Secure" in response.headers["set-cookie"] and "HttpOnly" in response.headers["set-cookie"]
    )
    assert client.get("/api/identity").json() == {"role": "customer"}


def test_claim_across_restart_and_lost_response(demo, sign, monkeypatch):
    """Real ADK, claim tools, HTTP routes and S3/DynamoDB adapters. Script only inference and transport."""
    staff = portal("adjuster", sign("adjuster", "reviewer"))
    client = portal("customer", sign())
    policy = staff.post(
        "/api/policies",
        json={
            "policyholder_name": "Taylor Demo",
            "vin": "DEMO123",
            "listed_drivers": ["Taylor Demo"],
            "collision": True,
            "comprehensive": False,
            "deductible": 500,
            "limits": 5000,
            "effective_date": "2025-01-01",
            "expiration_date": "2030-01-01",
            "exclusions": [],
        },
    ).json()
    number = policy["policy_number"]
    prices = json.loads((ROOT.parent.parent / "shared/data/seed/parts_pricing.json").read_text())
    for part in ["front_bumper", "hood", "headlight", "fender"]:
        demo.collection("parts_pricing").document(part).set(prices[part])

    photos = sorted((ROOT.parent.parent / "shared/data/sample-photos/CLM-93776584").glob("*.webp"))
    files = [("images", (p.name, p.read_bytes(), "image/webp")) for p in photos]
    assert len(photos) == 3
    stages, observed_photos = [], []
    responses = iter(
        [
            "What happened?",
            (
                "start_claim_intake",
                dict(
                    incident_date="2026-12-01",
                    incident_time="14:30",
                    location="Ohio",
                    description="Hit a pole",
                    driver_name="Taylor Demo",
                    is_drivable=False,
                    anyone_injured=False,
                    other_party_involved=False,
                    other_party_info="",
                    police_report_filed=False,
                ),
            ),
            ("identify_policy", {"policy_number": number}),
            "Please add the last photo and VIN.",
            (
                "record_damage_evidence",
                dict(
                    photo_descriptions=["Bumper", "Hood", "Headlight"],
                    customer_damage_description="Front suspension noise",
                    consistency_score=0.95,
                    consistency_note="",
                    vin="DEMO123",
                ),
            ),
            ("finish_task", {"result": "Intake complete"}),
            (
                "verify_coverage",
                dict(
                    incident_type="collision",
                    cause_covered=True,
                    coverage_confidence=0.95,
                    coverage_reasoning="Covered",
                ),
            ),
            ("check_claim_history", {}),
            (
                "estimate_repair_cost",
                dict(
                    photo_confirmed_parts=["front_bumper", "hood", "headlight", "fender"],
                    claimed_only_parts=["radiator", "airbag_system"],
                ),
            ),
            "Assessment complete",
            ("classify_claim_priority", {}),
            ("recommend_decision", {}),
            ("package_for_adjuster", {}),
            "Queued for review",
            "Waiting for review",
        ]
    )

    async def scripted_model(self, request, stream=False):
        assert request.model.startswith("mistral/")
        tools = request.tools_dict
        stages.append(
            next(
                (
                    stage
                    for tool, stage in [
                        ("start_claim_intake", "intake"),
                        ("verify_coverage", "assessment"),
                        ("package_for_adjuster", "escalation"),
                    ]
                    if tool in tools
                ),
                "reply",
            )
        )
        observed_photos.append(
            [
                part.inline_data.data
                for c in request.contents
                for part in c.parts
                if part.inline_data
            ]
        )
        await asyncio.sleep(0.01)
        reply = next(responses)
        if isinstance(reply, tuple):
            name, args = reply
            assert name in tools
            part = types.Part(function_call=types.FunctionCall(name=name, args=args))
        else:
            part = types.Part(text=reply)
        yield LlmResponse(content=types.Content(role="model", parts=[part]))

    monkeypatch.setattr(LiteLlm, "generate_content_async", scripted_model)
    monkeypatch.setattr(runner_service, "INITIAL_BACKOFF_SECONDS", 0)
    original = aws.client
    lost = []
    invocations = []

    def invoke_agent_runtime(**options):
        body = json.loads(options["payload"])
        assert body["session_id"] == options["runtimeSessionId"]
        assert options["agentRuntimeArn"] == ARN and len(options["payload"]) < 2000
        invocations.append(body)
        # Cold start on every call. The last response is lost after the atomic commit.
        with TestClient(runtime.app) as worker:
            assert worker.get("/ping").json() == {"status": "Healthy"}
            response = worker.post(
                "/invocations",
                json=body,
                headers={"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": body["session_id"]},
            )
            assert response.status_code == 200, response.text
        if response.json()["outcome"] and not lost:
            lost.append(body)
            raise TimeoutError
        return {"response": io.BytesIO(response.content)}

    def factory(service, **kwargs):
        if service == "bedrock-agentcore":
            assert kwargs["config"].read_timeout > runtime.TURN_TIMEOUT
            return SimpleNamespace(invoke_agent_runtime=invoke_agent_runtime)
        return original(service, **kwargs)

    monkeypatch.setattr(aws, "client", factory)
    start = {"Idempotency-Key": str(uuid.uuid4())}
    sid = client.post("/api/session", json={}, headers=start).json()["session_id"]
    assert client.post("/api/session", json={}, headers=start).json()["session_id"] == sid
    path = f"/api/session/{sid}"
    first = client.post(
        path + "/message", data={"text": "Hit a pole, car cannot drive."}, files=files[:2]
    )
    assert "DEMO123" not in first.text + str(demo.read("adk_sessions", sid)["snapshot"])
    claim = first.json()["claim_id"]
    assert claim and claim == runner_service.claim_id(sid)
    assert stages == ["intake"] * 4
    get_store.cache_clear()
    runtime._load_runtime_secret.cache_clear()
    client = portal("customer", sign())
    last = client.post(
        path + "/message", data={"text": "VIN DEMO123, suspension noise."}, files=files[2:]
    )
    assert last.json()["outcome"] == {"status": "pending_review"}
    assert len(lost) == 1 and lost[0] == invocations[-1]
    assert list(dict.fromkeys(stages)) == ["intake", "assessment", "escalation", "reply"]
    assert [p.read_bytes() for p in photos] in observed_photos
    assert len(demo.collection("escalations").list_all()) == 1
    detail = staff.get(f"/api/claims/{claim}").json()
    assert detail["policy"]["vin"] == "DEMO123"
    assert "vin" not in demo.read("escalations", claim)["policy"]
    provenance = detail["cost_estimate"]["part_provenance"]
    assert provenance["suspension"]["provenance"] == "claimed_only"
    assert not {"airbag_system", "radiator", "fender"}.intersection(provenance)
    checkpoint = demo.read("adk_sessions", sid)["snapshot"]
    assert "s3://" in checkpoint and "inline_data" not in checkpoint
    history = client.get(path + "/history").json()
    assert history["photo_count"] == 3 and len(history["transcript"]) == 5
    assert "recommendation" not in str(history) and "s3://" not in str(history)
    assert staff.get("/api/queue").json()[0]["claim_id"] == claim
    for index, photo in enumerate(photos):
        assert staff.get(f"/api/claims/{claim}/photos/{index}").content == photo.read_bytes()
    decision = f"/api/claims/{claim}/decision"
    assert staff.post(decision, json={"action": "approve", "amount": 5001}).status_code == 400
    approve = {"action": "approve", "amount": 4859, "reason": "Internal notes"}
    assert staff.post(decision, json=approve).status_code == 200
    assert staff.post(decision, json=approve).status_code == 409
    assert staff.get("/api/queue").json() == []
    assert len(staff.get("/api/history").json()) == 1
    count = len(invocations)
    refreshed = client.get(path + "/history").json()
    assert refreshed["outcome"] == {"status": "approved", "approved_amount": 4859}
    assert "Internal notes" not in str(refreshed)
    assert len(invocations) == count


def _begin(demo):
    sid = str(uuid.uuid4())
    demo.collection("client_sessions").document(sid).set(
        {
            "user_id": "taylor",
            "backend": "agentcore",
            "claim_id": None,
            "photo_count": 0,
            "outcome": None,
            "transcript": [],
        }
    )
    return {
        "session_id": sid,
        "user_id": "taylor",
        "turn_id": str(uuid.uuid4()),
        "text": "hello",
        "images": [],
    }


def test_slow_mistral_and_simultaneous_retry(demo, monkeypatch):
    body = _begin(demo)
    started = asyncio.Event()
    ready = asyncio.Event()

    async def delayed(self, request, stream=False):
        started.set()
        await ready.wait()
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Ready")]))

    monkeypatch.setattr(LiteLlm, "generate_content_async", delayed)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=runtime.app), base_url=ORIGIN
        ) as worker:
            first = asyncio.create_task(worker.post("/invocations", json=body))
            await asyncio.wait_for(started.wait(), 5)
            try:
                assert (await asyncio.wait_for(worker.get("/ping"), 1)).status_code == 200
                retry = await worker.post("/invocations", json=body)
                assert retry.json()["rate_limited"]
            finally:
                ready.set()
            assert (await first).json()["reply_text"] == "Ready"
            assert (
                await worker.post("/invocations", json={**body, "text": "changed"})
            ).status_code == 409

    asyncio.run(run())
    assert len(demo.read("client_sessions", body["session_id"])["transcript"]) == 2


def test_rate_limit_mid_intake_and_retry(demo, monkeypatch):
    body = _begin(demo)
    seen = []

    async def limited(self, request, stream=False):
        has_incident = [
            p.function_response
            for c in request.contents
            for p in c.parts
            if p.function_response and p.function_response.name == "start_claim_intake"
        ]
        if has_incident:
            seen.append(has_incident[-1].response["claim_id"])
            if len(seen) == 1:
                error = RuntimeError("provider details")
                error.status_code = 429
                raise error
            part = types.Part(text="Next question")
        else:
            part = types.Part(
                function_call=types.FunctionCall(
                    name="start_claim_intake",
                    args={
                        "incident_date": "2026-12-01",
                        "incident_time": "14:30",
                        "location": "Ohio",
                        "description": "Hit a pole",
                        "driver_name": "Taylor Demo",
                        "is_drivable": False,
                        "anyone_injured": False,
                        "other_party_involved": False,
                        "other_party_info": "",
                        "police_report_filed": False,
                    },
                )
            )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))

    monkeypatch.setattr(LiteLlm, "generate_content_async", limited)
    with TestClient(runtime.app) as worker:
        first = worker.post("/invocations", json=body)
        assert first.status_code == 200 and first.json()["rate_limited"]
        assert demo.read("adk_sessions", body["session_id"]) is None
        result = worker.post("/invocations", json=body).json()
        assert result["reply_text"] == "Next question"
        assert seen == [result["claim_id"]] * 2
        assert len(demo.collection("agent_turns").list_all()) == 1


def test_invocation_rejects_foreign_photos_and_identity(demo):
    body = _begin(demo)
    with TestClient(runtime.app) as worker:
        assert worker.post("/invocations", json={**body, "user_id": "other"}).status_code == 404
        bad = save_customer_photo("other", 0, b"test", "image/webp")
        assert (
            worker.post("/invocations", json={**body, "images": [[bad, "image/webp"]]}).status_code
            == 400
        )
        assert (
            worker.post(
                "/invocations",
                json=body,
                headers={
                    "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": str(uuid.uuid4()),
                },
            ).status_code
            == 400
        )
        assert demo.collection("agent_turns").list_all() == {}


def test_botocore_signs_invocation_before_transport(demo, monkeypatch):
    """Intercept the SDK after signing with Moto's synthetic test identity."""

    class SignedRequestCaptured(Exception):
        pass

    body = _begin(demo)
    sdk = aws.client("bedrock-agentcore")
    captured = []

    def intercept(request, **kwargs):
        assert request.headers["Authorization"].startswith(b"AWS4-HMAC-SHA256 ")
        header = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
        assert request.headers[header].decode() == body["session_id"]
        assert json.loads(request.body) == body
        captured.append(request.method)
        raise SignedRequestCaptured

    sdk.meta.events.register_first("before-send.bedrock-agentcore.InvokeAgentRuntime", intercept)
    monkeypatch.setattr(aws, "client", lambda *args, **kwargs: sdk)
    with pytest.raises(SignedRequestCaptured):
        asyncio.run(runner_service.send_turn(**body))
    assert captured == ["POST"]


def test_upload_limits_and_denial_refresh(demo, sign, monkeypatch):
    body = _begin(demo)
    sid = body["session_id"]
    client = portal("customer", sign())
    monkeypatch.setattr(customer, "MAX_IMAGE_BYTES", 5)
    path = f"/api/session/{sid}"
    response = client.post(
        path + "/message", files={"images": ("test.jpg", b"123456", "image/jpeg")}
    )
    assert response.status_code == 413
    assert demo.read("client_sessions", sid)["photo_count"] == 0
    claim = runner_service.claim_id(sid)
    demo.collection("client_sessions").document(sid).set(
        {"claim_id": claim, "outcome": {"status": "pending_review"}}, merge=True
    )
    demo.collection("escalations").document(claim).set({"status": "pending_review"})
    staff = portal("adjuster", sign("adjuster"))
    assert staff.post(f"/api/claims/{claim}/decision", json={"action": "deny"}).status_code == 200
    assert client.get(path + "/history").json()["outcome"] == {"status": "denied"}


def test_exclusive_role_and_independent_policy_owner(demo, sign):
    from claims_core import claims

    for role in ("customer", "adjuster"):
        mixed = portal(role, sign(**{"cognito:groups": ["customer", "adjuster"]}))
        assert mixed.get("/api/identity").status_code == 403
    demo.collection("policies").document("POL-A").set({"vin": "VEHICLE123"})
    state = {}

    def lookup(user):
        return claims.identify_policy("POL-A", state, subject=user, messages=["VEHICLE123"])

    unknown = lookup("taylor")
    demo.collection("policy_owners").document("POL-A").set({"subject": "taylor"})
    assert lookup("someone-else") == unknown and not state
    result = claims.identify_policy("POL-A", state, subject="taylor", messages=[])
    assert result["status"] == "found"
    assert "VEHICLE123" not in str((result, state))


def test_assistant_cannot_supply_customer_vin():
    from insurance_claim_agent import tools

    def message(role, text):
        return SimpleNamespace(role=role, parts=[SimpleNamespace(text=text, thought=False)])

    event = SimpleNamespace(author="intake", content=message("model", "VIN CAR123"))
    session = SimpleNamespace(user_id="taylor", events=[event])
    invocation = SimpleNamespace(session=session, user_content=message("user", "I have a claim."))
    context = SimpleNamespace(
        state={"policy": {"coverage": {}}}, get_invocation_context=lambda: invocation
    )
    result = tools.record_damage_evidence([], "damage", 1.0, "", "CAR123", context)
    assert "error" in result and "evidence" not in context.state
