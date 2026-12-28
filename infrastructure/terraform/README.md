# Java deployment with Terraform

Run the complete offline rehearsal from the repository root. This path
does not run CloudFormation, inspect stacks, or call the legacy launcher.
The separate `./demo aws` entry point still uses the legacy implementation.

## Offline rehearsal

Use Bash, Python 3.12 and Terraform 1.17.3. Put the checksum-verified AWS
provider 6.75.0 zip for your OS under
`$TF_MIRROR/registry.terraform.io/hashicorp/aws/`. Both roots pin the same
release checksums. Provider binaries and state stay outside Git.

~~~sh
export TF_MIRROR=/absolute/path/to/terraform-mirror
./demo terraform rehearse
~~~

The command copies only the source files into a temporary directory and
uses an empty home, disabled AWS credentials and an explicit filesystem
mirror. It runs formatting checks, validates both roots, runs Terraform tests
with a mock AWS provider and tests the Python driver. The destroy test
uses real local Terraform state with a synthetic built-in resource. It
stubs AWS and binary downloads. No four-hour wait, remote backend, image
publication, credentials or external inference is involved.

## Deployment sequence

1. Take an exclusive local lock in a private directory per run. Pin a fresh
   16-digit hex run ID, full Git revision, account, Ohio region and original
   UTC start in an atomic checkpoint. Refuse prior runs, plan replacements,
   target mismatches or failed preflight. Never reset a partially used run.
2. Initialize the separate [control root](control/main.tf) with local
   bootstrap state under that directory. Back it up privately for recovery.
   It owns a versioned, private S3 bucket, encrypted with a dedicated
   KMS key, an IAM-scoped CodeBuild project and a one-time EventBridge
   schedule. The deadline is four hours from the original start including
   provisioning. An update cannot extend it. Verify the exact timer and
   refuse new stages with 15 minutes or less remaining.
3. Bind the workload to the control output using the S3 backend, expected
   bucket owner, account allowlist, encryption and native lockfile. Only
   the workload uses this remote state. Retain the control state separately.
4. Create disposable storage, pricing and demo identity records, two ECR
   repositories, Cognito groups/users and OAuth-disabled clients. Only the
   secret container belongs in Terraform. Provision demo passwords and the
   model key through private SDK calls. Use the existing Java build, scan and
   publish operations for ARM64 runtime and AMD64 portal images.
5. Apply the AgentCore V2 runtime, check readiness and set retention on its
   service-created log group. Apply two ECS Express services with bootstrap
   origins, then bind each Cognito client to its own discovered HTTPS endpoint
   and verify authenticated routing. No claim or decision is created.

## Failure and teardown

The [driver](scripts/pipeline.py) requests the independent cleanup project on
workload failure. An interruption while arming or a missing backend needs
operator recovery. Never treat a missing state, expired timer, failed
build or access denial as successful deletion. Preserve checkpoints.

At expiry Scheduler starts CodeBuild, independently of the Mac. The worker
uses embedded, version-pinned configuration, downloads checksum-verified
Terraform for Linux and uses the provider lockfile. It verifies the account,
region, run and state object before two locked destroys. Only the isolated
demo repositories and versioned evidence bucket opt into content deletion.
The state bucket never does. Cleanup checks the exact AgentCore log group.
One concurrent build is allowed. Scheduler retries delivery, not failed builds.

After confirming a successful worker and independently comparing the AWS
inventory with the baseline, an operator can retire the controls. The
driver removes the schedule first, checks again for a running worker,
refuses foreign keys and active locks, drains only the known state and
lock versions, then destroys and verifies the control root twice.
Keep the private bootstrap state until the comparison succeeds. The
automatic worker cannot retire its own recovery controls.

## Live acceptance is still required

Only the offline command is exposed. The bootstrap provider denies real
accounts. Before enabling live use, bind the operator-reviewed account,
credits, clean revision, quotas, temporary credentials, subnets, service
operations and independent AWS inventory verifier to [operations.py](scripts/operations.py).
The production adapter must account for service-managed revisions, identities
and shared roles. Rehearse failure recovery and real scheduled cleanup in
a separately authorized run. Mocked results do not prove cloud permissions.

## Demo-owned encryption and audit storage

The [control root](control/security.tf) creates two rotating symmetric keys
and one private, versioned audit bucket per run. The workload key protects
evidence, records, images, portal logs and the model secret. The other key
protects workload state and cleanup logs. No external key or audit bucket
is required. Account and region checks reject mismatched outputs.

The state and evidence buckets deliver to separate prefixes. The destination
policy allows S3 log delivery only from those sources in the same account
and denies insecure transport. Two Trivy exceptions apply only to the
destination. AWS-0089 avoids recursive logging and AWS-0132 allows the
[SSE-S3 encryption required by S3 log delivery](https://docs.aws.amazon.com/AmazonS3/latest/userguide/enable-server-access-logging.html).
Source encryption and logging checks remain enabled.

The four-hour worker deletes the workload. Finish the operator retirement
step after every demo, including timed runs. It removes state logging,
purges the dedicated audit bucket including object versions, deletes the
bucket and schedules both keys for deletion. This destroys the audit trail.
The worker has no permission to delete the recovery controls or keys.

[AWS KMS deletion](https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html)
is asynchronous. Terraform requests seven days, the minimum. The private
checkpoint records each exact key as PendingDeletion or Deleted. A retired
run may still have two pending keys. Recheck the original key ARNs after
the waiting period. Only a verified missing key counts as Deleted. The
inventory comparison must tolerate only these exact pending keys and
still report all other differences. Access errors or enabled keys fail
verification. Preserve private control state for recovery on any failure.

Review KMS, access logging,
DynamoDB recovery, Container Insights, CodeBuild, image and service costs
before use. Trial credit coverage has not been verified. No API keys,
passwords, private plans or state files belong in this repository.
