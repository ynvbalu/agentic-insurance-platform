locals {
  # Both implementations share the session table, Cognito schema, port and
  # HTTP health paths. The Java adapter pins Medium for both text and vision.
  model = var.implementation == "java" ? "mistral-medium-latest" : "mistral-small-latest"
  tracing = var.langfuse_enabled ? {
    LANGFUSE_ENABLED    = "true"
    LANGFUSE_SECRET_ARN = aws_secretsmanager_secret.langfuse[0].arn
  } : {}
  storage = {
    CLAIMS_AWS_TABLE       = aws_dynamodb_table.records.name
    CLAIMS_EVIDENCE_BUCKET = aws_s3_bucket.evidence.bucket
  }
  containers = { customer = "client_portal", adjuster = "adjuster_portal" }
}

resource "aws_bedrockagentcore_agent_runtime" "claims" {
  count              = local.runtime ? 1 : 0
  agent_runtime_name = "claims_${var.run_id}"
  role_arn           = aws_iam_role.service["runtime"].arn
  platform_version   = "V2"
  agent_runtime_artifact {
    container_configuration {
      container_uri = "${aws_ecr_repository.image["runtime"].repository_url}@${try(var.images.runtime, "")}"
    }
  }
  network_configuration { network_mode = "PUBLIC" }
  protocol_configuration { server_protocol = "HTTP" }
  environment_variables = merge(local.storage, local.tracing, { MISTRAL_SECRET_ARN = aws_secretsmanager_secret.mistral.arn, MISTRAL_MODEL = local.model })
  depends_on            = [aws_iam_role_policy.runtime]
}

resource "aws_cloudwatch_log_group" "portal" {
  for_each          = local.portals
  name              = "/claims-demo/${var.run_id}/${each.key}"
  kms_key_id        = var.evidence_key_arn
  retention_in_days = 1
}

resource "aws_ecs_express_gateway_service" "portal" {
  for_each                = local.portals
  cluster                 = aws_ecs_cluster.demo.arn
  service_name            = "${local.prefix}-${each.key}"
  execution_role_arn      = aws_iam_role.service["${each.key}-execution"].arn
  task_role_arn           = aws_iam_role.service["${each.key}-task"].arn
  infrastructure_role_arn = aws_iam_role.service["infra"].arn
  cpu                     = "512"
  memory                  = "2048"
  cpu_architecture        = "X86_64"
  health_check_path       = "/healthz"
  wait_for_steady_state   = true
  network_configuration   = [{ subnets = var.subnets, security_groups = null }]
  scaling_target          = [{ min_task_count = 1, max_task_count = 1, auto_scaling_metric = "AVERAGE_CPU", auto_scaling_target_value = 60 }]
  primary_container {
    image                  = "${aws_ecr_repository.image["portal"].repository_url}@${try(var.images.portal, "")}"
    container_port         = 8080
    aws_logs_configuration = [{ log_group = aws_cloudwatch_log_group.portal[each.key].name, log_stream_prefix = each.key }]
    dynamic "environment" {
      for_each = merge(local.storage, local.tracing, {
        PORTAL               = local.containers[each.key]
        PORTAL_ORIGIN        = lookup(var.origins, each.key, "https://bootstrap.invalid")
        COGNITO_DOMAIN       = "https://${aws_cognito_user_pool_domain.demo.domain}.auth.us-east-2.amazoncognito.com"
        COGNITO_CLIENT_ID    = aws_cognito_user_pool_client.portal[each.key].id
        COGNITO_USER_POOL_ID = aws_cognito_user_pool.demo.id
      }, each.key == "customer" ? { AGENTCORE_RUNTIME_ARN = aws_bedrockagentcore_agent_runtime.claims[0].agent_runtime_arn } : {})
      content {
        name  = environment.key
        value = environment.value
      }
    }
  }
  depends_on = [aws_iam_role_policy_attachment.infrastructure, aws_iam_role_policy.execution, aws_iam_role_policy.portal]
}

output "ingress" {
  value = { for k, v in aws_ecs_express_gateway_service.portal : k => v.ingress_paths }
}
output "repositories" {
  value = { for k, v in aws_ecr_repository.image : k => v.repository_url }
}
output "runtime_id" { value = one(aws_bedrockagentcore_agent_runtime.claims[*].agent_runtime_id) }
output "service_arns" { value = { for k, v in aws_ecs_express_gateway_service.portal : k => v.service_arn } }
output "client_ids" { value = { for k, v in aws_cognito_user_pool_client.portal : k => v.id } }
output "cluster_arn" { value = aws_ecs_cluster.demo.arn }
output "login_domain" { value = "https://${aws_cognito_user_pool_domain.demo.domain}.auth.us-east-2.amazoncognito.com" }
