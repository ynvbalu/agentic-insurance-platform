"""Offline sharing check. Run from a Git checkout with Gitleaks on PATH."""

import argparse
import hashlib
import re
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[3]
ACCOUNT = re.compile(rb"(?<![a-zA-Z0-9])(?:[0-9]{12}|[0-9]{4}-[0-9]{4}-[0-9]{4})(?![a-zA-Z0-9])")
PRIVATE = re.compile(
    r"(?:^|/)(?:\.aws|\.local|\.adk|\.ssh|credentials|\.secrets|\.env(?!\.example$)[^/]*)(?:/|$)"
    r"|\.(?:key|pem|p12|pfx|log|sqlite3?|db|tfstate|tfvars)$"
    r"|(?:^|/)aws-(?:inventory|baseline)\.|deploy/aws/(?:demo\.yaml|start\.sh)$",
    re.I,
)
SECRET = re.compile(
    rb"(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|(?i:(?:mistral_api_key|aws_secret_access_key|aws_session_token|client_secret|password)[\"']?[ \t]*[:=][ \t]*[\"']?[a-z0-9_+/.=-]{16,})"
)


def risk(name, data):
    name = name.replace("Insurance_Claims_Java/", "applications/java/").replace("Insurance_Claims/", "applications/python/")
    if PRIVATE.search(name):
        return "private file"
    if name.lower().endswith(".pdf"):
        # Require independent review of changed PDFs, including embedded screenshots.
        reviewed = {
            "docs/demo/python-terraform-acceptance.pdf":
                "7cb3029cf938d061305772d164d27b419e2a182cb29e4102ea39a79cbdf63c91",
            "docs/demo/claim-trace-CB20.pdf":
                "45ac66ad024cf6a7b136ce63988549de7170d1dcd9374a9501a3a9922f2fe33a",
            "applications/python/docs/demo/Claims-Demo.pdf":
                "d462cd893208ae08ee3bb1595fd26ac99720b75e76f0101e0c50eb0e24503985",
            "applications/python/docs/demo/aws-manual-claim-5F14.pdf":
                "d7cc2a68a901901ec5ee7172b33985af17b2709db983f2b894264b372fb63bbf",
        }
        if hashlib.sha256(data).hexdigest() != reviewed.get(name):
            return "unreviewed PDF"
        reader = PdfReader(BytesIO(data))
        data += b"\n" + "\n".join(page.extract_text() for page in reader.pages).encode()
    if SECRET.search(data):
        return "credential"
    # Only the all-zero sentinel can appear in these specific mock/deny files.
    tf = "applications/java/deploy/terraform/"
    if name.startswith("infrastructure/terraform/"):
        relative = name.removeprefix("infrastructure/terraform/")
        name = tf + relative.removeprefix("workload/")
        if relative == "tests/test_pipeline.py":
            name = tf + "test_pipeline.py"
    synthetic = name in {
        tf + "control/tests/timer.tftest.hcl",
        tf + "tests/stages.tftest.hcl",
        tf + "tests/lifecycle.tftest.hcl",
        tf + "test_pipeline.py",
        tf + "control/versions.tf",
        tf + "versions.tf",
    }
    for match in ACCOUNT.finditer(name.encode() + b"\n" + data):
        if synthetic and match.group() == b"0" * 12:
            continue
        if match.group() != b"0" * 12 or not name.endswith(
            ("/tests/test_aws.py", "/tests/smoke_images.py")
        ):
            return "account identifier"
    return None


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def leaks(*args):
    # Suppress output even on errors. Paths and snippets can themselves be private.
    result = subprocess.run(
        ["gitleaks", *args, "--redact", "--no-banner", "--no-color"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError("Gitleaks failed")
    return result.returncode


def scan(history=False):
    problems = 0

    def check(label, name, data):
        nonlocal problems
        finding = risk(name, data)
        if finding:
            problems += 1
            print(f"{label}: possible {finding} (details withheld)")

    with tempfile.TemporaryDirectory() as folder:
        names = git("ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0")
        count = 0
        for raw in filter(None, names):
            name = raw.decode()
            path = ROOT / name
            if path.resolve() != path or not path.is_file():
                if not path.exists() and not path.is_symlink():
                    continue
                raise RuntimeError("Unexpected link or non-file")
            data = path.read_bytes()
            check("working copy", name, data)
            copy = Path(folder) / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(data)
            count += 1
        problems += leaks("dir", folder)
        print(f"Checked {count} shareable working files.")
    # Check staged bytes independently, even if edited again after staging.
    for raw in filter(
        None, git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z").split(b"\0")
    ):
        name = raw.decode()
        check("index", name, git("show", ":" + name))
    problems += leaks("git", "--staged")
    if history:
        seen = set()
        revisions = git("rev-list", "--all").splitlines()
        check("commit messages", "messages", git("log", "--all", "--format=%B"))
        for revision in revisions:
            for record in git("ls-tree", "-rz", revision.decode()).split(b"\0"):
                if not record:
                    continue
                meta, raw = record.split(b"\t", 1)
                _, kind, oid = meta.split()
                if kind != b"blob" or (raw, oid) in seen:
                    continue
                seen.add((raw, oid))
                data = git("cat-file", "blob", oid.decode())
                # Only the historical tutorial image had digits in its compressed pixels.
                if (
                    raw == b"ADK Tutorial/Images/08_intake_structured_claim_state.png"
                    and hashlib.sha256(data).hexdigest()
                    == "fec25c702dd3d32b0d2a6c0c0e7e07b1f584f846f988a3754b76913a9401b473"
                    and risk(raw.decode(), data) == "account identifier"
                ):
                    continue
                # Two reviewed historical fixtures used sequential mock account IDs.
                # Never exempt a new working file, staged change or other blob.
                if (
                    raw == b"Insurance_Claims/deploy/aws/tests/test_cleanup.py"
                    and oid
                    in {
                        b"0e99151d30075b1e5f828e8dd6cbe328343a79c3",
                        b"aa1f3101eabef230b9f3d01cf6f8c43bf265bb0a",
                    }
                    and risk(raw.decode(), data) == "account identifier"
                ):
                    print("Reviewed historical synthetic account fixture.")
                    continue
                check("history", raw.decode(), data)
        problems += leaks("git", "--log-opts=--all")
        print(f"Checked {len(revisions)} commits across local refs.")
    if problems:
        raise SystemExit("Sharing check failed. Review findings privately.")
    print("No unreviewed credential, private path or account matches detected.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true")
    try:
        scan(parser.parse_args().history)
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError):
        raise SystemExit("Scan incomplete. Check Git, Gitleaks and file access.") from None
