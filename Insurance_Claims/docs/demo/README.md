# Reproduce the claims demo

## Read the evidence offline

[View the $4,859 claim walkthrough (PDF)](Claims-Demo.pdf) for screenshots of the customer portal, adjuster review and agent timeline.

Download [the execution timeline](agent-execution.html) and open it in a browser.
It works by itself, without a login or AWS account. It shows 34 saved ADK events
for the manual claim ending in 5730, including the three agent handoffs.
The timeline ends at the customer reply. The adjuster later approved $4,859 once.

[The API test report](claims-test.md) covers a separate synthetic claim ending in
5CB3. It includes the over-limit and duplicate approval checks. Neither report
contains deployable code or live access credentials. Use synthetic data only.

## Reproduce the demonstration

Start with [local setup](../../../docs/LOCAL_SETUP.md), then use the
[walkthrough](../../../docs/DEMO_WALKTHROUGH.md) to create your own synthetic
claim. Model estimates may vary. Inspect the new HTML and PDF before sharing.

For a separately approved cloud run, follow [AWS deployment](../../../docs/AWS_DEPLOYMENT.md)
and [cleanup](../../../docs/AWS_CLEANUP.md). Use your own private credentials,
baseline and run ID. These historical reports do not verify your deployment
or teardown.
