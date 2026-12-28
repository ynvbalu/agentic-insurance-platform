# AWS deployment plan for the insurance claims demo

**Status** — Prepared on `feature/aws-agentcore-deployment` from `main` at `b9aa930`.
Steps 1–3 and the manual rehearsal through 4.5 are complete. The first
scheduled cleanup required manual recovery. The [revised rehearsal](../../../infrastructure/cloudformation/README.md)
is being tested offline. Live repetition and Step 5 require separate approval.

**Goal** — Open two authenticated HTTPS portals in Chrome, file Taylor Demo's claim,
follow the four agents, approve $4,859 once, show the customer the decision, then
remove every resource created for the demo. Use synthetic data only.

## 1. Fixed scope

- Use one AWS project on the **Free Plan** in Ohio (`us-east-2`). Stay on that plan.
  Stop if the plan, credits, permissions, networking or cleanup requirements fail.
  Report the blocker before changing the design or region.
- Keep both FastAPI applications, Google ADK, the existing claims rules and
  Mistral through LiteLLM. Keep the local SQLite and filesystem path working.
- Use ECS Fargate for the two portals and one serverless AgentCore Runtime for the
  four agents. No Lambda, API Gateway, EC2 instances, NAT gateway, custom domain,
  GCP deployment, Google model key or model fallback.
- Keep the demo disposable. No real policyholders, production data or historical
  claim imports. The agent sends synthetic claim text and images to Mistral
  for inference. Mistral usage has its own limits outside AWS.
- Avoid unrelated refactors, a logging overhaul and changes to claim decisions.
  Record any agreed scope change here before implementation.

## 2. How a claim moves through AWS

```mermaid
flowchart TD
    C[Customer in Chrome] -->|HTTPS| LB[Application Load Balancer]
    A[Adjuster in Chrome] -->|HTTPS| LB
    LB -->|Customer hostname| CP[FastAPI customer portal on Fargate]
    LB -->|Adjuster hostname| AP[FastAPI adjuster portal on Fargate]
    CP -. Sign-in .-> ID[Cognito]
    AP -. Sign-in .-> ID
    CP -->|Signed call with session ID and photo references| RT
    subgraph RT[One AgentCore Runtime running Google ADK]
        I[Intake] --> AS[Assessment] --> E[Escalation] --> R[Reply]
    end
    RT -->|Inference| M[Mistral API]
    RT --> SM[Secrets Manager]
    CP --> DB[(DynamoDB)]
    AP --> DB
    RT --> DB
    CP --> S3[Private S3 evidence]
    AP --> S3
    RT --> S3
```

The customer portal starts or resumes a conversation. Intake can pause for more
information. Once intake finishes, ADK passes the previous result and the recorded
claim facts to each next stage. The adjuster reads the stored review package and
writes a decision directly through the existing claims rules. The customer portal
reads that decision on refresh without another model call.

| Service | Proposed configuration and purpose |
| --- | --- |
| ECS Express Mode on Fargate | Two services using the same portal image with different `PORTAL` values. Start with one task each, 0.5 vCPU and 2 GiB per task. Limit steady-state scaling to one each. Allow capacity for deployment replacements. |
| VPC, security groups, Application Load Balancer and AWS Certificate Manager | Use two suitable public subnets in different availability zones. Share the demo load balancer where supported. Accept HTTPS through the load balancer only. Allow task ingress only from the load balancer security group. Verify outbound access without NAT. |
| Cognito | Invite-only demo users, separate customer and adjuster roles. Enforce roles and claim ownership on the server for every protected route, including photos. |
| Bedrock AgentCore Runtime | Host the existing ADK workflow once. Only the customer backend invokes it. Use Mistral for all inference. |
| DynamoDB and S3 | Store policies, durable session state, claims, queue and decisions in DynamoDB. Store photos privately in S3. Pass object references between components. |
| Secrets Manager and IAM | Only the runtime can read the demo copy of the Mistral key. Separate portal, runtime, deployment and cleanup permissions. |
| ECR and CloudWatch | Store versioned portal and agent images. Retain brief, redacted health and stage events keyed by claim ID for the demo. |
| CloudFormation, EventBridge Scheduler and CodeBuild | Manage resources in stacks. Schedule independent cleanup 30 minutes after a rehearsal starts or four hours after a demo starts, even if the laptop disconnects. |

[Express Mode](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-work.html)
provides generated endpoints like `https://<service-id>.ecs.us-east-2.on.aws`.
Print both actual URLs after deployment. Keep protected routes closed until
Cognito callback URLs, sign-in and access checks pass.

## 3. Implementation order and acceptance checks

Work from `applications/python/`. Complete each step before starting the next.
Steps 1–3 are local preparation and read-only checks. Do not start step 4
until the user approves the cloud testing and deployment window.

### Step 1 — Establish the baseline and check the account

**Read-only checks completed 23 December 2026** at `655739c`. All 56 offline
tests passed with 25 warnings. The AWS role simulation allowed 76 checked
actions. Live creation and cleanup remain untested until step 4. Refresh the
inventory, account balance, quotas and Mistral key expiry before cloud tests.
Keep account-specific results in the ignored `.local/aws-step1/` directory.

- [x] Run the existing offline suite with `.venv/bin/python -m pytest -q`.
      Record the commit and results. Keep `.env`, credentials, local claims and
      personal data out of Git, Docker build contexts and logs.
- [x] Verify the intended AWS identity with temporary credentials, active Free Plan,
      credits, expiry and region. Earlier checks showed $100 remaining and 12
      On-Demand vCPUs with zero used. Recheck before each run. The two tasks
      request 1 vCPU total. Quota measures capacity, not free usage.
- [x] Confirm service permissions for creation **and deletion**, including Express
      Mode roles, AgentCore, ECR, Cognito, Scheduler and CodeBuild. Check subnets,
      routes, available IPs and load balancer quotas. Inventory pre-existing
      resources so cleanup can distinguish them from demo resources.
- [x] Estimate three hours of compute, load balancing, public IPv4, storage, logs,
      builds and agent usage. Confirm headroom in AWS credits and Mistral quota.
      No paid upgrade. Stop on insufficient or unverifiable coverage.

### Step 2 — Build and test teardown first

**Offline verification on 23 December 2026** — 32 cleanup tests and 56 existing
tests passed. Both CloudFormation templates and the rendered cleanup stack
passed local linting for Ohio. Live rollback, role permissions and independent
verification after scheduled cleanup must still pass step 4.

- [x] Implement the four rehearsal commands in section 4. Give every run a unique ID and
      expiry. Track stack IDs, tags and exact resource identifiers, including
      resources generated by AWS. Store a recoverable inventory in the cleanup stack and a local copy under the ignored `.local/` directory.
- [x] Define a separate cleanup stack and workload stacks. Arm the timer before
      provisioning the workload. Keep rollback enabled. Limit cleanup permissions
      to this project's demo resources. Block overlapping deployments.
- [x] Test cleanup locally with simulated partial creation, failed deletion,
      empty state and repeat execution. Validate templates locally. Require change set review
      before applying each stack in AWS. Never execute the old EC2 draft scripts.

### Step 3 — Adapt the application and test locally

**Local verification** — 106 tests passed, including 18 AWS application checks.
The local container tests exercised both portal modes on Linux AMD64 and the
AgentCore image on Linux ARM64. See the [reproduction steps and settings](../../../infrastructure/cloudformation/README.md#step-3-local-application-checks).

The multi-turn test ran the four ADK agents and claims tools with scripted
Mistral responses, simulated storage, synthetic identity tokens and an in-process
HTTP transport. It restarted between uploads, recovered a lost response, checked
all three photos, rejected $5,001, approved $4,859 once and refreshed the decision.
Separate tests verified recovery from throttling, isolation of customer sessions,
SDK signing before transmission, and health checks during a blocked model response.
Live IAM, Cognito sign-in, load balancer timeouts, model responses and cleanup
remain subject to the Step 4 and Step 5 checks below.

| Change | Acceptance check |
| --- | --- |
| Add `AGENT_BACKEND=agentcore` to [runner_service.py](../local_apps/client_portal/runner_service.py). Wrap [root_agent](../agent/insurance_claim_agent/agent.py) in the [AgentCore HTTP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-http-protocol-contract.html). | Health and invocation endpoints work. A multi-turn claim survives a restart. Retries after a timeout or rate limit cannot create a second claim. |
| Add DynamoDB to [storage.py](../packages/claims_core/src/claims_core/storage.py) and S3 to [evidence.py](../packages/claims_core/src/claims_core/evidence.py). | Preserve queries, merges and [atomic decisions](../packages/claims_core/src/claims_core/decisions.py). Keep ADK state separate from the visible transcript. Restore photo references without storing image bytes in DynamoDB. |
| Protect both portals and add a customer decision refresh to the [customer routes](../local_apps/client_portal/routers.py). | Anonymous users cannot read claims. Customers cannot access the adjuster API or another user's claim. Refresh shows the recorded outcome after review. |
| Adapt the [Docker build](../Dockerfile) and create a runtime image matching the selected AgentCore architecture. | Test both portal modes, image startup, health checks, all three photos and a slow Mistral response. Fail closed on missing AWS settings. Re-run existing tests and new adapter tests. |

### Step 4 — Prove rollback in AWS before the full demo

Use the [staged rehearsal commands](../../../infrastructure/cloudformation/README.md).
Each rehearsal has one **30-minute** deadline measured from deployment start.
Both DynamoDB tables use default encryption with AWS-owned keys.

- [x] 4.1 Validate the templates and run the offline checks.
- [x] 4.2 Check account identity, Free Plan, credits, inventory, permissions and
      capacity with read-only calls. Refresh these checks before live changes.
- [x] 4.3 Verify the six cleanup resources and timer.
- [x] 4.4 Create and verify the four test resources.
- [x] 4.5 Run manual cleanup twice and check the baseline.
- [x] 4.6.1 Separate final deletion from the build role.
- [x] 4.6.2 Remove the presigned request and session lifetime requirement.
- [x] 4.6.3 Add an independent CloudFormation role in its own stack.
- [x] 4.6.4 Test the 30-minute timer and both removal stages offline.
- [ ] 4.6.5 Recheck credits, account inventory, quotas and permissions.
- [ ] 4.6.6 After approval, deploy the role, six cleanup and four test resources.
- [ ] 4.6.7 Let Scheduler start the build without a local client.
- [ ] 4.6.8 Verify ten automated deletions before removing the temporary role.
- [ ] 4.6.9 Check the baseline and remaining credits. Stop before Step 5.

### Step 5 — Deploy the full application

- [ ] Refresh the Step 1 cost estimate for **four hours**, check credit coverage
      and Mistral quota, and allow for cleanup time. Use `--demo` to preview
      the deadline. The four hours include setup and review time.
- [ ] Arm the four-hour timer. Provision the demo repositories, roles, storage,
      secret and authentication. Seed only synthetic records and pricing data.
      Supply the key securely outside templates, build arguments and command output.
- [ ] Push versioned images to ECR. Deploy AgentCore and test a signed multi-turn
      conversation with a photo. Confirm Mistral is the sole provider.
- [ ] Start both Fargate services, configure the generated HTTPS callbacks and
      verify role isolation. Test upload limits, timeout handling and restart
      recovery. Print the URLs, run ID, expiry and manual cleanup command.
- [ ] On any failure, stop provisioning, collect redacted diagnostics, invoke
      cleanup and verify the result. Never leave the workload running to debug it.

## 4. Operating the demo and recovering from failure

The [rehearsal guide](../../../infrastructure/cloudformation/README.md) documents arguments and recovery.
Previews without an account are offline. The live deployment and cleanup commands
are for the separately approved Step 4 rehearsal. Step 5 will add the actual
portal and agent resources, health checks and URL output.

| Command from `applications/python/` | Current behavior |
| --- | --- |
| `./deploy/aws/preflight.sh` | Render locally. With an explicit account, check live readiness without creating resources. |
| `./deploy/aws/deploy.sh` | Preview locally. Use `--cleanup-only` for 4.3, `--resume-run` for 4.4 and `--demo` for the four-hour preview. Live rehearsals require an explicit account, an apply flag and interactive approvals. |
| `./deploy/aws/verify.sh` | With account and run ID, verify both rehearsal stacks, identities, inventory and timer. Add `--cleanup-only` for 4.3 alone. |
| `./deploy/aws/destroy.sh` | With account, run ID and confirmation, remove the rehearsal and verify cleanup. |
| `./deploy/aws/verify.sh --destroyed` | With account and run ID, check independently for leftovers and changes to the baseline. |

Manual and scheduled cleanup must use the same removal logic.

1. Verify account, region and ownership. Stop new work, wait for in-flight stack
   operations or roll them back, and stop the portals and runtime.
2. Empty only demo buckets, including versions, delete markers and incomplete
   uploads. Remove demo images, tables, credentials, users and workload stacks.
3. Check for generated target groups, load balancers, listeners, certificates,
   public IPs, network interfaces, security groups, log groups and roles. Never
   delete shared or unverified resources. Report ambiguous ownership.
4. Remove the cleanup stack, verify its deletion, then remove the execution role. Verify independently
   after the build exits. Keep a local redacted report. Retry transient failures.
   Return a failure with exact remaining IDs and recovery steps if anything is
   blocked or cannot be verified. Re-run after fixing the blocker.
5. Check billing again after usage data updates. Cleanup prevents future use of
   deleted resources. It cannot reverse prior usage. Keep the Git repository,
   local database, original Mistral key, AWS account and existing network intact.

AWS documents [S3 deletion requirements](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-attribute-deletionpolicy.html)
and [Express Mode resources that can remain](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-delete-task.html).
Stack deletion alone is insufficient evidence of cleanup.

## 5. Live demonstration and sign-off

Use two Chrome profiles to keep the roles separate. Follow the synthetic case
in [live_claim.py](../tests/live_claim.py). That script forces local mode, so
use the deployed URLs and a separate authenticated smoke test for AWS.

| Step | Demonstration | Pass condition |
| --- | --- | --- |
| 1 | Adjuster creates Taylor Demo's active collision policy with a $5,000 limit and $500 deductible. | Record its policy number. |
| 2 | Customer reports a collision with a pole, an undrivable vehicle and front suspension noise. Attach the [three example photos](../../../shared/data/sample-photos/CLM-93776584/). | One claim ID connects the conversation and all three photos. |
| 3 | Trace intake, assessment, escalation and reply by claim ID. | Three handoffs preserve the claim ID and carry the new evidence, coverage, risk, estimate and priority as each becomes available. The sample reaches pending review. |
| 4 | Adjuster reviews the photos and recommendation, then tries $5,001. | The API rejects the over-limit approval and the claim remains pending. |
| 5 | Approve $4,859, then repeat the same approval. | The first succeeds. The duplicate returns HTTP 409. One decision exists in history and the queue entry is gone. |
| 6 | Refresh the customer portal. | It shows the approved amount from the recorded human decision. The live model estimate can vary. |
| 7 | Destroy the demo, verify absence and run the check again. | No demo-owned resources remain. Pre-existing resources are intact. Record any unresolved issues before sign-off. |

**Completion** — Capture the test results, redacted claim ID, decision count,
cleanup report and later billing check. A successful deployment alone does not
complete the demo. If any check fails, record the failure and clean up.

[Free Plan terms](https://aws.amazon.com/free/free-tier-faqs/) ·
[Supported services](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html) ·
[AgentCore regions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html)
