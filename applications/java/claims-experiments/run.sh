#!/usr/bin/env bash
# Run from any directory. No environment file, listener, remote exporter or live model.
set -euo pipefail
umask 077
compare=false
if [[ $# == 1 && $1 == --compare ]]; then
    compare=true
elif [[ $# != 0 ]]; then
    echo "Usage: run.sh [--compare]" >&2
    exit 2
fi
cd "$(dirname "$0")/../../.."
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_REGION AWS_DEFAULT_REGION AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
unset AWS_SESSION_TOKEN AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI
unset AWS_WEB_IDENTITY_TOKEN_FILE CLAIMS_AWS_TABLE CLAIMS_EVIDENCE_BUCKET AGENTCORE_RUNTIME_ARN
unset MISTRAL_SECRET_ARN MISTRAL_API_KEY GOOGLE_API_KEY GEMINI_API_KEY CLAIMS_MISTRAL_JUDGE_ENABLED
unset LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY LANGFUSE_PROJECT_ID LANGFUSE_BASE_URL LANGFUSE_HOST
unset CLAIMS_TRACE_LOOPBACK_PORT OTEL_EXPORTER_OTLP_ENDPOINT OTEL_EXPORTER_OTLP_HEADERS
export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_EC2_METADATA_DISABLED=true
export LANGFUSE_ENABLED=false
revision=$(git rev-parse --verify HEAD)
changes=$(git status --porcelain --untracked-files=normal)
if [[ -n "$changes" ]]; then revision="$revision-dirty"; fi

applications/python/.venv/bin/python -IB evaluations/validate_golden.py
cd applications/java
mvn -o -B -ntp -Poffline-experiments -pl claims-experiments -am \
    -Dtest=OfflineExperimentTest,ExperimentDashboardTest -Dexperiment.compare="$compare" -Dsurefire.failIfNoSpecifiedTests=false \
    -Dexperiment.revision="$revision" test
test -s claims-experiments/target/golden-results.json
test -s claims-experiments/target/golden-dashboard.html
echo "Local dashboard in applications/java/claims-experiments/target/golden-dashboard.html"
echo "Local results in applications/java/claims-experiments/target/golden-results.json"
