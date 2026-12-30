locals {
  principals = merge({ infra = "ecs.amazonaws.com" }, local.runtime ? { runtime = "bedrock-agentcore.amazonaws.com" } : {}, {
    for role in setproduct(keys(local.portals), ["execution", "task"]) : join("-", role) => "ecs-tasks.amazonaws.com"
  })
  # DynamoDB decrypts its table key on behalf of the calling task or runtime.
  records_decrypt = {
    Sid      = "DecryptClaimsTable"
    Effect   = "Allow"
    Action   = "kms:Decrypt"
    Resource = var.evidence_key_arn
    Condition = {
      StringEquals = {
        "kms:ViaService"                                  = "dynamodb.us-east-2.amazonaws.com"
        "kms:CallerAccount"                               = local.account
        "kms:EncryptionContext:aws:dynamodb:subscriberId" = local.account
        "kms:EncryptionContext:aws:dynamodb:tableName"    = aws_dynamodb_table.records.name
      }
    }
  }
  records = {
    Effect   = "Allow"
    Action   = ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:ConditionCheckItem"]
    Resource = aws_dynamodb_table.records.arn
  }
  # Task roles and runtime only. No secret listing or secret value in a task definition.
  trace_read = flatten([for secret in aws_secretsmanager_secret.langfuse : [
    { Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = secret.arn },
    {
      Effect = "Allow", Action = "kms:Decrypt", Resource = var.evidence_key_arn
      Condition = { StringEquals = {
        "kms:CallerAccount"               = local.account
        "kms:ViaService"                  = "secretsmanager.us-east-2.amazonaws.com"
        "kms:EncryptionContext:SecretARN" = secret.arn
      } }
    }
  ]])
  photos    = "${aws_s3_bucket.evidence.arn}/photos/*"
  ecr_token = { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" }
  pull = { for key, repo in aws_ecr_repository.image : key => {
    Effect   = "Allow"
    Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    Resource = repo.arn
  } }
}
resource "aws_iam_role" "service" {
  for_each = local.principals
  name     = "${local.prefix}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [merge({
      Effect = "Allow", Principal = { Service = each.value }, Action = "sts:AssumeRole"
      }, each.key == "infra" ? {} : { Condition = merge({
        StringEquals = { "aws:SourceAccount" = local.account }
    }, each.key == "runtime" ? { ArnLike = { "aws:SourceArn" = "arn:aws:bedrock-agentcore:us-east-2:${local.account}:*" } } : {}) })]
  })
}
resource "aws_iam_role_policy_attachment" "infrastructure" {
  role       = aws_iam_role.service["infra"].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices"
}
resource "aws_iam_role_policy" "runtime" {
  count = local.runtime ? 1 : 0
  name  = "RunClaims"
  role  = aws_iam_role.service["runtime"].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(local.trace_read, local.evidence_key_grants.runtime, [local.records, local.records_decrypt, local.ecr_token, local.pull.runtime,
      { Effect = "Allow", Action = "kms:Decrypt", Resource = var.evidence_key_arn, Condition = { StringEquals = { "kms:ViaService" = "secretsmanager.us-east-2.amazonaws.com", "kms:EncryptionContext:SecretARN" = aws_secretsmanager_secret.mistral.arn } } },
      { Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = aws_secretsmanager_secret.mistral.arn },
      { Effect = "Allow", Action = "s3:GetObject", Resource = local.photos },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:CreateLogGroup"], Resource = "arn:aws:logs:us-east-2:${local.account}:log-group:/aws/bedrock-agentcore/runtimes/claims_${var.run_id}-*" }
    ])
  })
}
resource "aws_iam_role_policy" "execution" {
  for_each = local.portals
  name     = "PullAndLog"
  role     = aws_iam_role.service["${each.key}-execution"].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [local.ecr_token, local.pull.portal,
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.portal[each.key].arn}:*" }
    ]
  })
}
resource "aws_iam_role_policy" "portal" {
  for_each = local.portals
  name     = "Claims"
  role     = aws_iam_role.service["${each.key}-task"].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(local.trace_read, local.evidence_key_grants[each.key], [local.records, local.records_decrypt, {
      Effect = "Allow", Action = each.key == "customer" ? ["s3:GetObject", "s3:PutObject"] : ["s3:GetObject"], Resource = local.photos
      }], each.key == "customer" ? [{
      Effect   = "Allow", Action = "bedrock-agentcore:InvokeAgentRuntime"
      Resource = [aws_bedrockagentcore_agent_runtime.claims[0].agent_runtime_arn, "${aws_bedrockagentcore_agent_runtime.claims[0].agent_runtime_arn}/runtime-endpoint/DEFAULT"]
    }] : [])
  })
}

locals {
  evidence_key_grants = { for role in ["customer", "adjuster", "runtime"] : role => [{
    Effect   = "Allow"
    Resource = var.evidence_key_arn
    Action   = role == "customer" ? ["kms:Decrypt", "kms:GenerateDataKey"] : ["kms:Decrypt"]
    Condition = {
      StringEquals = { "kms:ViaService" = "s3.us-east-2.amazonaws.com", "kms:CallerAccount" = local.account }
      StringLike   = { "kms:EncryptionContext:aws:s3:arn" = local.photos }
    }
  }] }
}
