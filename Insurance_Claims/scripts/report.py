"""Read one local claim and produce two offline views of the same allowlisted facts."""

import argparse
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from html import escape

from demo_evidence import ACTIONS, AGENTS, APP, HANDOFFS, TOOLS, complete_trace, data_dir, validate


def money(value):
    if type(value) not in (int, float) or not 0 <= value < 100_000_000:
        raise ValueError("Invalid amount")
    return f"${value:,.2f}"


def stamp(value):
    parsed = datetime.fromisoformat(value)
    if not parsed.tzinfo:
        raise ValueError("Time zone missing")
    return parsed.astimezone(UTC).strftime("%d %b %Y  /  %H:%M:%S UTC")


def label(value, allowed):
    return value.replace("_", " ").capitalize() if value in allowed else "Unavailable"


def read_run(db, selected):
    # Read a consistent snapshot. Do not fall back to a seeded claim or a previous approval.
    db.execute("BEGIN")
    sql = """SELECT json_extract(data,'$.claim_id') FROM documents
             WHERE collection='client_sessions' AND json_extract(data,'$.backend')='local'
             AND json_extract(data,'$.claim_id') IS NOT NULL"""
    args = ()
    if selected:
        sql += " AND json_extract(data,'$.claim_id')=?"
        args = (selected,)
    row = db.execute(sql + " ORDER BY rowid DESC LIMIT 1", args).fetchone()
    if not row or not re.fullmatch(r"CLM-[A-F0-9]{8,16}", row[0]):
        raise SystemExit("No matching local claim. Check the selected run and data directory.")
    cid = row[0]
    records = {
        k: json.loads(v)
        for k, v in db.execute(
            "SELECT collection,data FROM documents WHERE id=? AND collection IN ('escalations','claims_log','demo_evidence')",
            (cid,),
        )
    }
    claim = records.get("escalations")
    if not claim:
        raise SystemExit("Assessment is incomplete. Finish the current walkthrough first.")
    if any(record.get("claim_id") != cid for record in records.values()):
        raise ValueError("Mismatched claim")
    log = records.get("claims_log", {})
    if log and log.get("policy_number") != claim["policy_number"]:
        raise ValueError("Mismatched policy")
    evidence = records.get("demo_evidence", {})
    events = evidence.get("events", [])
    validate(events)
    status = claim["status"]
    decision = log.get("final_decision", "")
    resolved = status == "resolved"
    if resolved and re.fullmatch(r"approved:[0-9]{1,8}(?:\.[0-9]{1,2})?", decision):
        title = "Adjuster approved " + money(float(decision.split(":")[1]))
    elif resolved and decision == "denied":
        title = "Adjuster denied the claim"
    elif status in {"pending_review", "auto_approved", "auto_denied"}:
        title = {
            "pending_review": "Awaiting adjuster review",
            "auto_approved": "Automatic approval",
            "auto_denied": "Automatic denial",
        }[status]
    else:
        raise ValueError("Unverified decision")
    confirmed = evidence.get("confirmed") is True and resolved and decision == "approved:4859.0"
    cost = claim.get("cost_estimate") or {}
    coverage = claim["policy"]["coverage"]
    priority = label(
        (claim.get("priority_result") or {}).get("priority"), ("high", "medium", "low")
    )
    risk = label((claim.get("risk_result") or {}).get("risk_flag"), ("clean", "needs_closer_look"))
    covered = label(
        (claim.get("coverage_result") or {}).get("status"),
        ("covered", "not_covered", "needs_review"),
    )
    suggestion = label(
        (claim.get("recommendation") or {}).get("recommended_action"),
        ("approve", "deny", "needs_manual_review"),
    )
    estimate = (
        (money(cost["estimated_cost_low"]) + " - " + money(cost["estimated_cost_high"]))
        if cost
        else "Unavailable"
    )
    photos = len((claim.get("evidence") or {}).get("photo_refs", []))
    checks = [
        (
            "Evidence",
            f"{photos} photos recorded" + (" and verified" if events and photos == 3 else ""),
        ),
        (
            "Agent sequence",
            "4 agents / 3 handoffs verified"
            if complete_trace(events)
            else "Full trace unavailable",
        ),
        ("Decision record", "Resolved / one decision" if resolved else title),
        ("Adjuster queue", "Removal verified" if confirmed else "No saved check"),
        (
            "Customer portal",
            "Approval confirmed on screen" if confirmed else "No saved confirmation",
        ),
    ]
    if events:
        calls = sum(row[2] == "call" for row in events)
        returns = sum(row[2] == "return" for row in events)
        errors = sum(row[2] == "error" for row in events)
        checks.insert(2, ("Tool activity", f"{calls} calls / {returns} results / {errors} errors"))
    assessment = [
        ("Coverage", covered),
        ("Claim history", risk),
        ("Repair estimate", estimate),
        ("Policy limit", money(coverage["limits"])),
        ("Deductible", money(coverage["deductible"])),
        ("Priority", priority),
        ("System recommendation", suggestion),
    ]
    results = {
        "start_claim_intake": "Claim opened",
        "identify_policy": "Policy matched",
        "record_damage_evidence": f"{photos} photos recorded",
        "verify_coverage": covered,
        "check_claim_history": risk,
        "estimate_repair_cost": estimate,
        "classify_claim_priority": priority + " priority",
        "recommend_decision": suggestion,
        "package_for_adjuster": "Submitted for review"
        if resolved or status == "pending_review"
        else title,
    }
    timeline = []
    for when, author, action, code in events:
        who = AGENTS.get(author, "Handoff" if author == "workflow" else "Customer")
        if action == "handoff":
            detail = HANDOFFS[code]
        elif action == "call":
            detail = "Call   /   " + code
        elif action == "return":
            detail = "Result   /   " + results.get(code, TOOLS[code] + " returned")
        else:
            detail = ACTIONS[action]
        timeline.append((when, who, detail))
    if resolved and events:
        timeline.append((stamp(log["logged_at"]).split()[-2], "Adjuster", title))
    return dict(
        suffix=cid[-4:],
        title=title,
        assessment=assessment,
        checks=checks,
        timeline=timeline,
        queued=stamp(claim["queued_at"]),
        decided=stamp(log["logged_at"]) if resolved else None,
    )


def pages(run):
    yield (
        "Claim walkthrough",
        run["title"],
        [
            ("Agent assessment", run["assessment"]),
            ("End-to-end checks", run["checks"]),
        ],
    )
    timeline = run["timeline"]
    size = 18
    for i in range(0, len(timeline), size):
        yield (
            "Execution timeline",
            f"Events {i + 1} to {min(i + size, len(timeline))} of {len(timeline)}",
            [("Recorded order   /   UTC", timeline[i : i + size])],
        )


def notes(run, first):
    if first:
        if not run["timeline"]:
            yield "No saved ADK trace. Individual calls and handoffs cannot be replayed."
        yield "Review package   /   " + run["queued"]
        if run["decided"]:
            yield "Human decision   /   " + run["decided"]
    else:
        yield "Tool results summarize saved claim facts. Private messages and arguments are omitted."
    yield "Synthetic demonstration. No money moved."


def html_report(run):
    from report_style import CSS

    html = [
        '<!doctype html><html lang="en"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">""",
        "<title>Local claim walkthrough</title><style>" + CSS + "</style><main>",
    ]
    for n, (title, subtitle, sections) in enumerate(pages(run)):
        html.append(
            f"<article><header>LOCAL CLAIMS &nbsp; / &nbsp; DEMO <span>ENDING {run['suffix']}</span></header>"
        )
        html.append(f"<h1>{escape(title)}</h1><strong>{escape(subtitle)}</strong>")
        for heading, rows in sections:
            html.append(f"<h2>{escape(heading)}</h2><table>")
            for row in rows:
                html.append(
                    "<tr><th scope=row>"
                    + escape(row[0])
                    + "</th>"
                    + "".join("<td>" + escape(cell) + "</td>" for cell in row[1:])
                    + "</tr>"
                )
            html.append("</table>")
        html.extend("<p>" + escape(line) + "</p>" for line in notes(run, n == 0))
        html.append("</article>")
    return "".join(html) + "</main></html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--claim", help="Exact local claim ID (default: most recently started local claim)"
    )
    args = parser.parse_args()
    os.umask(0o077)
    database = data_dir() / "claims.sqlite3"
    if not database.is_file():
        raise SystemExit(
            "No local database. Check CLAIMS_DATA_DIR or complete a local walkthrough."
        )
    try:
        from report_style import pdf_report
    except ImportError:
        raise SystemExit(
            "Sync report dependencies from Insurance_Claims with uv sync --locked --all-packages --extra local-agent."
        ) from None
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            run = read_run(db, args.claim)
        html = html_report(run)
        pdf = pdf_report(run, list(pages(run)), notes)
        directory = APP / ".local/reports"
        directory.mkdir(parents=True, exist_ok=True)
        base = directory / ("claim-" + run["suffix"])
        base.with_suffix(".html").write_text(html, encoding="utf-8")
        base.with_suffix(".pdf").write_bytes(pdf)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit(
            "Could not verify or write this report. Check the local records and permissions."
        ) from None
    print(f"Saved .local/reports/{base.name}.html and .pdf under Insurance_Claims.")
    if not run["timeline"]:
        print("Saved records only. No live event trace was available.")


if __name__ == "__main__":
    main()
