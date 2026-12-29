#!/usr/bin/env bash
# Separate foreground process. No launch or key access by default.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if [[ $# -ne 1 || ( "$1" != fixture && "$1" != live ) ]]; then
    echo "Choose fixture or live for an approved local synthetic run." >&2
    exit 2
fi
if [[ ${CLAIMS_ONLINE_EVAL_ENABLED:-false} != true || ${CLAIMS_MISTRAL_JUDGE_ENABLED:-false} != true || ${LANGFUSE_ENABLED:-false} != true ]]; then
    echo "Disabled. See claims-evals/README.md for the three opt-ins." >&2
    exit 2
fi
target=claims-evals/target
if [[ ! -s "$target/worker-classpath.txt" || ! -f "$target/classes/io/github/ynvbalu/claims/evals/OnlineEvaluations.class" ]]; then
    echo "Build with mvn -o -pl claims-evals -am package first." >&2
    exit 2
fi
exec java -cp "$target/classes:$(cat "$target/worker-classpath.txt")" io.github.ynvbalu.claims.evals.OnlineEvaluations "$1"
