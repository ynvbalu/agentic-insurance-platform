# Walk through one claim

For either implementation create a synthetic policy in the adjuster portal.
Use its exact policy number and VIN in the customer portal and attach the
[three demo photos](../shared/data/sample-photos/). Check the estimate,
coverage and evidence in the adjuster queue. Stop for a human decision.
After an authorized decision, refresh the customer portal and compare both
statuses. Follow the [Java instructions](JAVA_LOCAL.md) for the scripted case
or use `./demo local walkthrough --implementation python` for the Python flow below.
Infrastructure choice changes how the services run and how to remove them.
It does not change who can approve a claim.

Start both portals using [local setup](LOCAL_SETUP.md). Use synthetic data only.

## How the four agents work together

In the default Python flow, all four agents use the same Mistral model, `mistral-small-latest` by default.
Each gets its own instructions and tools. ADK passes the claim ID and the
information gathered so far to the next agent.

| Agent | Job | What it produces |
| --- | --- | --- |
| 1. Intake | Ask the driver what happened, look up the policy and collect photos. | A claim ID, incident details and evidence |
| 2. Assessment | Check coverage and claim history, then price the damage. | Coverage findings, risk signals and a repair estimate |
| 3. Escalation | Apply the demo rules and decide whether an adjuster must review the claim. | Priority, a recommendation and a review record |
| 4. Reply | Explain the current status to the customer. | A customer-facing message that keeps internal notes private |

**Example from the AWS demo.** The repair estimate was $4,770–$6,625.
The upper end exceeded the $5,000 policy limit, so the claim went to an
adjuster. The adjuster approved $4,859. The application rejected a duplicate
approval. [Read the test results](../applications/python/docs/demo/claims-test.md).

## File and review the claim

Run `./demo local walkthrough` at the repository root with
both managed portals running. Restart older portals first. Keep the terminal
open while using Chrome. The command creates a fresh synthetic policy after
confirmation, prints sample messages and the photo directory, then checks
the actual ADK session for the four agents and three handoffs. Only the
adjuster submits the decision. Confirm the customer display after refreshing
the original chat. Ctrl+C exits the guide without deleting records or stopping
portals. Each new walkthrough uses a new policy and vehicle.

Verify both pages load. Show the user the [adjuster queue](http://127.0.0.1:8001)
and [customer chat](http://127.0.0.1:8002). Explain each step as it happens.

1. Let the walkthrough create a synthetic active collision policy with a
   $5,000 limit and $500 deductible. Use its new policy number throughout.
2. In customer chat report a pole collision, an undrivable vehicle and front
   suspension noise. Supply the policy number and VIN printed by the guide and attach the
   [three example photos](../shared/data/sample-photos/CLM-93776584/).
3. Follow one claim through intake (policy and evidence), assessment
   (coverage, history and estimate), escalation (priority and review) and
   reply (customer update). Explain the three handoffs. Distinguish observed
   events from expected behavior. Estimates and follow-up questions can vary.
4. Review the evidence and recommendation in the queue. Let the user make
   the human decision during a guided demo. The example approval is $4,859.
   No money moves. Refresh customer chat and confirm one recorded decision
   and removal from the pending queue. For authorized automated testing,
   check over-limit and duplicate rejection using the
   [test report](../applications/python/docs/demo/claims-test.md).
5. After capturing the result, stop only the processes started for this demo.
   Local chat is in memory. Stored claims persist across restarts.

## Generate local evidence

From the repository root, run `./demo report` after a guided walkthrough.
Use `./demo report --claim CLM-XXXXXXXX` with the actual local ID to select
a specific claim. The default selects the newest local customer session with
a claim ID. Keep the same `CLAIMS_DATA_DIR` as the walkthrough. Reports work
after shutdown without an API key, network connection or AWS login.
For an existing environment, install the locked reporting dependencies from
`applications/python/` with `uv sync --locked --all-packages --extra local-agent`.

The guide captures selected ADK event types and times when it verifies
the handoffs and photos. It records the user's display confirmation after
the final step. Finish these checkpoints before stopping the portals.
The reporter reads SQLite and writes standalone HTML and PDF files to
`applications/python/.local/reports/`. Inspect both before sharing. Only the
claim suffix appears. Names, VINs, raw prompts, photos, policy numbers,
credentials and tool payloads stay out of the reports. Result summaries
use saved claim facts. Runs without saved events show a record summary
and mark unavailable checks explicitly. Never invent missing events.

For a deployed demo follow the [AWS checks](AWS_DEPLOYMENT.md#cloud-validation-and-demonstration).
