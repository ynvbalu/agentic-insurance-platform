# Claims platform architecture

Choose one application and one deployment engine per run. The choice of
language determines what runs inside both portals and the agent runtime.
The engine determines who owns the infrastructure and recovers it after a
failure. Offline previews and tests do not establish live AWS acceptance.

## Local execution

```mermaid
flowchart LR
  U["Customer browser"] --> C["Customer portal · 8002"]
  C -->|Python| P["ADK inside FastAPI"]
  C -->|Java| J["Spring Boot runtime · 8080"]
  P --> D["Private local database and evidence"]
  J --> D
  H["Adjuster browser"] --> A["Adjuster portal · 8001"]
  A --> D
  C --> D
  P -. live inference .-> M["Mistral API"]
  J -. live inference .-> M
```

Both implementations read the same [browser assets](../shared/frontend/),
[pricing](../shared/data/seed/parts_pricing.json) and [sample photos](../shared/data/sample-photos/).
Their private local databases are separate. A scripted test uses synthetic
responses. Live inference sends text and photos outside the machine.

## One AWS demo

```mermaid
flowchart TB
  User["Customer"] -->|HTTPS| Customer
  Reviewer["Human adjuster"] -->|HTTPS| Adjuster
  subgraph AWS["One reviewed account and region"]
    Auth["Cognito · separate portal clients and groups"]
    subgraph ECS["ECS Fargate · shared AMD64 portal image"]
      Customer["Customer service"]
      Adjuster["Adjuster service"]
    end
    Customer <-->|Sign-in| Auth
    Adjuster <-->|Sign-in| Auth
    Customer -->|Signed invocation| Runtime["AgentCore · ARM64 · four ADK stages"]
    Runtime -->|Fetch model key| Secret["Secrets Manager"]
    Customer --> DB["DynamoDB · policies, sessions and claims"]
    Runtime --> DB
    Adjuster -->|Review and record decision| DB
    Customer -->|Upload| Evidence["S3 · evidence"]
    Runtime -->|Read| Evidence
    Adjuster -->|Review| Evidence
    Runtime -.-> Logs["CloudWatch"]
    ECS -.-> Logs
  end
  Runtime -->|Live model requests| Model["Mistral outside AWS"]
```

The browser uses the portal's authenticated APIs. The customer service invokes
AgentCore. The adjuster reads the saved claim independently and owns the final
decision. Refresh the customer history to observe that decision.

## What gets handed off

```mermaid
flowchart LR
  Intake["1 · Intake"] -->|Missing details| Ask["Request input"]
  Ask -->|Resume same claim| Intake
  Intake -->|Policy, incident and evidence| Assess["2 · Assessment"]
  Assess -->|Coverage, risk and estimate| Escalate["3 · Escalation"]
  Escalate -->|Priority and review status| Reply["4 · Reply"]
  Escalate --> Queue["Adjuster queue"]
  Queue --> Decision["Human decision"]
  Reply --> Receipt["Customer acknowledgement"]
```

ADK follows the graph in the [Python workflow](../applications/python/agent/insurance_claim_agent/agent.py)
or the [Java workflow](../applications/java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/ClaimsWorkflow.java).
A receipt acknowledges submission. Only the adjuster can finalize a claim.

## Deployment and recovery boundaries

```mermaid
flowchart TD
  Preview["Offline selection and preview"] --> Check["Authorized preflight and cost review"]
  Check --> Approval{"Explicit deployment approval?"}
  Approval -->|No| Stop["Stop"]
  Approval -->|Yes| Record["Private checkpoint and baseline inventory"]
  Record --> CF["CloudFormation stacks and executor"]
  Record --> TF["Terraform control root · private bootstrap state"]
  CF --> Clock["Verify four-hour schedule before workload"]
  TF --> Clock
  Clock --> Work["Provision with the selected engine"]
  Work --> Demo["ECR images, AgentCore, portals and authentication"]
  Demo -->|Demo ends| Lock["Serialize cleanup for this run"]
  Work -->|Failure| Lock
  Clock -->|Deadline| Worker["EventBridge Scheduler starts CodeBuild"]
  Worker --> Lock
  Lock --> Verify["Destroy twice and check inventory"]
  Verify -->|Mismatch or unknown| Recover["Preserve checkpoint and investigate"]
  Verify -->|Workload cleared| Retire["Operator retires remaining controls"]
  Retire --> Final["Compare again with baseline"]
```

The clock includes provisioning. A scheduled worker can run while the laptop
is off. A delivered schedule alone proves neither successful teardown nor
zero cost. Never switch engines or infer ownership from a resource name.

- **CloudFormation** uses stack ownership. Keep the independent execution
  role until the workload and cleanup results have been verified.
- **Terraform** uses a separate workload root, encrypted S3 state and native
  locking. Preserve the local control state for recovery. After workload
  verification, retire the dedicated state and audit buckets and schedule
  deletion of both demo KMS keys. This deletes audit history. During the
  seven-day deletion window, report the keys as pending and verify them again.

See the [deployment guide](AWS_DEPLOYMENT.md) and [recovery guide](AWS_CLEANUP.md).
Keep raw logs, credentials, identities, plans and checkpoints private.
