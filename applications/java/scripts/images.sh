#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export TRIVY_DISABLE_TELEMETRY=true TRIVY_SKIP_VERSION_CHECK=true
container=
cleanup() {
    if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null; fi
}
trap cleanup EXIT
for arch in amd64 arm64; do
    target=aws-portal
    base=claims-java-portals-base:security
    modes=(client_portal adjuster_portal)
    if [[ "$arch" == arm64 ]]; then
        target=agentcore
        base=claims-java-base:security
        modes=(runtime)
    fi
    echo "CI_STAGE $arch-build"
    image=claims-java-$target:offline
    [[ $(docker image inspect -f '{{.Architecture}}' "$base") == "$arch" ]]
    docker buildx build --platform linux/"$arch" --load --network none --target "$target" \
        --build-arg JAVA_BASE="$base" -t "$image" .
    [[ $(docker image inspect -f '{{.Architecture}} {{.Config.User}}' "$image") == "$arch 10001:10001" ]]
    for mode in "${modes[@]}"; do
        echo "CI_STAGE $mode-health"
        start=$SECONDS
        container=$(docker run -d --network none --platform linux/"$arch" --cap-drop ALL \
            --security-opt no-new-privileges --memory=1g -e CLAIMS_AWS_IMAGE=0 -e PORTAL="$mode" "$image")
        for attempt in {1..90}; do
            [[ $(docker inspect -f '{{.State.Running}}' "$container") == true ]] || break
            [[ $(docker inspect -f '{{.State.Health.Status}}' "$container") == healthy ]] && break
            sleep 1
        done
        [[ $(docker inspect -f '{{.State.Health.Status}}' "$container") == healthy ]] || {
            docker logs "$container" 2>&1 | tail -25
            exit 1
        }
        if [[ "$mode" != runtime ]]; then
            page=chat.html
            [[ "$mode" == client_portal ]] || page=policies.html
            docker exec "$container" wget -q -O /dev/null "http://127.0.0.1:8080/$page"
        fi
        echo "$mode healthy in $((SECONDS-start))s, memory $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"
        cleanup
        container=
    done
    echo "CI_STAGE $arch-scan"
    trivy image --quiet --image-src docker --scanners vuln,secret --image-config-scanners misconfig,secret \
        --offline-scan --skip-db-update --skip-java-db-update --skip-check-update --exit-code 1 "$image"
    echo "$arch image scan passed"
done
