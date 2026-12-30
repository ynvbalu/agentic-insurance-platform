# Phase 8 — Java observability and AI evaluations

**Steps 8.1–8.4 complete locally.** The [connection check](JAVA_LOCAL.md#optional-langfuse-connection-check)
sent one synthetic trace to Langfuse Cloud Hobby in Step 8.2. The
[Java SDK tests](JAVA_LOCAL.md#local-opentelemetry-sdk-step-83) in Step 8.3
used a local receiver. In Step 8.4, one opt-in [Java submission trace](JAVA_LOCAL.md#tracing-a-java-claim-step-84)
was verified in the same Hobby project. Export remains off by default.
Step 8.5 has [20 validated synthetic fixtures](../evaluations/README.md).
Check the [review record](../evaluations/rubrics/golden-v1.md#review-record)
before replaying them. Step 8.6 adds [offline Java scoring](../applications/java/claims-evals/README.md)
with hand-written observations. Step 8.7 adds an [opt-in judge and reviewer comparison](../applications/java/claims-evals/README.md#judging-a-reply).
Step 8.8 completed the [20-case offline Java experiment](../applications/java/claims-experiments/README.md).
Step 8.9 adds an [optional online worker](../applications/java/claims-evals/README.md#online-evaluation-worker)
validated offline. Step 8.9.1 verified live scoring and Langfuse delivery on one
local synthetic claim. Step 8.10 checked the dashboards and compared two
[offline Java runs](../applications/java/claims-experiments/README.md#compare-local-runs).
Step 8.11 adds [repeatable local validation](JAVA_LOCAL.md#offline-evaluation-walkthrough-step-811).
Step 8.12 prepares [opt-in Java AWS tracing](JAVA_LOCAL.md#prepare-aws-tracing-offline-step-812)
in both infrastructure engines. Step 8.13.1 aligns Java and Python on one
[pinned Mistral configuration](../shared/contracts/mistral-v1.json).
Step 8.13.2 completed the read-only Java Terraform preflight and mock rehearsal.
Step 8.13.3 verified [separate local and AWS keys](JAVA_LOCAL.md#configure-the-aws-tracing-key-step-8133)
in one project. Live AWS acceptance and calibration against independent human
ratings remain open.

## Roadmap

| Phase | Question | Deliverable | Estimated hours |
| --- | --- | --- | --- |
| 8 | What did Java do, and was it correct? | Traced Java workflow and scored evaluations | 10–17 |
| [9](PHASE_9_PLAN.md) | Can Python use the same tests? | Equivalent traces and scores | 5–8 |
| [10](PHASE_10_PLAN.md) | Can we reproduce identical inputs? | Paired replay evidence for 100 scenarios | 6–10 |
| [11](PHASE_11_PLAN.md) | When outcomes agree, did the agents take the same steps? | Comparison engine and reports | 4–6 |
| [12](PHASE_12_PLAN.md) | Can another team reproduce the findings? | CI, guides and publication review | 3–5 |

Allow roughly 28–46 hours in total. External quotas, approvals and cleanup can extend elapsed time.

## 8.1 — Record scope and baseline

Local branch `feature/agent-observability-evaluations` starts from `main` at `b50f55b`.
It replaces the local name `feature/java-langfuse-evaluations`. Keep `v2.0.0` unchanged.
Commit each validated step locally. Obtain separate approval for publishing, live access,
spending, provisioning, teardown and any synthetic adjuster decision.

The [Java migration record](JAVA_MIGRATION.md) documents 13 saved Python business-rule
cases matched by Java. Separate runs demonstrated four agents and three handoffs.
Those checks establish neither identical live tool paths nor a paired 100-claim result.
Preserve [scripted local execution](JAVA_LOCAL.md), existing structured logs and
[privacy controls](SECURITY.md). Use synthetic data and Mistral only.

### Planned execution model

- The local customer portal calls the Java runtime hosting the Google ADK workflow.
  The adjuster portal handles human review separately. Preserve the six original Maven modules
  under [applications/java](../applications/java/pom.xml). Use `claims-observability`
  for instrumentation and `claims-evals` for scoring, keeping test dependencies out of runtime images.
- Embed OpenTelemetry in the JVMs. Send approved trace fields over HTTPS to Langfuse Cloud.
  Keep operational logs local or in CloudWatch. Run offline scoring on the developer machine
  and later in CI. Optional live inference and judging consume Mistral quota.
- Share versioned fixtures, schemas and rubrics under `evaluations/`. Keep raw evidence
  private and ignored. Use separate random run and trace identifiers to join scores to
  executions. A conversation can span multiple requests and traces.

## 8.2 — Configure Langfuse

Confirmed the US Hobby region and available monthly allowance before testing.
Created a dedicated project and verified a single `insurance-local-connectivity`
trace in its `local` environment. The offline checks passed without credentials.
Keep `LANGFUSE_ENABLED=false` by default. Use a private `LANGFUSE_BASE_URL`,
`LANGFUSE_PROJECT_ID` and `LANGFUSE_SECRET_KEY` for the local probe. Langfuse
issued a project-scoped secret with a project ID in place of the originally
planned public key. Reserve separate credentials and environment labels for
AWS and any future CI runs. No subscription upgrade or coupon is required.

## 8.3 — Integrate OpenTelemetry

Added a private SDK per application with bounded batch export, timeouts, retry
limits and shutdown draining. Verified W3C parent propagation over local HTTP
and context restoration across ADK callbacks. The loopback capture kept fixed
labels and excluded synthetic private values. A scripted claim reached pending
review with a failing exporter. No application logs or credentials were exported.

## 8.4 — Trace a claim

Verified one scripted three-photo submission against the Java workflow log and
saved receipt. Langfuse showed 19 observations under a single trace in the
`local` environment. The customer request and runtime invocation accounted for
two. The remaining 17 were four agents (`intake → assessment → escalation → reply`),
three handoffs recorded on receipt, six tool calls and four scripted model calls.
The submission reached `pending_review`. No adjuster decision was made.
The fixture supplied no token counts or cost. No live model was called.

The [local walkthrough](JAVA_LOCAL.md#tracing-a-java-claim-step-84) also checked
parentage, order, redaction, a pause at intake, recovery after restart, receipt
replay and an HTTP 409 rejection. Opening the adjuster view created a separate
linked trace locally. Offline tests covered exporter failure, model retry
categories and usage when reported. Only the final scripted submission was
sent to Langfuse.

## 8.5 — Establish the golden dataset

Created [20 golden cases](../evaluations/datasets/golden-20.json) with stable IDs,
a fixed clock, policies and vehicles, ordered customer turns, photo references,
scripted observations and expected outcomes. Seven paths define agent order,
required and forbidden tools, model calls and early stops. Cases include
invalid input, ambiguous evidence, policy and pricing boundaries, duplicate
requests and an attempt to bypass review.

The [offline checks](../evaluations/README.md#validate-locally) validate the
[schema](../evaluations/schemas/golden-20.schema.json), uniqueness, references,
catalog arithmetic and asset integrity. Check the [answer key and review status](../evaluations/rubrics/golden-v1.md)
before any execution. A reviewer must confirm it against the business rules
before either implementation runs the cases. No claim replay or scoring was
performed in this step.

## 8.6 — Score deterministic behavior

Implemented [claims-evals](../applications/java/claims-evals/README.md) in Java 21
with Maven and JUnit 5. It checks policy and VIN lookup, tool ownership and arguments,
ordered paths, handoff context, coverage, risk, pricing, limits, escalation and authorization.
All applicable checks must pass. Missing observations block success. Reports use
case IDs, positions and reason codes without private values.

The offline suite verifies successful paths, intake pauses, repeated requests and
deliberately incorrect evidence for every check. It uses hand-written observations.
The results describe scorer behavior only. Step 8.8 applies the same scorer to
observed Java executions after the separate answer-key review.

## 8.7 — Add model and human evaluation

Added a standalone Java Mistral judge for accuracy, completeness, relevance,
grounding, unsupported damage, consistency and customer communication.
The [rubric](../evaluations/rubrics/judge-v1.md) defines the 0–2 anchors.
The judge receives only reviewed synthetic excerpts as untrusted data. Each
score requires evidence references. Insufficient evidence yields an abstention.
Reviewer labels are separate from score reports and claim approval. The judge
has no access to claim tools, deterministic verdicts or payment operations.

Offline tests compared scripted outputs to fixed reference labels for three
short examples. A seeded disagreement and an abstention both triggered review.
Independent human calibration with live Mistral remains pending separate approval.
There was no inference, Langfuse export or 20-case experiment in this step.

## 8.8 — Automate offline experiments

Ran [the Java experiment](../applications/java/claims-experiments/README.md)
against the [reviewed key](../evaluations/rubrics/golden-v1.md#review-record).
All 20 cases and 850 deterministic checks passed across 24 customer messages,
67 agent visits, 45 handoffs, 100 tool calls and 61 scripted model calls.
Thirteen cases reached manual review, five paused at intake, one was automatically
approved and one automatically denied. No human decision was submitted.

The local report records versions, observed paths, per-case verdicts and failures.
An isolated $1 change to the hood price produced three expected mismatches.
It is excluded from the 20-case totals. No external services were used for replay.
Live Mistral inference, judge calibration and Langfuse exports require separate approval.

## 8.9 — Evaluate online

[Langfuse supports Mistral through an OpenAI-compatible adapter](https://langfuse.com/docs/administration/llm-connection).
Its [managed judge](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge)
needs access to the reply and supporting evidence. The Java exporter deliberately
omits both. The [separate worker](../applications/java/claims-evals/README.md#online-evaluation-worker)
reads new local submissions, supplies only approved status and reply templates
to Mistral and sends numeric scores linked to the submission trace to Langfuse.

One worker samples 10% by default for up to ten minutes, with at most five
judge attempts, 4,096 request bytes and 800 output tokens per attempt.
It reserves each trace before sending, records skips and failures and never retries.
Offline tests simulated both providers and exercised the local portal while the
judge stalled. Duplicate requests returned the same outcome during and after
the timeout with a single saved claim. No live judge, score upload or AWS access
was used in this validation.

## 8.9.1 — Constrain and verify Mistral scores

A previous live trace had no scores because the judge response failed validation.
The [Java evaluator](../applications/java/claims-evals/README.md#optional-live-adapter)
now requests a strict schema built from the seven rubric metrics and the supplied
evidence types. For the online reply and status, four metrics are eligible and
three must abstain. An invalid response still fails the entire evaluation.
The one-attempt rule, sample defaults, limits, privacy filters and human decision
boundary remain unchanged.

One isolated local run used Mistral and Langfuse Hobby with 100% sampling and a
one-attempt cap. The four agents completed three handoffs and left the claim
pending human review. The local trace ID matched the Langfuse trace. Its Scores
tab showed 2/2 for accuracy, grounding, consistency and customer communication.
Completeness, relevance and unsupported damage had no scores because the judge
did not receive the original request or inspection evidence. This example verifies
delivery only. It cannot establish judge accuracy or validate a claim decision.

## 8.10 — Inspect dashboards

Use **local** and a time range that includes the run. In Langfuse, select
**Dashboards** and open the maintained views below. The inspection used the
existing project without changing it, running inference or uploading new cases.

| View | What to check | Observed sample |
| --- | --- | --- |
| Langfuse Home | Traffic and trace names | 4 traces and 58 observations. Exclude the connectivity probe to get 3 claim traces of 19 observations each. |
| Agent Dashboard | Observations by Type and Tool reliability | 12 agent visits, 9 handoff events and 18 tool spans. The separate Total Tool Calls card was blank. Use the TOOL observations. |
| Agent Dashboard | P95 tool duration and failures | Submit claim 25.9 ms, identify policy 8.8 ms, assess damage 7.8 ms, collect incident 2 ms, check photos 1 ms. Verify coverage rounded to 0 ms. No error rows appeared. |
| Latency Dashboard | Compare time buckets and inspect individual calls | The claim p95 was 680 ms in the scripted bucket and 10.45 s in the two-live-claim bucket. Too few samples for a performance baseline. |
| Cost Dashboard | Total tokens and model split | 6,244 tracked tokens across the two live claims. Medium accounted for 3,838 and Small for 2,406. Monetary cost is unavailable. The displayed zero does not verify Mistral charges. Separate judge usage is outside the traced model spans. |
| Scores | Chart counts ratings. Table shows values. Follow a trace link. | Two replies had four ratings each, all 2/2. The earlier claim needed a separate evaluation after a malformed response. Step 8.9.1 completed in one worker attempt. |

**Sample reconciliation.** Match the private local submission trace ID to the
score row and inspect `customer.message` → `runtime.invoke`. The latest trace
showed intake → assessment → escalation → reply with six tools, three handoffs
and 3,030 tokens across four agent model calls. The 8.87 s root span and the
8.89 s local HTTP measurement cover slightly different boundaries. The
`submit_claim` output matched the stored `pending_review` record. No adjuster
decision was recorded. Worker failures are separate from tool errors.

Accuracy, grounding, consistency and communication evaluate the reply against
available evidence. Completeness, relevance and unsupported damage remain
unrated without the request or inspection evidence. An unsupported assertion
rate cannot be inferred from missing scores.

**Experiment comparison.** Trace metadata identifies local Java. The score
prefix identifies reply rubric v1. Code revision and golden scenario labels
are unavailable on those live traces. The Langfuse Experiments view had no runs.
Use the [local comparison](../applications/java/claims-experiments/README.md#compare-local-runs)
to group by revision, dataset, rubric, scenario category and case. A fresh
scripted Java replay matched the previous run across 20 cases, 24 turns,
100 tools, 45 handoffs and 850 checks. This verifies repeatability of the
scripted observations only. No live cross-language comparison was performed.

## 8.11 — Validate Java

The [offline walkthrough and troubleshooting guide](JAVA_LOCAL.md#offline-evaluation-walkthrough-step-811)
covers the Java regression suite, isolated Chrome review, trace inspection and
experiment comparison. The validation command checks real OTLP messages from
the customer portal, runtime and adjuster portal against a loopback receiver.
It also reruns the workflow with a persistent HTTP 503 response. Each batch
gets one retry. The claim still reaches pending review once, without a decision.

The privacy checks inspect synthetic identifiers, markers and allowed attributes
before grouping retries. Mock adapters verify the judge input and score bodies,
including partial and failed uploads. The tests do not send data to Langfuse or
Mistral. Keep local traces, logs and reports out of Git.

Local validation included the 20-case replay, rejected requests, retry and
restart checks, the stalled evaluator, Docker health and ARM64 runtime replay,
and repository scans with Gitleaks and Trivy. Review the existing
[security findings](SECURITY.md#offline-checks) separately. Live service
availability and agreement with independent human reviewers remain unverified.

## 8.12 — Prepare AWS integration

**Offline preparation complete.** The Java-only `--langfuse` option adds one
run-scoped Secrets Manager secret. Both ECS tasks and AgentCore use scoped
read and decrypt permissions. The signed customer request propagates the
trace parent. AWS exports use HTTPS, a separate Application key in the
existing project and the `aws` label.
The local judge stays outside the images. Both four-hour cleanup paths include
the disposable secret. See the [configuration and validation guide](JAVA_LOCAL.md#prepare-aws-tracing-offline-step-812).

**Offline evidence.** Tested the signed SDK request with a loopback receiver,
secret rejection, redaction, all three service archives, both Docker images,
the two previews, mocked control and workload lifecycles, and cleanup permissions.
The 20 golden cases matched the prior Java run across 850 checks.

**Live acceptance deferred.** Verify IAM, KMS, outbound connectivity, actual
Langfuse delivery, usage and teardown during the [approved replay sequence](PHASE_10_PLAN.md).
No AWS deployment or cloud evaluation is part of this step.

## 8.13.1 — Align the claims model

Java and Python use Mistral Medium 3.5 (`mistral-medium-3-5`) for all four
agents, including photo analysis and tool requests. Leave `MISTRAL_MODEL`
unset or use this exact identifier. Remove old overrides in the shell or
private Python environment file. A mismatch stops setup or startup.
CloudFormation and Terraform select the same model for either language.

The [shared test contract](../shared/contracts/mistral-v1.json) fixes temperature
at 0 and the sampling seed at 42. Both clients use non-streaming responses,
disable parallel tool calls and leave top-p and output length at provider
defaults. The runtime allows 60 seconds per model attempt and one retry on a
timeout or server error, using the same model. The separate Java evaluation
judge uses the pinned model with its own JSON format and token budget.

From the repository root run `bash scripts/validate.sh` and
`bash applications/java/scripts/validate.sh` with the offline prerequisites.
The Python tests intercept serialized HTTP requests and the Java tests use a
loopback server. Both check text, photos and tool requests against the same
contract. Run `./demo terraform rehearse` with the local provider mirror to
check both mocked deployments. These tests require no Mistral inference.

A fixed seed reduces variation. Prompts, tool definitions, ADK execution and
the model itself can still produce different paths. Comparing live outcomes,
calls and handoffs requires a separate paired replay. No AWS acceptance or
Langfuse upload is included here.

[Mistral’s catalog](https://docs.mistral.ai/models) lists this version as
deprecated and scheduled for retirement on April 30, 2027. Verify access
before live testing. When changing models, update the contract, both clients,
telemetry allowlist and both templates together. Rerun both sides of any
comparison on the same version.

## 8.13.2 — Verify Java and Terraform readiness

The read-only AWS checks covered identity, Free Plan credits, IAM simulation,
quotas and the existing inventory. The Java deployment previews and all 64
mock Terraform and driver checks passed. Mistral advertised the pinned model
and Langfuse accepted the local key. Repeat time-sensitive checks before any
deployment. Account details and checkpoints stay private.

## 8.13.3 — Configure a Langfuse key for AWS

Created a 30-day Application key for AWS tracing in the existing Hobby project.
The [private setup guide](JAVA_LOCAL.md#configure-the-aws-tracing-key-step-8133)
covers file permissions, verification and rotation. Both keys authenticated
to the same project using a read-only lookup. Their secrets differ.

Use the `local` and `aws` environment filters for execution location. The
Java exporter records `implementation=java` in trace metadata. Python tracing
is planned for [Phase 9](PHASE_9_PLAN.md). No AWS secret was provisioned and
no telemetry was uploaded in this step. End-to-end delivery from AWS remains
unverified.
