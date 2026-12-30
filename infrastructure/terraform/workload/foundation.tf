resource "aws_s3_bucket" "evidence" {
  bucket        = "claims-demo-${local.account}-${var.run_id}-evidence"
  force_destroy = var.disposable
}
resource "aws_s3_bucket_public_access_block" "evidence" {
  bucket                  = aws_s3_bucket.evidence.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_versioning" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.evidence_key_arn
    }
  }
}
resource "aws_dynamodb_table" "records" {
  name = "${local.prefix}-records"
  point_in_time_recovery { enabled = true }
  server_side_encryption {
    enabled     = true
    kms_key_arn = var.evidence_key_arn
  }
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "collection"
  range_key    = "id"
  dynamic "attribute" {
    for_each = ["collection", "id"]
    content {
      name = attribute.value
      type = "S"
    }
  }
}
# No secret version, API keys or passwords in state.
resource "aws_secretsmanager_secret" "mistral" {
  name                    = "claims-demo/${var.run_id}/mistral"
  kms_key_id              = var.evidence_key_arn
  recovery_window_in_days = 0
}
# Only the ARN enters state. The operator writes the value directly after apply.
resource "aws_secretsmanager_secret" "langfuse" {
  count                   = var.langfuse_enabled ? 1 : 0
  name                    = "claims-demo/${var.run_id}/langfuse"
  kms_key_id              = var.evidence_key_arn
  recovery_window_in_days = 0
}
output "langfuse_secret" { value = one(aws_secretsmanager_secret.langfuse[*].arn) }

resource "aws_ecr_repository" "image" {
  for_each     = toset(["portal", "runtime"])
  name         = "${local.prefix}-${each.key}"
  force_delete = var.disposable
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = var.evidence_key_arn
  }
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}
resource "aws_ecs_cluster" "demo" {
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  name = local.prefix
}
resource "aws_cognito_user_pool" "demo" {
  name = local.prefix
  tags = { RunId = var.run_id }
  admin_create_user_config { allow_admin_create_user_only = true }
  account_recovery_setting {
    recovery_mechanism {
      name     = "admin_only"
      priority = 1
    }
  }
}
resource "aws_cognito_user_pool_domain" "demo" {
  domain       = local.prefix
  user_pool_id = aws_cognito_user_pool.demo.id
}
resource "aws_cognito_user_group" "role" {
  for_each     = local.users
  name         = each.key
  user_pool_id = aws_cognito_user_pool.demo.id
}
resource "aws_cognito_user" "demo" {
  for_each       = local.users
  username       = each.value
  message_action = "SUPPRESS"
  user_pool_id   = aws_cognito_user_pool.demo.id
}
resource "aws_cognito_user_in_group" "membership" {
  for_each     = local.users
  user_pool_id = aws_cognito_user_pool.demo.id
  username     = aws_cognito_user.demo[each.key].username
  group_name   = aws_cognito_user_group.role[each.key].name
}
resource "aws_cognito_user_pool_client" "portal" {
  for_each                             = local.users
  user_pool_id                         = aws_cognito_user_pool.demo.id
  name                                 = title(each.key)
  generate_secret                      = false
  prevent_user_existence_errors        = "ENABLED"
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  supported_identity_providers         = ["COGNITO"]
  allowed_oauth_flows_user_pool_client = local.login
  allowed_oauth_flows                  = local.login ? ["code"] : null
  allowed_oauth_scopes                 = local.login ? ["openid"] : null
  callback_urls                        = local.login ? ["${var.origins[each.key]}/auth/callback"] : null
  logout_urls                          = local.login ? ["${var.origins[each.key]}/signed-out"] : null
}

# Only synthetic reference data and the demo login binding. Policies are
# created through the adjuster portal and never managed as Terraform state.
variable "pricing" {
  type    = map(object({ part_cost = number, labor_hours = number }))
  default = {}
  validation {
    condition     = alltrue([for v in values(var.pricing) : v.part_cost >= 0 && v.labor_hours >= 0])
    error_message = "Invalid price list."
  }
}
resource "aws_dynamodb_table_item" "seed" {
  for_each = merge({ for k, v in var.pricing : "price/${k}" => { collection = "parts_pricing", id = k, document = jsonencode(v) } }, {
    customer = { collection = "demo_identity", id = "customer", document = jsonencode({ subject = aws_cognito_user.demo["customer"].sub }) }
  })
  table_name = aws_dynamodb_table.records.name
  hash_key   = "collection"
  range_key  = "id"
  item = jsonencode({
    collection = { S = each.value.collection }, id = { S = each.value.id },
    revision   = { N = "1" }, document = { S = each.value.document }
  })
}
output "pool_id" { value = aws_cognito_user_pool.demo.id }
output "model_secret" { value = aws_secretsmanager_secret.mistral.arn }

variable "audit_bucket" {
  type = string
  validation {
    condition     = var.audit_bucket == "claims-audit-${local.account}-${var.run_id}"
    error_message = "Only the matching run's audit bucket is permitted."
  }
}
resource "aws_s3_bucket_logging" "evidence" {
  bucket        = aws_s3_bucket.evidence.id
  target_bucket = var.audit_bucket
  target_prefix = "claims/${var.run_id}/evidence/"
}
