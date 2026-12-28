"""Step 6.9. Run-scoped status, manual browser guidance and authenticated API checks."""

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta

import _paths  # noqa: F401
import application
import aws_demo
import demo_services
import deployment
import httpx
import inventory as inv
from inventory import Blocked, require
from portal_sessions import authenticate

sys.path.insert(0, str(application.ROOT / "scripts"))
import cloud_evidence  # noqa: E402
import demo_evidence  # noqa: E402
import walkthrough  # noqa: E402

DECISION = "approved:4859.0"
PHOTO_DIR = application.ROOT.parent.parent / "shared/data/sample-photos/CLM-93776584"


def photos():
    files = sorted(PHOTO_DIR.glob("*.webp"))
    require(len(files) == 3, "Need the three bundled photos")
    return [p.read_bytes() for p in files]


def status(aws, data):
    run = data["run"]
    require(
        data["mode"] == "demo" and data["operator"] == inv.operator(aws), "Wrong run or identity"
    )
    print("Implementation:", data.get("implementation", "python"))
    expiry = datetime.fromisoformat(data["expires"] + "+00:00")
    left = int((expiry - inv.now()).total_seconds())
    print(
        f"Cleanup deadline {expiry.isoformat()}. Remaining {max(0, left) // 60} min {max(0, left) % 60} sec."
    )
    plan = aws("freetier").get_account_plan_state()
    require(plan["accountId"] == aws.account, "Account mismatch")
    credit = plan["accountPlanRemainingCredits"]
    print(
        "Plan",
        plan["accountPlanType"],
        plan["accountPlanStatus"],
        "credits",
        credit["amount"],
        credit["unit"],
    )
    outputs = {}
    for kind in ("executor", "cleanup", "application", "runtime", *application.PORTALS):
        state = inv.stack(aws, inv.stack_name(kind, run))
        print(kind, state["StackStatus"] if state else "absent")
        if state:
            require(data.get(kind) == state["StackId"], "Untracked stack")
            inv.check_stack(aws, state, run, kind, data[kind])
            if state["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
                outputs[kind] = {p["OutputKey"]: p["OutputValue"] for p in state.get("Outputs", [])}
    if "cleanup" in outputs:
        aws_demo.timer(aws, data)
        print("Cleanup schedule verified")
    if len(outputs) != 6 or data.get("state") != "ready" or left <= 0:
        print("Demo unavailable. Inspect cleanup-status.")
        return None
    urls = application.origins({role: outputs[role]["Endpoint"] for role in application.PORTALS})
    require(urls == data["origins"], "Portal endpoints changed")
    checkpoint = inv.recover(aws, run, inv.stack(aws, inv.CONTROL), False, require_checkpoint=True)
    require(
        all(
            checkpoint[k] == data[k]
            for k in (*outputs, "state", "revision", "origins", "demo_policy")
        ),
        "Run checkpoint changed",
    )
    f = outputs["application"]
    names = inv.names(aws.account, run)["workload"]
    require(
        f["TableName"] == names["Records"]
        and f["BucketName"] == names["Evidence"]
        and f["Domain"] == f"https://claims-demo-{run}.auth.{inv.REGION}.amazoncognito.com",
        "Unexpected demo resources",
    )
    runtime = outputs["runtime"]["RuntimeArn"]
    state = aws("bedrock-agentcore-control").get_agent_runtime(
        agentRuntimeId=runtime.split("/")[-1]
    )
    print("AgentCore", state["status"])
    require(
        state["agentRuntimeArn"] == runtime and state["status"] == "READY", "Runtime unavailable"
    )
    demo_services.health(aws, f, urls, outputs)
    print("Both ECS services healthy. Anonymous APIs denied. Cognito redirects verified.")
    return f


def record(aws, f, collection, key):
    response = aws("dynamodb").get_item(
        TableName=f["TableName"],
        ConsistentRead=True,
        Key={"collection": {"S": collection}, "id": {"S": key}},
    )
    return json.loads(response["Item"]["document"]["S"]) if "Item" in response else None


def verify_trace(snapshot, sid, cid, number, refs, owner):
    from google.adk.sessions import Session

    session = Session.model_validate_json(snapshot)
    require(
        session.id == sid
        and session.user_id == owner
        and walkthrough.verified_flow(session.events, cid, number),
        "Missing agents or claim handoffs",
    )
    for e in session.events:
        facts = e.output.get("claim_context") if isinstance(e.output, dict) else None
        if facts:
            require(
                facts["evidence"]["photo_refs"] == refs
                and facts["claim_id"] == cid
                and facts["policy_number"] == number,
                "Handoff changed claim evidence",
            )
    rows = demo_evidence.capture(session.events)
    demo_evidence.validate(rows)
    require(demo_evidence.complete_trace(rows), "Incomplete ADK event trace")
    return rows


def pending(aws, f, number, cid, sid=None):
    require(re.fullmatch(r"CLM-[A-F0-9]{16}", cid), "Invalid demo claim")
    claim = record(aws, f, "escalations", cid)
    require(
        claim
        and claim["claim_id"] == cid
        and claim["policy_number"] == number
        and claim["status"] == "pending_review"
        and not record(aws, f, "claims_log", cid),
        "Expected a fresh pending claim",
    )
    refs = claim["evidence"]["photo_refs"]
    require(len(set(refs)) == len(refs) == 3, "Expected three distinct photos")
    bucket = f["BucketName"]
    sid = sid or refs[0].split("/")[4]
    expected = "CLM-" + uuid.uuid5(uuid.UUID(sid), "claim").hex[:16].upper()
    require(cid == expected, "Session and claim mismatch")
    state = record(aws, f, "client_sessions", sid)
    require(
        state["claim_id"] == cid
        and state["backend"] == "agentcore"
        and state["photo_count"] == 3
        and state["outcome"]["status"] == "pending_review",
        "Invalid customer session",
    )
    observed = []
    for ref in refs:
        require(
            re.fullmatch(re.escape(f"s3://{bucket}/photos/{sid}/") + r"[a-f0-9-]+\.webp", ref),
            "Unexpected S3 evidence path",
        )
        body = aws("s3").get_object(
            Bucket=bucket, ExpectedBucketOwner=aws.account, Key=ref.split("/", 3)[3]
        )["Body"]
        try:
            observed.append(body.read(10 * 1024 * 1024 + 1))
        finally:
            body.close()
    require(sorted(observed) == sorted(photos()), "S3 evidence differs from the bundled files")
    events = verify_trace(
        record(aws, f, "adk_sessions", sid)["snapshot"], sid, cid, number, refs, state["user_id"]
    )
    print("Intake passed the incident, policy and three verified photos to assessment.")
    print("Assessment passed coverage, risk and repair estimates to escalation.")
    print("Escalation passed priority to reply. The claim awaits human review.")
    return events


def final(aws, f, number, cid):
    claim = record(aws, f, "escalations", cid)
    log = record(aws, f, "claims_log", cid)
    require(
        claim
        and log
        and all(r["claim_id"] == cid and r["policy_number"] == number for r in (claim, log))
        and claim["status"] == "resolved"
        and log["final_decision"] == DECISION
        and claim["resolved_at"] == log["logged_at"],
        "Decision mismatch. Do not submit again.",
    )
    return claim, log


def messages(number, vin):
    return (
        f"I am Taylor Demo. My policy is {number}. My VIN is {vin}. Yesterday ({date.today() - timedelta(days=1)}) at 2 PM on Kirk Street in Springfield I hit a stationary pole while driving for personal use. No injuries or other parties. Police report filed. The car cannot be driven. I confirm these details. Please open my claim.",
        f"My VIN is {vin}. The front bumper is torn, hood bent, left headlight broken and front suspension makes a grinding noise. Here are three damage photos. I confirm this report.",
    )


def create_policy(adjuster):
    today = date.today()
    vin = f"5YJSA1E26HF{secrets.randbelow(1000000):06d}"
    result = (
        adjuster.post(
            "/api/policies",
            json=dict(
                policyholder_name="Taylor Demo",
                listed_drivers=["Taylor Demo"],
                vin=vin,
                collision=True,
                comprehensive=True,
                limits=5000,
                deductible=500,
                exclusions=[],
                effective_date=(today - timedelta(days=180)).isoformat(),
                expiration_date=(today + timedelta(days=185)).isoformat(),
            ),
        )
        .raise_for_status()
        .json()
    )
    require(
        result["vin"] == vin
        and result["coverage"]["limits"] == 5000
        and result["coverage"]["deductible"] == 500,
        "Policy mismatch",
    )
    return result["policy_number"], vin


def api(aws, data, f, customer, adjuster):
    number, vin = create_policy(adjuster)
    sid = (
        customer.post(
            "/api/session",
            json={"policy_number": number},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        .raise_for_status()
        .json()["session_id"]
    )
    require(str(uuid.UUID(sid)) == sid, "Unexpected session")
    path = "/api/session/" + sid
    first, second = messages(number, vin)
    originals = photos()
    for i, text in enumerate((first, second)):
        uploads = (
            [("images", (f"{k}.webp", photo, "image/webp")) for k, photo in enumerate(originals)]
            if i
            else None
        )
        response = (
            customer.post(
                path + "/message",
                data={"text": text},
                files=uploads,
                headers={"Idempotency-Key": str(uuid.uuid4())},
            )
            .raise_for_status()
            .json()
        )
        require(not response.get("rate_limited"), "Assistant busy. No decision attempted.")

    def history():
        entry = customer.get(path + "/history").raise_for_status().json()
        require(
            entry["policy_number"] == number
            and entry["photo_count"] == 3
            and "s3://" not in json.dumps(entry)
            and "recommended_action" not in json.dumps(entry),
            "Unexpected customer history",
        )
        return entry

    entry = history()
    cid = entry["claim_id"]
    require(
        cid and (entry.get("outcome") or {}).get("status") == "pending_review",
        "Intake incomplete. No decision attempted.",
    )
    events = pending(aws, f, number, cid, sid)

    def matches(route):
        return [
            x
            for x in adjuster.get("/api/" + route).raise_for_status().json()
            if x["claim_id"] == cid
        ]

    require(
        len(matches("queue")) == 1 and not matches("history"),
        "Expected exactly one pending queue entry",
    )
    claim = "/api/claims/" + cid
    received = [adjuster.get(f"{claim}/photos/{i}").raise_for_status().content for i in range(3)]
    require(sorted(originals) == sorted(received), "Adjuster evidence mismatch")
    deployment.guard(aws, data)

    def decide(amount):
        return adjuster.post(
            claim + "/decision",
            json={"action": "approve", "amount": amount, "reason": "Synthetic demo review"},
        )

    require(
        decide(5001).status_code == 400
        and not record(aws, f, "claims_log", cid)
        and record(aws, f, "escalations", cid)["status"] == "pending_review"
        and not matches("history"),
        "Limit check failed",
    )
    print("Above-limit approval rejected. Recording the authorized synthetic approval once.")
    require(
        decide(4859).raise_for_status().json()["final_decision"] == DECISION, "Unexpected approval"
    )
    saved = final(aws, f, number, cid)
    require(decide(4859).status_code == 409, "Duplicate decision was not rejected")
    rows = matches("history")
    require(
        len(rows) == 1 and rows[0]["final_decision"] == DECISION and not matches("queue"),
        "Queue or history mismatch",
    )
    end = history()
    require(
        end["claim_id"] == cid
        and end["outcome"] == dict(status="approved", approved_amount=4859)
        and saved == final(aws, f, number, cid),
        "Inconsistent final customer status",
    )
    return *saved, events


def open_chrome(url, private=False):
    flags = ["--incognito"] if private else ["--new-window"]
    if sys.platform == "darwin":
        cmd = ["open", "-na", "Google Chrome", "--args"]
    else:
        executable = shutil.which("google-chrome") or shutil.which("chrome.exe")
        require(executable, "Google Chrome is required for the guided walkthrough")
        cmd = [executable]
    subprocess.Popen([*cmd, *flags, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def guided(aws, data, f):
    number = data["demo_policy"]
    policy = record(aws, f, "policies", number)
    require(
        re.fullmatch("POL-[A-F0-9]{8}", number)
        and policy["policyholder_name"] == "Taylor Demo"
        and re.fullmatch("5YJSA1E26HF[0-9]{6}", policy["vin"])
        and policy["coverage"]["collision"]
        and policy["coverage"]["limits"] == 5000
        and policy["coverage"]["deductible"] == 500,
        "Expected synthetic policy",
    )

    def claims():
        items = inv.rows(
            aws("dynamodb"),
            "query",
            "Items",
            TableName=f["TableName"],
            ConsistentRead=True,
            KeyConditionExpression="#c = :c",
            ExpressionAttributeNames={"#c": "collection"},
            ExpressionAttributeValues={":c": {"S": "escalations"}},
        )
        return [
            r["id"]["S"] for r in items if json.loads(r["document"]["S"])["policy_number"] == number
        ]

    before = set(claims())
    first, second = messages(number, policy["vin"])
    open_chrome(data["origins"]["customer"])
    print("1. In Chrome, sign in as taylor-demo. Start a new claim and wait for the greeting.")
    print("2. Send this incident description:", first)
    print("3. Attach the three WebP photos from", PHOTO_DIR)
    print("Send this with the photos:", second)
    print("Review any follow-up questions before confirming. Wait for pending review.")
    input("Press Enter when the customer chat shows pending review. ")
    deployment.guard(aws, data)
    fresh = set(claims()) - before
    require(len(fresh) == 1, "Expected one new claim for this policy")
    cid = fresh.pop()
    events = pending(aws, f, number, cid)
    open_chrome(data["origins"]["adjuster"], private=True)
    print("4. In the separate Chrome private window sign in as adjuster-demo. Review", cid)
    print(
        "Compare all three photos, estimated repairs, suspension noise, the $5,000 limit and $500 deductible."
    )
    print(
        "5. For this synthetic example, choose Approve, enter 4859 and confirm once. No money moves."
    )
    require(
        input("Is the claim in Resolved once and absent from the queue? [y/N] ").lower()
        in ("y", "yes"),
        "Queue check unconfirmed",
    )
    saved = final(aws, f, number, cid)
    require(
        input(
            "6. Refresh the original customer chat. Do you see approved for $4,859.00? [y/N] "
        ).lower()
        in ("y", "yes"),
        "Customer display unconfirmed",
    )
    return *saved, events


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./demo aws", allow_abbrev=False)
    parser.add_argument("action", choices=("status", "walkthrough", "test"))
    parser.add_argument("--account", default=os.getenv("ACCOUNT"))
    parser.add_argument("--run-id", default=os.getenv("RUN"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        print("Offline preview only. No AWS, browser, authentication or model calls.")
        print(
            "Check the saved run, stacks, timer, remaining credits, AgentCore and protected portals."
        )
        if args.action != "status":
            print(
                "Separate Chrome windows and manual decision."
                if args.action == "walkthrough"
                else "Separate API sessions. Reject $5,001 and duplicate approvals."
            )
            print(
                "Verify three S3 photos, four agents, three handoffs, one $4,859 approval, DynamoDB, queue and customer result. Save sanitized evidence."
            )
        return
    if not args.account or not args.run_id:
        parser.error("Specify --account and --run-id or use --dry-run")
    inv.names(args.account, args.run_id)
    aws = inv.AWS(args.account)
    data = inv.local(aws, args.run_id)
    require(data, "Missing original private run inventory")
    f = status(aws, data)
    if args.action == "status":
        return
    require(f, "Demo not ready")
    require(
        data.get("implementation", "python") == "python",
        "The Python ADK verifier cannot read Java events. Use the Java acceptance guide.",
    )
    print(
        "Synthetic claim only. Sends messages and photos to Mistral. Uses AWS resources and model quota."
    )
    if args.action == "test":
        print(
            "This API test creates a policy and claim, tests $5,001 rejection, approves $4,859 once and tests duplicate rejection. No money moves."
        )
        aws_demo.confirm("test " + data["run"])
        mode = "api"
        with (
            httpx.Client(timeout=340, follow_redirects=False, trust_env=False) as customer,
            httpx.Client(timeout=340, follow_redirects=False, trust_env=False) as adjuster,
        ):
            for role, client in (("customer", customer), ("adjuster", adjuster)):
                origin = data["origins"][role]
                authenticate(client, role, origin, f["Domain"], f[role.title() + "ClientId"])
                client.base_url = origin
                client.headers["Origin"] = origin
            deployment.guard(aws, data)
            result = api(aws, data, f, customer, adjuster)
    else:
        aws_demo.confirm("walkthrough " + data["run"])
        mode = "browser"
        deployment.guard(aws, data)
        result = guided(aws, data, f)
    cloud_evidence.save(data["run"], mode, *result)
    print("Verified one $4,859 approval. Generate the HTML and PDF offline with")
    print("./demo report --aws-run", data["run"], "--mode", mode)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(
            "Cloud check stopped.",
            str(exc) if isinstance(exc, Blocked) and "arn:" not in str(exc) else type(exc).__name__,
            "Inspect claim history before retrying. Check the cleanup deadline.",
            file=sys.stderr,
        )
        sys.exit(1)
