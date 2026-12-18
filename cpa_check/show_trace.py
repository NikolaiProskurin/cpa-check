"""Print the latest agent run from runs/trace.jsonl as an indented tree, for screenshots and debugging.

Usage: python -m cpa_check.show_trace
"""
import json
from pathlib import Path


def main(path="runs/trace.jsonl"):
    spans = [json.loads(line) for line in Path(path).read_text().splitlines()]
    roots = [span for span in spans if span["name"] == "cpa_check.run"]
    if not roots:
        print("No agent run in", path)
        return
    root = roots[-1]
    children = {}
    for span in spans:
        if span["trace_id"] == root["trace_id"] and span["parent_id"]:
            children.setdefault(span["parent_id"], []).append(span)

    def show(span, depth):
        attributes = span["attributes"]
        seconds = (span["end_ns"] - span["start_ns"]) / 1e9
        detail = ""
        if span["name"] == "GenerateContent":
            calls = [value for key, value in attributes.items()
                     if key.startswith("gen_ai.output.") and key.endswith("tool_call.function.name")]
            if span["status"] == "ERROR":
                detail = "error, retried"
            else:
                detail = f"tokens={attributes.get('gen_ai.usage.total_tokens')} -> {', '.join(calls) or 'text'}"
        elif span["name"].startswith("tool."):
            detail = str(attributes.get("output.value", ""))[:110]
        print(f"{'  ' * depth}{span['name']}  {seconds:.1f}s  {detail}")
        for child in sorted(children.get(span["span_id"], []), key=lambda item: item["start_ns"]):
            show(child, depth + 1)

    print("input:", root["attributes"].get("input.value"))
    show(root, 0)


if __name__ == "__main__":
    main()

