# Agentic Insurance Platform

A customer reports a collision, uploads photos and follows the claim through
review. An adjuster sees the evidence, checks the repair estimate and records
a decision. This demo uses **Google Agent Development Kit (ADK)** to coordinate
four agents, the **Mistral API** for text and image analysis, and **AWS** for
the cloud deployment.

Both runtimes use `mistral-medium-3-5` for text, photos and tools.
See the [shared settings and offline checks](docs/PHASE_8_PLAN.md#8131--align-the-claims-model).
Earlier AWS results below predate this change.

## Choose an application and deployment engine

**Deploy either Python or Java to AWS with either CloudFormation or Terraform.**
Choose the language for both portals and the four agents, then choose the tool
that creates and removes the AWS resources. All four combinations use ECS
Fargate for the portals and Amazon Bedrock AgentCore Runtime for the agents.

| Application | Infrastructure | Validation so far |
| --- | --- | --- |
| [Python](docs/LOCAL_SETUP.md) | CloudFormation | Earlier AWS demo completed through adjuster approval |
| [Python](docs/LOCAL_SETUP.md) | Terraform | [Live claim approved via portal APIs](docs/demo/python-terraform-acceptance.pdf). Cleanup required operator recovery |
| [Java](docs/JAVA_LOCAL.md) | CloudFormation | Earlier AWS demo completed through adjuster approval |
| [Java](docs/JAVA_LOCAL.md) | Terraform | Deployed on AWS. Both logins verified and a claim submitted using structured input |

The [Phase 7 acceptance plan](docs/PHASE_7_PLAN.md) tracks live verification of
the unified commands and scheduled cleanup. In the Java demo, free-form incident
details can fail intake validation. Use labeled fields, an ISO date and a 24-hour
time for the current walkthrough.

### Preview a deployment

[Prepare the shared command environment](docs/LOCAL_SETUP.md#offline-validation),
then run **one** command from the repository root. These previews require no AWS
credentials and create no resources.

```sh
./demo plan --implementation python --infra cloudformation
./demo plan --implementation python --infra terraform
./demo plan --implementation java --infra cloudformation
./demo plan --implementation java --infra terraform
```

Keep the same choices for preflight and deployment. Use the original run ID
for cleanup so the launcher selects the correct engine. See the
[architecture diagrams](docs/ARCHITECTURE.md), [deployment and cost guide](docs/AWS_DEPLOYMENT.md)
and [cleanup instructions](docs/AWS_CLEANUP.md).

**[Follow a $4,859 claim through Java (interactive HTML)](docs/demo/java-flow.html)**

Download the HTML file and open it in Chrome. Step through the four agents,
see how the adjuster makes the decision, and switch between local and AWS
views. Each step links to its Java source on GitHub.

For **Java 21 and Spring Boot**, use the [local walkthrough](docs/JAVA_LOCAL.md)
and [migration plan](docs/JAVA_MIGRATION.md). The offline demo uses scripted responses.
The earlier Java CloudFormation walkthrough with Mistral Medium reached manual approval and
customer confirmation. See the sanitized [HTML trace](docs/demo/claim-trace-CB20.html)
or [two-page PDF](docs/demo/claim-trace-CB20.pdf). Offline negative tests cover the Java portals. Live teardown needs verification for each new run.
The quick start below uses Python.

## Start with Codex or Claude Code

Open this checkout at the repository root and give either assistant this prompt.

> Set up this application locally, walk me through the demonstration, and then help me deploy it into my AWS account following the repository instructions.

Both assistants use the [same workflow and approval points](docs/AI_GUIDE.md).
Use synthetic data. A deployment request starts with a preview and a review of costs.

## Quick start

Use Git, Bash, Python 3.12 and [uv](https://docs.astral.sh/uv/) on macOS,
Linux or WSL. Keep a Mistral API key ready for the live demo. Run from the root.

```sh
./demo doctor
./demo local setup
```

When prompted, enter the key privately in `applications/python/.env` and repeat
setup. Setup checks the model with Mistral. Live claims send text and photos
to Mistral and use your quota. No AWS account is needed for local use.

```sh
./demo local start
./demo local status
./demo local walkthrough
./demo report
./demo local stop
```

| Goal | Guide |
| --- | --- |
| Configure the portals or run offline tests | [Local setup](docs/LOCAL_SETUP.md) |
| Follow one claim and save evidence | [Demo walkthrough](docs/DEMO_WALKTHROUGH.md) |
| Preview costs, deploy with approval and test | [AWS deployment](docs/AWS_DEPLOYMENT.md) |
| Destroy resources and verify deletion | [AWS cleanup](docs/AWS_CLEANUP.md) |
| Review privacy and scan before sharing | [Security](docs/SECURITY.md) |
| Recover an interrupted demo | [Troubleshooting](docs/TROUBLESHOOTING.md) |

[View the $4,859 claim walkthrough (PDF)](applications/python/docs/demo/Claims-Demo.pdf) for screenshots of the customer portal, adjuster review and agent timeline.

## AWS demo results

### Python with Terraform

On December 28, 2026, deployment to AWS Ohio took about **24 minutes**.
Both Cognito logins worked. The authenticated portal APIs handled a synthetic
collision policy and three photos. Four agents handed the claim to the adjuster
for review. An authorized automated test approved **$4,312.50** once after
checking coverage, the $5,000 policy limit and the repair prices. Both portals
and DynamoDB agreed on the result. No payment was made.

[Read the sanitized PDF](docs/demo/python-terraform-acceptance.pdf) ·
[Download the HTML trace](docs/demo/python-terraform-acceptance.html)

**Cleanup required operator recovery.** The worker reported empty Terraform
state twice, but AWS denied removal of the AgentCore runtime. Always compare
live inventory with the baseline. See the [Terraform recovery notes](infrastructure/terraform/README.md#live-testing-and-recovery).

### Python with CloudFormation

On December 25, 2026, the Python CloudFormation deployment from `main` took **39 minutes 14 seconds**
including interactive approvals. This single run excludes local preparation
and the claim walkthrough. An adjuster approved a synthetic **$4,859** claim
after four agents completed three handoffs and ten tool calls.

[Read the sanitized PDF](applications/python/docs/demo/aws-manual-claim-5F14.pdf) ·
[Download the HTML timeline](applications/python/docs/demo/aws-manual-claim-5F14.html) and open it locally ·
[Check Step 6.12 results and remaining work](applications/python/docs/phase-6-implementation-plan.md)

![Customer and adjuster portals on ECS Fargate, with the customer service invoking four ADK agents on AgentCore](applications/python/docs/assets/aws-claims-architecture.png)

[Open the scalable diagram](applications/python/docs/assets/aws-claims-architecture.svg) ·
[Explore the architecture](applications/python/docs/architecture.md)

**Trying this in your own AWS account?** Start locally, then
[preview your chosen combination](#preview-a-deployment). Follow the [deployment guide](docs/AWS_DEPLOYMENT.md) with your own
Mistral key, Docker Buildx for AMD64 and ARM64, Trivy and a temporary AWS CLI
session. Preflight checks Free Plan eligibility, credits, permissions and quotas
in `us-east-2`. Charges are possible. A second account has yet to be tested.

The four-hour timer starts workload cleanup. After every demo, follow the
[cleanup guide](docs/AWS_CLEANUP.md) to verify deletion and retire the
CloudFormation execution role or Terraform recovery resources. Track pending
KMS key deletions separately.

## How the four agents work together

See the [four agents and their handoffs](docs/DEMO_WALKTHROUGH.md#how-the-four-agents-work-together)
and the [implementation](applications/python/README.md#how-the-agents-communicate).

## Technology stack

| Layer | Technology |
| --- | --- |
| Agent workflow | Google ADK and Mistral in both implementations |
| Customer and adjuster portals | Python 3.12 with FastAPI and Uvicorn, or Java 21 with Spring Boot. Both serve the shared HTML, CSS and JavaScript |
| Local development | uv for Python, Maven for Java, SQLite and local photo storage |
| AWS compute | Amazon Bedrock AgentCore Runtime for the four agents and Amazon ECS on AWS Fargate for both portals |
| AWS identity and data | Amazon Cognito, DynamoDB, S3 and AWS Secrets Manager |
| Deployment and operations | Docker, Amazon ECR, AWS CloudFormation or Terraform, CloudWatch, EventBridge Scheduler and CodeBuild |

## Projects

| Project | Where to start |
| --- | --- |
| [applications/python](applications/python/) | Follow the [local setup](docs/LOCAL_SETUP.md) to seed the example database and launch the app. |
| [applications/java](applications/java/) | Follow the [Java walkthrough](docs/JAVA_LOCAL.md) to start Spring Boot and exercise the scripted claim. |
| [infrastructure](infrastructure/) | Explore the [CloudFormation](infrastructure/cloudformation/README.md) and [Terraform](infrastructure/terraform/README.md) deployment guides. |

Use the root commands above for the claims demo. See the [implementation
plan](applications/python/docs/phase-6-implementation-plan.md) for milestones.

For background on agents, tools and workflows, see the
[original ADK tutorial](https://github.com/The-Gen-Academy/Shipping-Agents/tree/main/ADK%20Tutorial).
The notebooks are optional for local setup and AWS deployment.
