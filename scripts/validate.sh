#!/usr/bin/env bash
# Run from a checkout with preinstalled tools, dependencies and a local Trivy DB.
set -euo pipefail
cd "$(dirname "$0")/.."
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
unset AWS_WEB_IDENTITY_TOKEN_FILE AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI
unset MISTRAL_API_KEY GOOGLE_API_KEY GEMINI_API_KEY CLAIMS_AWS_PYTHON CLAIMS_ENV_FILE CLAIMS_DATA_DIR
unset CLAIMS_TRACE_LOOPBACK_PORT LANGFUSE_SECRET_ARN LANGFUSE_PROJECT_ID LANGFUSE_SECRET_KEY
export LANGFUSE_ENABLED=false
export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
export AWS_EC2_METADATA_DISABLED=true LITELLM_LOCAL_MODEL_COST_MAP=True
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never PYTHONDONTWRITEBYTECODE=1
export TRIVY_DISABLE_TELEMETRY=true TRIVY_SKIP_VERSION_CHECK=true
py="$PWD/applications/python/.venv/bin/python"
export UV_PYTHON="$py"
for tool in git uv actionlint trivy gitleaks "$py"; do
    command -v "$tool" >/dev/null || { echo "Missing $tool. See docs/SECURITY.md."; exit 1; }
done
bash -n demo
for file in applications/python/deploy/aws/*.sh infrastructure/cloudformation/*.sh; do bash -n "$file"; done
actionlint -shellcheck= -pyflakes= .github/workflows/validation.yml
"$py" scripts/validate.py docs
(
    cd applications/python
    uv lock --check
    uv pip check --python "$py"
    .venv/bin/ruff check --no-cache ../../scripts scripts ../../infrastructure/common ../../infrastructure/terraform/scripts ../../infrastructure/terraform/tests ../../infrastructure/cloudformation/scripts ../../infrastructure/cloudformation/tests
    "$py" -m pytest -q -p no:cacheprovider --disable-warnings --tb=short
)
./demo aws plan >/dev/null
for command in status walkthrough test destroy cleanup-status resume-cleanup verify-cleanup; do
    ./demo aws "$command" --dry-run >/dev/null
done
(
    cd applications/python
    ./deploy/aws/preflight.sh >/dev/null
    ./deploy/aws/deploy.sh >/dev/null
    ./deploy/aws/deploy.sh --cleanup-only >/dev/null
    ./deploy/aws/deploy.sh --demo >/dev/null
)
echo 'Passed all 12 offline previews.'
for language in python java; do
    for engine in cloudformation terraform; do
        for action in plan preflight deploy; do
            ./demo "$action" --implementation "$language" --infra "$engine" >/dev/null
        done
        echo "Preview passed for $language on $engine"
    done
done
"$py" applications/python/scripts/security_scan.py --history
"$py" scripts/validate.py scan
