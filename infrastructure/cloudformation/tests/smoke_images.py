"""Smoke-test the two locally built images with the container network disabled."""

import subprocess
import time

PORTAL = "claims-step3-portal:local"
RUNTIME = "claims-step3-runtime:local"
SHARED = {
    "AWS_REGION": "us-east-2",
    "AWS_EC2_METADATA_DISABLED": "true",
    "CLAIMS_AWS_TABLE": "offline",
    "CLAIMS_EVIDENCE_BUCKET": "offline-photos",
}
AUTH = {
    "COGNITO_DOMAIN": "https://demo.auth.us-east-2.amazoncognito.com",
    "COGNITO_USER_POOL_ID": "us-east-2_Demo",
    "COGNITO_CLIENT_ID": "offline",
    "PORTAL_ORIGIN": "https://demo.example.org",
}
PROBE = """
import http.client, sys, json
conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=5)
conn.request('GET', sys.argv[1])
res = conn.getresponse()
assert res.status == 200 and json.load(res)['status'] == sys.argv[2]
if sys.argv[1] == '/healthz':
    conn.request('GET', '/api/identity')
    assert conn.getresponse().status == 401
else:
    conn.request('POST', '/invocations', '{}', {'Content-Type':'application/json'})
    assert conn.getresponse().status == 422
"""


def docker(*args, check=True, timeout=60):
    return subprocess.run(
        ["docker", *args], text=True, capture_output=True, check=check, timeout=timeout
    )


def smoke(image, settings, path, status):
    platform = "linux/arm64" if image == RUNTIME else "linux/amd64"
    start = ["run", "--pull=never", "--network=none", "--rm", "--platform", platform]
    label = settings.get("PORTAL", "agentcore")
    started = time.monotonic()
    missing = docker(*start, "-e", "PORTAL=client_portal", image, check=False)
    assert missing.returncode != 0 and "AWS_REGION is required" in missing.stderr, (
        f"{label} {platform} did not reject a missing AWS_REGION as expected"
    )
    elapsed = time.monotonic() - started
    print(f"{label} {platform} rejected missing AWS_REGION in {elapsed:.2f}s", flush=True)
    flags = [arg for k, v in {**SHARED, **settings}.items() for arg in ("-e", f"{k}={v}")]
    started = time.monotonic()
    cid = docker(*start, "-d", *flags, image).stdout.strip()
    try:
        for _ in range(60):
            probe = docker("exec", cid, "python", "-c", PROBE, path, status, check=False)
            if not probe.returncode:
                elapsed = time.monotonic() - started
                print(f"{label} {platform} passed in {elapsed:.2f}s", flush=True)
                return
            if "ConnectionRefusedError" not in probe.stderr:
                break
            time.sleep(1)
        raise RuntimeError(probe.stderr + docker("logs", cid, check=False).stderr)
    finally:
        docker("stop", "-t", "3", cid, check=False)


if __name__ == "__main__":
    smoke(
        PORTAL,
        dict(
            AUTH,
            PORTAL="client_portal",
            AGENTCORE_RUNTIME_ARN="arn:aws:bedrock-agentcore:us-east-2:000000000000:runtime/demo-abcdefghij",
        ),
        "/healthz",
        "ok",
    )
    smoke(PORTAL, dict(AUTH, PORTAL="adjuster_portal"), "/healthz", "ok")
    smoke(
        RUNTIME,
        {"MISTRAL_SECRET_ARN": "arn:aws:secretsmanager:us-east-2:000000000000:secret:demo-abcdef"},
        "/ping",
        "Healthy",
    )
