"""Offline repository checks shared by GitHub Actions and local contributors."""

import argparse
import json
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDES = (
    "AI_GUIDE",
    "LOCAL_SETUP",
    "DEMO_WALKTHROUGH",
    "AWS_DEPLOYMENT",
    "AWS_CLEANUP",
    "SECURITY",
    "TROUBLESHOOTING",
)


def files():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    )
    for name in filter(None, names.decode().split("\0")):
        path = ROOT / name
        if path.resolve() != path:
            raise SystemExit("Unexpected symbolic link in validation input")
        if path.is_file():
            yield path


def anchors(text):
    for heading in re.findall(r"^#{1,6}\s+(.+)$", text, re.M):
        yield re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")


def docs():
    paths = set(files())
    allowed = {ROOT}
    for path in paths:
        allowed.add(path)
        allowed.update(path.parents)
    errors = []
    for guide in GUIDES:
        if ROOT / f"docs/{guide}.md" not in paths:
            errors.append(f"Missing guide {guide}")
    entry = (ROOT / "AGENTS.md").read_text()
    if entry != (ROOT / "CLAUDE.md").read_text() or "(docs/AI_GUIDE.md)" not in entry:
        errors.append("Assistant instructions must agree and link to the shared guide")
    count = 0
    for path in sorted(paths):
        if path.suffix.lower() != ".md":
            continue
        fenced = False
        for line_no, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            if fenced:
                continue
            for link in re.findall(r"\]\(([^)]+)\)", line):
                uri = urlsplit(link.strip().strip("<>"))
                if uri.scheme or uri.netloc:
                    continue
                count += 1
                target = (path.parent / unquote(uri.path)).resolve() if uri.path else path
                if (
                    target not in allowed
                    or not target.is_relative_to(ROOT)
                    or (
                        uri.fragment
                        and target.suffix == ".md"
                        and unquote(uri.fragment) not in anchors(target.read_text())
                    )
                ):
                    errors.append(f"{path.relative_to(ROOT)}:{line_no} broken link {link}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Both assistant entry points agree. {count} local documentation links checked.")


# Each reviewed finding stays visible. Fail on additional occurrences or new rules.
def scan():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        for path in files():
            dest = source / path.relative_to(ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
        report = Path(tmp) / "scan.json"
        subprocess.run(
            [
                "trivy",
                "fs",
                "--offline-scan",
                "--skip-db-update",
                "--skip-java-db-update",
                "--skip-check-update",
                "--include-dev-deps",
                "--scanners",
                "vuln,secret,misconfig",
                "--no-progress",
                "--format",
                "json",
                "--output",
                str(report),
                ".",
            ],
            cwd=source,
            check=True,
        )
        check_results(json.loads(report.read_bytes())["Results"], source)


def check_results(results, source):
    app = "applications/python/"
    infra = "infrastructure/cloudformation/templates/"
    expected = {app + "uv.lock", app + "Dockerfile"}
    for root in ("control", "workload"):
        target = "infrastructure/terraform/" + root
        if not any(r["Target"] == target and r.get("MisconfSummary", {}).get("Successes") for r in results):
            raise SystemExit(f"Incomplete Terraform coverage for {root}")
    templates = list((source / infra).glob("*.yaml"))
    expected.update(p.relative_to(source).as_posix() for p in templates)
    if len(templates) < 6 or expected - {r["Target"] for r in results}:
        raise SystemExit("Incomplete Trivy coverage of the app lockfile, Dockerfile or templates")
    reviewed = {
        "application": "0024 0025 0033 0033 0034 0089 0098 0132",
        "cleanup": "0017 0024 0025",
        "portal": "0017",
        "workload": "0017 0024 0025 0033 0089 0132",
    }
    allowed = Counter(
        (infra + name + ".yaml", "AWS-" + rule)
        for name, rules in reviewed.items()
        for rule in rules.split()
    )
    allowed[app + "uv.lock", "pillow", "CVE-2026-137940", "MEDIUM"] = 1
    findings = Counter()
    for result in results:
        target = result["Target"]
        if result.get("Secrets"):
            raise SystemExit("Potential secret detected. Inspect privately.")
        for item in result.get("Vulnerabilities", []):
            findings[target, item["PkgName"], item["VulnerabilityID"], item["Severity"]] += 1
        for item in result.get("Misconfigurations", []):
            findings[target, item["ID"]] += 1
    for key, n in sorted(findings.items()):
        print(*key, "x", n)
    if findings - allowed:
        raise SystemExit("Unreviewed security findings. Review before sharing.")
    print(f"{sum(findings.values())} known findings. See docs/SECURITY.md.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("docs", "scan"))
    args = parser.parse_args()
    (docs if args.action == "docs" else scan)()
