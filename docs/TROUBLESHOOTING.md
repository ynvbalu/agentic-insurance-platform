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

**Manual path.** Start the first pass with the original run ID.

```sh
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN"
```

**Scheduled path.** Inspect Scheduler delivery, CodeBuild completion and
CloudFormation events. Timer expiry alone does not prove deletion. The full
demo normally leaves the independent executor after either path.

**Separate executor.** If only that executor remains, first verify absence
of the workload and cleanup controls. Continue only if verification succeeds
and the remaining role matches the saved identity.

```sh
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --workload-removed
```

Then remove the verified independent role and its stack.

```sh
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN" --executor-only
```

**Final check.** If the executor is already absent, go directly to the
destroyed-state check. For the two-pass test, run the general destroy command
again after the first verification and verify independently once more.
Stop on a failed check and investigate before the next command.

```sh
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --destroyed
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN"
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --destroyed
```

## Known teardown issues

These are operator checks while Step 6.6 is pending. Never bypass a failed
ownership check or report an unresolved resource as deleted.

| Observation | How to proceed |
| --- | --- |
| Gateway draining or stack deletion in progress | Check ECS tasks, services and CloudFormation events. Allow AWS to finish and recheck before issuing another deletion. |
| Task definitions remain after services disappear | Compare all revision states with the original baseline. Verify exact run, image and task and execution roles. The current cleanup helper handles inactive revisions. An active leftover needs reviewed, run-specific deregistration before deletion. Monitor pending revisions until absent. |
| Tag search still returns deleted resources | Check exact IDs with the owning service, including EC2 rules, ECS tasks, services and cluster, and Cognito pool. Distinguish missing, stopped or inactive records from live resources. Access errors never prove absence. Report any disagreement with the verifier for review. |
| Duplicate AgentCore log group or rollback | Inspect the runtime stack events and recorded log group identity and creation time. Follow the operator guide's ownership checks. Never delete an unrelated log group. |
| Scheduler deletion fails with an invalid token | Refresh credentials, inspect the failed resource and validate the dedicated CloudFormation executor. The manual path may need reviewed recovery using that role. Preserve it until control deletion is verified. |
| Independent executor stack reports DELETE_FAILED | Check exact stack and role IDs, inline policy, dependencies and remaining resources. The normal check expects a healthy executor stack. Escalate for targeted recovery if it fails. Confirm absence in IAM before treating the stack as empty. |
| Shared service-linked IAM roles appear | Check AWS ownership and service association. Report verified shared roles separately and leave them intact. Investigate unknown additions and missing baseline resources. |

## Completion report

Compare the final live inventory with the saved baseline. Account for all
application and control stacks, generated resources, storage, IAM and
networking. List deleted, pending and shared resources separately. Record
both cleanup results, unresolved verifier errors, manual interventions and
remaining credits if checked. Do not claim a clean teardown while demo-owned
resources or unverified discrepancies remain. Keep account identifiers,
credentials, raw logs and private claim details out of the report.
