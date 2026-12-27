mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_resource "aws_s3_bucket" { defaults = { id = "mock", arn = "arn:aws:s3:::mock" } }
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::000000000000:role/mock" } }
  mock_resource "aws_codebuild_project" { defaults = { arn = "arn:aws:codebuild:us-east-2:000000000000:project/mock" } }
}
variables {
  audit_bucket     = "test-access-log-destination"
  workload_key_arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
  state_key_arn    = "arn:aws:kms:us-east-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
  run_id           = "abcdef0123456789"
  revision         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  started_at       = "2026-12-31T22:30:00Z"
}
run "arm" {
  command = apply
  assert {
    condition     = aws_scheduler_schedule.expiry.schedule_expression == "at(2027-01-01T02:30:00)" && aws_scheduler_schedule.expiry.state == "ENABLED" && aws_scheduler_schedule.expiry.schedule_expression_timezone == "UTC" && aws_scheduler_schedule.expiry.flexible_time_window[0].mode == "OFF"
    error_message = "Expected exactly four hours including provisioning."
  }
  assert {
    condition     = jsondecode(aws_scheduler_schedule.expiry.target[0].input).ProjectName == aws_codebuild_project.cleanup.name && aws_codebuild_project.cleanup.concurrent_build_limit == 1 && !aws_codebuild_project.cleanup.environment[0].privileged_mode
    error_message = "Expected one serialized non-privileged cleanup project."
  }
  assert {
    condition     = output.workload_backend.use_lockfile && output.workload_backend.encrypt && aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.state.force_destroy && output.workload_backend.key == "runs/${var.run_id}/workload.tfstate"
    error_message = "Workload state must be encrypted, locked, versioned and isolated."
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
