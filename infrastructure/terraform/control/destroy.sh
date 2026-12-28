#!/usr/bin/env bash
# Embedded in CodeBuild after the immutable workload configuration is unpacked.
set -euo pipefail
export TF_VAR_disposable=true CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 TF_INPUT=0
[[ "$AWS_REGION" == us-east-2 && "$TF_VAR_run_id" =~ ^[a-f0-9]{16}$ ]] || exit 64
[[ "$STATE_BUCKET" == "claims-tf-$EXPECTED_ACCOUNT-$TF_VAR_run_id" ]] || exit 64
[[ "$STATE_KEY" == "runs/$TF_VAR_run_id/workload.tfstate" ]] || exit 64
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$EXPECTED_ACCOUNT" ]] || exit 64
# A missing state or permission error needs recovery, never an empty success.
aws s3api head-object --bucket "$STATE_BUCKET" --key "$STATE_KEY" --expected-bucket-owner "$EXPECTED_ACCOUNT" >/dev/null
curl --fail --silent --show-error --retry 3 -o terraform.zip https://releases.hashicorp.com/terraform/1.17.3/terraform_1.17.3_linux_amd64.zip
echo 'c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510  terraform.zip' | sha256sum -c -
unzip -q terraform.zip terraform
./terraform init -lockfile=readonly -no-color >init.log
# AgentCore creates this group itself. Capture the exact ID before deleting
# the runtime and never delete groups by a prefix alone.
# A partial apply can have a resource in state but no final runtime output.
runtime=$(./terraform state pull | python3 -c '
import json, sys
state = json.load(sys.stdin)
ids = {state.get("outputs", {}).get("runtime_id", {}).get("value")}
for resource in state.get("resources", []):
    if resource["type"] == "aws_bedrockagentcore_agent_runtime" and resource["name"] == "claims":
        ids.update(i["attributes"].get("agent_runtime_id") for i in resource["instances"])
ids.discard(None)
if len(ids) > 1:
    sys.exit(64)
print(next(iter(ids), ""))
')
if [[ -n "$runtime" ]]; then
  [[ "$runtime" =~ ^claims_${TF_VAR_run_id}-[a-zA-Z0-9]+$ ]] || exit 64
fi
for pass in 1 2; do
  ./terraform destroy -lock-timeout=15m -parallelism=2 -auto-approve -no-color >destroy.log
  ./terraform state list >inventory
  test ! -s inventory
  if [[ -n "$runtime" ]]; then
    group="/aws/bedrock-agentcore/runtimes/$runtime-DEFAULT"
    groups=$(aws logs describe-log-groups --log-group-name-prefix "$group" --query 'logGroups[].logGroupName' --output json)
    if python3 -c 'import json,sys; sys.exit(sys.argv[1] not in json.load(sys.stdin))' "$group" <<<"$groups"; then
      aws logs delete-log-group --log-group-name "$group"
    fi
  fi
done
echo 'Terraform workload state empty twice. Independent inventory verification required.'
