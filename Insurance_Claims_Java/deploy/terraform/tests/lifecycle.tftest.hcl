# One provider for both roots. Terraform keeps them in separate test states
# and tears down the application before its independent controls.
mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "000000000000" } }
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::000000000000:role/mock" } }
  mock_resource "aws_s3_bucket" { defaults = { id = "synthetic", arn = "arn:aws:s3:::synthetic" } }
  mock_resource "aws_codebuild_project" { defaults = { arn = "arn:aws:codebuild:us-east-2:000000000000:project/mock" } }
  mock_resource "aws_cognito_user_pool" { defaults = { id = "us-east-2_Test" } }
  mock_resource "aws_ecs_cluster" { defaults = { arn = "arn:aws:ecs:us-east-2:000000000000:cluster/demo" } }
  mock_resource "aws_bedrockagentcore_agent_runtime" { defaults = { agent_runtime_arn = "arn:aws:bedrock-agentcore:us-east-2:000000000000:runtime/claims_abcdef0123456789-demo" } }
  mock_resource "aws_ecr_repository" { defaults = { repository_url = "000000000000.dkr.ecr.us-east-2.amazonaws.com/demo" } }
}
variables {
  audit_bucket     = "test-access-log-destination"
  evidence_key_arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
  run_id           = "abcdef0123456789"
  revision         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  disposable       = true
  pricing          = { hood = { part_cost = 600, labor_hours = 3 } }
}
run "controls" {
  module { source = "./control" }
  command = apply
  variables {
    workload_key_arn = "arn:aws:kms:us-east-2:000000000000:key/bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
    started_at       = "2026-12-31T22:30:00Z"
    state_key_arn    = "arn:aws:kms:us-east-2:000000000000:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
  }
  assert {
    condition     = output.deadline == "2027-01-01T02:30:00Z" && output.workload_backend.encrypt && output.workload_backend.use_lockfile
    error_message = "Refuse to proceed without the independent timer and locked backend."
  }
}
run "foundation" {
  command = apply
  variables { stage = "foundation" }
  assert {
    condition     = length(output.repositories) == 2 && length(aws_dynamodb_table_item.seed) > 1 && aws_s3_bucket.evidence.force_destroy && alltrue([for r in aws_ecr_repository.image : r.force_delete])
    error_message = "Check seed, disposable storage and image repositories."
  }
}
run "runtime" {
  command = apply
  variables { stage = "runtime" }
  assert {
    condition     = output.runtime_id != null && output.pool_id == run.foundation.pool_id && length(output.ingress) == 0
    error_message = "The foundation must persist through the runtime stage."
  }
}
run "portals" {
  command = apply
  variables {
    stage   = "portals"
    subnets = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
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
    stage   = "login"
    subnets = ["subnet-aaaaaaaa", "subnet-bbbbbbbb"]
    origins = { for role, paths in run.portals.ingress : role => "https://${one(paths).endpoint}" }
  }
  assert {
    condition     = alltrue([for k, v in aws_cognito_user_pool_client.portal : one(v.callback_urls) == "https://${k}.ecs.us-east-2.on.aws/auth/callback"]) && output.runtime_id == run.runtime.runtime_id
    error_message = "The same runtime must serve the correct portal callback configuration."
  }
}
