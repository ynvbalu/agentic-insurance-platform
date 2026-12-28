# Troubleshooting and recovery

## Unified launcher

| Symptom | Safe next step |
| --- | --- |
| Missing Python environment on a Java preview | Prepare [shared tooling](LOCAL_SETUP.md#offline-validation) in the current checkout. |
| Provider unavailable offline | Verify TF_MIRROR, platform zip and pinned checksums in the [Terraform instructions](../infrastructure/terraform/README.md). |
| Missing, duplicate or mismatched run | Stop and restore the original protected checkpoint and bootstrap state from backup. Never initialize replacement state against a live workload. |
| Expired session or active worker | Renew temporary access for the same operator and account. Inspect worker status and wait for ownership to clear. Never extend the deadline or force unlock. |
| Partial failure or overdue timer | Follow [recovery](AWS_CLEANUP.md) with the original run ID. Keep controls until workload removal is verified. Record pending KMS deletion separately. |

The legacy AWS scripts below cover CloudFormation only.

Use the [shared guide](AI_GUIDE.md). Run `./demo` at the repository root and
`./deploy/aws/` scripts from `applications/python/`. Obtain approval for live actions.

## Local recovery

| Symptom | Action |
| --- | --- |
| Imports fail or a package is missing | Confirm Python 3.12, the project directory and uv. Repeat the [locked sync](LOCAL_SETUP.md#offline-validation). Preserve the lockfile. |
| Port 8001 or 8002 is in use | Identify the listener and check its page. Reuse the correct portal or coordinate a restart. Leave unrelated processes alone. |
| Local mode attempts cloud access | Inspect which backend and store settings are active without printing secrets. Restore local settings in the demo shell and restart the affected portal. |
| Mistral rejects a request | Verify key presence privately, quota, model access, vision and tool support. Restart the customer portal after configuration changes. Keep Mistral as the only provider. |
| Chat disappeared after restart | Check the persisted claim and queue before starting another session. Do not reseed or submit another approval to recover an in-memory conversation. |
| The example result differs | Follow the actual claim ID, evidence and recorded decision. The model may ask for more information or estimate a different amount. Check history before retrying a timed-out decision. |

## Resume the correct AWS run

1. Check the authorized scope. Recover the original private
   `applications/python/.local/aws-runs/` inventory. Verify the account, Ohio region, run ID,
   baseline, timer, stack identifiers, tags and last checkpoint against AWS
   using authorized reads. Keep `ACCOUNT` and `RUN` in the operator's shell.
   Do not copy values into documentation or reports.
2. If credentials expired, refresh the temporary session using the user's
   normal sign-in flow. Verify the same identity and scope again. CloudFormation
   may have continued after the terminal stopped. Inspect stack events and
   wait for active operations before retrying.
3. If ownership, baseline or target cannot be established, stop changes and
   report the mismatch. Never replace the baseline, guess a run ID, restart
   the timer or delete by name prefix. Keep the inventory until verification.
4. For armed controls, check `./deploy/aws/verify.sh --cleanup-only --account "$ACCOUNT" --run-id "$RUN"`
   when appropriate. The rehearsal's `--resume-run` applies only to Step 4.4.
   It cannot resume a full demo. For an interruption, reconcile each completed
   stage and continue only the next authorized, documented action. For a failed
   deployment or insufficient time, follow the approved full-run teardown
   scope. Obtain missing authorization before destructive work.

## Teardown and verification

Follow [manual and scheduled cleanup](AWS_CLEANUP.md) for the authorized run.

## Cleanup problems

| Observation | How to proceed |
| --- | --- |
| Expired credentials | The SDK refreshes supported profiles and the command retries once with a fresh session. If prompted, sign in again under the original identity and resume. Never replace the inventory or extend the timer. |
| Draining service or pending revisions | Wait for AWS, then check status and resume. Active revisions require a matching run, image and both IAM roles. Deletion in progress still counts as pending. |
| Stale tags | Exact EC2, ECS and Cognito lookups distinguish deleted resources from live ones. Investigate denied or ambiguous checks. |
| Control deletion failed | Both paths use the verified independent execution role. Keep it intact until every other stack is gone. |
| Executor stack failed | Resume checks stack and role identity, trust, inline policy and dependencies. It requires IAM absence before removing the empty failed stack. Stop on mismatches. |
| Shared IAM roles | Preserve verified service-linked roles. Investigate unknown additions or missing baseline resources. |
| Runtime rollback | Check runtime events and recorded log identity and creation time. Never delete an unrelated log group. |
