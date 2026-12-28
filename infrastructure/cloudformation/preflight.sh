#!/usr/bin/env bash
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
python="${CLAIMS_AWS_PYTHON:-$dir/../../applications/python/.venv/bin/python}"
exec "$python" -B "$dir/scripts/aws_demo.py" preflight "$@"
