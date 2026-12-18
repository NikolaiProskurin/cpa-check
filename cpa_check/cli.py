"""Run CPA Check on one evidence folder.

Usage:
  python -m cpa_check.cli data/cases/partial_export            # asks you before each data request
  python -m cpa_check.cli data/cases/partial_export --yes      # approves requests automatically
"""
import argparse
import json
import os
from pathlib import Path

from cpa_check.agent import run
from cpa_check.tracing import setup_tracing


def load_env(path=".env"):
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--question")
    parser.add_argument("--yes", action="store_true", help="approve data requests without asking")
    args = parser.parse_args()
    load_env()
    provider = setup_tracing("cpa-check")
    expected = json.loads((Path(args.folder) / "expected.json").read_text()) if (Path(args.folder) / "expected.json").exists() else {}
    question = args.question or expected.get("question", "Can I trust this week's CPA before I scale the campaign?")

    def approve(kind, reason):
        print(f"\nThe agent asks for: {kind}\n  Reason: {reason}")
        if args.yes:
            print("  Approved (--yes)")
            return True
        return input("  Hand it over? [y/N] ").strip().lower() == "y"

    print(f"Question: {question}")
    result = run(args.folder, question, approve)
    for step in result["steps"]:
        print(f"- {step['tool']} {json.dumps(step['args'])[:80] if step['args'] else ''}")
    if result["guard_rejections"]:
        print(f"\nGuard rejected {len(result['guard_rejections'])} draft(s):")
        for rejection in result["guard_rejections"]:
            print("  " + "; ".join(rejection["errors"]))
    final = result["final"] or {"verdict": "none", "memo": "The agent did not finish."}
    print(f"\nVerdict: {final['verdict']}\n\n{final['memo']}")
    out = Path("runs") / f"{Path(args.folder).name}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    provider.shutdown()


if __name__ == "__main__":
    main()

