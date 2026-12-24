# Claims demo teardown rehearsal

This directory implements the teardown rehearsal in the [deployment plan](../../docs/aws-deployment-plan.md).
It contains the safety mechanisms and the small disposable workload for Step 4.
It does not deploy the portals, run a model, read the Mistral key or touch Google Cloud.

## Offline checks

Run from `Insurance_Claims/` with the project Python 3.12 environment.

```bash
./deploy/aws/preflight.sh
./deploy/aws/deploy.sh
./deploy/aws/deploy.sh --cleanup-only
./deploy/aws/deploy.sh --demo
.venv/bin/python -m pytest -q deploy/aws/tests
```

These commands render the templates or run tests without starting an AWS
session. No credentials are needed. The tests prohibit
network connections and replace AWS clients with in-memory doubles. To lint
both the source and the exact rendered cleanup template, use a local
`cfn-lint` installation with the Ohio schemas.

```bash
mkdir -p .local/aws-validation
PYTHONPATH=deploy/aws/scripts .venv/bin/python -c 'from aws_demo import template; print(template("cleanup"))' > .local/aws-validation/cleanup.yaml
cfn-lint -r us-east-2 -t deploy/aws/infrastructure/*.yaml .local/aws-validation/cleanup.yaml
```

## Cleanup deadlines

| Run | Fixed duration | Scope |
| --- | --- | --- |
| Step 4 rehearsal | 30 minutes | Each fresh run gets one timer. Continuing the same run preserves its original deadline. |
| Step 5 demo | 4 hours (240 minutes) | `--demo` previews the cleanup configuration. Adding `--account` runs read-only checks. Application provisioning belongs to Step 5. |

The clock starts at the beginning of the deployment command, including preflight,
review and setup. An active session does not postpone cleanup. The printed UTC
time is when cleanup should start. Deletion and independent verification take
additional time. Run manual teardown as soon as the session ends.

## What the rehearsal protects

1. The operator specifies the expected account. A temporary session must match
   it. Only Ohio is allowed. The preflight checks active Free Plan coverage
   through expiry plus one hour, at least $1 of remaining credits, simulated
   permissions, network capacity, quotas and existing stacks. This allowance
   follows the Step 1 estimate. It cannot cap costs.
2. Each run has an independent `claims-demo-executor-<run-id>` stack, a fixed `claims-demo-cleanup` stack and a
   `claims-demo-workload-<run-id>` stack. The fixed name prevents two active
   control stacks. Stack tags include project, environment, manager, run ID,
   automatic cleanup and UTC expiry. Keep the original run ID for recovery.
3. The deployer requests a CloudFormation CREATE change set with rollback
   enabled. Review each stack separately. The cleanup stack contains the
   inventory table, log group, CodeBuild job, Scheduler timer and two roles.
   The job embeds only the shared Python cleanup and inventory modules.
   The repository, credentials and local data never enter the archive.
   Both DynamoDB tables use default encryption with AWS-owned keys. The templates
   do not request an AWS-managed `alias/aws/dynamodb` key in the account.
4. The deployer checks the actual timer, runner, project and target, then saves
   the baseline in DynamoDB. Step 4.3 stops here with `--cleanup-only`.
   Only a separately authorized continuation requests the Step 4.4 change set. The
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

Only run the following commands during an approved cloud test. Set `ACCOUNT`
to the verified AWS account number. Each `--apply-rehearsal` command can
create billable resources after interactive confirmation and change-set review.

### Step 4.3 — Arm cleanup only

```bash
./deploy/aws/preflight.sh --account "$ACCOUNT"
./deploy/aws/deploy.sh --account "$ACCOUNT" --apply-rehearsal --cleanup-only
```

Keep `--cleanup-only` on the Step 4.3 command. It creates the independent
execution role and six cleanup resources, checks the saved inventory and exits before requesting
any workload change set. Set `RUN` to the printed run ID. Check it again with
`./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --cleanup-only`.

### Step 4.4 — Continue after separate approval

```bash
./deploy/aws/deploy.sh --account "$ACCOUNT" --apply-rehearsal --resume-run "$RUN"
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN"
```

Continuation checks the original stack, inventory, baseline, timer and account
readiness before workload review. It keeps the same run ID and UTC deadline.
The deployer refuses to request or execute a change set when five minutes or
less remain. If time runs short, tear down and verify before starting a new run.

### Steps 4.5 and 4.6 — Verify both cleanup paths

For the manual test, interrupt a partial deployment, run destroy twice and check
the result. These commands also work after Step 4.3 alone.

```bash
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN"
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --destroyed
```

### Step 4.6 — Unattended deletion and operator verification

The first automatic rehearsal lost its permissions when it deleted its own
build role. The replacement uses a [CloudFormation service role](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/using-iam-servicerole.html)
in a separate stack. It requires no stored signed request or deployment session
during scheduled cleanup. The operator needs temporary credentials for setup and
can sign in again for verification and final removal.

| Stack | Count | Removed by |
| --- | ---: | --- |
| Workload | 4 | CodeBuild requests stack deletion after storage cleanup. |
| Cleanup | 6 | CodeBuild passes the independent role to CloudFormation after workload verification. |
| Executor | 1 | An operator confirms removal after the ten resources are verified absent. |

The execution role trusts CloudFormation. Its write permissions target only the
six named cleanup resources. Listing log groups is read-only. The build role can
pass only this execution role to CloudFormation for the cleanup stack. It cannot
delete the executor stack. Its separate role stack has `AutoDestroy=false`.

Use this offline simulation first. It blocks network access and exercises the
timer at 29:59 and 30:00 with the laptop checkpoint unavailable.

```bash
.venv/bin/python -m pytest -q deploy/aws/tests/test_cleanup.py -k timed_cleanup_and_separate_completion
```

After separate approval and fresh preflight, use
`./deploy/aws/deploy.sh --account "$ACCOUNT" --apply-rehearsal`. Review the
three change sets in creation order, executor, cleanup and workload. Save the
run ID. Leave the timer alone. The fixed 30 minutes include setup and review.
After the build exits, compare Scheduler, CodeBuild and stack events. Verify the
two scheduled stacks reached DELETE_COMPLETE. A successful build alone only
confirms that the deletion request was submitted.

```bash
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --rehearsal-removed
```

Only after this passes, remove the temporary role and verify the baseline.
The role-only command refuses to proceed while either scheduled stack or
any of the ten resources remains. It can be repeated safely.

```bash
./deploy/aws/destroy.sh --account "$ACCOUNT" --run-id "$RUN" --executor-only
./deploy/aws/verify.sh --account "$ACCOUNT" --run-id "$RUN" --destroyed
```

The general destroy command remains available for manual recovery. It removes
the execution role last. The next fresh rehearsal is blocked while an earlier
executor stack remains.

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

## Step 3 local application checks

Run these commands from `Insurance_Claims/`. The builds download public
dependencies and load images into local Docker. They do not push to ECR.
The Python tests use Moto, generated signing keys and scripted inference.
The container checks run without networking, publish no ports and remove
the temporary containers when finished.

```bash
uv sync --locked --all-packages --inexact
AWS_EC2_METADATA_DISABLED=true LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python -m pytest -q
docker buildx build --platform linux/amd64 --target aws-portal --build-arg AGENT_EXTRA= \
  --provenance=false --load -t claims-step3-portal:local .
docker buildx build --platform linux/arm64 --target agentcore \
  --provenance=false --load -t claims-step3-runtime:local .
.venv/bin/python deploy/aws/tests/smoke_images.py
```

### Configuration for the later deployment

The AWS image targets enable `AGENT_BACKEND=agentcore` and
`CLAIMS_STORE=dynamodb`. Missing settings stop startup. Keep developer
`.env` files, keys, credentials and local data outside both images.

| Component | Required settings and access |
| --- | --- |
| All three services | `AWS_REGION=us-east-2`, `CLAIMS_AWS_TABLE`, `CLAIMS_EVIDENCE_BUCKET`. Use the same optional `CLAIMS_EVIDENCE_PREFIX`. Use a private bucket and a DynamoDB table with string partition key `collection` and string sort key `id`. |
| Both portals | `PORTAL_ORIGIN` is the individual HTTPS origin with no trailing slash. Set `COGNITO_DOMAIN` to the full Ohio hosted sign-in origin, `COGNITO_USER_POOL_ID` and a separate `COGNITO_CLIENT_ID` for each portal. Use invite-only users, groups `customer` and `adjuster`, public clients with authorization code flow, PKCE, OpenID scope and callback `<PORTAL_ORIGIN>/auth/callback`. Probe `GET /healthz`. |
| Customer | `PORTAL=client_portal` and `AGENTCORE_RUNTIME_ARN`. Only this task invokes the runtime. The browser sends a UUID in `Idempotency-Key` for each new session or message and reuses it on retries. |
| Adjuster | `PORTAL=adjuster_portal`. Review evidence and submit decisions through the shared claim rules. No model or runtime access is required. |
| Runtime | `MISTRAL_SECRET_ARN` refers to a plain SecretString containing the demo key. Only the runtime role reads it on first inference. `MISTRAL_MODEL` is optional. Serve `GET /ping` and `POST /invocations` on port 8080. |

The [AgentCore HTTP adapter](../../local_apps/client_portal/agentcore_runtime.py)
accepts a session ID, customer subject, turn ID, text and S3 references. It
checks ownership, reserves the turn with a time limit, and restores the last
completed ADK session. A successful transaction stores the private checkpoint
in `adk_sessions`, the retry result in `agent_turns` and the visible conversation
in `client_sessions`. The claim ID stays stable even if a timeout occurs after
the claim tools wrote a review package. The browser reads its decision from
the existing history route. Only the approved amount or denial is returned.

This design targets short synthetic conversations. Each checkpoint must fit
in a single DynamoDB item. Queries filter one collection at a time. The
runtime limits a turn to 240 seconds and the portal SDK allows 300 seconds
for a response. Verify the actual HTTPS timeout and retry behavior in Step 5.

The local tests exercise the [HTTP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-http-protocol-contract.html),
[session header](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeAgentRuntime.html)
and [Cognito authorization flow](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html).
Live sign-in, access policies and provider connectivity require separate verification.
