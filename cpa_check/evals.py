"""Eval suite for CPA Check: run the agent on every synthetic case and score it.

Scores per case:
- verdict_correct: verdict equals the one in expected.json
- requests_correct: the agent asked for exactly the data the case needs, nothing more
- figures_verified: the accepted memo passed the guard (no figure, verdict or source the checks did not produce)
- faithfulness: Future AGI ai-evaluation faithfulness of the memo against the tool outputs
- guard_rejections: drafts the guard sent back before acceptance

Usage: python -m cpa_check.evals            # all cases
       python -m cpa_check.evals match zero_paid
"""
import json
import sys
import time
from pathlib import Path

from fi.evals import evaluate

from cpa_check.agent import run
from cpa_check.guard import citations_in, invalid_sources
from cpa_check.cli import load_env
from cpa_check.tracing import setup_tracing

CASES_DIR = Path("data/cases")
# One extra scenario reuses the demo data: the owner refuses to share the full export.
VARIANTS = {"owner_declines": ("partial_export", False, {"verdict": "needs_data", "requests": ["full_spend_export"]})}


def score(name, folder, approve_all, expected):
    cached = Path("runs/cases") / f"{name}.json"
    if cached.exists():
        return json.loads(cached.read_text())
    started = time.time()
    try:
        result = run(folder, expected["question"], lambda kind, reason: approve_all)
    except Exception as error:  # a model or quota error fails this case, not the suite
        return {"case": name, "verdict": None, "expected_verdict": expected["verdict"], "verdict_correct": False,
                "requests": [], "requests_correct": False, "figures_verified": False, "guard_rejections": 0,
                "rejection_reasons": [], "faithfulness": None, "seconds": round(time.time() - started, 1),
                "memo": "", "error": str(error)[:300]}
    final = result["final"] or {"verdict": None, "memo": ""}
    asked = [request["kind"] for request in result["requests"]]
    context = json.dumps(result["tool_outputs"])
    faith = evaluate("faithfulness", output=final["memo"], context=context) if final["memo"] else None
    known = set()
    for output in result["tool_outputs"]:
        citations_in(output, known)
    checks_run = {step["tool"] for step in result["steps"]}
    bad_sources = invalid_sources(final["memo"], known, checks_run)
    row = {
        "case": name,
        "verdict": final["verdict"],
        "expected_verdict": expected["verdict"],
        "verdict_correct": final["verdict"] == expected["verdict"],
        "requests": asked,
        "requests_correct": sorted(set(asked)) == sorted(expected["requests"]) and len(asked) == len(set(asked)),
        "figures_verified": result["final"] is not None,
        "sources_valid": not bad_sources,
        "invalid_sources": bad_sources,
        "guard_rejections": len(result["guard_rejections"]),
        "rejection_reasons": [error for rejection in result["guard_rejections"] for error in rejection["errors"]],
        "faithfulness": round(faith.score, 2) if faith else None,
        "seconds": round(time.time() - started, 1),
        "memo": final["memo"],
    }
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(row, indent=2))
    time.sleep(4)  # stay under the free tier's per-minute limit
    return row


def main(selected):
    load_env()
    provider = setup_tracing("cpa-check-evals")
    rows = []
    for folder in sorted(CASES_DIR.iterdir()):
        if selected and folder.name not in selected:
            continue
        expected = json.loads((folder / "expected.json").read_text())
        rows.append(score(folder.name, folder, True, expected))
        print(json.dumps({k: rows[-1][k] for k in ("case", "verdict", "verdict_correct", "requests_correct", "guard_rejections")}))
    for name, (base, approve, override) in VARIANTS.items():
        if selected and name not in selected:
            continue
        expected = dict(json.loads((CASES_DIR / base / "expected.json").read_text()), **override)
        rows.append(score(name, CASES_DIR / base, approve, expected))
        print(json.dumps({k: rows[-1][k] for k in ("case", "verdict", "verdict_correct", "requests_correct", "guard_rejections")}))
    out = Path("runs")
    out.mkdir(exist_ok=True)
    (out / "eval.json").write_text(json.dumps(rows, indent=2))
    lines = ["| Case | Verdict | Correct | Requests correct | Figures verified | Sources valid | Guard rejections | Faithfulness | Seconds |",
             "|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['case']} | {row['verdict']} | {'yes' if row['verdict_correct'] else 'NO'} | "
                     f"{'yes' if row['requests_correct'] else 'NO'} | {'yes' if row['figures_verified'] else 'NO'} | "
                     f"{'yes' if row.get('sources_valid') else 'NO'} | {row['guard_rejections']} | {row['faithfulness']} | {row['seconds']} |")
    total = len(rows)
    lines.append("")
    lines.append(f"Verdicts correct: {sum(r['verdict_correct'] for r in rows)}/{total}. "
                 f"Requests correct: {sum(r['requests_correct'] for r in rows)}/{total}. "
                 f"Accepted memos with every figure verified: {sum(r['figures_verified'] for r in rows)}/{total}. "
                 f"Memos citing only real sources: {sum(bool(r.get('sources_valid')) for r in rows)}/{total}.")
    (out / "eval.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    provider.shutdown()


if __name__ == "__main__":
    main(sys.argv[1:])

