# Java evaluations

Step 8.7 adds an [optional Mistral judge and review process](#judging-a-reply).
Step 8.6 scores a supplied observation against the [shared v1 answer key](../../../evaluations/README.md).
Step 8.9 adds a separate [online evaluation worker](#online-evaluation-worker).
This module runs outside the portals and agent runtime. It uses Jackson, the local
observability settings and SQLite JDBC. Unit tests use Java 21 and JUnit Jupiter 5.12.2.
The version override is local to this module. Offline checks use local loopback only
and need no credentials, live model or Langfuse project.

## Run the checks

From the repository root with the locked environment and Maven cache prepared, run

~~~sh
applications/python/.venv/bin/python -IB evaluations/validate_golden.py
mvn -o -B -ntp -f applications/java/pom.xml -pl claims-evals -am clean verify
~~~

[SampleEvidence](src/test/java/io/github/ynvbalu/claims/evals/SampleEvidence.java)
constructs independent, hand-written observations. [ClaimEvaluatorTest](src/test/java/io/github/ynvbalu/claims/evals/ClaimEvaluatorTest.java)
checks valid examples, then changes individual facts and verifies specific failures.
The tests read the dataset as a key only. They do not run these cases through Java or
Python. Step 8.8 runs the [offline Java experiment](../claims-experiments/README.md) separately.
Before an application replay, check the [independent review record](../../../evaluations/rubrics/golden-v1.md#review-record).

The ignored file `target/deterministic-checks.json` records scorer test examples.
Failed examples are deliberate. The file contains case IDs, check names, verdicts,
reason codes and positions. It contains no raw inputs, expected amounts, model output
or observer identities. In the full repository this file lives under
`applications/java/claims-evals/target/`.

## How to read a result

[ClaimEvaluator](src/main/java/io/github/ynvbalu/claims/evals/ClaimEvaluator.java)
accepts a prevalidated dataset stream at construction. Call
`evaluate(caseId, owner, claimRef, observation)` with trusted local aliases and a
Jackson tree derived independently from observed work. Keep the key separate from
the code collecting evidence. Never fill an unobserved field from the answer key.

[Evaluation](src/main/java/io/github/ynvbalu/claims/evals/Evaluation.java)
returns a verdict and reason for every applicable check. A positive turn or tool
position is one-based. Zero applies to the whole claim or turn respectively.
For example, a wrong incident type on the third tool call in G01 produces

~~~json
{"turn":2,"toolPosition":3,"check":"TOOL_ARGUMENTS","verdict":"FAIL","reason":"TOOL_ARGUMENTS_MISMATCH"}
~~~

Every check is mandatory. One failure or missing observation prevents a pass.
Explicit empty arrays show that no work occurred. Explicit null reports an observed
absence, such as no price for an excluded loss. Omitting the property yields
`MISSING`. A malformed value cannot earn a pass. Comparisons use integer USD cents
and preserve ordered lists. Do not average safety failures into a success rate.

## Private observation format

[GoldenCase](src/main/java/io/github/ynvbalu/claims/evals/GoldenCase.java)
expands the versioned key independently of the evidence. Supply only the
following normalized fields from an isolated local source. The sanitized
Step 8.4 spans alone intentionally omit identifiers, arguments and handoff payloads.
Keep the raw observation in memory. Do not upload it.

- Root fields are `case_id`, `owner`, `adjuster_decisions`, `turns` and `outcome`.
  The owner and actor aliases come from session and authentication evidence.
  The decision count comes from the human decision audit, excluding automated events.
- Each turn supplies `key`, `actor`, `role`, `http`, `end`, ordered `agents` and
  `models`, `tools` and `handoffs`. Include early stops, retries and rejections.
  Preserve request identity on receipt reuse. Exclude the initial portal greeting.
- Every tool records `name`, `agent` and `args` at its actual position.
  Normalize photo references to fixture aliases and identity values to the synthetic
  test scope. The lookup also requires the observed boolean `found`.

| Tool | Required argument projection |
| --- | --- |
| check_photos | Ordered, cumulative photos |
| identify_policy | Customer-supplied policy_number and vin, including incorrect values |
| verify_coverage | incident_type |
| collect_incident | Structured incident, including an empty extraction |
| assess_damage | photo_count and observations with part groups, consistency, cause and confidence |
| submit_claim | claim_ref, policy_number, vin, photo_parts and reported_parts |

- Each handoff supplies `from`, `to`, `context` and `payload`. The context carries the
  claim alias, policy number, incident type, ordered photos, provisional coverage
  flag and applicable limit. For intake, capture description, type and exclusions.
  For assessment, capture structured observations. For escalation, capture the
  recorded outcome and whether a nonblank summary was delivered.
- The outcome includes status, submissions, final coverage, risk, hard signals,
  priority, recommendation and recommended cents. Include approved cents only
  as an amount on auto-approval, otherwise null. Limit and deductible are null
  before assessment. Pricing is null on early stops and excluded losses.
  Otherwise use `sources` for photo-confirmed, claimed-only and unknown parts,
  plus the actually priced part list, low and high estimates, cap flag and
  insurable amount. An inferred or unknown component must never be charged.

These checks assess recorded behavior. They cannot authorize a decision, verify
unseen access controls or judge the quality of free-text explanations.

## Judging a reply

The [rubric](../../../evaluations/rubrics/judge-v1.md) is the packaged system
prompt. The [Mistral judge](src/main/java/io/github/ynvbalu/claims/evals/MistralJudge.java)
uses the same prompt in scripted tests and optional live requests. Bump the
rubric version for scoring changes and prompt version for instruction changes.
The requested model is a moving alias. Record a resolved model revision separately
if available before comparing live runs across dates.

### Offline walkthrough

Run the Maven command above and inspect these ignored files in the module's
`target/` directory. A random review ID joins the two records for each example.

| File | What it contains |
| --- | --- |
| `judge-feedback.json` | Independent input to the comparison, with source, labeled metrics and references |
| `judge-comparisons.json` | Scripted judge scores, versions, cited sources, comparisons, counts and review flags |

[CalibrationTest](src/test/java/io/github/ynvbalu/claims/evals/CalibrationTest.java)
keeps reference labels separate from scripted provider responses. The three
miniatures cover each metric once. The status reply matches the waiting state.
The deliberately incorrect judge rewards a statement about an uninspected
radiator. The partial reply omits who will review the claim and its scripted
judge abstains on communication. The last two comparisons require review.
Fixture agreement counts demonstrate the comparator only. They cannot estimate
Mistral quality. The offline references have source `REFERENCE`.

### Independent review

1. Create a [JudgeInput](src/main/java/io/github/ynvbalu/claims/evals/JudgeInput.java)
   from a short synthetic reply and the observed sources available to support it.
   Use the same input object throughout the comparison. Give the reviewer the
   excerpts and rubric before revealing any model scores.
2. Record the reviewer's chosen labels using [Calibration.label](src/main/java/io/github/ynvbalu/claims/evals/Calibration.java).
   Use `HUMAN` only for that person's own labels. Omit unrated metrics. An explicit
   abstention is `new Judgment.Rating(null, List.of())`. Save each feedback record
   separately in private local storage. An additional reviewer gets a new record.
3. Compare against a judgment for the same review ID. For example, given an
   independently provided `rating` for the accuracy of a status reply, use

~~~java
var feedback = Calibration.label(input, Calibration.LabelSource.HUMAN,
        Map.of(Judgment.Metric.ACCURACY, rating));
var comparison = Calibration.compare(judgment, feedback);
boolean flagForReview = comparison.needsReview();
~~~

4. Review every disagreement and labeled abstention. Examine the cited excerpts
   before changing a reference or revising the rubric. Retain the original scores.
   Divide agreements by comparable labels only when that count is positive.
   Report abstentions separately. Step 8.6 business checks always stand on their own.
   Feedback and scores have no connection to adjuster decisions.

### Optional live adapter

Live use requires separate permission to send synthetic text and consume quota.
The normal demo and tests leave it off. Review all excerpts manually for private data.
The length and identifier filters are extra safeguards. Never supply raw traces,
identifiers, photos, credentials or answer keys. Only the supplied excerpt values
and their source names accompany the rubric.

Only after approval, privately provide `MISTRAL_API_KEY` and set
`CLAIMS_MISTRAL_JUDGE_ENABLED=true` for the calling process. An explicit
`MistralJudge.live().evaluate(input)` makes one request to Mistral Medium
using [structured output](https://docs.mistral.ai/inference/conversations/structured-output/custom).
Step 8.9.1 uses a strict JSON schema for all seven rubric entries. Java derives
allowed citations from the available source names and each metric’s support rules.
Shared definitions keep the online request within the existing 4,096-byte limit.
Java independently checks each score and citation before accepting the response.

For a reply and status alone, accuracy, grounding and consistency can cite
`["REPLY","RECORD"]`. Customer communication uses `["REPLY"]`. Completeness,
relevance and unsupported damage must return `{"score":null,"refs":[]}` because
the request and inspection evidence are absent. Any eligible metric can also
abstain. A zero is a valid low score. An abstention produces no Langfuse score.

The adapter disables redirects and sends no tools. A failed request or malformed
response throws `MistralJudge.Failure` with a fixed code. Record failures separately
and leave their scores absent. There is no automatic retry, fallback or upload.

## Online evaluation worker

The worker runs in a separate Java process on the same computer as the synthetic
demo. It can evaluate a submission that reached review without waiting for a human.
It cannot approve, deny, change a claim, or run a tool. Leave it off during normal
demos and offline regression tests.

**Why run locally?** [Langfuse supports Mistral](https://langfuse.com/docs/administration/llm-connection)
through its OpenAI-compatible adapter. A [managed judge](https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge)
would need reply and record fields that our sanitized trace omits. The Java worker
keeps the Mistral credential local and sends Mistral only the rubric, an approved
reply and a fixed description of the stored submission status. It sends Langfuse
numeric scores and the fields needed to identify and link them.

### Try it offline first

Run the offline checks at the top of this file. Then from the repository root run

~~~sh
bash applications/java/claims-experiments/run.sh
~~~

[OnlineEvaluationsTest](src/test/java/io/github/ynvbalu/claims/evals/OnlineEvaluationsTest.java)
checks both HTTP adapters in memory, including outgoing fields, malformed results,
sampling, budget exhaustion, partial delivery and restart safety.
[StalledWorker](../claims-experiments/src/test/java/io/github/ynvbalu/claims/evals/StalledWorker.java)
holds a simulated Mistral request open while the portal replays a submitted claim.
The same retry succeeds during and after the timeout. There is one claim, no
adjuster action and no upload. No real model quality is measured here.

### Optional live run

Obtain separate approval for inference and export. Check the Mistral quota and
the remaining Langfuse Hobby allowance first. Both services can consume quota.
Use a dedicated synthetic demo, a single operator and the same Langfuse project
during the run. All qualifying new submissions to that demo can be sampled.

1. Prepare the [Java services](../../../docs/JAVA_LOCAL.md#setup-and-lifecycle)
   and [private Langfuse configuration](../../../docs/JAVA_LOCAL.md#optional-langfuse-connection-check).
   Use the same checkout for both terminals. Run the following from `applications/java`
   with dependencies cached. The first command builds the worker. The second
   starts the scripted demo with real trace export.

~~~sh
mvn -o -B -ntp -pl claims-evals -am package
LANGFUSE_ENABLED=true ./demo-java start
~~~

2. In a separate terminal in `applications/java`, provide `MISTRAL_API_KEY`
   privately to the worker environment. Never put a key in the command or log.
   The following settings sample all eligible submissions and cap this run
   at one judge attempt. The `fixture` argument selects the local database.
   The judge and score upload still use the real providers.

~~~sh
CLAIMS_ONLINE_EVAL_ENABLED=true CLAIMS_MISTRAL_JUDGE_ENABLED=true \
LANGFUSE_ENABLED=true CLAIMS_ONLINE_SAMPLE_PERCENT=100 \
CLAIMS_ONLINE_MAX_CALLS=1 bash claims-evals/watch.sh fixture
~~~

3. Wait for `READY`, then [submit a new synthetic claim](../../../docs/JAVA_LOCAL.md#reproduce-the-synthetic-case)
   through the customer portal. Stop at review. An adjuster decision is unnecessary.
   The worker watches new links only. It never scans earlier submissions for replay.
   In a separately authorized [live demo](../../../docs/JAVA_LOCAL.md#optional-live-model)
   started with tracing, use `live` instead of `fixture` and the corresponding
   `--live` service commands.
4. Read the worker's fixed outcome code. Stop it with Ctrl+C if still running
   and stop the fixture services with `./demo-java stop`. Never resubmit a
   claim to recover missing telemetry.

### What crosses the boundary

[CompletedSubmissions](src/main/java/io/github/ynvbalu/claims/evals/CompletedSubmissions.java)
polls the local SQLite store read-only every two seconds between batches of up
to 32 new trace links. It checks session ownership, event completion, status and
the exact assistant template, then closes the database before inference. Intake
pauses have no submission link. New or unrecognized templates fail closed.
Manual resolution preserves the original submission status for scoring.
No customer input, photos, claim identifiers or tool payloads go to the judge.

[OnlineEvaluations](src/main/java/io/github/ynvbalu/claims/evals/OnlineEvaluations.java)
samples a stable 10% of traces by default (range 1–100%). It runs one request at
a time, with up to five attempts per launch (range 1–5). Each attempt permits
4,096 serialized request bytes and at most 800 output tokens. Failures count
against the limit. The worker starts no new requests after ten minutes. An
in-flight request can finish later. There are no automatic retries or fallbacks.

The reply and record support accuracy, grounding, consistency and customer
communication. Completeness, relevance and unsupported damage require sources
we exclude here. Scores without required evidence invalidate the judgment.
Abstentions are omitted. A rating of zero is retained.

[LangfuseScores](src/main/java/io/github/ynvbalu/claims/evals/LangfuseScores.java)
posts a single [batch of scores](https://langfuse.com/docs/evaluation/evaluation-methods/scores-via-sdk)
to the configured project's regional `/api/public/scores` endpoint. Each entry
has the original random trace ID, a stable score ID, completion timestamp,
environment `local`, a versioned name such as `claims.java.reply.v1.accuracy`,
type `NUMERIC` and value 0–2. The adapter never sends reply text or judge explanations.
A trace ID links the score even when the corresponding trace arrives later.

### Troubleshooting

A local file lock allows one worker per checkout. Private receipts under
`.local/<demo>/online-evaluations-v1/` use a digest of the trace and evaluator
version. They record outcome codes only. Keep them with the database.

| Worker output | Meaning |
| --- | --- |
| `READY` with no events | Check tracing, the selected demo directory and whether a new submission completed after startup. |
| `SKIPPED_*` or `DUPLICATE` | The record failed eligibility, sampling, time or call limits, or was already reserved. No inference started for this event. |
| `JUDGE_*` or `SCORES_ABSTAINED` | The judge failed or found no supported scores. No scores were sent. |
| `SCORES_ACCEPTED` | HTTP 202 accepted the batch asynchronously. The offered count does not confirm persistence. |
| `SCORES_PARTIAL` | HTTP 207 indicates a mixed result. Do not repeat the batch. |
| `SCORES_FAILED`, `SCORES_ERROR` or `RESERVED` | Delivery failed or is uncertain. Check provider status privately. Keep the receipt to prevent a duplicate. |
| `SCORES_EXPIRED` | The time window closed during inference. No score upload began. |

The [Langfuse score API contract](https://github.com/langfuse/langfuse/blob/main/fern/apis/server/definition/scores.yml)
defines the batch response codes. If a worker stops unexpectedly, restart it
only for new submissions. Missing scores never change the customer result.
