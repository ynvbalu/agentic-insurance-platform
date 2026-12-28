# Deploy the claims demo on AWS

Run commands from the repository root. Start with the [local environment](LOCAL_SETUP.md#offline-validation).
For live use prepare Docker Buildx with Linux AMD64 and ARM64 support, Trivy,
a temporary AWS CLI profile, the Mistral key and an eligible AWS Free Plan.
Review [security](SECURITY.md) and [cleanup](AWS_CLEANUP.md) first.

## AWS approval and deployment sequence

**Preview only.** From the root, use `./demo aws plan`. It estimates the
cost, renders templates and calculates a hypothetical four-hour deadline
offline. See the [AWS operator guide](../applications/python/deploy/aws/README.md).

**Authorized read-only checks.** Use the user's temporary AWS session.
Keep `ACCOUNT` as the privately verified expected account number and `RUN`
as the exact run ID from the matching inventory. Check the caller and
`us-east-2` region. From the repository root, run
`./demo aws preflight --account "$ACCOUNT"` with the selected temporary
profile. Add `--mistral-tpm "$TPM" --mistral-rps "$RPS"` only for current
limits confirmed by the operator in Studio. Unverified rate limits trigger a warning.
Both implementations require a successful authenticated Mistral catalog read.
For Java, unavailable Small or Medium capabilities warn during infrastructure
deployment. Verify live model responses before testing a claim. Python still
requires the configured model capabilities.
Use the [preflight guide](../applications/python/deploy/aws/README.md#read-only-account-validation)
to investigate failures. Never proceed on a nonzero exit or replace the private
baseline to bypass a discrepancy.

**Approval boundary.** Present the proposed resources, cost estimate,
credit limits, timing, teardown scope and remaining manual steps. Credits
do not guarantee zero charges. Obtain explicit approval for the intended
scope before provisioning. A local test, preflight or preview grants no
permission to create resources. Keep the 30-minute rehearsal separate
from the four-hour demo. Confirm there is a reviewed path to complete and
clean up the requested stages before starting.

**Approved demo only.** From a clean reviewed checkout, run
`./demo aws deploy --account "$ACCOUNT"` in an interactive terminal.
Check Trivy and Docker Buildx first. The operator enters private passwords
and confirms the revision, cleanup run and individual change sets. Do not
arm separate cleanup controls before this command. It verifies the original
inventory, creates and checks the timer, provisions the foundation, loads
Mistral and synthetic data, scans and publishes images, verifies AgentCore
with a synthetic photo, deploys both portals, binds Cognito callbacks and
checks protected endpoints. Keep the run ID and deadline for cleanup.
Only share URLs once the checks succeed. A successful deployment does not
establish that a complete authenticated claim has passed.

On failure, use [recovery and teardown](TROUBLESHOOTING.md) for the same
run. Report outstanding resources and the cleanup deadline.

## Cloud validation and demonstration

See the [Step 6.9 guide](../applications/python/deploy/aws/README.md#step-69--check-and-demonstrate-a-deployed-run).
Use only `--dry-run` for offline previews of `./demo aws status`,
`./demo aws walkthrough` and `./demo aws test`. For approved live checks use
`--account "$ACCOUNT" --run-id "$RUN"` and start with status. Check remaining
time and credits. The walkthrough uses Chrome and requires a human decision.
The API test needs explicit authorization for a fresh synthetic claim, one
$4,859 approval and rejection checks. It uses separate Cognito sessions.
Never claim the automated test verified a screen. Run
`./demo report --aws-run "$RUN" --mode browser` or `--mode api` for the latest
successful observation in that mode. Do not present earlier evidence as a
new result. Verify the deadline and follow the approved cleanup scope.


Use the [log and evidence guide](../applications/python/deploy/aws/README.md#reports-and-execution-logs)
for ECS, AgentCore, CodeBuild and DynamoDB. Finish with [cleanup](AWS_CLEANUP.md).
