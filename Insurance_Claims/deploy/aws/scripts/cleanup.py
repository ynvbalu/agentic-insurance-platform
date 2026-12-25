"""Shared manual and scheduled teardown. No side effects on import."""

import os
import sys
import time

from botocore.exceptions import BotoCoreError, ClientError
from inventory import (
    AWS,
    CHANGE,
    CONTROL,
    Blocked,
    check_stack,
    checkpoint,
    control_arns,
    delta,
    executor_arn,
    executor_arns,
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
    for field in ("Evidence", "Images", "PortalImages", "RuntimeImages"):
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
    for field in ("Images", "PortalImages", "RuntimeImages"):
        if field in live:
            empty_images(aws, live[field])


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


def remaining(aws, data, *, final, keep_executor=False):
    run = data["run"]
    current = snapshot(aws)
    pending = present(aws, run, current, "workload")
    if final:
        pending += present(aws, run, current, "cleanup")
        if not keep_executor:
            pending += present(aws, run, current, "executor")
    if "application_baseline" in data:
        from application_cleanup import differences

        pending.extend(differences(aws, data, current, final=final, keep_executor=keep_executor))
    elif "baseline" in data:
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
    if keep_executor:
        active -= executor_arns(aws, data)
    if "application_baseline" in data:
        from application_cleanup import stale_tags

        stale = stale_tags(aws, data, active)
        data["verified_stale_tags"] = sorted(stale)
        active -= stale
    pending.extend(sorted(active))
    return pending


def confirm_absent(aws, data, *, final, keep_executor=False):
    delays = (0, 2, 5, 10, 20)
    if "application_baseline" in data:
        delays += (30,) * 10
    for delay in delays:
        if delay:
            time.sleep(delay)
        pending = remaining(aws, data, final=final, keep_executor=keep_executor)
        if (
            not final
            and not data.get("scheduled")
            and data.get("pending_revisions")
            and any(p.startswith("DELETE_IN_PROGRESS: ") for p in pending)
        ):
            data.update(state="ecs_pending", remaining=pending)
            checkpoint(aws, data)
            raise Blocked("ECS deletion pending. Check cleanup-status and resume-cleanup")
        if not pending:
            if "application_baseline" in data:
                retained = data["retained_service_linked_roles"]
                if retained:
                    print("Retained shared AWS service-linked roles:", ", ".join(retained))
                if not data.get("scheduled"):
                    write_local(data)
            return
    data.update(state="inspection_required", remaining=pending)
    if not final and "application_baseline" in data:
        checkpoint(aws, data)
    elif not data.get("scheduled"):
        write_local(data)
    raise Blocked("Inspect remaining resources: " + ", ".join(pending))


def verify_executor(aws, data):
    run = data["run"]
    state = stack(aws, stack_name("executor", run))
    require(
        data.get("executor") and state and state["StackStatus"] == "CREATE_COMPLETE",
        "Missing execution role stack",
    )
    check_stack(aws, state, run, "executor", data["executor"])
    require(
        tagmap(state["Tags"])["ExpiresAt"] == data["expires"] + "Z"
        and members(aws, state, "executor", run) == names(aws.account, run)["executor"],
        "Execution role mismatch",
    )
    role = aws("iam").get_role(RoleName=names(aws.account, run)["executor"]["ExecutionRole"])[
        "Role"
    ]
    require(
        role["Arn"] == executor_arn(aws, run)
        and role["RoleId"] == data.get("executor_role_id", role["RoleId"]),
        "Unexpected execution role identity",
    )
    return role["RoleId"]


def verify_destroyed(aws, run, *, keep_executor=False):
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
    if keep_executor:
        verify_executor(aws, data)
        confirm_absent(aws, data, final=True, keep_executor=True)
        print(f"Verified workload and cleanup absent. Separate execution role remains: {run}")
        return
    require(not stack(aws, stack_name("executor", run)), "Execution role stack still exists")
    confirm_absent(aws, data, final=True)
    data.update(state="destroyed", pending_revisions=[], remaining=[], verified=now().isoformat())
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
        if kind == "executor":
            require(
                state["StackStatus"] != "DELETE_FAILED",
                "Review failed executor with resume-cleanup",
            )
            if state["StackStatus"] == "CREATE_COMPLETE":
                require(
                    data.get("executor_role_id") and verify_executor(aws, data),
                    "Missing executor identity",
                )
        actual = members(aws, state, kind, run)
        if kind == "workload":
            data.setdefault("resources", {}).update(actual)
            data["generated"] = sorted(tagged(aws, run) - control_arns(aws, data))
            checkpoint(aws, data)
            prepare(aws, data, actual)
        options = {}
        if kind == "cleanup":
            require(
                data.get("executor_role_id") and verify_executor(aws, data),
                "Missing saved executor identity",
            )
            options["RoleARN"] = executor_arn(aws, run)
        if scheduled and kind == "cleanup":
            # CloudFormation needs a separate identity after this build role disappears.
            cf.delete_stack(StackName=stack_id, **options)
            print(f"Final stack deletion submitted. Verify independently: {run}")
            return
        try:
            cf.delete_stack(StackName=stack_id, **options)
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
        and tags(run, data["expires"], kind).items() <= tagmap(plan["Tags"]).items(),
        "Unrecognized pending review",
    )
    require(
        not data.get(kind + "_change") or data[kind + "_change"] == plan["ChangeSetId"],
        "Pending change set was replaced",
    )
    require(not data.get(kind) or sid == data[kind], "Pending stack was replaced")
    if "application_baseline" in data and kind not in ("cleanup", "executor"):
        from inventory import rows

        require(
            not rows(cf, "list_stack_resources", "StackResourceSummaries", StackName=sid),
            "Application review already has resources",
        )
    else:
        require(not members(aws, state, kind, run), "Review stack has unexpected resources")
    cf.delete_stack(StackName=sid)
    require(not stable(aws, sid), "Review stack removal incomplete")


def finish_executor(aws, run):
    """Local operator only. Never let the build remove its own execution role."""
    data = local(aws, run)
    require(data is not None, "No local inventory for independent verification")
    state = stack(aws, stack_name("executor", run))
    if state:
        require(
            data.get("executor") == state["StackId"] and "baseline" in data,
            "Untracked execution role stack",
        )
        require(not present(aws, run, data["baseline"], "executor"), "Pre-existing role")
        require(
            not stack(aws, CONTROL) and not stack(aws, stack_name("workload", run)),
            "Rehearsal stacks still exist",
        )
        for kind in ("cleanup", "workload"):
            if data.get(kind):
                require(not stack(aws, data[kind]), "Rehearsal deletion incomplete")
        if state["StackStatus"] == "DELETE_FAILED":
            from cleanup_operator import recover_executor

            confirm_absent(aws, data, final=True, keep_executor=True)
            recover_executor(aws, data, state)
            return verify_destroyed(aws, run)
        if state["StackStatus"] == "CREATE_COMPLETE":
            verify_executor(aws, data)
        confirm_absent(aws, data, final=True, keep_executor=True)
        if state["StackStatus"] == "REVIEW_IN_PROGRESS":
            discard_review(aws, run, state, data, "executor")
        else:
            delete_stack(aws, data, "executor")
    verify_destroyed(aws, run)


def complete_manual(aws, run):
    # A full demo leaves its independent role for the separate final review.
    data = local(aws, run)
    if data and "application_baseline" in data and stack(aws, stack_name("executor", run)):
        verify_destroyed(aws, run, keep_executor=True)
        return
    finish_executor(aws, run)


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
            complete_manual(aws, run)
        return
    if control["StackStatus"] == "REVIEW_IN_PROGRESS":
        data = local(aws, run) if not scheduled else None
        require(data and data.get("cleanup") == control["StackId"], "Unknown pending control stack")
        discard_review(aws, run, control, data, "cleanup")
        complete_manual(aws, run)
        return
    check_stack(aws, control, run, "cleanup", scheduled_id)
    if control["StackStatus"].endswith("_IN_PROGRESS"):
        control = stable(aws, control["StackId"])
        if control is None:
            if not scheduled:
                complete_manual(aws, run)
            return
    data = recover(aws, run, control, scheduled)
    full = any(
        p["ParameterKey"] == "ApplicationCleanup" and p["ParameterValue"] == "enabled"
        for p in control["Parameters"]
    )
    require(full == ("application_baseline" in data), "Application cleanup inventory mismatch")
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
    if control["StackStatus"] == "DELETE_FAILED":
        # Control deletion can remove DynamoDB before failing on another resource.
        require("baseline" in data and not work, "Incomplete control cleanup")
        confirm_absent(aws, data, final=False)
    elif full:
        from application_cleanup import remove

        require(not work and "baseline" in data, "Mixed or incomplete demo inventory")
        # A failed bootstrap can roll back the inventory table before the first write.
        if control["StackStatus"] == "ROLLBACK_COMPLETE" and not data.get("revision"):
            from application_cleanup import ORDER

            require(
                not members(aws, control, "cleanup", run)
                and not any(data.get(k) or stack(aws, stack_name(k, run)) for k in ORDER),
                "Inspect incomplete control rollback",
            )
        else:
            remove(aws, data, stable, discard_review, prepare)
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
        complete_manual(aws, run)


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
