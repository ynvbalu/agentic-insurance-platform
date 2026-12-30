"""Select a deployment. Offline unless the operator explicitly enables live access."""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infrastructure/terraform/scripts"))
from reporting import summary  # noqa: E402
from run_records import resolve  # noqa: E402

LANGUAGES = ("python", "java")
ENGINES = ("cloudformation", "terraform")
NEW = ("preflight", "plan", "deploy")
EXISTING = ("status", "destroy", "verify-cleanup")


def parse(argv):
    parser = argparse.ArgumentParser(prog="./demo", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in NEW + EXISTING:
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument(
            "--implementation", choices=LANGUAGES, required=name in NEW
        )
        command.add_argument("--infra", choices=ENGINES, required=name in NEW)
        if name in ("plan", "deploy"):
            command.add_argument(
                "--langfuse",
                action="store_true",
                help="Java only, use the same Langfuse project with a separate key for AWS tracing",
            )
        if name in EXISTING:
            command.add_argument("--run-id", required=True)
        if name != "plan":
            command.add_argument("--account", default=os.getenv("ACCOUNT"))
            mode = command.add_mutually_exclusive_group()
            mode.add_argument("--approve-live", action="store_true")
            mode.add_argument("--dry-run", action="store_true")
    for option in ("--implementation", "--infra", "--account", "--run-id"):
        if sum(a.split("=")[0] == option for a in argv) > 1:
            parser.error("Supply each selector only once")
    args = parser.parse_args(argv)
    if getattr(args, "langfuse", False) and args.implementation != "java":
        parser.error("--langfuse requires Java")
    return args


def cloudformation(action, args):
    return subprocess.call([str(ROOT / "demo"), "aws", action, *args], cwd=ROOT)


def preview(action, engine, language, langfuse=False):
    print(json.dumps(summary(engine, language, "preview")), flush=True)
    if action in EXISTING:
        print(
            f"Offline {action}. Verify ownership and compare with the original inventory."
        )
    elif engine == "cloudformation":
        return cloudformation(
            "plan",
            ["--implementation", language] + (["--langfuse"] if langfuse else []),
        )
    else:
        from image_inputs import image_builds, pricing

        print("Offline Terraform preview. No provider or account access.")
        print("Review identity, credits, quotas, inventory and model access first.")
        if langfuse:
            print(
                "Java Langfuse enabled. One disposable secret, scoped reads by both tasks and runtime."
            )
            print(
                "Outbound HTTPS. Verify project allowance and secret costs. Worker deletes without reading values."
            )
        print(
            "Four-hour controls, locked state, foundation, runtime, portals and login."
        )
        print("Pricing entries", len(pricing()["parts_pricing"]))
        for build in image_builds(
            {"RuntimeRepository": "runtime", "PortalRepository": "portal"},
            "0" * 40,
            language,
        ):
            print(build[6], build[4])
        print(
            "Verify the scheduled worker before workloads. Operator retires controls."
        )
        print("Use ./demo terraform rehearse for full mocked plans.")
    return 0


def main(argv):
    args = parse(argv)
    action = args.action
    engine, language = args.infra, args.implementation
    approved = getattr(args, "approve_live", False)
    langfuse = getattr(args, "langfuse", False)
    if action in EXISTING:
        record = resolve(args.run_id)
        if (engine and engine != record["infra"]) or (
            language and language != record["implementation"]
        ):
            raise ValueError("Wrong deployment selection")
        engine, language = record["infra"], record["implementation"]
        if args.account and args.account != record["account"]:
            raise ValueError("Account mismatch")
        if not approved:
            return preview(action, engine, language)
        if not args.account:
            raise ValueError("Confirm the original account")
        if engine == "cloudformation":
            if record["directory"] != ROOT / "applications/python/.local/aws-runs":
                raise ValueError(
                    "Restore the original run directory before live recovery"
                )
            return cloudformation(
                "cleanup-status" if action == "status" else action,
                ["--account", args.account, "--run-id", args.run_id],
            )
        import live

        result = live.run(
            action,
            account=args.account,
            implementation=language,
            run_id=args.run_id,
            revision=record["revision"],
            approved=True,
            directory=record["directory"].parent,
        )
    else:
        if not approved:
            return preview(action, engine, language, langfuse)
        if not re.fullmatch("[0-9]{12}", args.account or ""):
            raise ValueError("Expected account required")
        if engine == "cloudformation":
            return cloudformation(
                action,
                ["--implementation", language, "--account", args.account]
                + (["--langfuse"] if langfuse else []),
            )
        import live

        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        result = live.run(
            action,
            account=args.account,
            implementation=language,
            run_id=secrets.token_hex(8),
            revision=revision,
            approved=True,
            langfuse=langfuse,
        )
    print(json.dumps(result, sort_keys=True))
    return int(action in ("destroy", "verify-cleanup") and result["phase"] != "retired")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (Exception, KeyboardInterrupt) as exc:
        # SDK responses and provider diagnostics can contain credentials and resource IDs.
        print(
            f"Stopped safely ({type(exc).__name__}). Check selectors, private checkpoint, "
            "credentials and docs/TROUBLESHOOTING.md. Cleanup is unverified.",
            file=sys.stderr,
        )
        sys.exit(2)
