# Troubleshooting and recovery

Use with the [shared assistant guide](AI_GUIDE.md). Run commands from
`Insurance_Claims/`. The [AWS operator guide](../Insurance_Claims/deploy/aws/README.md)
describes the existing scripts. The [Phase 6 plan](../Insurance_Claims/docs/phase-6-implementation-plan.md)
tracks fixes that still need implementation. This document is not approval
to deploy, delete or change permissions.

## Local recovery

| Symptom | Action |
| --- | --- |
| Imports fail or a package is missing | Confirm Python 3.12, the project directory and uv. Repeat the locked sync in the shared guide. Preserve the lockfile. |
| Port 8001 or 8002 is in use | Identify the listener and check its page. Reuse the correct portal or coordinate a restart. Leave unrelated processes alone. |
| Local mode attempts cloud access | Inspect which backend and store settings are active without printing secrets. Restore local settings in the demo shell and restart the affected portal. |
| Mistral rejects a request | Verify key presence privately, quota, model access, vision and tool support. Restart the customer portal after configuration changes. Keep Mistral as the only provider. |
| Chat disappeared after restart | Check the persisted claim and queue before starting another session. Do not reseed or submit another approval to recover an in-memory conversation. |
| The example result differs | Follow the actual claim ID, evidence and recorded decision. The model may ask for more information or estimate a different amount. Check history before retrying a timed-out decision. |

## Resume the correct AWS run

1. Check the authorized scope. Recover the original private
   `.local/aws-runs/` inventory. Verify the account, Ohio region, run ID,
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

Only for the verified run with teardown authorization. Check whether the
scheduled build has already started. Avoid racing it. Review any failed stack
events and the latest inventory before each recovery attempt.

Run the following from the repository root with the original private account
and run values. Use the same temporary AWS profile and region `us-east-2`.
To preview any command offline, supply only `--dry-run` after its name.

```sh
./demo aws cleanup-status --account "$ACCOUNT" --run-id "$RUN"
./demo aws destroy --account "$ACCOUNT" --run-id "$RUN"
./demo aws verify-cleanup --account "$ACCOUNT" --run-id "$RUN"
```

Status and verification are read-only. Status can succeed with pending items.
Verification exits nonzero for unresolved differences, including missing
pre-existing resources. Both destructive commands require interactive confirmation
and include the separate executor after independent checks. Repeat destroy and
verification for the second pass. Preserve the original private checkpoint.

For interrupted runs or a finished scheduled build with resources remaining,
check status first. Check Scheduler delivery, CodeBuild and CloudFormation
events. After the active build finishes, continue the approved teardown with

```sh
./demo aws resume-cleanup --account "$ACCOUNT" --run-id "$RUN"
./demo aws verify-cleanup --account "$ACCOUNT" --run-id "$RUN"
```

| Observation | How to proceed |
| --- | --- |
| Expired credentials | The SDK refreshes supported profiles and the command retries once with a fresh session. If prompted, sign in again under the original identity and resume. Never replace the inventory or extend the timer. |
| Draining service or pending revisions | Wait for AWS, then check status and resume. Active revisions require a matching run, image and both IAM roles. Deletion in progress still counts as pending. |
| Stale tags | Exact EC2, ECS and Cognito lookups distinguish deleted resources from live ones. Investigate denied or ambiguous checks. |
| Control deletion failed | Both paths use the verified independent execution role. Keep it intact until every other stack is gone. |
| Executor stack failed | Resume checks stack and role identity, trust, inline policy and dependencies. It requires IAM absence before removing the empty failed stack. Stop on mismatches. |
| Shared IAM roles | Preserve verified service-linked roles. Investigate unknown additions or missing baseline resources. |
| Runtime rollback | Check runtime events and recorded log identity and creation time. Never delete an unrelated log group. |

## Completion report

Compare the final live inventory with the saved baseline. Account for all
application and control stacks, generated resources, storage, IAM and
networking. List deleted, pending and shared resources separately. Record
both cleanup results, unresolved verifier errors, manual interventions and
remaining credits if checked. Do not claim a clean teardown while demo-owned
resources or unverified discrepancies remain. Keep account identifiers,
credentials, raw logs and private claim details out of the report.
