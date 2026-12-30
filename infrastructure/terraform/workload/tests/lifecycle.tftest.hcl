# One provider for both roots. Terraform keeps them in separate test states
# and tears down the application before its independent controls.
mock_provider "aws" {
  override_resource {
    target = aws_kms_key.demo["state"]
    values = { arn = "arn:aws:kms:us-east-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" }
  }
  override_resource {
    target = aws_kms_key.demo["workload"]
    values = { arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee" }
  }
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::000000000000:role/mock" } }
  mock_resource "aws_s3_bucket" { defaults = { id = "synthetic", arn = "arn:aws:s3:::synthetic" } }
  mock_resource "aws_codebuild_project" { defaults = { arn = "arn:aws:codebuild:us-east-2:000000000000:project/mock" } }
  override_resource {
    target = aws_secretsmanager_secret.langfuse[0]
    values = { arn = "arn:aws:secretsmanager:us-east-2:000000000000:secret:claims-demo/abcdef0123456789/langfuse-Abc123" }
  }
  mock_resource "aws_cognito_user_pool" { defaults = { id = "us-east-2_Test" } }
  mock_resource "aws_ecs_cluster" { defaults = { arn = "arn:aws:ecs:us-east-2:000000000000:cluster/demo" } }
  mock_resource "aws_bedrockagentcore_agent_runtime" { defaults = { agent_runtime_arn = "arn:aws:bedrock-agentcore:us-east-2:000000000000:runtime/claims_abcdef0123456789-demo" } }
  mock_resource "aws_ecr_repository" { defaults = { repository_url = "000000000000.dkr.ecr.us-east-2.amazonaws.com/demo" } }
}
variables {
  implementation   = "java"
  langfuse_enabled = true
  images = {
    implementation = "java"
    revision       = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    portal         = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    runtime        = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  run_id     = "abcdef0123456789"
  revision   = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  disposable = true
  pricing    = { hood = { part_cost = 600, labor_hours = 3 } }
}
run "controls" {
  module { source = "../control" }
  command = apply
  variables {
    langfuse_enabled = true
    started_at       = "2026-12-31T22:30:00Z"
  }
  assert {
    condition     = strcontains(aws_iam_role_policy.cleanup.policy, "/langfuse-??????") && !strcontains(aws_iam_role_policy.cleanup.policy, "GetSecretValue") && anytrue([for v in aws_codebuild_project.cleanup.environment[0].environment_variable : v.name == "TF_VAR_langfuse_enabled" && v.value == "true"])
    error_message = "Cleanup may remove the run secret without seeing its value."
  }
  assert {
    condition     = output.deadline == "2027-01-01T02:30:00Z" && output.workload_backend.encrypt && output.workload_backend.use_lockfile
    error_message = "Refuse to proceed without the independent timer and locked backend."
  }
}
run "foundation" {
  command = apply
  variables {
    audit_bucket     = run.controls.demo_security.audit_bucket
    evidence_key_arn = run.controls.demo_security.workload_key_arn
    stage            = "foundation"
  }
  assert {
    condition     = one(aws_secretsmanager_secret.langfuse).kms_key_id == var.evidence_key_arn && one(aws_secretsmanager_secret.langfuse).recovery_window_in_days == 0 && endswith(output.langfuse_secret, "/langfuse-Abc123")
    error_message = "The dedicated secret must be encrypted and disposable."
  }
  assert {
    condition     = aws_s3_bucket_logging.evidence.target_bucket == run.controls.demo_security.audit_bucket && aws_secretsmanager_secret.mistral.kms_key_id == run.controls.demo_security.workload_key_arn && length(output.repositories) == 2 && length(aws_dynamodb_table_item.seed) > 1 && aws_s3_bucket.evidence.force_destroy && alltrue([for r in aws_ecr_repository.image : r.force_delete])
    error_message = "Check seed, disposable storage and image repositories."
  }
}
run "runtime" {
  command = apply
  variables {
    audit_bucket     = run.controls.demo_security.audit_bucket
    evidence_key_arn = run.controls.demo_security.workload_key_arn
    stage            = "runtime"
  }
  assert {
    condition     = output.runtime_id != null && output.pool_id == run.foundation.pool_id && length(output.ingress) == 0
    error_message = "The foundation must persist through the runtime stage."
  }
}
run "portals" {
  command = apply
  variables {
    audit_bucket     = run.controls.demo_security.audit_bucket
    evidence_key_arn = run.controls.demo_security.workload_key_arn
    stage            = "portals"
    subnets          = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
  }
  override_resource {
    target = aws_ecs_express_gateway_service.portal["customer"]
    values = { ingress_paths = [{ access_type = "PUBLIC", endpoint = "customer.ecs.us-east-2.on.aws" }] }
  }
  override_resource {
    target = aws_ecs_express_gateway_service.portal["adjuster"]
    values = { ingress_paths = [{ access_type = "PUBLIC", endpoint = "adjuster.ecs.us-east-2.on.aws" }] }
  }
  assert {
    condition     = length(output.ingress) == 2 && alltrue([for client in aws_cognito_user_pool_client.portal : !client.allowed_oauth_flows_user_pool_client])
    error_message = "OAuth is disabled until both portals exist."
  }
}
run "login" {
  command = apply
  variables {
    audit_bucket     = run.controls.demo_security.audit_bucket
    evidence_key_arn = run.controls.demo_security.workload_key_arn
    stage            = "login"
    subnets          = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    origins          = { for role, paths in run.portals.ingress : role => "https://${one(paths).endpoint}" }
  }
  assert {
    condition = alltrue([for env in concat([aws_bedrockagentcore_agent_runtime.claims[0].environment_variables], [
      for service in aws_ecs_express_gateway_service.portal : { for item in service.primary_container[0].environment : item.name => item.value }
      ]) : env["LANGFUSE_ENABLED"] == "true" && env["LANGFUSE_SECRET_ARN"] == run.foundation.langfuse_secret &&
    length([for k in keys(env) : k if startswith(k, "LANGFUSE_")]) == 2])
    error_message = "Only an opt-in and secret reference belong in each container."
  }
  assert {
    condition = alltrue([for policy in concat(aws_iam_role_policy.runtime[*].policy, [for p in aws_iam_role_policy.portal : p.policy]) :
      length([for g in jsondecode(policy).Statement : g if try(g.Action == "secretsmanager:GetSecretValue" && g.Resource == output.langfuse_secret, false)]) == 1 &&
      length([for g in jsondecode(policy).Statement : g if try(g.Action == "kms:Decrypt" && g.Resource == var.evidence_key_arn &&
        g.Condition.StringEquals["kms:ViaService"] == "secretsmanager.us-east-2.amazonaws.com" &&
        g.Condition.StringEquals["kms:CallerAccount"] == local.account &&
      g.Condition.StringEquals["kms:EncryptionContext:SecretARN"] == output.langfuse_secret, false)]) == 1
      ]) && alltrue([for p in aws_iam_role_policy.execution : !strcontains(p.policy, "secretsmanager")]) && alltrue([for p in aws_iam_role_policy.portal :
    length([for g in jsondecode(p.policy).Statement : g if try(g.Action == "secretsmanager:GetSecretValue", false)]) == 1])
    error_message = "The runtime and two tasks need scoped read and decrypt. Execution roles need neither."
  }
  assert {
    condition     = alltrue([for k, v in aws_cognito_user_pool_client.portal : one(v.callback_urls) == "https://${k}.ecs.us-east-2.on.aws/auth/callback"]) && output.runtime_id == run.runtime.runtime_id
    error_message = "The same runtime must serve the correct portal callback configuration."
  }
}
