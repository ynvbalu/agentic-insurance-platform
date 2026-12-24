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
2. A random run ID scopes a fixed `claims-demo-cleanup` stack and a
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

Keep `--cleanup-only` on the Step 4.3 command. It creates and verifies the
six cleanup resources, checks the saved inventory and exits before requesting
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

For the unattended test, start a separately approved fresh rehearsal with
`./deploy/aws/deploy.sh --account "$ACCOUNT" --apply-rehearsal`. This requests
**both** stacks in order with separate reviews. Save its new run ID. Let the
timer fire without a local client, then verify with `--destroyed`.

### How scheduled cleanup finishes

The build uses its own role for workload deletion and checks the original
inventory. It then submits a short-lived CloudFormation DeleteStack request
signed by the temporary deployment session. This keeps the authorization
valid when CloudFormation removes the build role. The request is bound to
the exact cleanup stack ARN. It expires 15 minutes after the timer deadline.
A delayed or failed job may require manual cleanup.

Treat this request as a bearer secret. Anyone with the request could delete
the cleanup stack early. Keep it in the private encrypted inventory table,
separate from the run checkpoint. Do not export table contents, enable SDK
debug tracing or log request URLs. The build cannot overwrite this item.
Use a fresh temporary session valid through the deadline plus 15 minutes.
Deployment stops if it cannot verify this window. A four-hour demo would
need credentials covering the longer window. Check this before Step 5.

CloudFormation records the final deletion under the signing identity.
Correlate the scheduler's StartBuild event, build result, workload deletion
and both stack histories. Verify all ten resource deletions separately.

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
