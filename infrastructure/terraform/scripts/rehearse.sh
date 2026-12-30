#!/usr/bin/env bash
# Requires a local provider mirror. No registry fallback or cloud profile.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
: "${TF_MIRROR:?Set TF_MIRROR to a local Terraform filesystem mirror}"
[[ "$TF_MIRROR" = /* && -d "$TF_MIRROR/registry.terraform.io/hashicorp/aws" ]] || exit 2
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/infra/control" "$work/home"
mkdir -p "$work/infra"/{workload,scripts,tests}
cp workload/*.tf workload/.terraform.lock.hcl "$work/infra/workload/"
cp -R workload/tests "$work/infra/workload/"
cp scripts/*.py ../common/aws_tracing.py "$work/infra/scripts/"
cp tests/*.py "$work/infra/tests/"
cp -R control/*.tf control/.terraform.lock.hcl control/destroy.sh control/tests "$work/infra/control/"
python3 -IB - "$TF_MIRROR" "$work/config.tfrc" <<'PY'
import json, pathlib, sys
pathlib.Path(sys.argv[2]).write_text("provider_installation {\n filesystem_mirror {\n path = " + json.dumps(sys.argv[1]) + "\n }\n}\n")
PY
cd "$work/infra"
sandbox() {
    env -i PATH="$PATH" HOME="$work/home" CHECKPOINT_DISABLE=1 TF_INPUT=0 \
      AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null \
      AWS_EC2_METADATA_DISABLED=true TF_CLI_CONFIG_FILE="$work/config.tfrc" "$@"
}
bash -n control/destroy.sh
sandbox terraform fmt -check -recursive
for root in control workload; do
    sandbox terraform -chdir="$root" init -backend=false -lockfile=readonly -no-color >/dev/null
    sandbox terraform -chdir="$root" validate -no-color
    sandbox terraform -chdir="$root" test -no-color
done
sandbox python3 -B -c 'import sys,unittest; sys.path[:0]=["scripts","tests"]; unittest.main(module=None,argv=["test","discover","-s","tests","-v"])'
