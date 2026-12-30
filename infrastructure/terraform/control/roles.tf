locals {
  identity = "${local.region}:${local.account}"
  trust = { for name, service in { worker = "codebuild", timer = "scheduler" } : name => jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "${service}.amazonaws.com" }
      Condition = { StringEquals = {
        "aws:SourceAccount" = local.account
        "aws:SourceArn"     = name == "timer" ? "arn:aws:scheduler:${local.identity}:schedule-group/default" : "arn:aws:codebuild:${local.identity}:project/${local.name}"
      } }
    }]
  }) }
  evidence   = "arn:aws:s3:::claims-demo-${local.account}-${var.run_id}-evidence"
  state      = "arn:aws:s3:::${local.bucket}"
  state_path = "${local.state}/${local.state_key}"
  grants = {
    BuildLogs = [["logs:CreateLogStream", "logs:PutLogEvents"], ["${aws_cloudwatch_log_group.cleanup.arn}:*"]]
    Bucket    = [["s3:ListBucket", "s3:GetBucketLocation"], [local.state]]
    State     = [["s3:GetObject", "s3:PutObject"], [local.state_path]]
    Lock      = [["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], ["${local.state_path}.tflock"]]
    # Terraform refreshes the bucket before destroying it. Acceleration,
    # lifecycle and replication have IAM names outside s3:GetBucket*.
    EvidenceConfig = [[
      "s3:GetAccelerateConfiguration", "s3:GetLifecycleConfiguration", "s3:GetReplicationConfiguration",
      "s3:GetBucketAcl", "s3:GetBucketCORS", "s3:GetBucketLocation", "s3:GetBucketLogging",
      "s3:GetBucketObjectLockConfiguration", "s3:GetBucketOwnershipControls", "s3:GetBucketPolicy",
      "s3:GetBucketPublicAccessBlock", "s3:GetBucketRequestPayment", "s3:GetBucketTagging",
      "s3:GetBucketVersioning", "s3:GetBucketWebsite", "s3:GetEncryptionConfiguration"
    ], [local.evidence]]
    Photos    = [["s3:ListBucket", "s3:ListBucketVersions", "s3:ListBucketMultipartUploads", "s3:DeleteBucket", "s3:DeleteBucketPolicy", "s3:PutBucketPublicAccessBlock", "s3:PutBucketOwnershipControls", "s3:PutBucketLogging", "s3:PutBucketVersioning", "s3:PutEncryptionConfiguration"], [local.evidence]]
    Clear     = [["s3:DeleteObject", "s3:DeleteObjectVersion", "s3:AbortMultipartUpload"], ["${local.evidence}/*"]]
    Records   = [["dynamodb:GetItem", "dynamodb:DeleteItem", "dynamodb:DeleteTable", "dynamodb:DescribeTable", "dynamodb:DescribeContinuousBackups", "dynamodb:DescribeTimeToLive", "dynamodb:ListTagsOfResource"], ["arn:aws:dynamodb:${local.identity}:table/${local.prefix}-records"]]
    Images    = [["ecr:DescribeRepositories", "ecr:DeleteRepository", "ecr:ListTagsForResource"], [for suffix in ["runtime", "portal"] : "arn:aws:ecr:${local.identity}:repository/${local.prefix}-${suffix}"]]
    Secret    = [["secretsmanager:DeleteSecret", "secretsmanager:DescribeSecret", "secretsmanager:GetResourcePolicy"], [for name in concat(["mistral"], var.langfuse_enabled ? ["langfuse"] : []) : "arn:aws:secretsmanager:${local.identity}:secret:claims-demo/${var.run_id}/${name}-??????"]]
    Agent     = [["bedrock-agentcore:GetAgentRuntime", "bedrock-agentcore:ListTagsForResource", "bedrock-agentcore:DeleteAgentRuntime"], ["arn:aws:bedrock-agentcore:${local.identity}:runtime/claims_${var.run_id}-*"]]
    Cluster   = [["ecs:DescribeClusters", "ecs:DeleteCluster", "ecs:ListTagsForResource"], ["arn:aws:ecs:${local.identity}:cluster/${local.prefix}"]]
    Portals   = [["ecs:DescribeExpressGatewayService", "ecs:DeleteExpressGatewayService", "ecs:ListTagsForResource", "ecs:DescribeServices"], [for role in ["customer", "adjuster"] : "arn:aws:ecs:${local.identity}:service/${local.prefix}/${local.prefix}-${role}"]]
    Roles     = [["iam:GetRole", "iam:GetRolePolicy", "iam:ListInstanceProfilesForRole", "iam:ListAttachedRolePolicies", "iam:ListRolePolicies", "iam:DetachRolePolicy", "iam:DeleteRolePolicy", "iam:DeleteRole"], [for suffix in ["runtime", "infra", "customer-task", "adjuster-task", "customer-execution", "adjuster-execution"] : "arn:aws:iam::${local.account}:role/${local.prefix}-${suffix}"]]
    Logs      = [["logs:ListTagsForResource", "logs:DeleteLogGroup"], ["arn:aws:logs:${local.identity}:log-group:/claims-demo/${var.run_id}/*", "arn:aws:logs:${local.identity}:log-group:/aws/bedrock-agentcore/runtimes/claims_${var.run_id}-*"]]
    Discovery = [["logs:DescribeLogGroups", "cognito-idp:DescribeUserPoolDomain"], ["*"]]
  }
}
resource "aws_iam_role" "timer" {
  name               = "${local.name}-timer"
  assume_role_policy = local.trust.timer
}
resource "aws_iam_role" "worker" {
  name               = "${local.name}-worker"
  assume_role_policy = local.trust.worker
}
resource "aws_iam_role_policy" "start" {
  role = aws_iam_role.timer.name
  name = "StartOneProject"
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "codebuild:StartBuild", Resource = aws_codebuild_project.cleanup.arn }]
  })
}
resource "aws_iam_role_policy" "cleanup" {
  role = aws_iam_role.worker.name
  name = "DestroyOneRun"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Sid       = "StateKey", Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"]
      Resource  = aws_kms_key.demo["state"].arn
      Condition = { StringEquals = { "kms:ViaService" = "s3.us-east-2.amazonaws.com", "kms:CallerAccount" = local.account } }
      }, {
      # DynamoDB refreshes the encrypted seed items as the worker principal.
      Sid      = "SeedTableKey", Effect = "Allow", Action = ["kms:Decrypt"]
      Resource = aws_kms_key.demo["workload"].arn
      Condition = { StringEquals = {
        "kms:ViaService"                                  = "dynamodb.us-east-2.amazonaws.com"
        "kms:CallerAccount"                               = local.account
        "kms:EncryptionContext:aws:dynamodb:subscriberId" = local.account
        "kms:EncryptionContext:aws:dynamodb:tableName"    = "${local.prefix}-records"
      } }
      }], [for id, g in local.grants : { Sid = id, Effect = "Allow", Action = g[0], Resource = g[1] }], [{
      Sid                                    = "Login", Effect = "Allow"
      Action                                 = ["cognito-idp:DescribeUserPool", "cognito-idp:GetUserPoolMfaConfig", "cognito-idp:DescribeUserPoolClient", "cognito-idp:ListTagsForResource", "cognito-idp:GetGroup", "cognito-idp:AdminGetUser", "cognito-idp:AdminListGroupsForUser", "cognito-idp:DeleteUserPool", "cognito-idp:DeleteUserPoolClient", "cognito-idp:DeleteUserPoolDomain", "cognito-idp:AdminRemoveUserFromGroup", "cognito-idp:AdminDeleteUser", "cognito-idp:DeleteGroup"]
      Resource                               = "arn:aws:cognito-idp:${local.identity}:userpool/*"
      Condition                              = { StringEquals = { "aws:ResourceTag/RunId" = var.run_id } }
    }])
  })
}
