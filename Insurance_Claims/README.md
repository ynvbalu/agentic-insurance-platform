# Multi-agent auto insurance claims

**Google ADK** coordinates four agents that share one claim record.
**LiteLLM** connects each agent to the **Mistral API** using
`mistral-small-latest` by default. Mistral interprets the conversation and
photos. Python tools look up policies, calculate estimates and save decisions.
The local workflow needs no Google API key.

[Cohort quick start and demo reports](docs/demo/README.md) · [Local setup](#local-setup) · [AWS deployment](#aws-deployment)

[View the $4,859 claim walkthrough (PDF)](docs/demo/Claims-Demo.pdf) for screenshots of the customer portal, adjuster review and agent timeline.

[Phase 6 implementation plan](docs/phase-6-implementation-plan.md) — planned setup, deployment and cleanup automation for Codex and Claude Code.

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

```mermaid
flowchart TD
    Driver[Customer] --> LB[HTTPS application load balancer]
    Reviewer[Adjuster] --> LB
    LB --> C[Customer portal on Fargate]
    LB --> A[Adjuster portal on Fargate]
    C -. Sign-in .-> Auth[Amazon Cognito]
    A -. Sign-in .-> Auth
    C -->|Signed invocation| R[Amazon Bedrock AgentCore Runtime]
    R --> W[Google ADK workflow]
    W -->|LiteLLM| M[Mistral API]
    R --> K[AWS Secrets Manager]
    C --> D[(DynamoDB)]
    A --> D
    W --> D
    C --> S[Amazon S3 photos]
    A --> S
    W --> S
```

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

From the repository root, use `./demo aws plan` for the offline preview and
`./demo aws deploy --account "$ACCOUNT"` only with explicit approval. Review the [AWS plan](docs/aws-deployment-plan.md)
and [deployment and cleanup guide](deploy/aws/README.md) before provisioning.

## Repository layout

The root is a **uv workspace**, not an application package. Members share a
lockfile and development environment, while the agent has its own deployment
dependencies.

| Path | Purpose |
| --- | --- |
| [`agent/`](agent/README.md) | ADK agents, Mistral adapter and Vertex deployment entry point |
| [`local_apps/`](local_apps/README.md) | Customer chat and adjuster queue |
| [`packages/claims_core/`](packages/claims_core/README.md) | Shared claims rules, records, and evidence storage |
| [`deploy/aws/`](deploy/aws/README.md) | AWS templates, preflight checks and teardown scripts |
| [`data/seed/`](data/README.md) | Example records; runtime writes go elsewhere |
| [`docs/`](docs/architecture.md) | Architecture, data, deployment, and claims policy |

## Local setup

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). Run commands from the
`Insurance_Claims/` folder.

```bash
uv sync --all-packages
cp .env.example .env
```

Set `MISTRAL_API_KEY` in the ignored `.env` file. Keep `AGENT_BACKEND=local`
and `CLAIMS_STORE=local`. The four Google ADK agents use only Mistral through
LiteLLM. The default is `MISTRAL_MODEL=mistral-small-latest`. Claim text and
photos go to Mistral for inference. Use demo data and restart the customer
portal after changing the configuration.

Initialize the local records from the checked-in examples:

```bash
uv run --package claims-core claims-data seed --source data/seed --apply --with-evidence
```

The local database lives at `.local/data/claims.sqlite3`; bundled example
photos are copied to its evidence directory. Seed data is never updated by
the application. See [data storage](docs/data.md) for backend configuration
and imports.

## Run

For ADK's development UI:

```bash
uv run --package insurance-claim-agent adk web agent
```

Open <http://localhost:8000> and select `insurance_claim_agent`.

For the two portals, use separate terminals:

```bash
uv run --package claims-local-apps --extra local-agent python -m uvicorn client_portal.app:app --port 8002 --reload
```

```bash
uv run --package claims-local-apps python -m uvicorn adjuster_portal.app:app --port 8001 --reload
```

Open <http://localhost:8002> for customer chat and <http://localhost:8001>
for the adjuster queue. Local chat sessions are held in memory; claim records
persist in the database. The portals have no login and are intended for localhost.

## Optional Vertex AI deployment

Follow the [Vertex deployment guide](docs/deployment.md), then set
`AGENT_BACKEND=vertex` and `AGENT_ENGINE_ID` in the local `.env`. Configure
the local portals and deployed agent to use the same Firestore database and
GCS evidence bucket. The portals continue running locally.

## Verify

```bash
uv run --all-packages pytest
uv run --all-packages ruff check .
uv run --all-packages ruff format --check .
```

## Workflow and rules

The workflow runs intake → assessment → escalation → customer reply. It
preserves this project's existing demo rules: low-priority claims may be
auto-approved, hard fraud signals may trigger auto-denial, and other claims
go to a human adjuster. A coverage denial recommendation still requires
human review.

See [architecture](docs/architecture.md), the [claims handling policy](docs/claims_handling_policy.md),
and the [ten-step process](docs/insurance_steps.md). These are demonstration
rules, not a validated insurance decision system.

The original [notebook](../ADK%20Tutorial/02_Insurance_Claims_Agent.ipynb) and `docs/reference/`
are historical snapshots; use the guides above for the current application.
