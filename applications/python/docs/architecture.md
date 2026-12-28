# Architecture

## Runtime

![AWS claims architecture showing portal authentication, agent execution, storage and cleanup](assets/aws-claims-architecture.png)

[Open the scalable diagram](assets/aws-claims-architecture.svg) ·
[Inspect a completed claim](demo/aws-manual-claim-5F14.pdf)

1. Cognito authenticates customers and adjusters. HTTPS routes each browser
   to its FastAPI portal on ECS Fargate.
2. The customer service sends a signed AWS SDK request to Bedrock AgentCore
   Runtime. Google ADK coordinates four agents in one runtime. LiteLLM calls
   the external Mistral API with the key retrieved from Secrets Manager.
3. Both portals and the workflow use DynamoDB for records and S3 for photos.
   The adjuster service reads pending claims and saves the human decision
   without invoking the agents.
4. EventBridge Scheduler starts CodeBuild cleanup after four hours. The
   operator verifies the inventory and removes the independent execution role.

For local development, `AGENT_BACKEND=local` runs the workflow inside the
customer portal. `CLAIMS_STORE=local` uses SQLite and local files. Mistral
still receives claim text and photos, so use synthetic data in both modes.

## Package boundaries

```mermaid
flowchart TD
    Agent[insurance-claim-agent] --> Core[claims-core]
    Apps[claims-local-apps] --> Core
    Apps -. local-agent extra .-> Agent
```

The root uv workspace coordinates one lockfile and local environment.
Each member declares its own dependencies. ECR holds two images for AWS.
Both portal services share the AMD64 image. AgentCore runs the ARM64 image.

## Claim flow

1. **Intake:** collect the incident, identify the policy, and attach evidence.
2. **Assessment:** check coverage, risk signals, and repair estimates. Confirmed
   lack of coverage skips risk and cost assessment.
3. **Escalation:** determine priority, recommend a decision, and persist either
   an automatic outcome or a pending adjuster handoff.
4. **Reply:** explain the executed outcome or tell the customer the claim is
   awaiting review.
5. **Human review:** the adjuster portal records the final decision for pending claims.

The ADK workflow controls ordering and waits across intake turns. Tools
adapt ADK session state to shared domain functions. Deterministic rules
live in `claims-core`; image interpretation and exclusion assessment also
use model judgment, as specified in the [claims policy](claims_handling_policy.md).

## State

Local ADK sessions live in memory. Save the report before stopping the
portals. On AWS, the DynamoDB `adk_sessions` snapshot preserves ordered
tool calls and handoffs. Use CloudWatch for service logs and the decision
record to verify the human outcome. Save sanitized evidence before teardown.

See [AWS deployment](../../../docs/AWS_DEPLOYMENT.md) and
[cleanup verification](../../../docs/AWS_CLEANUP.md).
