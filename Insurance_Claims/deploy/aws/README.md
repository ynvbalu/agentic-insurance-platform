# Claims demo teardown rehearsal

This directory implements Step 2 of the [deployment plan](../../docs/aws-deployment-plan.md).
It contains the safety mechanisms and the small disposable workload for Step 4.
It does not deploy the portals, run a model, read the Mistral key or touch Google Cloud.

## Offline checks for Step 2

Run from `Insurance_Claims/` with the project Python 3.12 environment.

```bash
./deploy/aws/preflight.sh
./deploy/aws/deploy.sh
.venv/bin/python -m pytest -q deploy/aws/tests
```

With no arguments, both scripts render the templates locally and exit before
creating an AWS session. No AWS credentials are needed. The tests prohibit
network connections and replace AWS clients with in-memory doubles. To lint
both the source and the exact rendered cleanup template, use a local
`cfn-lint` installation with the Ohio schemas.

```bash
mkdir -p .local/aws-validation
PYTHONPATH=deploy/aws/scripts .venv/bin/python -c 'from aws_demo import template; print(template("cleanup"))' > .local/aws-validation/cleanup.yaml
cfn-lint -r us-east-2 -t deploy/aws/infrastructure/*.yaml .local/aws-validation/cleanup.yaml
```

## What the rehearsal protects

1. The operator specifies the expected account. A temporary session must match
   it. Only Ohio is allowed. The preflight checks active Free Plan coverage
   through expiry plus one hour, at least $1 of remaining credits, simulated
   permissions, network capacity, quotas and existing stacks. This allowance
   follows the Step 1 estimate. It cannot cap costs.
2. A random run ID scopes a fixed `claims-demo-cleanup` stack and a
   `claims-demo-workload-<run-id>` stack. The fixed name prevents two active
   control stacks. Stack tags include project, environment, manager, run ID,
   automatic cleanup and UTC expiry. Keep the original run ID for recovery.
3. The deployer requests a CloudFormation CREATE change set with rollback
   enabled. Review each stack separately. The cleanup stack contains the
   inventory table, log group, CodeBuild job, Scheduler timer and two roles.
   The job embeds only the shared Python cleanup and inventory modules.
   The repository, credentials and local data never enter the archive.
4. The deployer checks the actual timer, runner, project and target, then saves
   the baseline in DynamoDB before requesting a workload change set. The
   workload contains only a private versioned S3 bucket, ECR repository,
   DynamoDB table and log group. The timer is checked again before execution.
5. Manual and scheduled teardown both compare the account, run, tags, stack
   ARNs, resource IDs and baseline. They abort multipart uploads, remove
   versions and delete markers, and empty the repository by image digest.
   They delete the workload before the control stack. Untagged or ambiguous
   leftovers trigger inspection. Never bulk-delete based on a name prefix.
6. The independent check reads live service inventories and run tags. It reports
   changes in network interfaces, addresses, target groups, listeners, load
   balancers, security groups and certificates without deleting unrelated
   resources. A missing permission or inventory cannot count as verified.
   Each local checkpoint is private under `.local/aws-runs/<run-id>.json`.

## Future Step 4 only — requires explicit cloud approval

Use a temporary project role with a current Boto3 SDK. For an AWS CLI login
profile, use a separate Python environment with `boto3[crt]` and point
`CLAIMS_AWS_PYTHON` at its Python executable. The Step 1 CLI session was
logged out. Do not put static keys in scripts or tracked configuration.

The commands below are for the approved test window. Set `ACCOUNT` to the
verified AWS project number. Set `RUN` to the printed run ID. The first
command queries AWS. The second can create real, billable resources after
interactive confirmation and change-set review.

```bash
./deploy/aws/preflight.sh --account "$ACCOUNT"
./deploy/aws/deploy.sh --account "$ACCOUNT" --apply-rehearsal --minutes 30
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN"
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN"
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --destroyed
```

The timer defaults to 180 minutes. A shortened rehearsal can use 15–180
minutes. Leave enough time to review both change sets. The deployer refuses
execution inside the last five minutes. Manually test an interrupted run,
then repeat destroy on its verified inventory. On a fresh run, allow the
timer to fire without a local client.

### Recovery

- Before the timer is armed, no workload may be created. If interrupted during
  bootstrap, resume manual cleanup with the same account and run ID. Preserve
  the local inventory, especially during initial review.
- Scheduler retries failed delivery to CodeBuild. A failed build after
  successful delivery may need manual cleanup. The running build can submit
  the deletion of its own stack but cannot attest to its final removal.
  Run independent verification after the build exits.
- On a failed check, inspect the reported IDs, stack events, cleanup log group
  and local inventory. Resolve ownership or permissions and repeat the same
  destroy command. Do not change the run ID to bypass a failure.
- Confirm that unrelated resources remain, check billing after it refreshes
  and record the result. Do not run the full demo until both live cleanup
  rehearsals succeed. Extend resource checks and scoped permissions with
  the application infrastructure before Step 5.
