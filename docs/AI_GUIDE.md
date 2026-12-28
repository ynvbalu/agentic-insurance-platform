# Shared guide for Codex and Claude Code

## Choose the path first

For local work use `./demo local status --implementation java` or the Python
equivalent. Start one language at a time. For AWS work confirm both selections
with the operator, then run the corresponding [offline preview](../README.md#choose-an-application-and-deployment-engine).
The legacy `./demo aws` commands always use CloudFormation. Keep Terraform
runs on the unified commands, including during recovery. Use only the original
checkpoint, verify the timer before workloads and budget time for two destroys
and independent verification. Never run the live matrix in parallel.

Codex checks the local workflow with synthetic fixtures. Independent Claude Code
validation is deferred. Tell users when CI or live acceptance remains unverified.

Use this workflow when someone asks to set up the application, demonstrate
a claim and help deploy it to their AWS account. Start with the requested
stage. Respect any stop point. If the user only asks for a plan, describe
the steps without executing them. For code or documentation work, limit
validation to the requested scope.

## Java option

Use [the Java guide](JAVA_LOCAL.md) for Java 21, Spring Boot and Maven.
The scripted browser test stops at review unless the user authorizes a
single synthetic decision. Do not enable live inference or AWS implicitly.
Preview with `./demo aws plan --implementation java`. The Python-only
cloud walkthrough cannot read Java session events. Keep all checkout
data, run directories, reports and credentials private.

## Establish current state

1. From the repository root, check `git status --short --branch`. Preserve
   unrelated changes. The main project is [applications/python](../applications/python/README.md).
   Run `./demo` from the repository root and other examples from `applications/python/`.
2. For a local run, check for an existing `.venv`, `.env`, local database and
   listeners on ports 8001 and 8002. Identify their owners before starting
   processes. Reuse healthy instances from this checkout. Keep existing data.
3. For an AWS request, look for private run checkpoints in `applications/python/.local/aws-runs/` and `.local/terraform-runs/`.
   Before any live action, reconcile the intended account, region, run ID,
   deadline, stack IDs and original inventory with authorized live reads.
   A missing local checkpoint does not establish that the account is empty.
   Keep local-only work and offline previews free of AWS calls.

## Follow the requested scope

1. Read [security and privacy](SECURITY.md). Use synthetic data and Mistral
   only. Keep secrets and account information private.
2. Follow [local setup](LOCAL_SETUP.md). Run `./demo doctor` first. Obtain
   permission before installing missing tools. For offline validation use
   [the offline checks](LOCAL_SETUP.md#offline-validation) and skip live setup.
3. Follow the [walkthrough](DEMO_WALKTHROUGH.md). Explain each observed
   handoff and pause for the user's adjuster decision. Verify the customer
   result and generate the reports before stopping managed portals.
4. For AWS, preview the selected pair from the root. Follow [deployment](AWS_DEPLOYMENT.md).
   Obtain authorization for live reads. Review the account, region, credits,
   costs, timer, teardown and failure recovery before explicit provisioning
   approval. An offline preview never grants permission to deploy.
5. Verify status before any live demonstration. Obtain separate approval for
   automated claim creation and its synthetic decision. Distinguish API
   evidence from browser observations.
6. Follow [cleanup](AWS_CLEANUP.md) for the authorized run. Confirm scope
   before deletion. For interruptions use [recovery](TROUBLESHOOTING.md).
   Report pending items and verification gaps. Never infer deletion from
   the timer alone.

The [implementation plan](../applications/python/docs/phase-6-implementation-plan.md)
records milestones. Follow the current guides for executable commands.
