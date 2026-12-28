# Phase 6 — Self-contained AI-assisted deployment

**Step 6.12 is partially complete.** Codex passed local acceptance. After the
private merge, AWS deployment and a manual claim passed. Automated cloud
testing and cleanup verification remain open. Claude Code validation is optional
and deferred.
Use the [current quick start](../../../README.md#quick-start) and
[shared workflow](../../../docs/AI_GUIDE.md) for executable instructions.

## Starting point after Phase 5

| Capability | Status |
| --- | --- |
| Cleanup automation | ✅ Implemented |
| Complete one-command AWS deployment | ⚠️ Pending |
| Automated Cognito configuration | ⚠️ Needs packaging |
| Automated cloud claims testing | ⚠️ Needs packaging |
| Automatic HTML report generation | ⚠️ Pending |
| Codex-specific instructions (`AGENTS.md`) | ⚠️ Pending |
| Claude Code instructions (`CLAUDE.md`) | ⚠️ Pending |

The [Phase 5 deployment plan](aws-deployment-plan.md) describes the original
deployment. The existing scripts support an offline preview, rehearsal,
scheduled cleanup controls, manual teardown and verification. The live demo
also used separate operator commands. Step 6.6 addresses the manual recovery
needed during teardown. The existing [HTML timeline](demo/agent-execution.html)
and [PDF walkthrough](demo/Claims-Demo.pdf) are examples of the intended reports.

## Goal and scope

After a fresh clone, a user should be able to open Codex or Claude Code and ask:

> Set up this application locally, walk me through the demonstration, and then help me deploy it into my AWS account following the repository instructions.

The repository must supply the instructions, scripts, sample data and recovery
procedures. Neither assistant should need chat history, another user's files,
credentials or cloud resources. The user supplies credentials privately,
authenticates and approves provisioning. A request for a plan or preview alone
must leave AWS unchanged.

Both assistants follow the same sequence. Check prerequisites, configure
Mistral, start both local portals and demonstrate one claim. Validate the
user's AWS account, preview resources and costs, obtain approval, deploy,
test the same workflow, generate sanitized reports, destroy the demo and
verify the result against the original inventory.

### Architecture to retain

| Area | Existing technology |
| --- | --- |
| Environment | Python 3.12, uv and Docker |
| Agents | Google ADK, with intake, assessment, escalation and reply agents |
| Model | Mistral AI only, through LiteLLM for text, images and tool calls |
| Portals | FastAPI customer and adjuster applications |
| AWS compute | One ARM64 Bedrock AgentCore runtime for all four agents and two ECS Fargate services sharing an AMD64 portal image |
| Storage and images | DynamoDB claims and sessions, S3 evidence and Amazon ECR images |
| Authentication and secrets | Amazon Cognito and AWS Secrets Manager |
| Infrastructure and operations | CloudFormation, CloudWatch, EventBridge Scheduler and CodeBuild |

## Implementation sequence

Complete and validate each step in order. Keep implementation and offline
validation separate from approved live AWS testing. Paths for new files are
relative to the repository root unless otherwise specified.

### Step 6.1 — Give both assistants the same instructions

- Add `AGENTS.md` for Codex and `CLAUDE.md` for Claude Code. Both point to
  `docs/AI_GUIDE.md` for the shared workflow and `docs/TROUBLESHOOTING.md` for
  known failures and recovery.
- Explain the architecture, Mistral-only configuration, privacy boundaries,
  deployment sequence and explicit AWS approval point.
- Check existing local and cloud run status before acting. Explain how to
  resume interrupted work, protect credentials and verify teardown.

**Pass when** both entry points direct a new assistant to the same commands,
approval boundaries and recovery instructions without prior conversation.

### Step 6.2 — Check prerequisites

Plan a repository-root command, `./demo doctor`, that identifies missing
tools, explains their purpose and offers installation with permission.
Support macOS and Linux initially, with Windows through WSL.

| Requirement | Local demonstration | AWS deployment |
| --- | --- | --- |
| Git, Python 3.12 and uv | Required | Required |
| User's Mistral API key | Required for live inference | Required |
| Docker and Docker Buildx | Optional | Required |
| AWS CLI and temporary authentication | Optional | Required |

**Pass when** missing tools produce actionable guidance, no secrets appear in
output and a local user can proceed without AWS credentials or Docker.

### Step 6.3 — Automate local setup and lifecycle

1. Use `./demo local setup` to create the Python environment and install locked
   dependencies. Create the ignored `applications/python/.env` from the example
   only if absent. Preserve existing configuration.
2. Guide the user to enter their Mistral key privately. Validate connectivity,
   select the local agent and store, and initialize synthetic insurance data.
   Explain that live inference sends synthetic text and photos to Mistral
   and uses the user's quota.
3. Use `./demo local start` to start both portals on localhost, check their
   health and print both URLs.
4. Use `./demo local status` to inspect the processes and `./demo local stop`
   to stop the demo.

**Pass when** setup works on a fresh checkout, a repeat preserves the user's
configuration, and both portals start and stop without AWS or Google Cloud.

### Step 6.4 — Guide a local claim from intake to decision

Provide `./demo local walkthrough` with synthetic policy details, photographs,
sample prompts and expected outcomes. Guide the user through each action.

1. Create a synthetic insurance policy.
2. Open the customer portal.
3. Report a vehicle accident.
4. Upload damage photographs.
5. Observe intake collecting the incident, policy and evidence.
6. Observe assessment checking coverage, history and repair costs.
7. Observe escalation assigning priority and recommending review.
8. Observe the reply agent explaining the next step to the customer.
9. Open the adjuster portal.
10. Review the evidence, policy and recommendation.
11. Have the adjuster approve the sample **$4,859** amount.
12. Confirm the customer sees the approved decision.

**Pass when** the user can follow one claim across all four agents, three
handoffs and both portals. Explain that Mistral may ask different questions or
produce a different estimate. The sample amount is a human decision and no
money moves.

### Step 6.5 — Generate evidence from the current run

Use `./demo report` to generate a sanitized HTML timeline and PDF walkthrough.
Include ordered agent events, handoffs, tool calls and results, assessment
summary, human decision and end-to-end test outcomes. Link evidence to the
correct claim and distinguish agent responses from subsequent human actions.

**Pass when** reports can be opened offline and match the current run.
Exclude credentials, AWS account identifiers, authentication tokens and
private customer information. Use the existing reports as examples only.

### Step 6.6 — Fix cleanup and recovery before another deployment

Build on the existing teardown scripts. Keep the original pre-deployment
inventory and run identity throughout retries. Preserve the 30-minute cleanup
rehearsal and four-hour demo timer.

| Observed issue | Planned fix |
| --- | --- |
| Temporary credentials expired during long operations | Refresh supported temporary sessions. If a new login is necessary, prompt the user and resume from the saved checkpoint after verifying identity. |
| Four portal task revisions remained active | Verify ownership against the baseline, run ID, image and IAM roles. Deregister only the demo revisions, then delete them. |
| ECS deletion outlasted the script's wait limit | Track pending deletions asynchronously, expose progress and resume safely without declaring success early. |
| Tagging results included deleted resources | Verify exact IDs with EC2, ECS and Cognito. Distinguish missing rules, stopped tasks, inactive services and deleted pools from live resources. Keep unresolved checks pending. |
| CloudFormation rejected the token during manual schedule deletion | Use the verified independent CloudFormation execution role for both manual and scheduled cleanup-stack deletion. |
| The independent role stack entered `DELETE_FAILED` | Confirm all other stacks are gone. Verify the exact stack, role ID, policy and dependencies before targeted recovery. Confirm absence in IAM before removing an empty failed stack. |
| Shared service-linked IAM roles appeared in the inventory | Verify service ownership and report shared roles separately. Preserve existing resources and shared account roles. |
| Recovery depended on one-off commands | Package the checks and recovery paths in the repository for both assistants. |

Plan four commands. `./demo aws destroy` starts teardown.
`./demo aws cleanup-status` reports deleted, pending and retained resources.
`./demo aws resume-cleanup` continues the same run.
`./demo aws verify-cleanup` compares live inventory against the original
baseline and checks for missing pre-existing resources.

**Pass when** offline tests cover interruption, expired credentials, partial
deletion, stale tags, mismatched ownership, failed stacks and repeated cleanup.
The live acceptance test must show that a second pass is safe and that no
demo-owned resources remain. Verify the separate executor after scheduled
cleanup and remove it before declaring completion.

### Step 6.7 — Validate a new AWS account

Use `./demo aws preflight` for read-only checks before creating resources.

- Verify identity, temporary authentication, active Free Plan eligibility,
  remaining credits and estimated costs. Keep the existing Ohio
  (`us-east-2`) checks and credit guard. Credits and estimates do not
  guarantee a zero bill.
- Check AgentCore availability, Fargate CPU quotas, IAM permissions, VPC
  and two public subnets in different availability zones.
- Check Docker Buildx support for Linux AMD64 and ARM64, Mistral connectivity
  and the user's model limits.
- Inspect existing resources and save the original inventory privately for
  cleanup verification. Preserve it on resume.

**Pass when** failed prerequisites stop deployment before provisioning and
explain what needs attention. The checks must leave AWS unchanged.

### Step 6.8 — Package the complete AWS deployment

Use `./demo aws plan` to preview the resources, estimated costs and cleanup
deadline. Preserve the offline preview. Require explicit user approval before
`./demo aws deploy` provisions anything. Package the operator steps in this order.

1. Validate the AWS account and credentials.
2. Capture or confirm the original baseline inventory.
3. Create the cleanup safeguards, including the independent execution role.
4. Configure and verify the four-hour cleanup timer.
5. Deploy the foundational infrastructure.
6. Configure the user's Mistral key privately in Secrets Manager.
7. Initialize synthetic pricing and policy data.
8. Build the portal and AgentCore Docker images for their target architectures.
9. Push both images to ECR.
10. Deploy and verify the AgentCore runtime.
11. Deploy the customer and adjuster portals to ECS Fargate.
12. Configure Cognito authentication, app clients and role groups.
13. Bind callback URLs to the deployed portals.
14. Verify application health.
15. Display both authenticated portal URLs.

**Pass when** the deployment can proceed from the repository without
conversation-specific commands. Save checkpoints, check remaining timer
headroom and support safe recovery or teardown after interruption. Preserve
the full-teardown procedure for failed deployments.

### Step 6.9 — Automate cloud testing and the guided demonstration

- `./demo aws status` reports resource status, remaining cleanup time and credits.
- `./demo aws walkthrough` opens both authenticated portals and guides the
  user through the sample claim and manual review.
- `./demo aws test` uses separate authenticated customer and adjuster sessions.
  Verify four agents and three handoffs, S3 evidence, DynamoDB records,
  one approval, duplicate rejection, queue removal and final customer status.
- Generate sanitized evidence with `./demo report`. Distinguish browser checks
  from API tests and explain how to find service logs and saved ADK events.

**Pass when** both the guided demonstration and automated checks show a
consistent decision. Use the [recorded test](demo/claims-test.md) as a reference.

### Step 6.10 — Strengthen security before sharing

- Verify policy ownership independently before disclosing vehicle information.
  Prevent the premature VIN disclosure observed in Phase 5.
- Enforce customer and adjuster permissions, validate uploads and prevent
  unintentional public access.
- Protect secrets, logs and reports. Add credential scanning and exclude local
  run inventories, private configuration, account details and old EC2 files.
- Review Git history before considering public visibility.

**Pass when** tests cover unauthorized access, sensitive data exposure and
invalid uploads, and scans cover the files proposed for sharing. Repository
visibility remains a separate decision.

### Step 6.11 — Consolidate documentation and offline validation

Plan the following root layout. Keep the existing application under
`applications/python/` and link to detailed guides instead of duplicating instructions.

| Planned path | Purpose |
| --- | --- |
| `README.md` | Starting prompt, prerequisites and quick start |
| `AGENTS.md`, `CLAUDE.md` | Assistant entry points |
| `demo` | Shared command entry point |
| `docs/AI_GUIDE.md` | Shared workflow and approval points |
| `docs/LOCAL_SETUP.md` | Configuration and local lifecycle |
| `docs/DEMO_WALKTHROUGH.md` | Synthetic claim and agent explanations |
| `docs/AWS_DEPLOYMENT.md` | Preflight, deployment, testing and status |
| `docs/AWS_CLEANUP.md` | Manual and scheduled cleanup, recovery and verification |
| `docs/SECURITY.md` | Access, privacy, credentials and sharing |
| `docs/TROUBLESHOOTING.md` | Known failures and recovery |
| `.github/workflows/validation.yml` | Offline tests, documentation checks, security scans and infrastructure validation |

**Pass when** both assistants follow consistent instructions, links resolve
and the validation workflow runs without provisioning AWS resources.

### Step 6.12 — Validate a fresh clone independently

#### Codex local acceptance — passed

A fresh Codex session used the [starting prompt](../../../README.md#start-with-codex-or-claude-code)
and repository instructions without prior chat context, run files or an existing
virtual environment. The retest used a new clone of `cd3272d` with the four
fixes later committed as `f6b496a`.

- [x] Fresh setup installed the locked dependencies and started both portals.
- [x] One synthetic claim passed through four agents and three handoffs.
      The adjuster approved $4,859 once and the customer saw the decision.
- [x] The sanitized HTML and PDF reports opened offline.
- [x] Both [push validation](https://github.com/ynvbalu/agentic-insurance-platform/actions/runs/51711981922)
      and [pull request validation](https://github.com/ynvbalu/agentic-insurance-platform/actions/runs/51711986177)
      passed on `f6b496a` with 292 tests and 12 offline previews.
      The [19 known security findings](../../../docs/SECURITY.md#offline-checks) remain open.

#### Claude Code — deferred

Independent execution has not been tested in Claude Code. This optional check
does not block Phase 6 acceptance or merge review. Contributors with access
can use [CLAUDE.md](../../../CLAUDE.md) and the same starting prompt in a new
clone and fresh session. Record the revision and results separately from Codex.

#### Live AWS acceptance — partially complete

On December 25, 2026, `main` at `36846c2` deployed in `us-east-2` in
**39 minutes 14 seconds** including approvals. Timing excludes setup,
local image tests and the manual walkthrough. An earlier failed deployment
was cleaned up twice and checked against its baseline. That recovery covered
a different run.

- [x] Preflight and deployment passed in the original account. Both portals,
      Cognito and AgentCore were available. The four-hour timer was enabled.
- [x] The operator created a fresh policy, submitted three synthetic photos
      and approved the high-priority claim ending in **5F14**. Four agents
      completed three handoffs and ten tool calls with ten results and no tool errors.
- [x] The ADK snapshot, S3 photos and DynamoDB decision were checked.
      The single $4,859 approval exceeded the estimate's upper bound by
      $546.50 and stayed $141 below the $5,000 policy limit. No pending
      decision remained. The final customer view was not independently checked.
- [x] Reviewed the sanitized [HTML timeline](demo/aws-manual-claim-5F14.html)
      and [PDF report](demo/aws-manual-claim-5F14.pdf) offline.
      See the [AWS architecture](assets/aws-claims-architecture.png).

**Remaining acceptance checks** require separate approval for live AWS work.

- [ ] Run automated cloud claim tests with their expected fixtures and verify
      the final customer and adjuster views.
- [ ] Verify manual cleanup and a safe second pass for a successful deployment.
- [ ] Observe a separate timed cleanup through completion and verify operator
      removal of the independent execution role.
- [ ] Compare final inventory against the baseline, including shared roles,
      and check remaining credits privately.

Deployment in a cohort member's separate account remains unverified.
Follow the [deployment guide](../../../docs/AWS_DEPLOYMENT.md) and
[cleanup guide](../../../docs/AWS_CLEANUP.md) for each new trial.

## Delivery and merge sequence

The owner approved merging the locally validated changes into the private
repository before live AWS acceptance. The merge does not authorize AWS activity.

| Steps | Milestone |
| --- | --- |
| 6.1–6.2 | Assistant instructions and prerequisite checks |
| 6.3–6.5 | Local automation, walkthrough and reports |
| 6.6–6.7 | Cleanup fixes and AWS account validation |
| 6.8–6.9 | AWS deployment, guided demonstration and automated testing |
| 6.10–6.11 | Security, documentation and offline validation |
| 6.12 | Codex local, AWS deployment and manual claim passed. Automated cloud tests and cleanup checks remain open. Claude Code deferred. |
| Final review | Merged into private `main`. Track remaining AWS checks separately. |
