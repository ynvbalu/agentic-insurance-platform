# Run the Java insurance demo

From the repository root, after installing the prerequisites below, use the
shared launcher or the direct commands further down. Run stop after the walkthrough.

~~~sh
./demo local setup --implementation java
./demo local start --implementation java
./demo local status --implementation java
./demo local walkthrough --implementation java
./demo local stop --implementation java
~~~

The walkthrough prints instructions for the operator. For AWS previews,
prepare the [shared tooling](LOCAL_SETUP.md#offline-validation) first.

The default Java demonstration uses scripted responses with the real ADK
workflow, Spring Boot services and SQLite. It requires no AWS account,
model key or Python application. Use synthetic data only. The separate
[Python quick start](../README.md#quick-start) remains the repository default.

## Setup and lifecycle

Use JDK 21, Maven 3.9, Python 3.12 for the launcher, Bash and Chrome on
macOS or Linux. Open a checkout containing [the Maven parent](../applications/java/pom.xml).
Start at the repository root. The first setup downloads Maven dependencies.
If they are already cached, substitute `mvn -o -B -ntp clean verify` for setup.

~~~sh
cd applications/java
./demo-java setup
./demo-java start
./demo-java status
~~~

The launcher checks all ports before starting any service. An occupied port
stops startup. Use status for this checkout and leave unrelated processes
alone. Each JVM runs a private copy of its JAR. Stop and start to pick up
a rebuild. Keep the same data folder to resume after a restart.

| Component | Loopback URL | Responsibility |
| --- | --- | --- |
| Adjuster | http://127.0.0.1:8001 | Create policies, inspect photos and record a decision. |
| Customer | http://127.0.0.1:8002 | File a claim, attach photos and see the decision. |
| Runtime | http://127.0.0.1:8080/ping | Host the ADK graph and claim tools. |

Open both portals in Chrome. Keep the customer tab and its local cookie.
Use the same hostname throughout. One browser profile can use both ports.
See [the HTTP contract](JAVA_PORTALS.md) for request fields and access controls.

## Reproduce the synthetic case

1. Sign in as adjuster. Open Policies and create a collision policy for
   **Test Driver**, VIN **DEMO-1**. Add **Test Driver** to the listed drivers.
   Set the dates to **2026-01-01** and **2026-12-31**, deductible **500**
   and limit **5000**. Copy the generated policy number.
2. Sign in as client and start a new claim. Replace the placeholder below
   with the policy number. Send this message alone.

   > My policy is POL-REPLACE. I had a collision.

3. Wait for the assistant to ask for details. Run `./demo-java restart-runtime`.
   Refresh the chat and verify the previous turn is present.
4. Attach all three [sample WebP photos](../shared/data/sample-photos/CLM-93776584/).
   Send the exact fixture text below. The scripted model only handles this case.

   > VIN DEMO-1. Test Driver at Junction on 2026-09-03. Front impact with suspension noise. Not drivable, no injuries, no other party, no police report.

5. In the adjuster queue, inspect the three photos and verify that suspension
   is reported. Expect an estimate of $3,591.00 to $4,987.50. The customer
   should see pending review. An amount above $5,000 must be rejected.
6. The decision belongs to the reviewer. If approving the test case, choose
   Approve, enter **4859**, add notes and confirm once. Verify one resolved
   history row and refresh the customer's decision. No money moves.

~~~sh
./demo-java stop
~~~

Logs, photo files and the private database stay in `.local/fixture/`.
The Java process never opens the Python database. For a clean repeat, stop
the demo, keep the original directory and use a new checkout. The optional
browser test below creates a separate directory on each run.

## Chrome verification and reports

Install Node.js 22 and Chrome. Run these commands from `applications/java`.
Keep the optional browser dependency under the ignored local folder.

~~~sh
npm install --prefix .local/browser-tools --ignore-scripts --no-audit --no-fund playwright@1.62.1
export NODE_PATH="$PWD/.local/browser-tools/node_modules"
python3 scripts/report.py
~~~

The report expects one completed manual-review case in the fixture directory.
It renders `.local/fixture/report.html` and `report.pdf` from the saved
Java timeline, three handoffs, assessment and separate decision log. Review
before sharing. Keep logs, database files and raw photos private.

For automated testing, stop the demo first. `node scripts/browser.cjs`
creates isolated data, starts headless Chrome, checks both portals through
the rejected over-limit amount and shuts down its three JVMs. It leaves
the claim pending. Only with specific authorization for one synthetic
approval, add `--approve-synthetic-once`. The script prints a directory
such as `.local/browser-Ab1234`. Use its basename with
`python3 scripts/report.py browser-Ab1234`. This case labels the approval
as automated.

## Negative scenarios and log checks

From `applications/java`, build the JARs with Maven first. Use the
repository's locked Python environment from the [local setup guide](LOCAL_SETUP.md).
The HTTP suite picks three available loopback ports so the regular demo
can keep running. The offline Java validation script includes this check.
Run just the HTTP scenarios with the following command.

~~~sh
../python/.venv/bin/python -IB scripts/negative.py
~~~

GitHub Actions reports fixed Java stage names and a failure category, exit
code and elapsed time. Raw output stays out of the CI log. For detailed local
diagnostics, run `bash scripts/validate.sh` from `applications/java` and
keep the output private. The ARM64 smoke test waits up to two minutes
for Docker health on both initial startup and replay.

The test starts three isolated Java processes with scripted responses,
restarts the runtime during intake and stops its own processes on exit.
The valid control claim stays pending. No approval is required or recorded.
For a browser check with the optional Chrome tools above, run
`node scripts/browser.cjs --review-only`. This checks the 413 response
and recovery through review, then exits before sending any decision.

Each HTTP suite run prints the private `.local/browser-XXXXXX/negative.json` path.
Compare the observed HTTP status and reason with the expected values.
The five deltas count policies, files, saved turns, reviews and decisions.
Keep that file and the three service logs local.

For example, an oversized upload produces `PHOTO_TOO_LARGE` and HTTP 413
before the customer controller runs. A disallowed origin still produces
`ORIGIN_REJECTED` and 403. An above-limit approval produces
`APPROVAL_EXCEEDS_POLICY_LIMIT` and 400. A 200 with
`CLAIM_DETAILS_REQUIRED` is a paused conversation. Early rejections get
a new event ID in `turn_id`. Runtime calls share the customer's turn ID.
Adjuster requests have independent IDs. Codes come from a fixed list and
exclude exception messages, customer data, credentials and raw evidence.

## Optional Langfuse connection check

Step 8.2 tests connectivity from the Mac with one synthetic Java request.
This standalone check
uses the JDK HTTP client and one fixed OTLP JSON sample. It sends no
claim, photo, model request or application logs. Normal Maven tests run
the offline configuration tests only.

### Offline first

With the Maven dependencies cached, run this from `applications/java`.
No key, file or external account is required. Expect four passing checks
and `Langfuse disabled. No request sent.`

~~~sh
LANGFUSE_ENABLED=false mvn -o -B -ntp -pl agentcore-runtime -am \
  -Dtest=LangfuseConfigurationTest,LangfuseConnectionIT \
  -Dsurefire.failIfNoSpecifiedTests=false test
~~~

### Private local setup

1. In Langfuse Cloud verify the organization is on Hobby and check the
   remaining units under Billing. Use one project for the claims demo, such as
   `agentic-insurance-platform`. Local and AWS traces share its allowance.
2. In **Project Settings → API Keys** create an Application key for local use.
   Prefer a short expiration. Record the project ID and the one-time secret
   privately. The [current Langfuse authentication scheme](https://langfuse.com/integrations/native/opentelemetry)
   uses a Bearer secret and the project ID. Do not use an organization key.
3. From `applications/java` prepare the ignored file once. Preserve any existing file.

~~~sh
(umask 077 && mkdir -p .local && cp -n .env.example .local/langfuse.env)
~~~

4. Edit `.local/langfuse.env` privately using plain `NAME=value` lines without
   shell quotes. Use mode 600. Set `LANGFUSE_BASE_URL` to the exact regional
   origin (US, EU or Japan) from the project, and fill `LANGFUSE_PROJECT_ID`
   and `LANGFUSE_SECRET_KEY`. Keep `LANGFUSE_TRACING_ENVIRONMENT=local` and
   `LANGFUSE_ENABLED=false`. Never paste keys in chat, command arguments or
   the tracked template. Replace an expired key privately.
5. Keep local credentials out of CI and AWS. This check rejects other environment
   labels and redirects. See [the AWS key setup](#configure-the-aws-tracing-key-step-8133)
   for the second credential in the same project. Give any future CI exporter
   its own key and label.

### Send one synthetic trace

Only after authorization, enable the probe for this command alone.
Maven's `-o` disables dependency downloads. The selected Java test still
contacts Langfuse over HTTPS and uses billable units.

~~~sh
LANGFUSE_ENABLED=true mvn -o -B -ntp -pl agentcore-runtime -am \
  -Dtest=LangfuseConnectionIT -Dsurefire.failIfNoSpecifiedTests=false test
~~~

Check that the integration test ran and reported acceptance. In **Tracing**
filter the intended project by `local` and find `insurance-local-connectivity`
at the current time. Its one-millisecond duration is synthetic. If the request
times out, check Tracing before repeating it. For HTTP 401 or 403 verify the
region, project ID, role and expiry privately. For HTTP 429 check remaining
allowance and throttling before retrying. Do not enable HTTP header logging.

### Local OpenTelemetry SDK (Step 8.3)

The explicit Step 8.2 probe above uses one fixed JSON request. The
[shared SDK module](../applications/java/claims-observability/pom.xml)
uses OTLP/HTTP protobuf. Its local test receiver binds only to loopback
and uses no real credentials. From `applications/java`, run the following
with cached Maven dependencies.

~~~sh
LANGFUSE_ENABLED=false mvn -o -B -ntp -pl claims-observability test
LANGFUSE_ENABLED=false mvn -o -B -ntp clean verify
~~~

The first suite verifies redaction, shutdown delivery, disabled mode,
context propagation, saturation and simulated outages. Expect a deliberate
queue overflow and HTTP 503 warning. Full verification also exercises the
portal client, runtime filter, ADK callbacks and a scripted claim reaching
review during export failure. Neither command needs Langfuse Cloud.

**Where to follow the code**

1. [The local launcher](../applications/java/demo-java) passes only the tracing
   opt-in flag to the three Java processes. Leave it unset for normal runs.
   To opt in after configuring the private file, prefix the start command with
   `LANGFUSE_ENABLED=true`. Repeat that prefix for a runtime restart. The flag
   enables export for the local APIs and workflow. See the single-turn
   [claim trace walkthrough](#tracing-a-java-claim-step-84) for a smaller test.
2. Each Spring Boot service owns a private [ClaimsTelemetry](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/ClaimsTelemetry.java)
   bean. Local mode reads `.local/langfuse.env` only on opt-in. Invalid settings
   disable tracing with a generic warning. AWS-backed storage disables this path.
   The SDK is never registered globally with ADK.
3. Given an active span, the [loopback client](../applications/java/customer-portal/src/main/java/io/github/ynvbalu/claims/customer/RuntimeClient.java)
   sends only the W3C `traceparent` propagation field. The [runtime filter](../applications/java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/RuntimeApplication.java)
   scopes the parent to `/invocations`. [ClaimsWorkflow](../applications/java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/ClaimsWorkflow.java)
   captures the turn context and restores it around each asynchronous node callback.
   Trace IDs link operations and never authorize requests.
4. [SafeExporter](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/SafeExporter.java)
   rebuilds labels from approved [operations](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/Operation.java),
   bounded counts, status codes and known model names. Dynamic span names,
   raw events, arbitrary links, exception messages, unrecognized attributes
   and trace state are discarded. Application logs stay separate.
5. Each process queues up to 256 spans. The batch processor sends up to 32
   at a time with a 500 ms schedule delay and a three-second export wait.
   The HTTP client uses a 500 ms connection timeout, a two-second request timeout
   and at most two attempts for retryable errors. Overflow drops telemetry.
   Shutdown waits up to five seconds for the SDK to drain. Never retry a claim
   because a trace is missing.

### Tracing a Java claim (Step 8.4)

Start in `applications/java`. Build the JARs with the offline Maven command
above and use the repository's [locked test environment](LOCAL_SETUP.md#offline-validation).
The test driver uses the existing Python HTTP and protobuf libraries. Both
portals, the ADK workflow, the offline model and the exporter run in Java.

~~~sh
../python/.venv/bin/python -IB scripts/trace_walkthrough.py
~~~

The [walkthrough](../applications/java/scripts/trace_walkthrough.py) creates
isolated loopback services and a private SQLite directory. A test receiver
reads actual OTLP batches without any Langfuse credentials. The script
checks a pause at intake, a restart, a three-photo submission, an identical
retry, a rejected second submission and the adjuster opening the claim.
The claim stays pending. No decision is posted. The script stops its own
services and keeps the private evidence under the printed directory in `.local/`.

For a single authorized Cloud check, verify the selected Hobby project's
available units in Billing, use the private setup above, and run only once.

~~~sh
LANGFUSE_ENABLED=true ../python/.venv/bin/python -IB scripts/trace_walkthrough.py --langfuse-once
~~~

Setup runs with export disabled. Only the final scripted message runs with
cloud export enabled. This consumes Langfuse units. The local checkpoint
confirms workflow completion. Verify delivery separately in **Tracing**,
environment **local**, trace **insurance-claim**, root **customer.message**.
A trace export can fail independently of the claim. Check the three private
service logs and the trace list before considering a new run.

| Observation | What to check |
| --- | --- |
| Customer and runtime | One request root and one runtime child share a trace ID via `traceparent`. |
| Agent callbacks | Intake, assessment, escalation and reply run under the runtime. The three handoffs appear on receipt of each previous result. |
| Tools | Check photos, identify the policy, verify coverage, collect the incident, assess damage and submit the claim. The last tool reports `pending_review`. |
| Model calls | Three text generations and one vision generation use the three-photo fixture. It reports no tokens or costs. |
| Adjuster | The offline check opens the review in a separate trace. A local `trace_submissions` row links review and decision requests through the original random trace ID. |

In the trace tree, expand `runtime.invoke` and each agent to inspect its tools
and generations. Select an observation and open **Metadata** to see `order`.
Use this number for events with matching timestamps. A handoff appears at the
runtime level when the next agent receives its input.

Shorter paths are valid. Missing
photos stop intake. A replay reuses a receipt without running the agents again.
An HTTP rejection or failed model attempt is marked as an error. If a
provider reports usage, the exporter includes the available counts per
attempt. [Langfuse cost inference](https://langfuse.com/docs/observability/features/token-and-cost-tracking)
requires matching model prices. Treat absent data as unknown. Never infer
an approval from a completed reply or count a handoff as a tool call.

## Optional online evaluation (Step 8.9)

Use the [separate Java worker](../applications/java/claims-evals/README.md#online-evaluation-worker)
to score new synthetic status replies against the recorded submission outcome.
Start it after the tracing-enabled local demo and before submitting a new claim.
The worker is off by default. It requires separate approval for Mistral inference
and Langfuse export. The [offline experiment](../applications/java/claims-experiments/README.md)
tests a judge outage with mock connections and temporary storage.

## Offline evaluation walkthrough (Step 8.11)

Use the [locked test environment](LOCAL_SETUP.md#offline-validation), JDK 21,
cached Maven dependencies (including the [experiment profile](../applications/java/claims-experiments/README.md))
and the [local Docker and scanner prerequisites](#offline-validation-and-packaging).
Start at the repository root. Leave the live provider flags off. These checks
use temporary SQLite stores, scripted models and local receivers. No cloud
credentials, data uploads or adjuster approvals are needed.

~~~sh
bash applications/java/scripts/validate.sh
bash applications/java/claims-experiments/run.sh
bash applications/java/claims-experiments/run.sh --compare
~~~

1. **Follow the customer request.** In `trace-privacy`, intake pauses for missing
   details. The test restarts the services, then sends the remaining fields and
   three photos. Follow the 19 observations in order. Intake verifies the
   policy, assessment checks damage, escalation saves the claim and reply
   reports `pending_review`. The private checkpoint must show one submission,
   three handoffs and no decision. A separate adjuster trace opens the review.
2. **Distinguish a retry from a duplicate.** Repeating the same request returns
   its receipt without running the agents again. A different submission in the
   same session returns 409. The HTTP suite also exercises oversized uploads,
   invalid inputs and attempts above the policy limit. The optional
   [Chrome check](#negative-scenarios-and-log-checks) exercises upload recovery.
3. **Inspect delivery.** The [receiver](../applications/java/scripts/trace_walkthrough.py)
   checks the actual OTLP request headers and protobuf bodies in memory. It
   looks for synthetic markers, private identifiers and photo data, rejects
   unexpected span fields and verifies the three service names. With HTTP 200,
   each batch arrives once. In `trace-outage`, every export gets HTTP 503 and
   exactly one retry. Batch counts depend on scheduling. Both runs must reach
   the same workflow checkpoint. An attempted export does not prove delivery.
4. **Check evaluation isolation.** The [worker tests](../applications/java/claims-evals/README.md#try-it-offline-first)
   examine requests to both mock providers. A delayed judge cannot hold up a
   receipt replay. Timeout or malformed output yields no score. A valid zero
   remains a score. A partial or failed score upload is never retried automatically.
5. **Compare behavior.** Open `applications/java/claims-experiments/target/golden-dashboard.html`
   in Chrome. Expand G01 and G19. Check the ordered paths, the 20 results and
   the separate pricing control. The two commands compare consecutive runs.
   To compare revisions, preserve the first JSON report and use `--compare`
   directly for the second revision. [Comparison rules](../applications/java/claims-experiments/README.md#compare-local-runs)
   explain how failed cases and timings are handled.

For a focused rerun with built JARs, execute either receiver test from the root.

~~~sh
applications/python/.venv/bin/python -IB applications/java/scripts/trace_walkthrough.py
applications/python/.venv/bin/python -IB applications/java/scripts/trace_walkthrough.py --collector-outage
~~~

### Troubleshooting offline evaluations

| Symptom | What to do |
| --- | --- |
| No batches or no submission trace | Confirm all three JARs were rebuilt, the loopback ports are available and all services stopped cleanly. Review the private run logs in `applications/java/.local/browser-*/`. |
| Private marker, unexpected field or header | Keep live export disabled. Check the [export filter](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/SafeExporter.java) and the [score projection](../applications/java/claims-evals/src/main/java/io/github/ynvbalu/claims/evals/LangfuseScores.java). Reproduce with synthetic fixtures. Never copy raw payloads into a ticket or commit. |
| Unexpected attempt count | Check that the healthy receiver returned 200 and the outage receiver returned 503. Inspect the SDK retry limit and shutdown flush. Count retries separately from submission attempts. |
| No scores in Langfuse | These offline runs never publish. For a separately authorized live run, check the [worker status codes](../applications/java/claims-evals/README.md#online-evaluation-worker) and sampling settings before considering another submission. |
| Missing comparison baseline | A clean build can remove ignored results. Run the experiment once without `--compare` or restore a compatible private report. |
| Docker or scanner startup fails | Check the Docker engine, both target architectures, cached image tags and Trivy databases. Prepare missing dependencies before the offline run. Keep the [security checks](SECURITY.md#offline-checks) enabled. |

## Optional live model

Obtain permission before sending synthetic data to Mistral. Supply
`MISTRAL_API_KEY` privately in the runtime environment. Use
`./demo-java start --live`, `./demo-java status --live` and
`./demo-java stop --live` for the separate `.local/live` directory.
The runtime uses `mistral-medium-3-5` for both text and photos. It retries
a server error or timeout once on the same model. Remove stale
`MISTRAL_MODEL` overrides before starting. See the
[shared settings](PHASE_8_PLAN.md#8131--align-the-claims-model). Availability,
quotas and charges depend on the account. No Google key is required.
The scripted case and its report do not establish live-model accuracy.

## Reading a live estimate

The vision prompt lists IDs from the bundled pricing catalog. The pricing
rules collapse equivalent names such as front_fender and fender to one
item and check the photo descriptions and reported symptoms. A generic
wheel assembly or unspecified engine components have no single safe price.
Review Unknown parts in the adjuster portal. An incomplete estimate totals
only priced items and requires review before payment approval. Suspected
damage alone never enters the estimate. Live results can vary.

## Prepare AWS tracing offline (Step 8.12)

Run these previews from the repository root. They read no tracing credentials,
use no AWS session and send no traces. Omitting `--langfuse` keeps the normal
deployment unchanged. The option applies only to Java plans and new deployments.

~~~sh
./demo plan --implementation java --infra terraform --langfuse
./demo plan --implementation java --infra cloudformation --langfuse
~~~

### Follow the integration

1. The [deployment selector](../infrastructure/common/cli.py) passes an explicit
   opt-in to either engine. The four-hour cleanup timer must be armed and
   verified before the foundation. When enabled, the foundation creates one
   empty Langfuse secret in the run alongside the separate Mistral secret.
   [The provisioner](../infrastructure/common/aws_tracing.py) checks the
   account, Ohio region, run, secret name and timer before writing the value
   directly to Secrets Manager. The templates, Terraform state, CLI arguments,
   Docker layers and checkpoints must never contain the project credentials.
2. The shared portal image runs as two Fargate services. Both task roles and
   the AgentCore runtime role can read that one tracing secret. Only the runtime
   reads Mistral. ECS execution roles cannot read either. The containers receive
   `LANGFUSE_ENABLED=true` and `LANGFUSE_SECRET_ARN`.
   [AwsTracing](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/AwsTracing.java)
   checks that the secret matches the records table's run and retrieves it
   once per JVM at startup. A failed lookup disables tracing with a generic
   warning. Restart the services after a credential rotation.
3. The [customer SDK client](../applications/java/customer-portal/src/main/java/io/github/ynvbalu/claims/customer/RuntimeClient.java)
   sets the [AgentCore traceParent field](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeAgentRuntime.html)
   from the active OpenTelemetry span. Only the W3C `traceparent` header is
   propagated. The runtime uses it for the four agents. Adjuster review uses a
   separate trace linked by the saved submission trace ID.
4. The [export filter](../applications/java/claims-observability/src/main/java/io/github/ynvbalu/claims/observability/SafeExporter.java)
   labels AWS observations `aws` and local observations `local`. The existing
   Fargate subnets and public AgentCore runtime need outbound DNS and TCP 443
   to Secrets Manager and the selected Langfuse host. The exporter sends filtered
   OTLP over HTTPS to `/api/public/otel/v1/traces`. Keep operational logs in
   CloudWatch. No new inbound port, collector, NAT gateway or evaluation service
   is introduced. The SQLite-backed online judge remains local.
5. Cleanup workers can describe and delete this run's tracing secret without
   reading the value. Use the [existing teardown and inventory checks](AWS_CLEANUP.md).
   Confirm that the extra secret and workload roles are absent. A scheduled
   deletion is still pending. Teardown does not revoke a Langfuse key or delete
   traces already in Langfuse. Manage those separately in the project.

### Configure the AWS tracing key (Step 8.13.3)

Use the existing Langfuse project with two **Application** keys. Both use the
same regional host and project ID. You can revoke either key independently.
[Langfuse environments](https://langfuse.com/faq/all/managing-different-environments)
let you filter traces by execution location. Users who can view project traces
can see both environments, so use synthetic data only.

| Trace source | Environment | Private file relative to `applications/java/` |
| --- | --- | --- |
| Local Java process | `local` | `.local/langfuse.env` |
| Future AWS deployment | `aws` | `.local/langfuse-aws.env` |

1. Leave the local key and file unchanged. In the same project's **Settings → API Keys**,
   check for an existing AWS key before creating one. Choose **Create new API keys**,
   name the key `claims-aws-tracing`, select **Application** and choose a short
   expiration, for example 30 days. The preset supports sending traces and scores.
2. Keep the one-time secret private. From the repository root, prepare an
   owner-only file. This command refuses to overwrite an existing file.

~~~sh
applications/python/.venv/bin/python -IB - <<'CREATE'
from pathlib import Path
target = Path("applications/java/.local/langfuse-aws.env")
target.parent.mkdir(mode=0o700, exist_ok=True)
target.touch(mode=0o600, exist_ok=False)
CREATE
~~~

3. Open the new file privately in an editor. Use mode `600`, a regular file and
   exactly these four unquoted lines in order with LF endings. Replace the
   placeholders. Set the example host to your existing project's regional host.

~~~text
LANGFUSE_TRACING_ENVIRONMENT=aws
LANGFUSE_BASE_URL=https://us.cloud.langfuse.com
LANGFUSE_PROJECT_ID=<existing-project-id>
LANGFUSE_SECRET_KEY=<new-aws-application-secret>
~~~

The host must match the project's region. The allowed hosts are
`us.cloud.langfuse.com`, `cloud.langfuse.com` and `jp.cloud.langfuse.com`.
Never place the values in a plan, trace, screenshot, shell history or Git.

4. Confirm both files are ignored by Git. Check the AWS file locally from the
   repository root without displaying its values or contacting any service.

~~~sh
git check-ignore applications/java/.local/langfuse.env applications/java/.local/langfuse-aws.env
applications/python/.venv/bin/python -IB - <<'PY'
import sys
sys.path.insert(0, "infrastructure/common")
import aws_tracing
aws_tracing.settings("java")
print("AWS tracing file accepted")
PY
~~~

5. For a separately authorized online credential check, use the
   [read-only project lookup](https://langfuse.com/docs/api-and-data-platform/features/public-api)
   with each key. Verify that both return the expected project ID and that the
   secrets differ. Keep the response and headers private. This check sends no
   traces or scores. Before deployment, check the AWS key's expiration covers
   the full run. Replace an expiring key privately and verify the replacement
   before revoking the old Langfuse key for AWS.

Saving the file leaves export off. A later approved Java deployment with
`--langfuse` stores the new Langfuse key in AWS Secrets Manager. Python tracing
is planned for [Phase 9](PHASE_9_PLAN.md).

### Requirements for a future authorized run

Check credits, costs, project quotas and cleanup time before provisioning.
Use synthetic data and obtain separate permission for AWS and external export.

| Engine | Requirements when tracing is enabled |
| --- | --- |
| [Terraform](../infrastructure/terraform/workload/iam.tf) | Reuse the demo workload KMS key. The worker retains the opt-in through teardown. Verify scheduled key deletion separately. |
| [CloudFormation](../infrastructure/cloudformation/templates/application.yaml) | Supply an existing Ohio customer-managed symmetric key ID privately in `CLAIMS_LANGFUSE_KMS_KEY_ID`. The operator must be able to describe the key and use it through Secrets Manager for encryption and decryption. The deployment validates the key before arming. The stack never owns or deletes that key. |

Use the same selector and opt-in for a future separately approved deployment.
Both engines limit service decryption to Secrets Manager in this account and
the exact secret encryption context. Check that the key policy allows these
grants. Stop if the key is unavailable or the allowance is unclear.

### Validation boundary

The offline checks below cover Java packaging and the signed request against
a loopback server. Use the [offline Terraform rehearsal](../infrastructure/terraform/README.md#offline-rehearsal)
for mocked plans, IAM and teardown. Confirm actual header propagation, network
reachability, delivery under the `aws` environment, costs and teardown during
[separate live acceptance](PHASE_10_PLAN.md). A passing preview cannot prove any
of those live results.

## Offline validation and packaging

For repository validation, prepare the locked Python environment and scanner
tools as described in [security checks](SECURITY.md). Use Docker with Buildx,
ARM64 and AMD64 support. Cache Maven dependencies, the Trivy vulnerability
and Java databases and both base images first. The base builds fetch and
patch the pinned Java 21 image. Run from the repository root.

~~~sh
docker buildx build --platform linux/amd64 --target patched --load -t claims-java-portals-base:security applications/java
docker buildx build --platform linux/arm64 --target patched --load -t claims-java-base:security applications/java
bash scripts/validate.sh
bash applications/java/scripts/validate.sh
./demo aws plan
./demo aws plan --implementation java
~~~

The two plans are offline previews. Python is the default. The Java plan
builds a shared AMD64 portal image and an ARM64 AgentCore image from the
approved revision. See [deployment selection](../infrastructure/cloudformation/README.md).
Each live deployment requires separate approval. The Java AWS walkthrough
verified sign-in, agent handoffs and the manual approval flow. See the
[Phase 5 results and remaining checks](JAVA_MIGRATION.md#phase-5--aws-acceptance-cleanup-and-release).
