"""Offline Step 6.9 checks. No SDK credentials, real HTTP, Chrome or model calls."""

import io
import json
import socket
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode

import httpx
import pytest
from google.adk.events import Event
from google.adk.sessions import Session
from google.genai import types
from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cloud_demo as demo  # noqa: E402
import portal_sessions  # noqa: E402
import report  # noqa: E402

sys.path.pop(0)

inv = demo.inv
RUN = "a" * 16
SID = str(uuid.uuid4())
CID = "CLM-" + uuid.uuid5(uuid.UUID(SID), "claim").hex[:16].upper()
NUMBER = "POL-ABCD1234"
STAMP = "2026-01-01T00:00:00+00:00"
DOMAIN = "https://demo.auth.us-east-2.amazoncognito.com"
URLS = {role: f"https://{role}.ecs.us-east-2.on.aws" for role in ("customer", "adjuster")}
MARKER = "private-test-marker"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(demo.application.ROOT / "scripts"))

    def denied(*args, **kwargs):
        raise AssertionError("Network, browser and credential discovery forbidden")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(inv.boto3, "Session", denied)
    monkeypatch.setattr(demo, "open_chrome", denied)
    monkeypatch.setattr(demo.cloud_evidence, "STORE", tmp_path / "evidence")
    monkeypatch.setattr(report, "APP", tmp_path)
    monkeypatch.setattr(demo.deployment, "guard", Mock())


@pytest.mark.parametrize("action", ["status", "test", "walkthrough"])
def test_preview(action, capsys):
    demo.main([action, "--dry-run"])
    assert "Offline preview" in capsys.readouterr().out


@pytest.mark.parametrize("action", ["test", "walkthrough"])
def test_incompatible_python_verifier_stops_before_submission(action, monkeypatch):
    monkeypatch.setattr(inv, "AWS", Mock())
    monkeypatch.setattr(inv, "local", lambda *_: {"implementation": "java"})
    monkeypatch.setattr(demo, "status", lambda *_: {"ready": True})
    monkeypatch.setattr(demo.aws_demo, "confirm", Mock(side_effect=AssertionError))
    with pytest.raises(inv.Blocked, match="Java events"):
        demo.main([action, "--account", "0" * 12, "--run-id", RUN])


def test_status(monkeypatch, capsys):
    aws = Mock(account="0" * 12, identity={"Arn": "test"})
    data = dict(
        mode="demo",
        run=RUN,
        operator=inv.operator(aws),
        expires=(inv.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S"),
        state="ready",
        origins=URLS,
    )
    data.update(revision=1, demo_policy=NUMBER)
    monkeypatch.setattr(inv, "recover", lambda *args, **kwargs: data.copy())
    aws.return_value.get_account_plan_state.return_value = dict(
        accountId=aws.account,
        accountPlanType="FREE",
        accountPlanStatus="ACTIVE",
        accountPlanRemainingCredits={"unit": "USD", "amount": 10},
    )
    names = inv.names(aws.account, RUN)["workload"]
    found = dict(
        TableName=names["Records"],
        BucketName=names["Evidence"],
        Domain=f"https://claims-demo-{RUN}.auth.{inv.REGION}.amazoncognito.com",
    )
    resources = dict(
        application=found,
        runtime=dict(RuntimeArn="runtime"),
        cleanup={},
        executor={},
        **{role: dict(Endpoint=url) for role, url in URLS.items()},
    )
    aws.return_value.get_agent_runtime.return_value = dict(
        status="READY", agentRuntimeArn="runtime"
    )
    stacks = {}
    for k, output in resources.items():
        name = inv.stack_name(k, RUN)
        data[k] = f"arn:aws:cloudformation:{inv.REGION}:{aws.account}:stack/{name}/mock"
        stacks[name] = dict(
            StackId=data[k],
            StackName=name,
            StackStatus="CREATE_COMPLETE",
            Tags=[dict(Key=x, Value=y) for x, y in inv.tags(RUN, data["expires"], k).items()],
            Outputs=[dict(OutputKey=x, OutputValue=y) for x, y in output.items()],
            Parameters=[dict(ParameterKey="ExpiresAt", ParameterValue=data["expires"])],
        )
    monkeypatch.setattr(inv, "stack", lambda _, name: stacks.get(name))
    monkeypatch.setattr(demo.aws_demo, "timer", Mock())
    monkeypatch.setattr(demo.demo_services, "health", Mock())
    assert demo.status(aws, data) == found
    output = capsys.readouterr().out
    assert "Remaining" in output and "10 USD" in output and aws.account not in output
    data["origins"] = {}
    with pytest.raises(inv.Blocked):
        demo.status(aws, data)
    stacks.pop(inv.CONTROL)
    assert demo.status(aws, data) is None


@pytest.mark.parametrize("bad", ["none", "form", "state", "role"])
def test_hosted_sessions(monkeypatch, bad):
    monkeypatch.setattr(portal_sessions, "getpass", lambda _: MARKER)
    for role, origin in URLS.items():
        callback = origin + "/auth/callback"
        query = urlencode(
            dict(state=role, redirect_uri=callback, client_id=role, code_challenge_method="S256")
        )

        def handle(request):
            assert request.url.host in (httpx.URL(origin).host, httpx.URL(DOMAIN).host)
            if request.url.path == "/":
                return httpx.Response(
                    303, headers={"location": DOMAIN + "/oauth2/authorize?" + query}
                )
            if request.url.path == "/oauth2/authorize":
                return httpx.Response(302, headers={"location": "/login?" + query})
            if request.url.path == "/login" and request.method == "GET":
                action = "https://wrong.invalid/login" if bad == "form" else "/login?" + query
                return httpx.Response(
                    200,
                    text=f'<form method="POST" action="{action}"><input type="hidden" name="_csrf" value="test"><input name="username"><input type="password" name="password"></form>',
                )
            if request.url.path == "/login":
                assert MARKER.encode() in request.content and request.headers["Origin"] == DOMAIN
                return httpx.Response(
                    302,
                    headers={
                        "location": callback
                        + "?code=stub&state="
                        + ("wrong" if bad == "state" else role)
                    },
                )
            if request.url.path == "/auth/callback":
                return httpx.Response(303, headers={"set-cookie": "example=1; Path=/; Secure"})
            assert request.url.path == "/api/identity" and request.headers["cookie"] == "example=1"
            return httpx.Response(200, json={"role": "wrong" if bad == "role" else role})

        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            if bad == "none":
                demo.authenticate(client, role, origin, DOMAIN, role)
            else:
                with pytest.raises(inv.Blocked):
                    demo.authenticate(client, role, origin, DOMAIN, role)


def snapshot(refs):
    events = []
    facts = dict(
        claim_id=CID, policy_number=NUMBER, incident={}, policy={}, evidence={"photo_refs": refs}
    )
    for agent in demo.walkthrough.AGENTS:
        events.append(Event(author=agent, content=types.Content(parts=[types.Part(text=MARKER)])))
        if agent == "reply_agent":
            break
        if agent == "assessment_agent":
            facts.update(coverage_result={}, risk_result={}, cost_estimate={})
        if agent == "escalation_agent":
            facts.update(priority_result={})
        events.append(Event(author="workflow", output={"claim_context": facts.copy()}))
    return Session(app_name="demo", id=SID, user_id=MARKER, events=events).model_dump_json()


@pytest.mark.parametrize(
    "case", ["api", "browser", "photo", "trace", "limit", "duplicate", "queue", "result", "manual"]
)
def test_claim(monkeypatch, tmp_path, case):
    refs = [f"s3://bucket/photos/{SID}/{i}.webp" for i in range(3)]
    policy = dict(
        vin="5YJSA1E26HF000001",
        policyholder_name="Taylor Demo",
        coverage=dict(limits=5000, deductible=500, collision=True),
    )
    claim = dict(
        claim_id=CID,
        policy_number=NUMBER,
        status="pending_review",
        policy=policy,
        queued_at=STAMP,
        evidence={"photo_refs": refs},
        coverage_result={"status": "covered"},
        risk_result={"risk_flag": "clean"},
        priority_result={"priority": "high"},
        recommendation={"recommended_action": "needs_manual_review"},
        cost_estimate=dict(estimated_cost_low=4770, estimated_cost_high=6625),
    )
    log = dict(
        claim_id=CID,
        policy_number=NUMBER,
        final_decision=demo.DECISION,
        logged_at=STAMP,
        adjuster_notes=MARKER,
    )
    records = dict(
        escalations=claim,
        client_sessions=dict(
            backend="agentcore",
            user_id=MARKER,
            claim_id=CID,
            photo_count=3,
            outcome={"status": "pending_review"},
        ),
        adk_sessions={"snapshot": snapshot(refs[::-1] if case == "trace" else refs)},
        policies=policy,
    )
    aws = Mock(account="0" * 12)

    def read(Key, **kw):
        value = records.get(Key["collection"]["S"])
        return {"Item": {"document": {"S": json.dumps(value)}}} if value else {}

    aws.return_value.get_item.side_effect = read
    files = demo.photos()
    aws.return_value.get_object.side_effect = lambda Key, **kw: {
        "Body": io.BytesIO(b"invalid" if case == "photo" else files[int(Key.split("/")[-1][0])])
    }
    data = dict(run=RUN, origins=URLS, demo_policy=NUMBER)
    foundation = dict(TableName="table", BucketName="bucket")

    def approve():
        records["claims_log"] = log
        claim.update(status="resolved", resolved_at=STAMP)

    def manual():
        opened = []
        monkeypatch.setattr(
            demo, "open_chrome", lambda url, private=False: opened.append((url, private))
        )
        monkeypatch.setattr(
            inv,
            "rows",
            Mock(side_effect=[[], [dict(id={"S": CID}, document={"S": json.dumps(claim)})]]),
        )

        def answer(prompt):
            if "Resolved" in prompt:
                approve()
            return "no" if case == "manual" and "Refresh" in prompt else "yes"

        monkeypatch.setattr("builtins.input", answer)
        result = demo.guided(aws, data, foundation)
        assert opened == [(URLS["customer"], False), (URLS["adjuster"], True)]
        return result

    decisions = []

    def request(r):
        p = r.url.path
        done = "claims_log" in records
        if p == "/api/policies":
            return httpx.Response(
                200, json=dict(policy, policy_number=NUMBER, vin=json.loads(r.content)["vin"])
            )
        if p == "/api/session":
            return httpx.Response(200, json={"session_id": SID})
        if p.endswith("/message"):
            assert r.headers.get("Idempotency-Key")
            return httpx.Response(200, json={})
        if p.startswith("/api/session/"):
            outcome = {"status": "pending_review"}
            if done and case != "result":
                outcome = dict(status="approved", approved_amount=4859)
            return httpx.Response(
                200, json=dict(photo_count=3, claim_id=CID, policy_number=NUMBER, outcome=outcome)
            )
        if p == "/api/queue":
            return httpx.Response(200, json=[claim] if not done or case == "queue" else [])
        if p == "/api/history":
            return httpx.Response(200, json=[log] if done else [])
        if "/photos/" in p:
            return httpx.Response(200, content=files[int(p[-1])])
        assert p.endswith("/decision")
        amount = json.loads(r.content)["amount"]
        decisions.append(amount)
        if amount == 5001:
            return httpx.Response(200 if case == "limit" else 400)
        if done:
            return httpx.Response(200 if case == "duplicate" else 409)
        approve()
        return httpx.Response(200, json=log)

    def run():
        if case in ("browser", "manual"):
            return manual()
        with (
            httpx.Client(base_url=URLS["customer"], transport=httpx.MockTransport(request)) as c,
            httpx.Client(base_url=URLS["adjuster"], transport=httpx.MockTransport(request)) as a,
        ):
            return demo.api(aws, data, foundation, c, a)

    if case not in ("api", "browser"):
        with pytest.raises(inv.Blocked):
            run()
        if case in ("trace", "photo", "manual"):
            assert not decisions
        return
    result = run()
    assert decisions == ([5001, 4859, 4859] if case == "api" else [])
    demo.cloud_evidence.save(RUN, case, *result)
    monkeypatch.setattr("sys.argv", ["report", "--aws-run", RUN, "--mode", case])
    report.main()
    base = tmp_path / ".local/reports" / f"aws-{case}-claim-{CID[-4:]}"
    html = base.with_suffix(".html").read_text()
    pdf = " ".join(page.extract_text() for page in PdfReader(base.with_suffix(".pdf")).pages)
    for view in (html, pdf):
        assert "4 agents / 3 handoffs verified" in view and "$4,859.00" in view
        assert ("screen untested" in view) == (case == "api")
        assert ("confirmed on screen" in view) == (case == "browser")
    for text in (html, pdf, demo.cloud_evidence.location(RUN, case).read_text()):
        for value in (CID, NUMBER, SID, MARKER, refs[0], policy["vin"]):
            assert value not in text
