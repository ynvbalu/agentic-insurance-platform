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

## Run locally with your own Mistral account

Start with a fresh checkout of the branch containing this guide. Install Python
3.12 and [uv](https://docs.astral.sh/uv/). Run these commands in
`Insurance_Claims/` on macOS or Linux. Dependency installation needs internet
access. The tests and AWS preview require no cloud credentials.

```bash
uv sync --locked --all-packages --extra local-agent
AWS_EC2_METADATA_DISABLED=true LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python -m pytest -q
./deploy/aws/deploy.sh --demo
```

For the live local test, copy the example only if you have no local configuration.

```bash
test -f .env || cp .env.example .env
```

Edit the ignored `.env` file locally. Set your own `MISTRAL_API_KEY`, keep
`AGENT_BACKEND=local` and `CLAIMS_STORE=local`, and use a model with vision
and tool calling. The live test sends synthetic text and photos to Mistral and
uses your quota. Run it from a clean shell without cloud deployment settings.

```bash
.venv/bin/python tests/live_claim.py
```

The script uses temporary local data. It checks the four agents and one
$4,859 decision. The model can request clarification or produce a different
estimate. For interactive use, follow the [local setup and portal commands](../../README.md#local-setup)
and the [demo checklist](../aws-deployment-plan.md). Keep local portals on localhost.

## Deploying to a separate AWS account

The checked-in AWS CLI previews the application and supports the cleanup
rehearsal and timed controls. It does **not** yet deploy the whole application.
Do not arm controls just to try the preview. The live run used separate
operator commands for the foundation, private secrets, pricing seed, image
publishing, AgentCore, Fargate, callback binding and authenticated tests.

Before a cloud run, review the [AWS guide](../../deploy/aws/README.md).
The current guard requires an eligible active AWS Free Plan with credit
headroom, temporary credentials, Ohio region permissions, sufficient quotas
and two public subnets in separate zones. Buildx must support Linux AMD64
and ARM64. Check your own billing and Mistral limits. Costs and service
availability vary. Use a dedicated demo account and your own secrets.

Never reuse another person's inventory, credentials or run IDs. Record the
new run's resource IDs for cleanup. Verify deletion against the original
baseline and separately remove the independent executor after verification.
The reports do not certify full teardown or production readiness.
