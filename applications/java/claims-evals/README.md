# Java evaluations

Step 8.7 adds an [optional Mistral judge and review process](#judging-a-reply).
Step 8.6 scores a supplied observation against the [shared v1 answer key](../../../evaluations/README.md).
This library runs outside the portals and the agent runtime. Its only application dependency
is Jackson. Unit tests use Java 21 and JUnit Jupiter 5.12.2. The version override is local
to this module. Offline checks need no credentials, network, live model or Langfuse project.

## Run the checks

From the repository root with the locked environment and Maven cache prepared, run

~~~sh
applications/python/.venv/bin/python -IB evaluations/validate_golden.py
mvn -o -B -ntp -f applications/java/pom.xml -pl claims-evals clean verify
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
No launcher or test enables it. Review all excerpts manually for private data.
The length and identifier filters are extra safeguards. Never supply raw traces,
identifiers, photos, credentials or answer keys. Only the supplied excerpt values
and their source names accompany the rubric.

Only after approval, privately provide `MISTRAL_API_KEY` and set
`CLAIMS_MISTRAL_JUDGE_ENABLED=true` for the calling process. An explicit
`MistralJudge.live().evaluate(input)` makes one request to Mistral Medium
using [JSON mode](https://docs.mistral.ai/inference/conversations/structured-output/json-mode).
The adapter disables redirects and sends no tools. A failed request or malformed
response throws `MistralJudge.Failure` with a fixed code. Record failures separately
and leave their scores absent. There is no automatic retry, fallback or upload.
