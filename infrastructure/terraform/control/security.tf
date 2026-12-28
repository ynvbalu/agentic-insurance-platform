# These belong to the independent root. The scheduled workload worker
# cannot delete its own state encryption key, audit trail or recovery state.
locals {
  audit_name = "claims-audit-${local.account}-${var.run_id}"
  audit_arn  = "arn:aws:s3:::${local.audit_name}"
  sources    = { state = local.state, evidence = local.evidence }
  run_tags   = { RunId = var.run_id, ManagedBy = "Terraform", ExpiresAt = local.expires }
  log_contexts = {
    state    = ["arn:aws:logs:${local.identity}:log-group:/claims-tf/${var.run_id}/cleanup"]
    workload = [for role in ["customer", "adjuster"] : "arn:aws:logs:${local.identity}:log-group:/claims-demo/${var.run_id}/${role}"]
  }
}
resource "aws_kms_key" "demo" {
  for_each                = local.log_contexts
  description             = "${local.name} ${each.key}"
  deletion_window_in_days = 7
  enable_key_rotation     = true
  tags                    = merge(local.run_tags, { Purpose = each.key })
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountIAM"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${local.account}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "EncryptOnlyDemoLogs"
        Effect    = "Allow"
        Principal = { Service = "logs.${local.region}.amazonaws.com" }
        Action    = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey"]
        Resource  = "*"
        Condition = { ArnEquals = { "kms:EncryptionContext:aws:logs:arn" = each.value } }
      }
    ]
  })
  depends_on = [terraform_data.identity]
}

# Terminal access-log destination. Self-logging would generate recursive writes.
# Both source buckets have their own aws_s3_bucket_logging resources.
#trivy:ignore:AWS-0089
resource "aws_s3_bucket" "audit" {
  bucket        = local.audit_name
  force_destroy = true
  tags          = merge(local.run_tags, { Purpose = "audit" })
  depends_on    = [terraform_data.identity]
}
resource "aws_s3_bucket_ownership_controls" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_public_access_block" "audit" {
  bucket                  = aws_s3_bucket.audit.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_versioning" "audit" {
  bucket = aws_s3_bucket.audit.id
  versioning_configuration { status = "Enabled" }
}
# S3 server access logging requires SSE-S3 for the destination. See README.
#trivy:ignore:AWS-0132
resource "aws_s3_bucket_server_side_encryption_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_policy" "audit" {
  bucket = aws_s3_bucket.audit.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Sid       = "RequireTLS", Effect = "Deny", Principal = "*", Action = "s3:*"
      Resource  = [local.audit_arn, "${local.audit_arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
      }], [for source, arn in local.sources : {
      Sid       = "Deliver${title(source)}", Effect = "Allow"
      Principal = { Service = "logging.s3.amazonaws.com" }
      Action    = "s3:PutObject"
      Resource  = "${local.audit_arn}/claims/${var.run_id}/${source}/*"
      Condition = { StringEquals = { "aws:SourceAccount" = local.account }, ArnEquals = { "aws:SourceArn" = arn } }
    }])
  })
  depends_on = [aws_s3_bucket_public_access_block.audit, aws_s3_bucket_ownership_controls.audit, aws_s3_bucket_versioning.audit, aws_s3_bucket_server_side_encryption_configuration.audit]
}
output "demo_security" {
  sensitive = true
  value = {
    state_key_arn    = aws_kms_key.demo["state"].arn
    workload_key_arn = aws_kms_key.demo["workload"].arn
    audit_bucket     = aws_s3_bucket.audit.bucket
  }
  depends_on = [aws_s3_bucket_logging.state]
}
