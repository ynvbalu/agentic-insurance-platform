#!/usr/bin/env bash
# Run after Maven verify. No registry push, port publishing, keys or external model.
set -euo pipefail
cd "$(dirname "$0")"
image=claims-java-runtime:step-1.8
classes=io/github/ynvbalu/claims/runtime
fixtures=../../../shared/data/sample-photos/CLM-93776584
# Image scanners may skip compressed Java dependencies. Inspect those before building.
echo "CI_STAGE runtime-archive"
python3 - <<'SCAN'
import io
import re
import zipfile

sensitive = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----\s+[a-zA-Z0-9+/=\s]{60,}-----END"
    rb"|sk-lf-[a-zA-Z0-9_-]{16,}"
    rb"|(?:AKIA|ASIA)[0-9A-Z]{16}"
)
forbidden = re.compile(
    r"(^|/)(langfuse[^/]*\.env$|\.env($|\.)|\.aws/|credentials$|id_rsa$|TestCertificates\.class$|ContainerSmoke[^/]*\.class$|.*\.webp$)"
)

def check_archive(source):
    with zipfile.ZipFile(source) as jar:
        for entry in jar.infolist():
            data = jar.read(entry)
            if forbidden.search(entry.filename) or sensitive.search(data):
                raise SystemExit("A credential pattern or test fixture was found in a service archive")
            if entry.filename.endswith(".jar"):
                check_archive(io.BytesIO(data))

for archive in ["target/claims-runtime.jar", "../customer-portal/target/claims-customer.jar",
                "../adjuster-portal/target/claims-adjuster.jar"]:
    with zipfile.ZipFile(archive) as app:
        libraries = app.namelist()
        for name in ("claims-observability", "secretsmanager", "opentelemetry-exporter-otlp"):
            if not any(re.fullmatch(r"BOOT-INF/lib/" + name + r"-[0-9].*\.jar", path) for path in libraries):
                raise SystemExit("Missing tracing dependency in " + archive)
        if any("claims-evals-" in path or "claims-experiments-" in path for path in libraries):
            raise SystemExit("Offline evaluation dependency in service archive")
    check_archive(archive)
print("Nested credential and fixture checks passed")
SCAN
stage=$(mktemp -d)
volume=
server=
worker=
cleanup() {
    if [[ -n "$worker" ]]; then docker rm -f "$worker" >/dev/null; fi
    if [[ -n "$server" ]]; then docker rm -f "$server" >/dev/null; fi
    if [[ -n "$volume" ]]; then docker volume rm "$volume" >/dev/null; fi
    rm -rf -- "$stage"
}
trap cleanup EXIT
mkdir -p "$stage/smoke/$classes"
cp target/test-classes/"$classes"/ContainerSmoke*.class "$stage/smoke/$classes/"
cp "$fixtures"/{0,1,2}.webp "$stage/smoke/"
chmod -R a+rX "$stage/smoke"
# Provision the patched base separately. No package download during the smoke test.
echo "CI_STAGE runtime-build"
base=claims-java-base:security
docker image inspect "$base" >/dev/null || {
    echo "Build the patched ARM64 base first (see docs/JAVA_MIGRATION.md)." >&2
    exit 1
}
docker buildx build --platform linux/arm64 --network none --build-arg RUNTIME_BASE="$base" --load -t "$image" .
platform=$(docker image inspect -f '{{.Os}}/{{.Architecture}}' "$image")
[[ "$platform" == linux/arm64 ]]
[[ "$(docker image inspect -f '{{.Config.User}}' "$image")" == 10001:10001 ]]
echo "Platform verified $platform"

volume=$(docker volume create)
options=(--platform linux/arm64 --network none --cap-drop ALL --security-opt no-new-privileges
         --mount "type=volume,src=$volume,dst=/data")
probe=(java -Dloader.path=/smoke -Dloader.main=io.github.ynvbalu.claims.runtime.ContainerSmoke
       -cp /app/runtime.jar org.springframework.boot.loader.launch.PropertiesLauncher)

# Use the shipped entrypoint for the first turn. Only the client is injected.
server=$(docker create "${options[@]}" "$image")
docker cp "$stage/smoke" "$server:/smoke"
# Wait for the shipped health check before launching a second JVM under QEMU.
start_ready() {
    docker start "$server" >/dev/null
    local deadline=$((SECONDS + 120))
    while (( SECONDS < deadline )); do
        case "$(docker inspect -f '{{.State.Running}} {{.State.Health.Status}}' "$server")" in
            "true healthy") return 0 ;;
            "true "*) sleep 1 ;;
            *) echo "container stopped before readiness" >&2; return 1 ;;
        esac
    done
    echo "readiness deadline exceeded" >&2
    return 1
}
echo "CI_STAGE start-readiness"
start_ready
echo "CI_STAGE first-turn"
docker exec "$server" "${probe[@]}" start
docker stop "$server" >/dev/null

# A separate JVM starts Spring with an offline model and only the saved volume.
echo "CI_STAGE resume"
worker=$(docker create "${options[@]}" --entrypoint java "$image" "${probe[@]:1}" resume)
docker cp "$stage/smoke" "$worker:/smoke"
docker start -a "$worker"
[[ "$(docker inspect -f '{{.State.ExitCode}}' "$worker")" == 0 ]]

# Cold start the unmodified service again. Replaying both turns needs no model.
echo "CI_STAGE replay-readiness"
start_ready
echo "CI_STAGE replay"
docker exec "$server" "${probe[@]}" replay
