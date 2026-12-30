"""Service operations for an approved demo. Keep secrets out of stack inputs and logs."""

import io
import json
import os
import re
import secrets
import subprocess
import tarfile
import tempfile
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from botocore.config import Config
from botocore.exceptions import ClientError
from image_inputs import ROOT, image_builds, pricing
from inventory import REGION, Blocked, require

USERS = {"customer": "taylor-demo", "adjuster": "adjuster-demo"}


def insert(aws, table, collection, key, record):
    aws("dynamodb").put_item(
        TableName=table,
        Item={
            "collection": {"S": collection},
            "id": {"S": key},
            "revision": {"N": "1"},
            "document": {"S": json.dumps(record, allow_nan=False, separators=(",", ":"))},
        },
        ConditionExpression="attribute_not_exists(#id)",
        ExpressionAttributeNames={"#id": "id"},
    )


def seed(aws, foundation, implementation="python"):
    require(implementation in ("python", "java"), "Invalid implementation")
    table = foundation["TableName"]
    customer = aws("cognito-idp").admin_get_user(
        UserPoolId=foundation["PoolId"], Username=USERS["customer"]
    )
    (subject,) = (a["Value"] for a in customer["UserAttributes"] if a["Name"] == "sub")
    require(customer["Enabled"] and subject, "Customer binding unavailable")
    insert(aws, table, "demo_identity", "customer", {"subject": subject})
    for key, row in pricing()["parts_pricing"].items():
        insert(aws, table, "parts_pricing", key, row)
    today = date.today()
    number = "POL-" + secrets.token_hex(4).upper()
    insert(aws, table, "policy_owners", number, {"subject": subject})
    insert(
        aws,
        table,
        "policies",
        number,
        dict(
            policyholder_name="Taylor Demo",
            policyholder_id="CUST-" + secrets.token_hex(4).upper(),
            vin=f"5YJSA1E26HF{secrets.randbelow(1000000):06d}",
            listed_drivers=["Taylor Demo"],
            coverage=dict(collision=True, comprehensive=True, deductible=500, limits=5000),
            effective_date=(today - timedelta(days=180)).isoformat(),
            expiration_date=(today + timedelta(days=185)).isoformat(),
            exclusions=[],
            created_at=datetime.now(UTC).isoformat()
            if implementation == "java"
            else today.isoformat(),
        ),
    )
    return number


def command(argv, timeout=600, *, cwd=ROOT, **kwargs):
    return subprocess.run(
        argv, cwd=cwd, timeout=timeout, check=True, capture_output=True, **kwargs
    ).stdout


# Export only reviewed build inputs. Maven uses the two shared UI directories,
# pricing fixture and three bundled photos for resources and offline tests.
FRONTEND_INPUTS = tuple(
    f":(glob)shared/frontend/{portal}/{asset}"
    for portal in ("customer-portal", "adjuster-portal")
    for asset in ("*.html", "js/*.js", "css/*.css")
)
JAVA_INPUTS = (
    "applications/java/pom.xml",
    "applications/java/Dockerfile",
    "applications/java/.dockerignore",
    ":(glob)applications/java/*/pom.xml",
    ":(glob)applications/java/*/src/**/*.java",
    ":(glob)applications/java/*/src/main/resources/application.properties",
    "applications/java/portal-common/src/main/resources/claims-logout.js",
    "shared/contracts/claims-v1.json",
    "shared/contracts/mistral-v1.json",
    "shared/contracts/portal-v1.json",
    "shared/data/seed/parts_pricing.json",
    *(f"shared/data/sample-photos/CLM-93776584/{i}.webp" for i in range(3)),
    *FRONTEND_INPUTS,
)


def java_context(folder, revision):
    root = Path(folder)
    archive = command(["git", "-C", "../..", "archive", revision, "--", *JAVA_INPUTS])
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        require(all(item.isfile() or item.isdir() for item in source), "Unexpected build link")
        source.extractall(root, filter="data")
    context = root / "applications/java"
    require(
        all((context / name).is_file() for name in (".dockerignore", "Dockerfile", "pom.xml")),
        "Missing Java build inputs",
    )
    # The approved revision runs Maven tests locally, without inherited API keys,
    # cloud profiles, project data folders, live-test switches or Java options.
    env = {
        k: os.environ[k] for k in ("PATH", "HOME", "JAVA_HOME", "TMPDIR", "LANG") if k in os.environ
    }
    env.update(
        AWS_CONFIG_FILE=os.devnull,
        AWS_SHARED_CREDENTIALS_FILE=os.devnull,
        AWS_EC2_METADATA_DISABLED="true",
    )
    command(
        ["mvn", "-o", "-B", "-ntp", "-f", "applications/java/pom.xml", "clean", "verify"],
        cwd=root,
        env=env,
        timeout=1200,
    )
    return str(context)


def build(foundation, revision, guard, implementation="python"):
    require(implementation in ("python", "java"), "Invalid implementation")
    require(re.fullmatch("[0-9a-f]{40}", revision), "Expected a full commit SHA")
    images = []
    # Only tracked files at the exact approved commit enter the build context.
    with tempfile.TemporaryDirectory() as folder:
        if implementation == "java":
            guard()
            context = java_context(folder, revision)
        else:
            archive = command(
                [
                    "git",
                    "-C",
                    "../..",
                    "archive",
                    revision,
                    "--",
                    ".dockerignore",
                    "applications/python",
                    *FRONTEND_INPUTS,
                ]
            )
            command(["tar", "-xf", "-", "-C", folder], input=archive)
            context = folder
            require(
                (Path(context) / ".dockerignore").is_file(),
                "Missing Python build allowlist",
            )
        dockerfile = "Dockerfile" if implementation == "java" else "applications/python/Dockerfile"
        require((Path(context) / dockerfile).is_file(), "Missing Docker build context")
        for args in image_builds(foundation, revision, implementation):
            guard()
            image = args[-2]
            command([*args[:-1], context], cwd=Path(context), timeout=1200)
            platform = (
                command(
                    ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image]
                )
                .decode()
                .strip()
            )
            require(platform == args[4], "Built image architecture mismatch")
            guard()
            command(
                [
                    "trivy",
                    "image",
                    "--image-src",
                    "docker",
                    "--scanners",
                    "vuln",
                    "--severity",
                    "HIGH,CRITICAL",
                    "--exit-code",
                    "1",
                    image,
                ]
            )
            images.append(image)
    return images


def scan(ecr, repository, revision):
    for _ in range(60):
        try:
            result = ecr.describe_image_scan_findings(
                repositoryName=repository, imageId={"imageTag": revision}
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ScanNotFoundException":
                raise
        else:
            status = result["imageScanStatus"]["status"]
            if status == "COMPLETE":
                counts = result["imageScanFindings"]["findingSeverityCounts"]
                require(not any(counts.get(k) for k in ("HIGH", "CRITICAL")), "ECR image findings")
                return result["imageId"]["imageDigest"]
            require(status in ("PENDING", "IN_PROGRESS"), "ECR scan unavailable")
        time.sleep(5)
    raise Blocked("ECR scan incomplete")


def publish(aws, images, run, revision, guard):
    ecr = aws("ecr")
    host = f"{aws.account}.dkr.ecr.{REGION}.amazonaws.com"
    repos = [f"claims-demo-{run}-{suffix}" for suffix in ("portal", "runtime")]
    require(images == [f"{host}/{repo}:{revision}" for repo in repos], "Unverified ECR destination")
    (auth,) = ecr.get_authorization_token()["authorizationData"]
    require(auth["proxyEndpoint"] == "https://" + host, "Unexpected ECR registry")
    with tempfile.TemporaryDirectory() as folder:
        # A transient config avoids changing the user's Docker keychain.
        path = Path(folder) / "config.json"
        path.write_text(json.dumps({"auths": {host: {"auth": auth["authorizationToken"]}}}))
        path.chmod(0o600)
        endpoint = (
            command(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
            .decode()
            .strip()
        )
        endpoint = os.environ.get("DOCKER_HOST") or endpoint
        require(endpoint.startswith("unix://"), "Expected a local Docker engine")
        for image in images:
            guard()
            command(["docker", "--config", folder, "--host", endpoint, "push", image])
    return {repo: scan(ecr, repo, revision) for repo in repos}


def probe(aws, foundation, runtime):
    arn = runtime["RuntimeArn"]
    rid = arn.split("/")[-1]
    status = aws("bedrock-agentcore-control").get_agent_runtime(agentRuntimeId=rid)
    require(status["status"] == "READY" and status["agentRuntimeArn"] == arn, "AgentCore not ready")
    sid = str(uuid.uuid4())
    user = "probe-" + uuid.uuid4().hex
    insert(
        aws,
        foundation["TableName"],
        "client_sessions",
        sid,
        dict(
            backend="agentcore",
            user_id=user,
            transcript=[],
            photo_count=0,
            claim_id=None,
            outcome=None,
        ),
    )
    bucket = foundation["BucketName"]
    key = f"photos/{sid}/0.webp"
    photo = (ROOT.parent.parent / "shared/data/sample-photos/CLM-93776584/0.webp").read_bytes()
    aws("s3").put_object(
        Bucket=bucket,
        Key=key,
        Body=photo,
        ContentType="image/webp",
        ExpectedBucketOwner=aws.account,
    )
    client = aws.session.client(
        "bedrock-agentcore",
        region_name=REGION,
        config=Config(
            connect_timeout=5,
            read_timeout=300,
            retries={"total_max_attempts": 1},
            ignore_configured_endpoint_urls=True,
        ),
    )
    for text, images in [
        ("I need help with an auto claim. What details do you need?", []),
        (
            "Here is a synthetic damage photo. What other details are needed?",
            [[f"s3://{bucket}/{key}", "image/webp"]],
        ),
    ]:
        payload = dict(
            user_id=user, session_id=sid, turn_id=str(uuid.uuid4()), text=text, images=images
        )
        response = client.invoke_agent_runtime(
            agentRuntimeArn=arn,
            runtimeSessionId=sid,
            contentType="application/json",
            accept="application/json",
            payload=json.dumps(payload).encode(),
        )
        stream = response["response"]
        try:
            result = json.loads(stream.read())
        finally:
            stream.close()
        require(
            result.get("reply_text")
            and not result.get("rate_limited")
            and not result.get("outcome"),
            "AgentCore probe failed",
        )
    item = aws("dynamodb").get_item(
        TableName=foundation["TableName"],
        ConsistentRead=True,
        Key={"collection": {"S": "client_sessions"}, "id": {"S": sid}},
    )["Item"]
    state = json.loads(item["document"]["S"])
    require(state["photo_count"] == 1 and state["user_id"] == user, "Photo checkpoint missing")


def cognito(aws, foundation, passwords):
    client = aws("cognito-idp")
    pool = foundation["PoolId"]
    require(
        foundation["CustomerClientId"] != foundation["AdjusterClientId"], "Shared portal client"
    )
    for role, name in USERS.items():
        args = dict(UserPoolId=pool, Username=name)
        groups = client.admin_list_groups_for_user(**args)
        require(
            [g["GroupName"] for g in groups["Groups"]] == [role] and not groups.get("NextToken"),
            "Unexpected role membership",
        )
        client.admin_set_user_password(**args, Password=passwords[role], Permanent=True)


def health(aws, foundation, urls, services):
    for role, url in urls.items():
        client_id = foundation[role.title() + "ClientId"]
        client = aws("cognito-idp").describe_user_pool_client(
            UserPoolId=foundation["PoolId"], ClientId=client_id
        )["UserPoolClient"]
        callback = url + "/auth/callback"
        require(
            client["CallbackURLs"] == [callback]
            and client.get("LogoutURLs") == [url + "/signed-out"]
            and client["AllowedOAuthFlowsUserPoolClient"]
            and client["AllowedOAuthFlows"] == ["code"]
            and not client.get("ClientSecret"),
            "Unsafe Cognito client",
        )
        arn = services[role]["ServiceArn"]
        result = aws("ecs").describe_services(cluster=foundation["ClusterArn"], services=[arn])
        (service,) = result["services"]
        require(
            not result.get("failures")
            and service["serviceArn"] == arn
            and service["status"] == "ACTIVE"
            and service["runningCount"] == service["desiredCount"] == 1
            and not service["pendingCount"],
            "ECS service unstable",
        )
        with httpx.Client(base_url=url, follow_redirects=False, timeout=15) as browser:
            require(
                browser.get("/healthz").raise_for_status().json() == {"status": "ok"},
                "Portal health failed",
            )
            require(browser.get("/api/identity").status_code == 401, "Anonymous API access")
            login = browser.get("/")
            target = urlsplit(login.headers["location"])
            query = parse_qs(target.query)
            require(
                login.status_code == 303
                and target._replace(query="").geturl() == foundation["Domain"] + "/oauth2/authorize"
                and query["redirect_uri"] == [callback]
                and query["client_id"] == [client_id]
                and query["code_challenge_method"] == ["S256"],
                "Login redirect mismatch",
            )
