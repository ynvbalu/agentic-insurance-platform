# Claims demo deployment and teardown rehearsal

## Step 6.8 — Four-hour demo

Run from the repository root. Preview without credentials, AWS requests,
image builds, model calls or a real timer.

```sh
./demo aws plan
./demo aws plan --implementation java
```

Python remains the default. Step 4.5 adds an explicit Java selection
for `plan`, `preflight` and `deploy`. The latter two require separate live
authorization. Use the same `--implementation java` flag for each command.
Java also requires JDK 21 and Maven with cached dependencies. Both applications
use `mistral-medium-3-5` locally and in AgentCore. The template sets
`MISTRAL_MODEL` for both implementations. Before requesting live
approval, verify the project offline from the repository root.

```sh
mvn -o -B -ntp -f applications/java/pom.xml clean verify
./demo aws cleanup-status --dry-run
./demo aws resume-cleanup --dry-run
./demo aws verify-cleanup --dry-run
```

The Java build extracts the approved commit into a private temporary
directory. It includes Java sources, module build files, the contract fixtures,
shared browser assets, prices and the three synthetic photos. Maven runs
offline with a restricted environment. Docker receives only the Java context
and its three packaged JARs via the Java `.dockerignore`. Both implementations
use the same two image targets and unchanged deployment sequence. They record
the implementation and revision with the original run inventory. Cleanup
always uses the original run ID and needs no implementation flag.

See the [Java acceptance results](../../docs/JAVA_MIGRATION.md). The two-turn deployment probe
checks session and photo persistence. The separate Python `aws test` and
`aws walkthrough` commands cannot validate Java checkpoints and stop before
submitting a claim on a Java run. Check both portals manually during the
authorized Java acceptance run and use the Java event format for evidence.

For a separately authorized live deployment use a clean, reviewed Git commit,
the local Python environment, Git, tar, Docker Buildx with a local Unix socket,
Trivy on PATH, a temporary AWS profile in Ohio and the private Mistral key.
Remove older model overrides before running the
[account checks](#read-only-account-validation) and review cost, data transfer,
public HTTPS endpoints, and full teardown on failure with the user first.

```sh
./demo aws deploy --account "$ACCOUNT"
```

This command can incur charges. It runs preflight again. Enter distinct demo
passwords at the hidden prompts for `taylor-demo` and `adjuster-demo`.
Use 12–256 characters including uppercase, lowercase, a digit and punctuation,
without spaces. Keep them private. Approve the displayed revision, cleanup run
and each reviewed CloudFormation change set interactively. No unattended
approval flag is provided. The four-hour timer includes stack reviews and builds.

1. The command compares the original inventory, creates the executor and six
   controls, and verifies the schedule and cleanup runner before the foundation.
   It rechecks timing, credits and controls throughout deployment.
2. The foundation creates storage, repositories, an empty secret, and disabled
   OAuth clients with synthetic users and role groups. The SDK writes the key
   directly to Secrets Manager. The command inserts pricing and one synthetic
   Taylor Demo policy without overwriting records.
3. Buildx uses the approved Git archive for AMD64 portals and ARM64 AgentCore.
   Each image must pass Trivy before publication. ECR scan completion is required.
   High or critical findings stop deployment. The runtime probe sends two
   synthetic turns including one sample photo through AgentCore. Java waits
   for complete intake before calling Mistral.
4. Both Fargate portals start with a placeholder origin. The command checks
   memberships, sets passwords, binds each HTTPS origin, enables exact callback and logout URLs,
   and checks ECS, health, anonymous API denial and login redirects. It prints
   the two URLs and policy number only after checks pass. Sign in with the
   matching user. Full authenticated claims testing is separate.

Save the run ID and deadline. Checkpoints stay in the private run directory
and the run inventory table. On a failed stage or Ctrl+C the command attempts
full teardown. After an abrupt shutdown or uncertain result, use the
[recovery procedure](../../docs/TROUBLESHOOTING.md#teardown-and-verification)
with the original run ID. Resume cleanup, verify deletion and start a fresh
deployment only after the discrepancy is resolved. Never restart with a new
timer to bypass an existing run. The scheduled build leaves its independent
executor for final operator verification and removal.

## Step 5.1 — Application preview

Run `./deploy/aws/deploy.sh --demo` without an account. It computes a hypothetical
240-minute deadline and renders the control and application templates locally.
No timer is armed. The live Step 4 runner only understands rehearsal resources.
Use the root command above for the complete demo.

The [planner](scripts/application.py) checks two sets of stack inputs using
symbolic outputs. The intended order for a later approved deployment is as follows.

1. After verifying cleanup protection, create [the foundation](templates/application.yaml).
   OAuth starts disabled. Both synthetic users suppress invitations. Set their
   passwords privately and put the Mistral value directly into the empty secret
   outside CloudFormation. Seed pricing and a synthetic Taylor Demo policy.
2. Build the two Step 3 targets from a clean approved commit. Use its full SHA
   as the tag in each immutable repository. The preview constructs argument lists
   only. It never builds, signs in to ECR or pushes.
3. Use [the runtime](templates/runtime.yaml) for the ARM64 agent image.
   AgentCore creates its DEFAULT log group. After successful creation, call
   `inspect_stack` and `checkpoint` before invocation. Runtime inspection waits
   for that exact group, sets one-day retention and records its creation time.
   During cleanup, inspection skips retention. If rollback removed the physical
   ID, cleanup checks the stack events. It verifies runtime deletion before
   removing its log group and blocks on changed ownership or creation time.
   Validate signed invocation and a photo before starting either portal.
4. Use [the portal template](templates/portal.yaml) twice with the same
   two verified public subnets in different Ohio availability zones. Express
   Mode manages security groups and HTTPS. Verify the actual load balancer,
   ingress rules, task count, outbound access and health before enabling login.
5. Start with a reserved invalid origin. Read each endpoint from its own verified
   stack, bind both actual HTTPS origins to their matching services, then enable
   both Cognito callbacks in the foundation. Recheck endpoint stability, user
   groups, owner isolation and role permissions before opening sign-in.

The four application stacks declare 27 resources. This count excludes control
stacks and resources generated by AWS services. Never use it as a teardown inventory.

## Step 5.2 — Full demo cleanup

The demo renderer adds [scoped permissions](templates/application-cleanup.inc)
and [application cleanup](scripts/application_cleanup.py) only to the four-hour
variant. The rehearsal still has its own 30-minute timer and two-file runner.
The demo package also includes the three reviewed application templates for
comparison with CloudFormation. It contains no application data or credentials.

For a future authorized deployment, call `application_cleanup.baseline(aws)`
before creating the executor. Store both returned fields in the demo inventory.
Checkpoint each exact stack ID **before** executing its change set, and record
the physical IDs and Express Mode outputs with `inspect_stack` and `checkpoint`
after creation and callback updates. A live demo apply command remains disabled.

Both manual and scheduled cleanup follow the same sequence.

1. Check the control marker, account, region, run, timer, baseline and stack
   identity. A scheduled run must reach its original deadline. Wait for pending
   operations and discard only verified, unexecuted review placeholders.
2. Remove customer and adjuster stacks, then the runtime. Let Express Mode
   handle its managed infrastructure. Record its reported identifiers before
   removing the services. Never delete network resources based on a name or
   inventory difference. Verify the image, roles and baseline before deregistering active portal revisions and deleting inactive revisions.
3. Verify ownership before emptying both repositories and all S3 versions,
   delete markers and multipart uploads. CloudFormation removes the foundation,
   including the users, pool, secret copy, table, cluster and remaining roles.
4. Compare direct inventories and tags, including load balancers, rules, alarms,
   scaling, certificates, interfaces, addresses, identities and logs. Retry
   delayed deletion. A mismatch blocks control removal. Review the reported
   identifiers and retry the same run after resolving the cause.
5. From the root, follow the [operator commands](../../docs/TROUBLESHOOTING.md#teardown-and-verification)
   to check progress and finish the independent executor. Pending ECS deletions
   require a later status check and resume. Both paths use the verified
   CloudFormation execution role for control deletion.
   With the older low-level scripts, independently verify with `verify.sh --workload-removed`.
   Only then use `destroy.sh --executor-only` and `verify.sh --destroyed`.
   Supply the same account and run ID to each command. Repeating the low-level demo destroy script
   preserves the separate executor until that explicit final step.

On first use, AWS can create account-wide service-linked roles for
[ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/using-service-linked-roles-for-clusters.html),
[load balancing](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/elb-service-linked-roles.html)
AgentCore runtime identity and [ECS scaling](https://docs.aws.amazon.com/autoscaling/application/userguide/services-that-can-integrate-ecs.html).
During full demo cleanup, fresh IAM listings must confirm each new role's exact
name, path, account ARN and service trust. The run must have tracked the
foundation stack, the runtime stack for AgentCore identity and a portal stack
for load balancing and scaling. Verified
roles are preserved, printed and recorded in the local verification report as
`retained_service_linked_roles`. The baseline stays unchanged. Missing baseline
roles, unknown additions and remaining run-tagged resources still block cleanup.
The rehearsal has no such exceptions.

After the foundation disappears, verify missing EC2 security group rules, stopped ECS tasks and inactive zero-count services by exact ID. Also check the
recorded pool when Cognito reports it missing, or for the exact ECS cluster
when missing or inactive with zero tasks, services and registered instances.
Each verification repeats these lookups and records `verified_stale_tags`.
Permission errors and unrelated tags block completion. The cleanup role can
describe pools in the account and region even after their tags disappear.
Cognito deletion permissions still require the matching run tag.

The scheduler triggers a build. It cannot guarantee successful deletion.
A shared resource, changed template, missing permission or timed-out build
can require manual review. Live IAM and AWS-managed deletion remain unverified.

## Step 5.3 — Local security checks

The AWS targets use a pinned minimal glibc image, Python 3.12.16 and a
non-root user. The runtime images have no shell. Use Python for probes.
Refresh the base digest and rescan both architectures before publishing.
The default local image remains a separate target.

The repositories request scanning on push. Confirm registry settings before
relying on service-side scans. Always scan the actual images locally as well.
The evidence uploader inherits bucket encryption. SSE-S3 (AES-256) is the
disposable default. To use an existing customer-managed key, pass its Ohio
key ARN as `evidence_key_arn` to the application planner for every creation and
callback update. This passes `EvidenceKeyArn` to all four stacks. Verify account,
key policy, active key state and cost coverage before selecting it. Key use is
restricted to S3 operations on this run's photo objects. The templates never
create, modify or schedule deletion of the key. The rehearsal CLI uses SSE-S3.

The disposable baseline keeps point-in-time recovery, Container Insights
and extra access log buckets off. It uses service-managed encryption for the
other stores. Record these scanner findings for review. The demo requires
synthetic data and is unsuitable for real insurance records.

### Step 6.10 security review

Run `python scripts/security_scan.py --history` from `applications/python` in
the locked environment with Gitleaks on PATH. Scan the same shareable files
with Trivy including development dependencies. Keep the raw findings visible.
Never publish scan output containing private paths or credentials.

The offline template scan reports 18 findings across the demo and rehearsal.
These are open risks for a production deployment.

| Control | Findings | Disposable demo behavior |
| --- | --- | --- |
| Customer-managed keys | 2 S3, 3 DynamoDB, 3 ECR, 3 CloudWatch Logs, 1 Secrets Manager | Service encryption remains enabled. S3 also supports the existing key option above. No key is provisioned. |
| Point-in-time recovery | 3 DynamoDB | Synthetic records are disposable. No backup retention after teardown is requested. |
| S3 access logs | 2 buckets | No separate log destination or retained request records. Public access is blocked and ACLs are disabled. |
| Container Insights | 1 cluster | Extra monitoring is off. Application logs remain available during the demo. |

Before using these controls outside a disposable demo, review key policies,
logging destinations, retention, cost and teardown. Never let demo cleanup
delete a shared key or log destination.

The Pillow dependency has a medium finding in ImageMath integer operations
(CVE-2026-137940). Photo validation only decodes JPEG, PNG and WebP. Tests
exercise those formats with the arithmetic modules unavailable. Keep this
finding open until a patched release can be locked and rescanned.

## Step 5.5 — Arm only the demo controls

After approval and a fresh Mistral key check, use
`./deploy/aws/deploy.sh --arm-demo-cleanup --account "$ACCOUNT"`.
The four hours include preflight and change-set review. This command checks
for an active Free Plan and at least $2 in credits, saves both inventories,
and reviews exactly one executor role plus six controls. It cannot create
application stacks. Keep the printed run ID. Verify the armed state with
`./deploy/aws/verify.sh --cleanup-only --account "$ACCOUNT" --run-id "$RUN"`.
The scheduled build leaves the independent executor for separate verification
and removal. Never restart the timer by starting another run.

## Offline checks

Run from `applications/python/` with the project Python 3.12 environment.

```bash
./deploy/aws/preflight.sh
./deploy/aws/deploy.sh
./deploy/aws/deploy.sh --cleanup-only
./deploy/aws/deploy.sh --demo
.venv/bin/python -m pytest -q ../../infrastructure/cloudformation/tests
```

These commands render the templates or run tests without starting an AWS
session. No credentials are needed. The tests prohibit
network connections and replace AWS clients with in-memory doubles. To lint
both the source and the exact rendered cleanup template, use a local
`cfn-lint` installation with the Ohio schemas.

```bash
mkdir -p .local/aws-validation
PYTHONPATH=../../infrastructure/cloudformation/scripts .venv/bin/python -c 'from aws_demo import template; print(template("cleanup"))' > .local/aws-validation/cleanup.yaml
cfn-lint -r us-east-2 -t ../../infrastructure/cloudformation/templates/*.yaml .local/aws-validation/cleanup.yaml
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
.venv/bin/python -m pytest -q ../../infrastructure/cloudformation/tests/test_cleanup.py -k timed_cleanup_and_separate_completion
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
  and record the result. Keep live deployment disabled until offline validation and account readiness checks pass.

## Step 3 local application checks

Run these commands from `applications/python/`. The Python Dockerfile uses the repository
root as its context. The root `.dockerignore` includes the shared frontend and excludes
seed data, photos, test contracts and local settings. The builds download public
dependencies and load images into local Docker. They do not push to ECR.
The Python tests use Moto, generated signing keys and scripted inference.
The container checks run without networking, publish no ports and remove
the temporary containers when finished.

```bash
uv sync --locked --all-packages --inexact
AWS_EC2_METADATA_DISABLED=true LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python -m pytest -q
docker buildx build --platform linux/amd64 --target aws-portal --build-arg AGENT_EXTRA= \
  --provenance=false --load -t claims-step3-portal:local -f Dockerfile ../..
docker buildx build --platform linux/arm64 --target agentcore \
  --provenance=false --load -t claims-step3-runtime:local -f Dockerfile ../..
.venv/bin/python ../../infrastructure/cloudformation/tests/smoke_images.py
```

### Configuration for the later deployment

The AWS image targets enable `AGENT_BACKEND=agentcore` and
`CLAIMS_STORE=dynamodb`. Missing settings stop startup. Keep developer
`.env` files, keys, credentials and local data outside both images.

The [Python runtime factory](../../applications/python/local_apps/client_portal/agentcore_startup.py)
checks the local configuration before importing Google ADK or the claims workflow.
It validates the secret reference without fetching its value. The smoke test
reports separate timings for rejection of a missing region and for a configured
startup. A valid runtime must still load the full workflow, respond to `/ping`
and reject an invalid invocation before the test passes.

| Component | Required settings and access |
| --- | --- |
| All three services | `AWS_REGION=us-east-2`, `CLAIMS_AWS_TABLE`, `CLAIMS_EVIDENCE_BUCKET`. Use the same optional `CLAIMS_EVIDENCE_PREFIX`. Use a private bucket and a DynamoDB table with string partition key `collection` and string sort key `id`. |
| Both portals | `PORTAL_ORIGIN` is the individual HTTPS origin with no trailing slash. Set `COGNITO_DOMAIN` to the full Ohio hosted sign-in origin, `COGNITO_USER_POOL_ID` and a separate `COGNITO_CLIENT_ID` for each portal. Use invite-only users, groups `customer` and `adjuster`, public clients with authorization code flow, PKCE, OpenID scope and callback `<PORTAL_ORIGIN>/auth/callback`. Probe `GET /healthz`. |
| Customer | `PORTAL=client_portal` and `AGENTCORE_RUNTIME_ARN`. Only this task invokes the runtime. The browser sends a UUID in `Idempotency-Key` for each new session or message and reuses it on retries. |
| Adjuster | `PORTAL=adjuster_portal`. Review evidence and submit decisions through the shared claim rules. No model or runtime access is required. |
| Runtime | `MISTRAL_SECRET_ARN` refers to a plain SecretString containing the demo key. Only the runtime role reads it on first inference. `MISTRAL_MODEL` is optional. Serve `GET /ping` and `POST /invocations` on port 8080. |

The [AgentCore HTTP adapter](../../applications/python/local_apps/client_portal/agentcore_runtime.py)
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

## Read-only account validation

From the repository root, after local setup, choose a temporary AWS profile
for the expected account, start Docker and set the private `ACCOUNT` variable.
With permission for read-only AWS and Mistral checks, run

```sh
./demo aws preflight --account "$ACCOUNT"
```

Missing or invalid rate limits produce a warning. An authenticated catalog
read is required. Java warns if Medium capabilities are unavailable.
Confirm live inference before the claims walkthrough. Python requires chat,
tool calling and vision. Available chat models must have a valid context limit. To include rate
limits confirmed in Mistral Studio, run

```sh
./demo aws preflight --account "$ACCOUNT" --mistral-tpm "$TPM" --mistral-rps "$RPS"
```

The command reads the Mistral model catalog with the configured key. It sends
no claims or inference requests. Studio limits are operator supplied. A nonzero
exit blocks deployment. Fix the reported issue and rerun under the same role.
IAM simulation and regional AgentCore inventory access cannot prove that a
future deployment will succeed.

The Ohio estimate uses the Step 5.4 planning rates for four hours, two half-vCPU
tasks with 2 GiB each, one load balancer, four public addresses, light AgentCore
usage and cleanup. Allow about $0.63 to $1.00 before credits. Require an active
Free Plan with at least $2 and more than five hours remaining. Prices and
usage can change. Mistral billing is separate. There is no spending cap.

The first complete inventory with no active demo stack is saved under
`applications/python/.local/aws-preflight/` in an owner-only file. Reruns compare
the original identity and inventory. Keep this directory private. Investigate
drift or use the cleanup guide for an existing run. The command never arms
a timer, provisions resources or grants deployment approval.

## Step 6.9 — Check and demonstrate a deployed run

Use the repository root. These previews require no login and make no requests.

```sh
./demo aws status --dry-run
./demo aws walkthrough --dry-run
./demo aws test --dry-run
```

For live use, select the original temporary AWS profile in Ohio. Keep the
expected account in `ACCOUNT` and the exact deployment ID in `RUN`. Keep the
private inventory from deployment. Never paste credentials into chat.
Check the deadline before each demonstration. No command extends the timer.

```sh
./demo aws status --account "$ACCOUNT" --run-id "$RUN"
```

Status reads the remaining credits, schedule, stack state and deployment
checkpoint. For a ready run it also checks AgentCore, ECS task health,
anonymous API denial and the two sign-in redirects. An absent or incomplete
deployment cannot run the claim checks. Use cleanup-status for teardown.

### Guided browser demonstration

After approval, run the following in an interactive terminal.

```sh
./demo aws walkthrough --account "$ACCOUNT" --run-id "$RUN"
```

1. The customer portal opens in Chrome. Sign in as `taylor-demo`. Select
   **Start a claim** and send the printed incident for the seeded Taylor Demo
   policy. Send the three bundled photos with the printed damage description.
   Check the facts before answering follow-up questions. Live inference sends
   synthetic data to Mistral and consumes quota.
2. Wait for pending review. Return to Terminal for the four agent checks.
   The script reads the new claim for this policy, compares S3 bytes with the
   originals and verifies the recorded handoffs. Use one walkthrough at a time.
3. The adjuster portal opens in a separate Chrome private window. Sign in as
   `adjuster-demo`. Check the claim ID, evidence, deductible, limit and estimate.
   The human chooses the decision. For the recorded example approve $4,859
   once. No money moves. Verify one resolved entry and removal from the queue.
4. Refresh the original customer chat. Confirm the amount only if it is visible.
   The report distinguishes these operator observations from automated checks.

### Authenticated API test

Obtain explicit permission to create a synthetic policy and claim, submit
one approval and exercise both negative checks. Use the two distinct demo
passwords at the hidden prompts. This path expects the deployed Cognito
hosted username and password form and stops if it cannot verify the flow.

```sh
./demo aws test --account "$ACCOUNT" --run-id "$RUN"
```

Separate HTTPS sessions verify each role. The test compares the evidence,
ADK trace and pending records before trying $5,001 (HTTP 400), approving
$4,859 and repeating the decision (HTTP 409). It checks the unchanged
decision, resolved history, empty matching queue and final customer API
response. It does not exercise Chrome rendering. If the model needs more
details or any check fails, inspect the current claim before retrying.
A new test starts a new claim. Preserve the original cleanup deadline.

### Reports and execution logs

After a successful run, choose the matching mode. Both commands work offline,
including after teardown. Each uses the most recent successful observation
for that run and mode. Keep the private files under `.local/aws-evidence/`
out of Git. Review the sanitized HTML and PDF in `applications/python/.local/reports/`
before sharing. A failed or interrupted attempt does not replace prior evidence.

```sh
./demo report --aws-run "$RUN" --mode browser
./demo report --aws-run "$RUN" --mode api
```

While the deployment exists, select Ohio in AWS. In **CloudWatch → Logs →
Log groups** look for `/claims-demo/<run>/customer` and
`/claims-demo/<run>/adjuster` for ECS, `/claims-demo/<run>/cleanup` for
CodeBuild, and `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT` for
AgentCore. Find the runtime ID in the runtime stack. For the actual sequence,
open **DynamoDB → Explore table items → claims-demo-<run>-records**. Locate
the matching `client_sessions` item by claim ID. Its item ID selects the
`adk_sessions` record. The JSON snapshot in `document` contains ordered events,
tool results and handoff outputs. Check `escalations` and `claims_log` by claim ID
for the final decision. Raw snapshots contain private messages and identifiers.
Use the reports for sharing. Follow the [cleanup procedure](../../docs/TROUBLESHOOTING.md#teardown-and-verification)
after the demonstration.
