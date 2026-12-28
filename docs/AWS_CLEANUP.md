# AWS cleanup and recovery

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
