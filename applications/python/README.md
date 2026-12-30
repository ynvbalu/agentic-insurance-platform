# Multi-agent auto insurance claims

**Google ADK** coordinates four agents that share one claim record.
**LiteLLM** connects each agent to the **Mistral API** using
`mistral-medium-3-5`, the same model as Java. Mistral interprets the conversation and
photos. Python tools look up policies, calculate estimates and save decisions.
The local workflow needs no Google API key.

[Cohort quick start and demo reports](docs/demo/README.md) · [Local setup](#local-setup) · [AWS deployment](#aws-deployment)

[View the $4,859 claim walkthrough (PDF)](docs/demo/Claims-Demo.pdf) for screenshots of the customer portal, adjuster review and agent timeline.

[Phase 6 implementation plan](docs/phase-6-implementation-plan.md) — setup, deployment and cleanup milestones for Codex and Claude Code.

## How the agents communicate

The [ADK workflow](agent/insurance_claim_agent/agent.py) runs the agents in
order. Intake can pause for a customer response. Each handoff sends the
previous agent's summary and the accumulated claim facts under the same claim ID.
The [model adapter](agent/insurance_claim_agent/model.py) selects Mistral for
all four roles. Each role has its own instructions and access to specific tools.

| Agent and source | Tools | Information passed on |
| --- | --- | --- |
| [Intake](agent/insurance_claim_agent/sub_agents/intake.py) | `start_claim_intake`, `identify_policy`, `record_damage_evidence` | Incident, policy, driver statement, VIN and photo references |
| [Assessment](agent/insurance_claim_agent/sub_agents/assessment.py) | `verify_coverage`, `check_claim_history`, `estimate_repair_cost` | Coverage, risk flags and repair cost range |
| [Escalation](agent/insurance_claim_agent/sub_agents/escalation.py) | `classify_claim_priority`, `recommend_decision`, `package_for_adjuster` | Priority, recommendation and review status |
| [Reply](agent/insurance_claim_agent/sub_agents/reply.py) | No external tools | A customer-facing status update |

For a claim awaiting review, the reply agent tells the customer that a decision
is pending. After the adjuster decides, refreshing the customer conversation
reads the saved decision. [Open the recorded agent timeline](docs/demo/agent-execution.html)
in a browser to follow the three handoffs offline.

## Architecture

Locally, two FastAPI portals run on Uvicorn. The customer portal runs the ADK
workflow in process. Both portals use SQLite and local photo files.

## AWS deployment

![AWS claims architecture from both portals through AgentCore and shared storage](docs/assets/aws-claims-architecture.png)

[Scalable diagram](docs/assets/aws-claims-architecture.svg) ·
[Architecture guide](docs/architecture.md) ·
[Step 6.12 results](docs/phase-6-implementation-plan.md)

The latest manual AWS claim ended in a $4,859 human approval.
Read the [PDF report](docs/demo/aws-manual-claim-5F14.pdf) or download
the [HTML timeline](docs/demo/aws-manual-claim-5F14.html) to open locally.

- **Compute.** Docker builds two images for Amazon ECR. Both ECS Fargate
  services share the AMD64 portal image. One ARM64 AgentCore runtime hosts
  all four agents. Only the customer service can invoke the runtime.
- **Authentication and secrets.** Cognito uses separate app clients and groups
  for customers and adjusters. The runtime reads the Mistral key from Secrets
  Manager. Use synthetic records only. Review the [privacy findings](docs/demo/claims-test.md)
  before considering real customer data.
- **Execution history.** CloudWatch contains service and runtime logs. For
  individual tool calls and handoffs, inspect the DynamoDB item with
  `collection=adk_sessions` and `id` equal to the session ID. The saved
  snapshot contains the ordered events.
- **Deployment and cleanup.** CloudFormation defines the stacks. EventBridge
  Scheduler starts a CodeBuild cleanup job after four hours for the demo.
  Verify deletion and remove the independent execution role separately.

Follow [AWS deployment](../../docs/AWS_DEPLOYMENT.md) and review
[cleanup and recovery](../../docs/AWS_CLEANUP.md) before provisioning.

## Repository layout

The root is a **uv workspace**, not an application package. Members share a
lockfile and development environment, while the agent has its own deployment
dependencies.

| Path | Purpose |
| --- | --- |
| [`agent/`](agent/README.md) | ADK agents, Mistral adapter and Vertex deployment entry point |
| [`local_apps/`](local_apps/README.md) | Customer chat and adjuster queue |
| [`packages/claims_core/`](packages/claims_core/README.md) | Shared claims rules, records, and evidence storage |
| [`deploy/aws/`](../../infrastructure/cloudformation/README.md) | AWS templates, preflight checks and teardown scripts |
| [`../../shared/data/seed/`](data/README.md) | Example records; runtime writes go elsewhere |
| [`docs/`](docs/architecture.md) | Architecture, data, deployment, and claims policy |

## Local setup

Start at the [repository root](../../README.md#quick-start). Follow
[local setup](../../docs/LOCAL_SETUP.md) and the
[guided claim](../../docs/DEMO_WALKTHROUGH.md). For implementation details see
[data storage](docs/data.md). The [Vertex deployment reference](docs/deployment.md)
is outside the Mistral and AWS workflow.

## Verify

Use [offline validation](../../docs/LOCAL_SETUP.md#offline-validation) and
review [security findings](../../docs/SECURITY.md) before sharing.

## Workflow and rules

The workflow runs intake → assessment → escalation → customer reply. It
preserves this project's existing demo rules: low-priority claims may be
auto-approved, hard fraud signals may trigger auto-denial, and other claims
go to a human adjuster. A coverage denial recommendation still requires
human review.

See [architecture](docs/architecture.md), the [claims handling policy](docs/claims_handling_policy.md),
and the [ten-step process](docs/insurance_steps.md). These are demonstration
rules, not a validated insurance decision system.

Use the guides above for the current application. For background, see the
[original claims notebook](https://github.com/The-Gen-Academy/Shipping-Agents/blob/main/ADK%20Tutorial/02_Insurance_Claims_Agent.ipynb)
and the historical material in `docs/reference/`.
