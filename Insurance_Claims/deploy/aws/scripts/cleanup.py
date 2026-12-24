"""Shared manual and scheduled teardown. No side effects on import."""

import os
import sys
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from botocore.awsrequest import AWSRequest
from botocore.exceptions import BotoCoreError, ClientError
from botocore.httpsession import URLLib3Session
from inventory import (
    AWS,
    CHANGE,
    CONTROL,
    REGION,
    Blocked,
    check_stack,
    checkpoint,
    control_arns,
    delta,
    local,
    members,
    names,
    now,
    present,
    recover,
    require,
    snapshot,
    stack,
    stack_name,
    tagged,
    tagmap,
    tags,
    write_local,
)

FINAL_MARGIN = timedelta(minutes=15)


def check_session(aws, expires):
    # Freeze first so supported login providers can refresh expiring credentials.
    credentials = aws.session.get_credentials()
    credentials.get_frozen_credentials()
    end = getattr(credentials, "_expiry_time", None)
    require(
        end and end > expires + FINAL_MARGIN,
        "Refresh temporary AWS sign-in before deployment. Insufficient cleanup coverage.",
    )


def final_item(aws, data):
    return dict(
        TableName=names(aws.account, data["run"])["cleanup"]["Inventory"],
        Key={"RunId": {"S": "final-" + data["run"]}},
    )


def arm_final_delete(aws, data, expires):
    # Only a stack-specific DeleteStack request goes into the encrypted table.
    # Never include the request in a checkpoint, log, template or build environment.
    check_session(aws, expires)
    seconds = int((expires + FINAL_MARGIN - now()).total_seconds())
    require(seconds > 0, "Final authorization already expired")
    url = aws("cloudformation").generate_presigned_url(
        "delete_stack",
        Params={"StackName": data["cleanup"]},
        ExpiresIn=seconds,
        HttpMethod="GET",
    )
    item = final_item(aws, data)
    aws("dynamodb").put_item(
        TableName=item["TableName"],
        Item={**item["Key"], "Request": {"S": url}},
        ConditionExpression="attribute_not_exists(RunId)",
    )
    final_request(aws, data)


def final_request(aws, data):
    item = aws("dynamodb").get_item(**final_item(aws, data), ConsistentRead=True).get("Item") or {}
    url = item.get("Request", {}).get("S", "")
    parts = urlsplit(url)
    fields = parse_qs(parts.query, keep_blank_values=True)
    require(
        parts.scheme == "https"
        and parts.netloc == f"cloudformation.{REGION}.amazonaws.com"
        and parts.path == "/"
        and not parts.fragment
        and fields.get("Action") == ["DeleteStack"]
        and fields.get("StackName") == [data["cleanup"]]
        and fields.get("X-Amz-Signature")
        and all(k.startswith("X-Amz-") or k in {"Action", "Version", "StackName"} for k in fields),
        "Missing or invalid final stack authorization",
    )
    signed = datetime.strptime(fields["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    end = signed + timedelta(seconds=int(fields["X-Amz-Expires"][0]))
    deadline = datetime.fromisoformat(data["expires"]).replace(tzinfo=UTC)
    require(
        now() < end and deadline < end <= deadline + FINAL_MARGIN + timedelta(seconds=1),
        "Final stack authorization outside cleanup window",
    )
    return url


def submit_final_delete(aws, data):
    # The CodeBuild role vanishes during deletion. CloudFormation must use the
    # independent deployer's authorization through the last stabilization check.
    url = final_request(aws, data)
    try:
        response = URLLib3Session(timeout=20).send(AWSRequest(method="GET", url=url).prepare())
    except Exception:
        raise Blocked("Final deletion transport failed. Check stack status.") from None
    require(
        response.status_code == 200, f"Final stack deletion failed (HTTP {response.status_code})"
    )


def empty_bucket(aws, bucket):
    """Restart each listing after mutation. Never paginate past a partial deletion."""
    s3 = aws("s3")
    scope = {"Bucket": bucket, "ExpectedBucketOwner": aws.account}
    for _ in range(200):
        uploads = s3.list_multipart_uploads(**scope).get("Uploads", [])
        if uploads:
            for upload in uploads:
                try:
                    s3.abort_multipart_upload(
                        **scope, Key=upload["Key"], UploadId=upload["UploadId"]
                    )
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "NoSuchUpload":
                        raise
            continue
        response = s3.list_object_versions(**scope)
        objects = [
            {"Key": i["Key"], "VersionId": i["VersionId"]}
            for field in ("Versions", "DeleteMarkers")
            for i in response.get(field, [])
        ]
        if not objects:
            objects = [{"Key": i["Key"]} for i in s3.list_objects_v2(**scope).get("Contents", [])]
        if not objects:
            return
        result = s3.delete_objects(**scope, Delete={"Objects": objects[:1000], "Quiet": True})
        require(not result.get("Errors"), f"Partial object deletion in {bucket}")
    raise Blocked(f"Bucket still changing: {bucket}")


def empty_images(aws, repo):
    ecr = aws("ecr")
    for _ in range(200):
        images = ecr.list_images(repositoryName=repo, maxResults=100).get("imageIds", [])
        if not images:
            return
        # Remove manifests by digest, including untagged images.
        ids = [{"imageDigest": d} for d in sorted({i["imageDigest"] for i in images})]
        failed = ecr.batch_delete_image(repositoryName=repo, imageIds=ids).get("failures", [])
        require(
            not [f for f in failed if f["failureCode"] != "ImageNotFound"],
            f"Partial image deletion in {repo}",
        )
    raise Blocked(f"Repository still changing: {repo}")


def prepare(aws, data, items):
    """Confirm both CloudFormation ownership and service tags before removing contents."""
    expected = tags(data["run"], data["expires"])
    live = {}
    for field in ("Evidence", "Images"):
        if field not in items:
            continue
        name = items[field]
        try:
            if field == "Evidence":
                obj = aws("s3").get_bucket_tagging(Bucket=name, ExpectedBucketOwner=aws.account)
                actual = tagmap(obj["TagSet"])
            else:
                arn = f"arn:aws:ecr:{data['region']}:{aws.account}:repository/{name}"
                obj = aws("ecr").list_tags_for_resource(resourceArn=arn)
                actual = tagmap(obj["tags"])
        except ClientError as exc:
            if exc.response["Error"]["Code"] in (
                "NoSuchBucket",
                "RepositoryNotFoundException",
            ):
                continue
            raise
        require(
            expected.items() <= actual.items(),
            f"Ownership tags missing or changed: {name}",
        )
        live[field] = name
    if "Evidence" in live:
        empty_bucket(aws, live["Evidence"])
    if "Images" in live:
        empty_images(aws, live["Images"])


def stable(aws, stack_id, timeout=480):
    deadline = time.monotonic() + timeout
    while True:
        status = stack(aws, stack_id)
        if not status or not status["StackStatus"].endswith("_IN_PROGRESS"):
            return status
        if status["StackStatus"] == "REVIEW_IN_PROGRESS":
            return status
        require(time.monotonic() < deadline, f"Timed out waiting for {stack_id}")
        time.sleep(5)


def remaining(aws, data, *, final):
    run = data["run"]
    current = snapshot(aws)
    pending = present(aws, run, current, "workload")
    if final:
        pending += present(aws, run, current, "cleanup")
    if "baseline" in data:
        changes = delta(data["baseline"], current)
        if changes:
            pending.append(f"Inspect network changes (never auto-delete): {changes}")
        for key, values in data["baseline"].items():
            missing = set(values) - set(current[key])
            if missing:
                pending.append(f"Missing baseline {key}: {sorted(missing)}")
    active = tagged(aws, run)
    if not final:
        # Control resources remain in place while verifying the workload.
        active -= control_arns(aws, data)
    pending.extend(sorted(active))
    return pending


def confirm_absent(aws, data, *, final):
    for delay in (0, 2, 5, 10, 20):
        if delay:
            time.sleep(delay)
        pending = remaining(aws, data, final=final)
        if not pending:
            return
    if not data.get("scheduled"):
        data.update(state="inspection_required", remaining=pending)
        write_local(data)
    raise Blocked("Inspect remaining resources: " + ", ".join(pending))


def verify_destroyed(aws, run):
    data = local(aws, run)
    require(data is not None, "No local inventory for independent verification")
    require(not stack(aws, stack_name("workload", run)), "Workload still exists")
    c = stack(aws, CONTROL)
    require(
        not c or tagmap(c.get("Tags", [])).get("RunId") != run,
        "Cleanup stack still exists",
    )
    for key in ("cleanup", "workload"):
        if data.get(key):
            require(not stack(aws, data[key]), f"{key} stack deletion incomplete")
    confirm_absent(aws, data, final=True)
    data.update(state="destroyed", remaining=[], verified=now().isoformat())
    write_local(data)
    print(f"Verified absent: {run}")


def delete_stack(aws, data, kind, *, scheduled=False):
    run = data["run"]
    cf = aws("cloudformation")
    stack_id = data[kind]
    for attempt in range(3):
        state = stable(aws, stack_id)
        if state is None:
            return
        check_stack(aws, state, run, kind, stack_id)
        actual = members(aws, state, kind, run)
        if kind == "workload":
            data.setdefault("resources", {}).update(actual)
            data["generated"] = sorted(tagged(aws, run) - control_arns(aws, data))
            checkpoint(aws, data)
            prepare(aws, data, actual)
        if scheduled and kind == "cleanup":
            submit_final_delete(aws, data)
            print(f"Final stack deletion submitted. Verify independently: {run}")
            return
        try:
            cf.delete_stack(StackName=stack_id)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ValidationError" or stack(aws, stack_id):
                raise
            return
        if not stable(aws, stack_id):
            return
        if attempt < 2:
            time.sleep(2**attempt)
    raise Blocked(
        f"Delete failed: {stack_id} with {sorted(actual.values())}. Inspect stack events and retry."
    )


def discard_review(aws, run, state, data, kind):
    # A laptop can disappear after CreateChangeSet but before the review prompt.
    # REVIEW_IN_PROGRESS placeholders may have no propagated stack tags yet.
    sid = state["StackId"]
    cf = aws("cloudformation")
    plan = cf.describe_change_set(ChangeSetName=CHANGE, StackName=sid)
    require(
        plan["StackId"] == sid
        and plan["ExecutionStatus"] in ("AVAILABLE", "UNAVAILABLE")
        and tags(run, data["expires"]).items() <= tagmap(plan["Tags"]).items(),
        "Unrecognized pending review",
    )
    require(
        not data.get(kind + "_change") or data[kind + "_change"] == plan["ChangeSetId"],
        "Pending change set was replaced",
    )
    require(not data.get(kind) or sid == data[kind], "Pending stack was replaced")
    require(not members(aws, state, kind, run), "Review stack has unexpected resources")
    cf.delete_stack(StackName=sid)
    require(not stable(aws, sid), "Review stack removal incomplete")


def destroy(aws, run, scheduled_id=None):
    names(aws.account, run)
    scheduled = scheduled_id is not None
    control = stack(aws, CONTROL)
    if control is None:
        require(
            not stack(aws, stack_name("workload", run)),
            "Missing control stack for an existing workload. Inspect before cleanup.",
        )
        if not scheduled:
            verify_destroyed(aws, run)
        return
    if control["StackStatus"] == "REVIEW_IN_PROGRESS":
        data = local(aws, run) if not scheduled else None
        require(data and data.get("cleanup") == control["StackId"], "Unknown pending control stack")
        discard_review(aws, run, control, data, "cleanup")
        verify_destroyed(aws, run)
        return
    check_stack(aws, control, run, "cleanup", scheduled_id)
    if control["StackStatus"].endswith("_IN_PROGRESS"):
        control = stable(aws, control["StackId"])
        if control is None:
            if not scheduled:
                verify_destroyed(aws, run)
            return
    data = recover(aws, run, control, scheduled)
    if scheduled:
        require(now().strftime("%Y-%m-%dT%H:%M:%S") >= data["expires"], "Timer fired early")
    else:
        write_local(data)
    work = stack(aws, stack_name("workload", run))
    if "baseline" in data:
        require(
            not any(present(aws, run, data["baseline"], kind) for kind in ("cleanup", "workload")),
            "Refusing to remove pre-existing resources",
        )
    if work and work["StackStatus"] == "REVIEW_IN_PROGRESS":
        discard_review(aws, run, work, data, "workload")
        work = None
    if work:
        check_stack(aws, work, run, "workload", data.get("workload"))
        require(
            tagmap(work["Tags"])["ExpiresAt"] == data["expires"] + "Z",
            "Expiry mismatch",
        )
        require("baseline" in data, "Missing baseline. Do not remove workload.")
        data["workload"] = work["StackId"]
        data["state"] = "destroying"
        delete_stack(aws, data, "workload")
    confirm_absent(aws, data, final=False)
    delete_stack(aws, data, "cleanup", scheduled=scheduled)
    if not scheduled:
        verify_destroyed(aws, run)


def fail(exc):
    # Never print request bodies, credentials, object keys or session data.
    if isinstance(exc, ClientError):
        message = f"{exc.operation_name} failed ({exc.response['Error']['Code']})"
    elif isinstance(exc, Blocked):
        message = str(exc)
    else:
        message = type(exc).__name__
    print(
        f"Check failed: {message}. Inspect the inventory and stack events, then retry.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    try:
        destroy(
            AWS(os.environ["CLAIMS_ACCOUNT"]),
            os.environ["RUN_ID"],
            os.environ["CLEANUP_STACK"],
        )
    except (BotoCoreError, ClientError, Blocked, ValueError, KeyError, OSError) as exc:
        fail(exc)
        sys.exit(1)
