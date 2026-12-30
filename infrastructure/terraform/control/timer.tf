locals {
  # Pin the destroy configuration to the reviewed checkout. No GitHub, local
  # credentials, environment files or mutable build source in the worker.
  files           = ["versions.tf", "variables.tf", "foundation.tf", "iam.tf", "services.tf", ".terraform.lock.hcl"]
  workload_source = fileexists("${path.module}/../workload/versions.tf") ? "${path.module}/../workload" : "${path.module}/.."
  payload         = [for f in local.files : "echo '${base64gzip(file("${local.workload_source}/${f}"))}' | base64 -d | gzip -d > ${f}"]
  buildspec = jsonencode({
    version = "0.2"
    env     = { shell = "bash" }
    phases = { build = { commands = [join("\n", concat(
      ["set -euo pipefail", "umask 077", "cd \"$(mktemp -d)\""],
      local.payload,
      ["echo '${base64encode(jsonencode({ terraform = { backend = { s3 = local.backend } } }))}' | base64 -d > backend.tf.json",
      file("${path.module}/destroy.sh")]
    ))] } }
  })
}
resource "aws_cloudwatch_log_group" "cleanup" {
  name              = "/claims-tf/${var.run_id}/cleanup"
  kms_key_id        = aws_kms_key.demo["state"].arn
  retention_in_days = 1
}
resource "aws_codebuild_project" "cleanup" {
  name                   = local.name
  service_role           = aws_iam_role.worker.arn
  build_timeout          = 60
  queued_timeout         = 30
  concurrent_build_limit = 1
  artifacts { type = "NO_ARTIFACTS" }
  source {
    type      = "NO_SOURCE"
    buildspec = local.buildspec
  }
  environment {
    compute_type    = "BUILD_GENERAL1_SMALL"
    type            = "LINUX_CONTAINER"
    image           = "aws/codebuild/standard:7.0"
    privileged_mode = false
    dynamic "environment_variable" {
      for_each = merge({ TF_VAR_run_id = var.run_id, TF_VAR_implementation = var.implementation, TF_VAR_audit_bucket = aws_s3_bucket.audit.bucket, TF_VAR_evidence_key_arn = aws_kms_key.demo["workload"].arn, TF_VAR_disposable = "true", TF_VAR_expected_account = local.account, TF_VAR_revision = var.revision, EXPECTED_ACCOUNT = local.account, STATE_BUCKET = local.bucket, STATE_KEY = local.state_key }, var.langfuse_enabled ? { TF_VAR_langfuse_enabled = "true" } : {})
      content {
        name  = environment_variable.key
        value = environment_variable.value
      }
    }
  }
  logs_config {
    cloudwatch_logs {
      status     = "ENABLED"
      group_name = aws_cloudwatch_log_group.cleanup.name
    }
  }
  depends_on = [aws_iam_role_policy.cleanup, aws_s3_bucket_policy.tls, aws_s3_bucket_versioning.state, aws_s3_bucket_server_side_encryption_configuration.state]
}
resource "aws_scheduler_schedule" "expiry" {
  name                         = local.name
  state                        = "ENABLED"
  schedule_expression          = "at(${trimsuffix(local.expires, "Z")})"
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = "arn:aws:scheduler:::aws-sdk:codebuild:startBuild"
    role_arn = aws_iam_role.timer.arn
    input    = jsonencode({ ProjectName = aws_codebuild_project.cleanup.name })
    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 5
    }
  }
  depends_on = [aws_iam_role_policy.start]
}
