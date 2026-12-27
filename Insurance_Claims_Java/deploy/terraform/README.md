# Java AWS deployment with Terraform

This is an offline prototype for a fresh, isolated demo in us-east-2.
The existing `./demo aws` launcher still manages CloudFormation. Never use
both engines on the same run, reuse a run ID, or import active resources here.
The provider only allows the synthetic all-zero account until recovery and
expiry are implemented. Keep this guard in place.

## Validate without credentials

Use Terraform 1.17.3 and the locked AWS provider. From this directory run:

~~~sh
terraform fmt -check -recursive
terraform init -backend=false -lockfile=readonly
terraform validate
terraform test
~~~

Initialization requires the HashiCorp registry or a local provider mirror.
Tests use a mock provider for every plan, apply and teardown. All IDs, keys
and domains in the tests are synthetic. No application, real credentials,
account, images or AWS services are needed. Mock tests cannot establish
real IAM access, pricing, service readiness or cleanup.

## Resource stages

The stages are cumulative within one state. Going backwards would remove
resources. Do not use them as live commands.

| Stage | Terraform configuration | Future operator checks between stages |
| --- | --- | --- |
| foundation | Private versioned S3 evidence, DynamoDB records, empty Secrets Manager secret, immutable ECR repositories, ECS cluster and admin-only Cognito users, groups and clients | Set secrets and passwords outside Terraform. Build and scan ARM64 runtime and AMD64 portal images from the same commit, push immutable SHA tags. |
| runtime | IAM and one AgentCore V2 HTTP runtime for all four agents | Verify runtime readiness and set retention on the service-created log group. |
| portals | Two ECS Express services with one task each, portal roles and logs | Verify distinct subnet zones, service ownership, health and HTTPS ingress. Only the customer can invoke AgentCore. |
| login | Replace bootstrap origins and enable separate Cognito authorization-code callbacks | Match each origin to its actual ECS service before enabling login. Test role separation. |

The Java runtime selects Mistral Medium in AWS. Only the secret ARN goes
into its environment. Never supply model keys, passwords or login sessions
through Terraform. Treat plans, outputs and state as private account data.

## Requirements before any live use

1. Integrate the existing credit, identity, inventory, permission, quota and
   clean-commit checks. Add encrypted, locked per-run state with recovery.
2. Create and verify an independent four-hour cleanup schedule **first**.
   The existing Lambda deletes CloudFormation stacks and cannot tear down
   this graph. Design a scoped AWS-side destroy runner with durable state
   access that survives a sleeping laptop. Keep its controls separate until
   the workload is gone. Prevent concurrent manual and timed teardown.
3. Wire the stage checks above into the launcher. Verify callback ownership,
   image digests, private credential handling and rollback on partial failure.
4. Reconcile service-managed roles, ECS revisions and AgentCore logs with
   the baseline. Empty only owned ECR images and S3 versions before destroy.
   Both force-delete switches are off. The demo secret uses immediate deletion.
   Rehearse manual and timed cleanup separately, repeat teardown and verify
   inventory twice before retiring the independent controls.
5. Review Trivy findings before approval. The default uses SSE-S3, which
   lacks customer-managed key control even when the scanner misses it.
   An existing same-account Ohio KMS key is optional for evidence only.
   DynamoDB recovery, customer-managed keys for the table, repositories
   and secret, S3 access logging and ECS insights need a cost and security
   decision. No paid monitoring or extra keys are provisioned by default.
