"""Report only known validation milestones and failure categories to GitHub."""

import subprocess
import sys
import time

STAGES = {
    "contracts",
    "maven",
    "negative-http",
    "trace-privacy",
    "trace-outage",
    "source-scan",
    "amd64-build",
    "arm64-build",
    "client_portal-health",
    "adjuster_portal-health",
    "runtime-health",
    "amd64-scan",
    "arm64-scan",
    "runtime-archive",
    "runtime-build",
    "start-readiness",
    "first-turn",
    "resume",
    "replay-readiness",
    "replay",
}
REASONS = {
    "is busy. No process was stopped": "test port unavailable",
    "did not become healthy": "service health timeout",
    "Runtime startup timeout": "runtime startup timeout",
    "readiness deadline exceeded": "container health timeout",
    "container stopped before readiness": "container stopped",
    "HttpTimeoutException": "HTTP timeout",
    "ConnectException": "connection failed",
    "OutOfMemoryError": "JVM memory exhausted",
    "no space left on device": "runner disk exhausted",
    "AssertionError": "assertion failed",
    "There are test failures": "Maven tests failed",
    "Could not resolve dependencies": "dependency resolution failed",
    "FATAL": "tool error",
}


def check(command):
    stage = "initialization"
    reason = "command failed"
    start = time.monotonic()
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as child:
        for raw in child.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if line.startswith("CI_STAGE ") and line[9:] in STAGES:
                stage = line[9:]
                reason = "command failed"
                start = time.monotonic()
                print(f"Java validation | {stage}", flush=True)
            elif reason == "command failed":
                for signature, category in REASONS.items():
                    if signature in line:
                        reason = category
                        break
        code = child.wait()
    if code:
        elapsed = int(time.monotonic() - start)
        print(
            f"::error::Java validation | {stage} | {reason} | exit {code} | {elapsed}s"
        )
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(check(sys.argv[1:]))
