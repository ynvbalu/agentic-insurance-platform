# Phase 7 • Unified deployment platform

**Progress** — Steps 7.1–7.13 are on `main`. All four offline combinations passed hosted CI. Step 7.14 has live evidence for both Terraform applications. Scheduled cleanup and independent Claude Code validation remain open.

A user should choose an application and a deployment engine independently. Both portals must use the selected runtime. Every demo ends with verified teardown.

| Application | CloudFormation today | Terraform today |
| --- | --- | --- |
| Python | Earlier live approval | Live API approval and verified handoffs. Operator recovery required |
| Java | Earlier live approval | Both live logins and structured submission. Operator recovery required |

## 7.1 — Capture the baseline

The original branch chain was `main` at `4bc31d4` → `feature/java-agentcore-deployment` at `ec38eac` (34 additional commits) → `feature/java-terraform-deployment` at `56b04bd` (three more). The unified platform has since merged into `main`.

| Area | Current dependencies to preserve |
| --- | --- |
| Python | `applications/python/`, uv lock, FastAPI, Google ADK, LiteLLM and Mistral. Root `./demo local` resolves paths relative to this folder. |
| Java | `applications/java/demo-java`, Java 21, Maven, Spring Boot, Google ADK and Mistral. Modules are claims-core, claims-agents, portal-common, customer-portal, adjuster-portal and agentcore-runtime. |
| Shared inputs | Java Maven resources and contract capture depend on Python seed data, pricing, photos and static assets under `local_apps/{client_portal,adjuster_portal}`. Preserve Java logout behavior, relative asset URLs and both API contracts. |
| Packaging | Preserve Docker build contexts, COPY paths, ignore rules and the Java source archive allowlist in `infrastructure/common/demo_services.py`. Check AMD64 portal and ARM64 AgentCore targets independently. |
| CloudFormation | `./demo aws` dispatches to `infrastructure/cloudformation/scripts/deployment.py`. Keep the implementation selector, preview, status, destroy, resume-cleanup and verify-cleanup paths. Check Python assumptions in `cloud_demo.py`. |
| Terraform | [Current rehearsal and retirement guide](../infrastructure/terraform/README.md). Workload root plus separate control root, provider locks, private control state and encrypted S3 workload state with locking. |
| Validation | Update `.github/workflows/validation.yml`, `scripts/validate.py`, both validation scripts, security scan paths, debug configurations and guide links together. The parent revision has 39 tracked files matching `git grep -l applications/python/`. Repeat the search for both old directory names after each move. |

### Reproducible offline checks

Use a prepared environment with cached dependencies, images and scanner databases. Run from the repository root with no cloud credentials. Use a clean copy and alternate loopback ports if another local demo is active.

~~~sh
bash scripts/validate.sh
bash applications/java/scripts/validate.sh
# Set TF_MIRROR to the verified local provider mirror as described in the guide.
./demo terraform rehearse
~~~

The baseline covers 310 Python tests, 12 offline previews, 134 Maven tests, 25 negative HTTP checks, Java image scans and the ARM64 recovery smoke test. Terraform covers 18 mock tests and 17 driver tests including local destroy. For this run the isolated Java harness uses ports 18080, 18001 and 18002. No live AWS or Mistral checks are included.

Track the 19 previously reviewed findings separately (18 CloudFormation findings and one Pillow advisory). Keep the two documented Terraform audit destination exceptions under review. See [security guidance](SECURITY.md). A passing baseline does not resolve those findings.

## 7.2 — Create the local integration branch

Create `feature/unified-deployment-platform` directly from `56b04bd` without an upstream. Verify that the first commit's parent equals the Terraform tip and that the diff contains only this plan. Commit each later step locally after its checks pass. Keep private run directories, credentials, account identifiers, state, saved plans and generated artifacts outside Git.

For a failed move, revert the isolated change and rerun the baseline. Never use a Git rollback to recover cloud state. Preserve the original launcher and run checkpoint until any existing run can be retired safely.

## Shared inputs

### 7.3 — Extract shared inputs

Move customer and adjuster assets to `shared/frontend/customer-portal` and `shared/frontend/adjuster-portal`, fixtures to `shared/data/seed` and `shared/data/sample-photos`, and request, response and event examples to `shared/contracts`. Update Maven resources, Python loaders, tests and image inputs. Compare file hashes, prices, photo counts and portal behavior in both implementations before removing duplicate paths.

The [claims contract](../shared/contracts/claims-v1.json) contains the Python reference cases verified by Java. The [portal example](../shared/contracts/portal-v1.json) supplies the session request and response to both HTTP suites and a synthetic intake handoff to the Python walkthrough test. Session identifiers vary by run. Java also appends its existing Cognito logout script at runtime.

## Planned work • Steps 7.4–7.15

### 7.4 — Relocate the applications

Move Python to `applications/python` and Java to `applications/java`. Keep runtime-specific dependencies and build files independent. Update imports, launchers, VS Code debugging, test discovery and container contexts. Verify local setup, start, status, walkthrough, negative cases and stop for each language, including a fresh checkout.

### 7.5 — Separate infrastructure

Move CloudFormation templates, scripts and tests under `infrastructure/cloudformation/`. Place Terraform control and workload roots, scripts and tests under `infrastructure/terraform/`. Reserve `infrastructure/common/` for shared operations. Preserve resource addresses, backend keys, provider locks and recovery checkpoints. Test both old and new run metadata. Block ambiguous ownership and cross-engine teardown.

### 7.6 — Share deployment operations

Extract reusable Python helpers for account and region checks, credits, quotas, permissions, inventory, Mistral readiness, image build and ECR publication, secret references, Cognito, health checks and sanitized reporting. Keep resource lifecycle calls in each engine. Validate inputs with mocked clients and check that previews never write to AWS.

### 7.7 — Support both applications in Terraform

Require a validated implementation selector. Map image digests, model settings, pricing, runtime configuration, session storage, identity and health endpoints for each language. Keep Terraform independent of CloudFormation. Compare mock plans for both selections and reject unknown or mixed configurations.

### 7.8 — Complete the Terraform deployment path

Keep real accounts blocked until explicit live authorization. Bind the reviewed identity, temporary credentials, clean commit, credit check, subnet and quota checks, service adapters and independent inventory verifier. Persist each checkpoint privately. Review the plan, bootstrap controls, confirm the timer, then provision storage and ECR, publish scanned images, start AgentCore and ECS Fargate, configure Cognito callbacks and check authenticated access. Test interrupted runs and recovery after every stage with fake services.

### 7.9 — Provide one command interface

The examples below run offline by default. Existing-run commands require a private checkpoint. Retain existing commands as compatibility wrappers and test their routing. Local actions are setup, start, status, walkthrough and stop. Preflight and plan take the same two selectors as deploy. Make preview the safe default and require explicit authorization for live operations.

~~~sh
./demo local setup --implementation java
./demo preflight --implementation java --infra terraform
./demo plan --implementation java --infra terraform
./demo deploy --implementation python --infra cloudformation
./demo deploy --implementation java --infra cloudformation
./demo deploy --implementation python --infra terraform
./demo deploy --implementation java --infra terraform
./demo status --run-id RUN_ID
./demo destroy --run-id RUN_ID
./demo verify-cleanup --run-id RUN_ID
~~~

Resolve status and teardown from the verified run record. Match the account, region, implementation, engine, revision and resource ownership before acting.

### 7.10 — Enforce cleanup after every demo

Start the four-hour deadline at provisioning. Verify the independent scheduled cleanup before creating the workload. Never extend the deadline on retry. Trigger immediate cleanup after the demo or a failed deployment. Serialize manual and scheduled workers and preserve retry information. Run destroy twice and compare independent inventory against the pre-run snapshot, including service-managed revisions, roles and log groups.

For Terraform, keep recovery controls until workload deletion is verified. The operator then empties versioned state and audit storage and retires the controls, including both demo keys. Record KMS keys in `PendingDeletion` separately during the seven-day window and verify final deletion later. Keep the run open for unresolved items. Never remove pre-existing resources or assume credits guarantee zero charges.

### 7.11 — Verify all four combinations offline

Run both regression suites, contract checks, synthetic negative cases, image builds and smoke tests, template validation, mocked Terraform tests, secret and vulnerability scans. Exercise wrong-account, wrong-engine, expired credentials, missing state, partial failure, timeout, overlapping cleanup and second destroy. Require unchanged shared behavior and investigate every new finding.

### 7.12 — Add a CI matrix

Run both languages against both engines with pinned tools, mocked infrastructure and no deployment credentials. Check a clean checkout, scan images and history, and retain only sanitized results. Require all four jobs to pass.

### 7.13 — Update onboarding

Update README, AGENTS.md, CLAUDE.md, architecture diagrams, setup, walkthrough, cost, troubleshooting and recovery guides. Validate the documented commands in a fresh clone using Codex. Mark Claude Code validation deferred until independently run.

### 7.14 — Run separately authorized AWS acceptance

Run Java/Terraform, Python/Terraform, Java/CloudFormation and Python/CloudFormation one at a time. Before each, confirm approval, credits, estimated cost, identity, limits and baseline inventory. Time deployment, inspect the timer and authenticate both portals. Create a synthetic policy, submit three photos, trace all four agents and stop for a human decision. Verify persisted results, structured logs and sanitized HTML/PDF evidence. Rehearse scheduled cleanup for each engine. Complete teardown checks and recheck credits before proceeding. Record pending deletions explicitly.

#### Python with Terraform, December 28, 2026

The live deployment of `807aff3` took about 24 minutes in Ohio. The test
used Cognito and the portal APIs. The adjuster created a synthetic policy,
and the customer submitted the three sample photos. The saved ADK session
showed 34 events across intake, assessment, escalation and reply. The three
handoffs preserved the claim and evidence. CloudWatch showed startup logs
and one invalid HTTP request warning. Per-agent events came from the stored
session. Browser interaction and structured CloudWatch tracing remain unverified.

The authorized test submitted one approval for $4,312.50 after independently
checking the $3,105 to $4,312.50 estimate against stored prices and validating
coverage. Customer status, adjuster history and both DynamoDB decision records
matched. See the [HTML trace](demo/python-terraform-acceptance.html) and
[PDF report](demo/python-terraform-acceptance.pdf).

The four-hour schedule was enabled. An operator triggered cleanup early.
The worker reported empty state twice but missed the runtime after AWS
denied its deletion. The operator requested removal of the verified runtime.
See [recovery notes](../infrastructure/terraform/README.md#live-testing-and-recovery).
Timer delivery and unattended teardown still need separate verification.

### 7.15 — Review and integrate

Review the combined diff against current main, reconcile any drift, rerun fresh-clone checks and summarize acceptance evidence and remaining risks. With permission, push the integration branch and open one pull request to main. Require passing CI and separate merge approval. Leave v1.0.0 intact.

Production rollout, new model choices, MCP, Langfuse, AI evaluations and a new release are outside this phase.
