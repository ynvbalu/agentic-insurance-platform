# This root outlives the workload. Keep its state in a private per-run directory.
variable "run_id" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{16}$", var.run_id))
    error_message = "Expected a 16-character lowercase hex run."
  }
}
variable "revision" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{40}$", var.revision))
    error_message = "Expected a full Git SHA."
  }
}
variable "started_at" {
  type = string
  validation {
    condition     = can(timeadd(var.started_at, "4h")) && can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", var.started_at))
    error_message = "Use the original UTC start, in whole seconds."
  }
}
data "aws_caller_identity" "current" {}
locals {
  account   = data.aws_caller_identity.current.account_id
  prefix    = "claims-demo-${var.run_id}"
  name      = "claims-tf-${var.run_id}"
  bucket    = "claims-tf-${local.account}-${var.run_id}"
  state_key = "runs/${var.run_id}/workload.tfstate"
  expires   = timeadd(var.started_at, "4h")
  region    = "us-east-2"
  backend = {
    region  = local.region, bucket = local.bucket, key = local.state_key,
    encrypt = true, kms_key_id = var.state_key_arn, use_lockfile = true, allowed_account_ids = [local.account], expected_bucket_owner = local.account
  }
}
resource "terraform_data" "identity" {
  input = [var.run_id, var.revision, var.started_at]
  lifecycle {
    ignore_changes = [input]
    postcondition {
      condition     = self.input == [var.run_id, var.revision, var.started_at]
      error_message = "Run, revision and original deadline cannot be changed."
    }
  }
}
resource "aws_s3_bucket" "state" {
  bucket        = local.bucket
  force_destroy = false
  depends_on    = [terraform_data.identity]
}
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.state_key_arn
    }
  }
}
resource "aws_s3_bucket_policy" "tls" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Deny", Principal = "*", Action = "s3:*",
      Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"],
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.state]
}
output "workload_backend" {
  sensitive  = true
  value      = local.backend
  depends_on = [aws_s3_bucket_versioning.state, aws_s3_bucket_policy.tls, aws_s3_bucket_server_side_encryption_configuration.state, aws_s3_bucket_ownership_controls.state, aws_scheduler_schedule.expiry]
}
output "deadline" { value = local.expires }

variable "state_key_arn" {
  type = string
  validation {
    condition     = can(regex("^arn:aws:kms:us-east-2:${local.account}:key/([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}|mrk-[a-f0-9]{32})$", var.state_key_arn))
    error_message = "State requires an existing same-account Ohio KMS key."
  }
}

variable "audit_bucket" {
  type = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.audit_bucket)) && !startswith(var.audit_bucket, "claims-demo-") && !startswith(var.audit_bucket, "claims-tf-")
    error_message = "Use a separate, approved access-log destination."
  }
}
resource "aws_s3_bucket_logging" "state" {
  bucket        = aws_s3_bucket.state.id
  target_bucket = var.audit_bucket
  target_prefix = "claims/${var.run_id}/state/"
}

variable "workload_key_arn" {
  type = string
  validation {
    condition     = var.workload_key_arn != var.state_key_arn && startswith(var.workload_key_arn, "arn:aws:kms:us-east-2:${local.account}:key/")
    error_message = "Keep state encryption separate from the workload."
  }
}
