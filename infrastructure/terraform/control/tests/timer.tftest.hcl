mock_provider "aws" {
  override_resource {
    target = aws_kms_key.demo["state"]
    values = { arn = "arn:aws:kms:us-east-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" }
  }
  override_resource {
    target = aws_kms_key.demo["workload"]
    values = { arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee" }
  }
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_resource "aws_s3_bucket" { defaults = { id = "mock", arn = "arn:aws:s3:::mock" } }
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::000000000000:role/mock" } }
  mock_resource "aws_codebuild_project" { defaults = { arn = "arn:aws:codebuild:us-east-2:000000000000:project/mock" } }
}
variables {
  implementation = "java"
  run_id         = "abcdef0123456789"
  revision       = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  started_at     = "2026-12-31T22:30:00Z"
}
run "arm" {
  command = apply
  assert {
    condition     = !strcontains(aws_iam_role_policy.cleanup.policy, "/langfuse-") && length(local.buildspec) <= 25600
    error_message = "Keep default controls free of tracing permissions and the embedded worker within its size limit."
  }
  assert {
    condition     = length(aws_kms_key.demo) == 2 && output.demo_security.state_key_arn != output.demo_security.workload_key_arn && alltrue([for key in aws_kms_key.demo : key.enable_key_rotation && key.deletion_window_in_days == 7 && key.tags.RunId == var.run_id]) && output.workload_backend.kms_key_id == output.demo_security.state_key_arn
    error_message = "Both keys must be distinct, run-scoped and scheduled for minimum-delay deletion."
  }
  assert {
    condition     = aws_s3_bucket.audit.force_destroy && !aws_s3_bucket.state.force_destroy && aws_s3_bucket_versioning.audit.versioning_configuration[0].status == "Enabled" && aws_s3_bucket_public_access_block.audit.restrict_public_buckets && aws_s3_bucket_ownership_controls.audit.rule[0].object_ownership == "BucketOwnerEnforced" && one(aws_s3_bucket_server_side_encryption_configuration.audit.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256" && aws_s3_bucket_logging.state.target_bucket == output.demo_security.audit_bucket
    error_message = "The audit destination must be private, encrypted, disposable and versioned."
  }
  assert {
    condition     = alltrue([for id, arn in local.sources : length([for s in jsondecode(aws_s3_bucket_policy.audit.policy).Statement : s if try(s.Effect == "Allow" && s.Principal.Service == "logging.s3.amazonaws.com" && s.Action == "s3:PutObject" && s.Resource == "${local.audit_arn}/claims/${var.run_id}/${id}/*" && s.Condition.ArnEquals["aws:SourceArn"] == arn && s.Condition.StringEquals["aws:SourceAccount"] == local.account, false)]) == 1]) && length(jsondecode(aws_s3_bucket_policy.audit.policy).Statement) == 3
    error_message = "Only the two demo buckets can deliver logs to their own prefixes."
  }
  assert {
    condition     = aws_scheduler_schedule.expiry.schedule_expression == "at(2027-01-01T02:30:00)" && aws_scheduler_schedule.expiry.state == "ENABLED" && aws_scheduler_schedule.expiry.schedule_expression_timezone == "UTC" && aws_scheduler_schedule.expiry.flexible_time_window[0].mode == "OFF"
    error_message = "Expected exactly four hours including provisioning."
  }
  assert {
    condition     = jsondecode(aws_scheduler_schedule.expiry.target[0].input).ProjectName == aws_codebuild_project.cleanup.name && aws_codebuild_project.cleanup.concurrent_build_limit == 1 && !aws_codebuild_project.cleanup.environment[0].privileged_mode
    error_message = "Expected one serialized non-privileged cleanup project."
  }
  assert {
    condition     = !contains(keys(output.workload_backend), "expected_bucket_owner") && output.workload_backend.use_lockfile && output.workload_backend.encrypt && aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.state.force_destroy && output.workload_backend.key == "runs/${var.run_id}/workload.tfstate"
    error_message = "Workload state must be encrypted, locked, versioned and isolated."
  }
  assert {
    condition = length([for grant in jsondecode(aws_iam_role_policy.cleanup.policy).Statement : grant if try(
      grant.Sid == "EvidenceConfig" && grant.Effect == "Allow" &&
      one(grant.Resource) == "arn:aws:s3:::claims-demo-${local.account}-${var.run_id}-evidence" &&
      alltrue([for action in grant.Action : startswith(action, "s3:Get") && !strcontains(action, "*")]) &&
      alltrue([for action in ["s3:GetAccelerateConfiguration", "s3:GetLifecycleConfiguration", "s3:GetReplicationConfiguration", "s3:GetBucketObjectLockConfiguration", "s3:GetEncryptionConfiguration"] : contains(grant.Action, action)]),
      false
    )]) == 1
    error_message = "Bucket refresh requires explicit reads on this run's evidence bucket only."
  }
  assert {
    condition = length([for grant in jsondecode(aws_iam_role_policy.cleanup.policy).Statement : grant if try(
      grant.Effect == "Allow" && contains(grant.Action, "cognito-idp:GetUserPoolMfaConfig") &&
      grant.Resource == "arn:aws:cognito-idp:us-east-2:${local.account}:userpool/*" &&
      grant.Condition.StringEquals["aws:ResourceTag/RunId"] == var.run_id &&
      !contains(grant.Action, "cognito-idp:SetUserPoolMfaConfig"),
      false
    )]) == 1
    error_message = "MFA configuration lookup must be restricted to the tagged demo pool."
  }
  assert {
    condition = length([for grant in jsondecode(aws_iam_role_policy.cleanup.policy).Statement : grant if try(
      grant.Effect == "Allow" && grant.Resource == aws_kms_key.demo["workload"].arn &&
      one(grant.Action) == "kms:Decrypt" &&
      grant.Condition.StringEquals["kms:ViaService"] == "dynamodb.us-east-2.amazonaws.com" &&
      grant.Condition.StringEquals["kms:CallerAccount"] == local.account &&
      grant.Condition.StringEquals["kms:EncryptionContext:aws:dynamodb:subscriberId"] == local.account &&
      grant.Condition.StringEquals["kms:EncryptionContext:aws:dynamodb:tableName"] == "claims-demo-${var.run_id}-records",
      false
    )]) == 1
    error_message = "Only DynamoDB may decrypt the seed table key in the demo account and table context."
  }
  assert {
    condition     = !strcontains(lower(local.buildspec), "cloudformation") && strcontains(local.buildspec, "terraform destroy") && !strcontains(aws_iam_role_policy.cleanup.policy, "secretsmanager:GetSecretValue")
    error_message = "The worker must use Terraform and cannot read model credentials."
  }
}
run "cannot_extend" {
  command = plan
  variables { started_at = "2027-01-01T00:00:00Z" }
  expect_failures = [terraform_data.identity]
}
