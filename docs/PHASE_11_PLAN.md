# Phase 11 — Compare Java and Python execution paths

[Roadmap and safeguards](PHASE_8_PLAN.md) · [Previous phase](PHASE_10_PLAN.md) · [Next phase](PHASE_12_PLAN.md)

**Planned.** Answer whether the same outcome came from the same steps.
Keep deterministic replay, live inference and repeated trials in separate cohorts.

## 11.1 — Normalize evidence

Build `evaluations/comparison/` around the versioned event schema. Join by dataset
revision, scenario ID, input fingerprint and replay mode. Keep one primary attempt
per implementation and retain retries separately. Preserve sanitized source events.
Map generated IDs and tool aliases, normalize dates and currency, and retain ordering,
parallel groups, parent spans, exceptions and repeated calls. Flag missing telemetry
and mismatched inputs before scoring. Never infer a handoff from the final decision.

## 11.2 — Score each pair

| Dimension | Method |
| --- | --- |
| Outcome | Check each side against the answer key and separately against the other side. Distinguish referral from approval. |
| Agent trajectory | Compare ordered agent visits and transitions, including expected short paths. Compare handoff facts and required context. |
| Tool execution | Compare tool names, counts, retries, exact order and equivalent parallel groups. Flag omitted or extra calls. |
| Arguments and results | Compare approved structured fields with reviewed normalization rules. Mark unavailable values unknown. |
| Damage assessment | Measure component precision and recall against labeled evidence. Separate visible damage from customer reports. |
| Pricing | Compare both estimate bounds in cents and absolute and percentage differences. Report zero denominators separately. |
| Response quality | Use the shared rubric and human review for unsupported statements, relevance, clarity and completeness. |
| Performance | Compare mean, median and P95 latency, request counts, input and output tokens and estimated cost per scenario. Separate judge usage and human wait time. |

For the main finding, restrict the denominator to matched-outcome pairs with complete
paths on both sides. Report how many had identical ordered agent and tool sequences,
how many differed and where the first divergence occurred. Show missing-path counts
alongside that rate. Report argument and handoff equivalence separately. Two systems
can agree on an incorrect outcome.

## 11.3 — Investigate disagreements

Classify differences by business rules, ADK version, prompt, model variation, tool
implementation, image handling, infrastructure or telemetry gaps. Repeat selected
divergent cases under controlled conditions within approved limits. Keep hypotheses
separate from verified causes. Sequential live deployments cannot isolate language speed.

## 11.4 — Build the dashboard

Show attempted, completed, failed, skipped and unpaired cases per implementation.
Break down correctness, trajectory agreement, tool accuracy, unsupported claims,
latency, token usage and cost by category. Include numerators, denominators,
unavailable values and versions. Separate expected validation rejections from failures.

## 11.5 — Export evidence

Generate interactive HTML timelines, first-difference views, PDF summaries and
sanitized JSON and CSV under a private report directory. Review exports for sensitive
data, escape untrusted content and reconcile totals against source records.
Test identical paths, different paths with matching outcomes, missing traces and
retries. Publish only reviewed copies after approval.
