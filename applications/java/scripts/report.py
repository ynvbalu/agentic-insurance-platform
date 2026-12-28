"""Render only allowlisted values from one completed Java demonstration."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def verify(condition):
    if not condition:
        raise SystemExit("Expected one complete, consistent synthetic manual-review case.")


def load_case(folder):
    database = (folder / "claims-java.sqlite3").resolve()
    verify(database.parent == folder.resolve() and database.is_file())
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as conn:
        conn.execute("BEGIN")
        def records(collection):
            rows = conn.execute("SELECT id, document FROM documents WHERE collection=?", (collection,))
            return {key: json.loads(value) for key, value in rows}
        sessions, packages, logs = map(records, ("java_sessions", "escalations", "claims_log"))
        candidates = []
        for session in sessions.values():
            key = session["claim"]["claimId"]
            if key in logs and key in packages and packages[key]["status"] == "resolved":
                candidates.append((session, packages[key], logs[key]))
    verify(len(candidates) == 1)
    return candidates[0]


def money(value):
    amount = Decimal(str(value))
    verify(amount.is_finite() and 0 <= amount <= 10_000_000)
    return f"&#36;{amount:,.2f}"


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%H:%M:%S")


def render(session, package, log):
    events = session["events"]
    verify(session["format"] == 2 and all(e["version"] == 1 for e in events))
    verify(package["claim_id"] == log["claim_id"] == session["claim"]["claimId"])
    verify(package["owner"] == session["owner"] and package["policy_number"] == log["policy_number"])
    verify(events[-1]["state"] == "completed" and events[-1]["outcome"]["status"] == "pending_review")
    verify(all(e["state"] == "waiting" for e in events[:-1]))
    receipt = session["receipts"][events[-1]["turnId"]]["completed"]
    edges = receipt["handoffs"]
    verify([e["from"] for e in edges] == ["intake", "assessment", "escalation"] and receipt["reply"])
    verify(all(e["context"]["claim"]["claimId"] == package["claim_id"] for e in edges))
    damage = json.loads(edges[1]["previousAgentResult"])
    cost = package["cost_estimate"]
    provenance = cost["part_provenance"]
    visible = sum(v["provenance"] == "photo_confirmed" for v in provenance.values())
    reported = sum(v["provenance"] == "claimed_only" for v in provenance.values())
    inferred = set(damage["inferredParts"])
    verify(not inferred.intersection(provenance))
    photos = len(package["evidence"]["photo_refs"])
    verify(photos == len(session["claim"]["evidence"]) == len(damage["photoDescriptions"]))
    verify(package["coverage_result"]["status"] == "covered")
    risk = {"clean": "Clean", "flagged": "Flagged"}.get(package["risk_result"]["risk_flag"], "Review")
    priority = {"low":"Low", "medium":"Medium", "high":"High"}[package["priority_result"]["priority"]]
    decision = log["final_decision"]
    verify(decision == "denied" or decision.startswith("approved:"))
    result = "Denied" if decision == "denied" else "Approved " + money(decision.split(":")[1])
    automated = log.get("adjuster_notes") == "Automated local synthetic approval"
    mode = "Automated adjuster action with user authorization" if automated else "Adjuster portal action"
    rows = "".join(f'<tr><td>{timestamp(e["recordedAt"])}</td><td>Turn {i}</td>'
                   f'<td>{len(e["evidence"])} photos</td><td>{"Submitted" if e["state"] == "completed" else "Waiting for details"}</td></tr>'
                   for i,e in enumerate(events,1))
    return f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Java claims walkthrough</title>
<style>
@page {{size:A4;margin:14mm}}
*{{box-sizing:border-box}}body{{margin:0 auto;max-width:690px;color:#163449;background:white;
font:15px/1.45 Arial,sans-serif;print-color-adjust:exact}}header{{border-top:7px solid #087568;padding:21px 0 14px}}
small,th{{font-size:11px;text-transform:uppercase;letter-spacing:1.3px;font-weight:bold;color:#08675d}}
h1{{font-size:32px;margin:4px 0}}h2{{font-size:18px;margin:20px 0 8px}}
aside{{padding:18px;background:#10364b;color:white;border-radius:8px;display:flex;justify-content:space-between}}
b{{display:block;font-size:19px}}table{{width:100%;border-collapse:collapse;text-align:left}}
td,th{{padding:7px 5px;border-bottom:1px solid #dce4e6}}section{{break-inside:avoid}}
article{{display:grid;grid-template-columns:148px auto;gap:10px;padding:10px 5px;border-bottom:1px solid #dce4e6}}
footer{{font-size:12px;color:#4d6570;margin-top:20px}}.result{{padding:15px;background:#e3f5ed;border-radius:8px;margin-top:18px}}
</style><header><small>Insurance claims &nbsp; / &nbsp; Java 21 &nbsp; / &nbsp; Local simulation</small>
<h1>From intake to a recorded decision</h1>
Google ADK &nbsp; · &nbsp; Scripted model responses &nbsp; · &nbsp; Synthetic data</header>
<aside><div>Repair estimate<b>{money(cost["estimated_cost_low"])} – {money(cost["estimated_cost_high"])}</b></div>
<div>Policy limit<b>{money(cost["policy_limit"])}</b></div><div>Deductible<b>{money(package["policy"]["coverage"]["deductible"])}</b></div></aside>
<h2>Customer timeline</h2><table><thead><tr><th>UTC</th><th>Event</th><th>Uploaded</th><th>State</th></tr></thead>
<tbody>{rows}</tbody></table>
<section><h2>Four agents and three handoffs</h2>
<article><strong>01 &nbsp; Intake</strong><span>Verified policy and collected {photos} photos. Coverage applies.</span></article>
<article><strong>02 &nbsp; Assessment</strong><span>Photo-confirmed parts · {visible}. Reported parts · {reported}.
Unpriced hypotheses · {len(inferred)}. Risk check &middot; {risk}.</span></article>
<article><strong>03 &nbsp; Escalation</strong><span>{priority} priority. The claim entered the adjuster queue for review.</span></article>
<article><strong>04 &nbsp; Reply</strong><span>Customer received a pending-review status before the decision.</span></article></section>
<section class="result"><small>Separate adjuster decision &nbsp; / &nbsp; {timestamp(log["logged_at"])} UTC</small>
<b>{result}</b>{mode}. No money moved.</section>
<footer>Source &nbsp; Java session events, handoffs, claim assessment and decision log in SQLite.
Identifiers, customer text, internal notes and photos are omitted.</footer></html>"""


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", default="fixture")
    args = parser.parse_args()
    verify(re.fullmatch(r"fixture|browser-[A-Za-z0-9]{6}", args.run))
    folder = ROOT / ".local" / args.run
    verify(folder.resolve().parent == ROOT / ".local")
    html = render(*load_case(folder))
    (folder / "report.html").write_text(html, encoding="utf-8")
    subprocess.run(["node", "-e", """
const {chromium}=require('playwright');
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const page=await browser.newPage();
    await page.route('**/*', route=>route.abort());
    await page.setContent(require('node:fs').readFileSync(0,'utf8'));
    await page.pdf({path:process.argv[1],preferCSSPageSize:true,printBackground:true});
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
""", str(folder / "report.pdf")], cwd=ROOT, input=html, text=True, check=True)
    print(f"Saved .local/{args.run}/report.html and report.pdf")
