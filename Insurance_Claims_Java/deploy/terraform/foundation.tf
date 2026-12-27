resource "aws_s3_bucket" "evidence" {
  bucket        = "claims-demo-${local.account}-${var.run_id}-evidence"
  force_destroy = false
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
      sse_algorithm     = var.evidence_key_arn == null ? "AES256" : "aws:kms"
      kms_master_key_id = var.evidence_key_arn
    }
  }
}
resource "aws_dynamodb_table" "records" {
  name         = "${local.prefix}-records"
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
  recovery_window_in_days = 0
}
resource "aws_ecr_repository" "image" {
  for_each             = toset(["portal", "runtime"])
  name                 = "${local.prefix}-${each.key}"
  force_delete         = false
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}
resource "aws_ecs_cluster" "demo" {
  name = local.prefix
}
resource "aws_cognito_user_pool" "demo" {
  name = local.prefix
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
