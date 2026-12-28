# AWS cleanup and recovery

## Every demo ends with cleanup

Use the private run ID as RUN and expected account as ACCOUNT. Preserve the
original checkout, temporary profile and baseline. Run `./demo status --run-id "$RUN"`
for an offline ownership preview. The CLI resolves the original engine and
language. Never supply a replacement identity or switch engines to recover.

For a separately authorized live run, check the timer and any active cleanup
worker before proceeding. Terraform status summarizes the checkpoint. Confirm
actual worker status independently. Wait for an active worker to finish.
After confirming teardown scope, run these commands one at a time.

~~~sh
./demo status --run-id "$RUN" --account "$ACCOUNT" --approve-live
./demo destroy --run-id "$RUN" --account "$ACCOUNT" --approve-live
./demo destroy --run-id "$RUN" --account "$ACCOUNT" --approve-live
./demo verify-cleanup --run-id "$RUN" --account "$ACCOUNT" --approve-live
~~~

Inspect each result before continuing. Stop on an unexpected error. Preserve
the private record for retries and compare with the pre-run inventory.
The repeat destroy checks that retries are safe. Never delete unrelated resources.

**Terraform** keeps bootstrap state in `.local/terraform-runs/`. The timer
destroys the workload. Operator recovery verifies the worker, drains owned
versions from the state and audit buckets and retires controls. This discards
audit history. Both dedicated KMS keys have a seven-day deletion window.
A pending-keys result leaves verification open with a nonzero exit. Recheck
after the window using verify-cleanup. See the [Terraform guide](../infrastructure/terraform/README.md).

**CloudFormation** keeps records in `applications/python/.local/aws-runs/`.
Verify workload deletion before retiring the independent executor. The
remaining commands below apply to CloudFormation only.

## CloudFormation recovery

The four-hour demo timer includes provisioning and testing. The separate
rehearsal uses 30 minutes. EventBridge Scheduler starts CodeBuild even if
the laptop is off. The scheduled path leaves the independent executor for
operator verification and removal. Never assume the timer succeeded.

Preview safely from the root with `./demo aws destroy --dry-run`. For live
commands set `ACCOUNT` and `RUN` privately using the original checkpoint in
`applications/python/.local/aws-runs/`. Review [run recovery](TROUBLESHOOTING.md#resume-the-correct-aws-run).
Use the same temporary profile. Check remaining credits with authorized
reads. Preserve the baseline for both manual cleanup passes.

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

See [recovery cases](TROUBLESHOOTING.md#cleanup-problems) for failed checks.

## Completion report

Compare the final live inventory with the saved baseline. Account for all
application and control stacks, generated resources, storage, IAM and
networking. List deleted, pending and shared resources separately. Record
both cleanup results, unresolved verifier errors, manual interventions and
remaining credits if checked. Do not claim a clean teardown while demo-owned
resources or unverified discrepancies remain. Keep account identifiers,
credentials, raw logs and private claim details out of the report.
