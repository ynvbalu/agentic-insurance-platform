mock_provider "aws" {
  mock_resource "aws_cognito_user_pool" {
    defaults = { id = "us-east-2_Synthetic" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::000000000000:role/mock" }
  }
  mock_resource "aws_ecs_cluster" {
    defaults = { arn = "arn:aws:ecs:us-east-2:000000000000:cluster/mock" }
  }
  mock_resource "aws_ecr_repository" {
    defaults = { repository_url = "000000000000.dkr.ecr.us-east-2.amazonaws.com/mock" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
  mock_resource "aws_bedrockagentcore_agent_runtime" {
    defaults = { agent_runtime_arn = "arn:aws:bedrock-agentcore:us-east-2:000000000000:runtime/claims_abcdef0123456789-example" }
  }
}

variables {
  implementation = "java"
  images = {
    implementation = "java"
    revision       = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    portal         = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    runtime        = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  audit_bucket     = "claims-audit-000000000000-abcdef0123456789"
  evidence_key_arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
  run_id           = "abcdef0123456789"
  revision         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "foundation" {
  command = plan
  assert {
    condition     = length(aws_ecs_express_gateway_service.portal) == 0 && length(aws_bedrockagentcore_agent_runtime.claims) == 0 && length(aws_ecr_repository.image) == 2 && alltrue([for repo in aws_ecr_repository.image : repo.image_tag_mutability == "IMMUTABLE" && repo.image_scanning_configuration[0].scan_on_push])
    error_message = "Only create the foundation before the images are ready."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.evidence.restrict_public_buckets && aws_s3_bucket_versioning.evidence.versioning_configuration[0].status == "Enabled" && aws_dynamodb_table.records.hash_key == "collection" && aws_dynamodb_table.records.range_key == "id"
    error_message = "Evidence controls and claim keys must match both implementations."
  }
}

run "runtime" {
  command = plan
  variables { stage = "runtime" }
  assert {
    condition     = length(aws_ecs_express_gateway_service.portal) == 0 && aws_bedrockagentcore_agent_runtime.claims[0].platform_version == "V2"
    error_message = "Runtime stage starts only AgentCore V2."
  }
}

run "bootstrap" {
  command = plan
  variables {
    stage   = "portals"
    subnets = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
  }
  assert {
    condition     = length(aws_ecs_express_gateway_service.portal) == 2 && alltrue([for service in aws_ecs_express_gateway_service.portal : service.scaling_target[0].max_task_count == 1 && service.scaling_target[0].min_task_count == 1 && service.scaling_target[0].auto_scaling_metric == "AVERAGE_CPU" && service.scaling_target[0].auto_scaling_target_value == 60 && service.health_check_path == "/healthz"]) && alltrue([for c in aws_cognito_user_pool_client.portal : !c.allowed_oauth_flows_user_pool_client])
    error_message = "Start one task per role with OAuth off."
  }
}

run "login" {
  command = apply
  variables {
    stage   = "login"
    subnets = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    origins = { customer = "https://first.ecs.us-east-2.on.aws", adjuster = "https://second.ecs.us-east-2.on.aws" }
  }
  assert {
    condition     = aws_bedrockagentcore_agent_runtime.claims[0].environment_variables["MISTRAL_MODEL"] == "mistral-medium-3-5"
    error_message = "Java deployment pins Medium."
  }
  assert {
    condition     = alltrue([for role, client in aws_cognito_user_pool_client.portal : client.allowed_oauth_flows_user_pool_client && one(client.callback_urls) == "${var.origins[role]}/auth/callback" && one(client.logout_urls) == "${var.origins[role]}/signed-out"])
    error_message = "Each client must use its own origin."
  }
  assert {
    condition     = alltrue([for role, svc in aws_ecs_express_gateway_service.portal : contains([for e in svc.primary_container[0].environment : e.name], "AGENTCORE_RUNTIME_ARN") == (role == "customer") && !contains([for e in svc.primary_container[0].environment : e.name], "MISTRAL_SECRET_ARN")])
    error_message = "Only customer sees the runtime and neither sees Mistral."
  }
  assert {
    condition     = length(aws_secretsmanager_secret.langfuse) == 0 && !strcontains(jsonencode(aws_bedrockagentcore_agent_runtime.claims[0].environment_variables), "LANGFUSE") && alltrue([for p in aws_ecs_express_gateway_service.portal : !strcontains(jsonencode(p.primary_container[0].environment), "LANGFUSE")])
    error_message = "Tracing must be off by default."
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.portal["customer"].policy, "bedrock-agentcore:InvokeAgentRuntime") && !strcontains(aws_iam_role_policy.portal["adjuster"].policy, "bedrock-agentcore:") && !strcontains(aws_iam_role_policy.portal["adjuster"].policy, "s3:PutObject")
    error_message = "Adjuster must not call AgentCore or upload evidence."
  }
  assert {
    condition = alltrue([
      for policy in concat(aws_iam_role_policy.runtime[*].policy, [for role in ["customer", "adjuster"] : aws_iam_role_policy.portal[role].policy]) :
      length([for grant in jsondecode(policy).Statement : grant if try(grant.Sid, "") == "DecryptClaimsTable" && try(grant.Action == "kms:Decrypt" && grant.Effect == "Allow" && grant.Resource == var.evidence_key_arn && grant.Condition == {
        StringEquals = {
          "kms:ViaService"                                  = "dynamodb.us-east-2.amazonaws.com"
          "kms:CallerAccount"                               = var.expected_account
          "kms:EncryptionContext:aws:dynamodb:subscriberId" = var.expected_account
          "kms:EncryptionContext:aws:dynamodb:tableName"    = "claims-demo-${var.run_id}-records"
        }
      }, false)]) == 1
    ]) && alltrue([for p in aws_iam_role_policy.execution : !strcontains(p.policy, "kms:Decrypt")])
    error_message = "Only application roles may decrypt the exact run's DynamoDB table via the regional service."
  }
}

run "python" {
  command = apply
  variables {
    implementation = "python"
    stage          = "portals"
    subnets        = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    images = {
      implementation = "python"
      revision       = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      portal         = "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      runtime        = "sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    }
  }
  assert {
    condition     = aws_bedrockagentcore_agent_runtime.claims[0].environment_variables["MISTRAL_MODEL"] == "mistral-medium-3-5" && endswith(aws_bedrockagentcore_agent_runtime.claims[0].agent_runtime_artifact[0].container_configuration[0].container_uri, "@${var.images.runtime}")
    error_message = "Python must use the same Medium version as Java with its own scanned immutable runtime."
  }
  assert {
    condition     = alltrue([for s in aws_ecs_express_gateway_service.portal : endswith(s.primary_container[0].image, "@${var.images.portal}") && s.health_check_path == "/healthz"])
    error_message = "Both portals must use the same scanned portal image."
  }
}

run "reject_python_tracing" {
  command = plan
  variables {
    implementation   = "python"
    langfuse_enabled = true
  }
  expect_failures = [var.langfuse_enabled]
}
run "mixed_images" {
  command = plan
  variables {
    implementation = "python"
    stage          = "runtime"
  }
  expect_failures = [var.images]
}
run "unknown_language" {
  command = plan
  variables { implementation = "ruby" }
  expect_failures = [var.implementation]
}

run "invalid_stage" {
  command = plan
  variables { stage = "unknown" }
  expect_failures = [var.stage]
}
run "bad_subnets" {
  command = plan
  variables {
    stage   = "portals"
    subnets = ["subnet-aaaaaaaa", "subnet-aaaaaaaa"]
  }
  expect_failures = [var.subnets]
}
run "bad_origin" {
  command = plan
  variables {
    stage   = "login"
    subnets = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    origins = { customer = "https://first.ecs.us-east-2.on.aws", adjuster = "https://example.invalid" }
  }
  expect_failures = [var.origins]
}
run "invalid_run_id" {
  command = plan
  variables { run_id = "../other" }
  expect_failures = [var.run_id]
}

run "kms_permissions" {
  command = apply
  variables {
    stage            = "portals"
    subnets          = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    evidence_key_arn = "arn:aws:kms:us-east-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.portal["customer"].policy, "kms:GenerateDataKey") && !strcontains(aws_iam_role_policy.portal["adjuster"].policy, "kms:GenerateDataKey") && strcontains(aws_iam_role_policy.runtime[0].policy, "kms:Decrypt") && !strcontains(aws_iam_role_policy.runtime[0].policy, "kms:GenerateDataKey")
    error_message = "Only the uploading portal may generate keys."
  }
}
run "wrong_region_key" {
  command = plan
  variables { evidence_key_arn = "arn:aws:kms:us-west-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" }
  expect_failures = [var.evidence_key_arn]
}

run "reject_foreign_audit" {
  command = plan
  variables { audit_bucket = "unrelated-audit-destination" }
  expect_failures = [var.audit_bucket]
}
