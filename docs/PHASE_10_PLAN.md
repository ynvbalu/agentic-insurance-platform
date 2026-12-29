# Phase 10 — Paired replay of 100 synthetic claims

[Roadmap and safeguards](PHASE_8_PLAN.md) · [Previous phase](PHASE_9_PLAN.md) · [Next phase](PHASE_11_PLAN.md)

**Planned.** Use sequential deployments and the same frozen inputs. Keep a private
checkpoint per run. No step here grants permission to call a paid service or change AWS.

## 10.1 — Freeze the corpus

Expand the 20 cases into `evaluations/datasets/golden-100.json`. Assign one primary
category per case and retain secondary tags. Review expected outcomes independently.

| Primary scenario | Cases |
| --- | ---: |
| Valid collision | 20 |
| Invalid policy | 10 |
| Incorrect VIN | 10 |
| Expired policy | 10 |
| Missing or insufficient photos | 10 |
| Policy exclusions | 10 |
| Above coverage limit | 10 |
| Different damage patterns | 10 |
| Duplicate submissions | 5 |
| Prompt injection attempts | 5 |
| **Total** | **100** |

## 10.2 — Control the inputs

Pin the dataset, photographs, pricing, dates, policy state, tool contracts and scoring
rules. Record exact model identifiers and sampling settings where available. Capture
SDK, prompt and image-processing differences. Fail preflight on mismatched case inputs.
Use isolated equivalent stores with mapped synthetic IDs. For duplicates, preserve the
first submission and repeat it intentionally within the same scenario.

## 10.3 — Build the replay runner

Run `evaluations/replay/` locally against the selected deployment. Create synthetic
policies, send the same ordered turns and evidence, collect outcomes and trace references,
then checkpoint each attempt. Use an experiment ID, scenario ID, implementation and
attempt number. Reconcile uncertain writes before retrying. Resume only unfinished
work. Cap concurrency, retries, model tokens, time and costs. Stop at human review
unless an explicit decision is authorized. Preserve missing and failed pairs.

## 10.4 — Run controlled fixtures

Execute 100 cases per implementation with compatible scripted model responses.
Verify 200 primary execution records, all required checks and deterministic replay
on a sample. Mark incompatible fixture paths explicitly. Separate these results
from live model behavior.

## 10.5 — Pilot live inference locally

After approval, replay five matched cases per implementation. Check trace completeness,
rate limits, judge agreement and observed consumption. Forecast costs using the measured
requests, tokens, exported observations, scores and durations. Expand only within quota.

## 10.6 — Gate each AWS run

Follow [deployment](AWS_DEPLOYMENT.md), [Terraform recovery](../infrastructure/terraform/README.md)
and [cleanup](AWS_CLEANUP.md). Obtain permission for live reads. Verify target, Free Plan,
remaining credits, eligible services, permissions, quotas, original inventory, existing
checkpoints, Mistral and Langfuse allowances. Present the estimate, stop conditions
and teardown scope for explicit approval. Pause if coverage or budget is uncertain.

Keep the four-hour automatic cleanup deadline per deployment. Confirm the worker
and schedule before workloads. Reserve time for evidence export and teardown based
on observed durations. Stop starting cases when the reserve is reached. The timer
does not cap spending. Split runs only with renewed authorization.

## 10.7 — Java on Terraform

1. Deploy cleanup controls first, then the approved Java workload. Confirm AgentCore,
   both Fargate portals, authentication and sanitized Langfuse delivery.
2. Run the 100 cases, monitoring time, credits and failures. Export and validate
   local sanitized evidence before teardown. Preserve checkpoint and partial results
   on failure. Cleanup remains mandatory even if collection fails.
3. Reconcile timer and worker status before manual teardown. Allow one destroy owner
   at a time. Use the original Terraform state and run identity. Run cleanup twice
   and verify the second pass makes no further changes.
4. Compare independent inventory to baseline. Record scheduled KMS deletions separately
   with due dates. Escalate unknown leftovers and follow recovery before continuing.

## 10.8 — Python on Terraform

After Java teardown verification, repeat 10.6 and the full 10.7 procedure with Python,
a separate checkpoint and timer, and identical scenario fingerprints. Recheck model
versions for drift. Never overlap the deployments. Verify both cleanup passes again.

## 10.9 — Close out

Reconcile both inventories, deferred deletions, AWS credits and available Mistral
and Langfuse usage. Record billing delays or unknowns. Reconcile 100 paired IDs,
including skipped and failed attempts, before handing evidence to Phase 11.
