#!/usr/bin/env bash
# Run from a prepared checkout with Maven, Trivy and both patched base images cached.
set -euo pipefail
cd "$(dirname "$0")/.."
unset AWS_PROFILE AWS_REGION AWS_DEFAULT_REGION AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
unset AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_WEB_IDENTITY_TOKEN_FILE
unset CLAIMS_AWS_TABLE CLAIMS_EVIDENCE_BUCKET AGENTCORE_RUNTIME_ARN MISTRAL_SECRET_ARN MISTRAL_API_KEY GOOGLE_API_KEY GEMINI_API_KEY
export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_EC2_METADATA_DISABLED=true
export TRIVY_DISABLE_TELEMETRY=true TRIVY_SKIP_VERSION_CHECK=true
bash -n scripts/images.sh
python3 -IB scripts/test_ci_check.py
echo "CI_STAGE contracts"
../python/.venv/bin/python -IB claims-core/capture_contract.py
echo "CI_STAGE maven"
mvn -o -B -ntp clean verify
echo "CI_STAGE negative-http"
../python/.venv/bin/python -IB scripts/negative.py
echo "CI_STAGE source-scan"
trivy fs --quiet --offline-scan --skip-db-update --skip-java-db-update --skip-check-update \
    --skip-dirs .local --include-dev-deps --scanners vuln,secret,misconfig --exit-code 1 .
bash scripts/images.sh
bash agentcore-runtime/smoke-arm64.sh
