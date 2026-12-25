# Agentic Insurance Platform

A customer reports a collision, uploads photos and follows the claim through
review. An adjuster sees the evidence, checks the repair estimate and records
a decision. This demo uses **Google Agent Development Kit (ADK)** to coordinate
four agents, the **Mistral API** for text and image analysis, and **AWS** for
the cloud deployment.

[Run locally](Insurance_Claims/README.md#local-setup) · [Explore the AWS architecture](Insurance_Claims/README.md#aws-deployment) · [View the demo reports](Insurance_Claims/docs/demo/README.md)

[View the $4,859 claim walkthrough (PDF)](Insurance_Claims/docs/demo/Claims-Demo.pdf) for screenshots of the customer portal, adjuster review and agent timeline.

[Phase 6 implementation plan](Insurance_Claims/docs/phase-6-implementation-plan.md) — planned setup, deployment and cleanup automation for Codex and Claude Code.

## How the four agents work together

All four agents use the same Mistral model, `mistral-small-latest` by default.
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
approval. [Read the test results](Insurance_Claims/docs/demo/claims-test.md).

## Technology stack

| Layer | Technology |
| --- | --- |
| Agent workflow | Google ADK, Python 3.12 and LiteLLM for Mistral API calls |
| Customer and adjuster portals | FastAPI, Uvicorn, HTML, CSS and JavaScript |
| Local development | uv, SQLite and local photo storage |
| AWS compute | Amazon Bedrock AgentCore Runtime for the four agents and Amazon ECS on AWS Fargate for both portals |
| AWS identity and data | Amazon Cognito, DynamoDB, S3 and AWS Secrets Manager |
| Deployment and operations | Docker, Amazon ECR, AWS CloudFormation, CloudWatch, EventBridge Scheduler and CodeBuild |

**Start with synthetic data.** The local demo needs a Mistral API key for live
inference. It sends claim text and photos to Mistral. The offline tests and AWS
preview run without cloud credentials. Run `./demo aws plan` from the repository
root. [Live AWS deployment](Insurance_Claims/deploy/aws/README.md) requires
interactive approval and can incur charges.

## Projects

| Project | Where to start |
| --- | --- |
| [ADK Tutorial](ADK%20Tutorial/) | Run [ADK fundamentals](ADK%20Tutorial/01_ADK_Fundamentals.ipynb) followed by [the claims workflow](ADK%20Tutorial/02_Insurance_Claims_Agent.ipynb). |
| [Insurance_Claims](Insurance_Claims/) | Follow the [local setup](Insurance_Claims/README.md#local-setup) to seed the example database and launch the app. |

Run each project's commands from its own folder. Each has a separate `uv.lock`
and `.env.example`. Copy the template to `.env` in that folder and add your
own credentials locally. The claims, policies, and photos are demonstration data.

Before committing changes, clear notebook outputs and check the staged files
for credentials or private records. Keep real customer data out of the sample folders.
