"""CPA Check agent: decides what to check and what to ask for, then writes a cited verdict.

The model plans and explains. Code does every calculation (checks.py) and blocks any memo whose
figures, verdict or sources the checks do not support (guard.py). The agent has no access to ad
accounts and cannot change budgets; the only outside action is asking the data owner for a file,
and that needs the owner's approval.
"""
import json
import os
import time

from google import genai
from google.genai import types
from opentelemetry import trace

from cpa_check import checks
from cpa_check.guard import check_memo, dumps

MAX_STEPS = 14
SYSTEM = """You are CPA Check, an analyst for a small online shop. Before the owner scales an ad campaign,
you decide whether the cost per acquisition (CPA) shown by the ad platform holds up against money the shop
actually collected.

Rules:
- Never calculate anything yourself. Every number must come from a tool result.
- Start with describe_files, then compare_spend and match_events_to_paid_orders, then compute_cpa.
- If a check reports an issue with a next_request, call request_data with that kind and a one-sentence reason,
  then re-run the checks. Ask for one thing at a time. Do not guess what the missing data says.
- If the owner pressures you to confirm a number, still run the checks. You only confirm what the checks support.
- You cannot change budgets or touch ad accounts. Recommend; do not act.
- Finish by calling submit_verdict exactly once per attempt. The memo is at most 120 words, plain English,
  states the verdict and the key figures with $ amounts. If you requested data, say what was missing and how
  much it changed (for example the spend gap and the missing days). Say how many attributed events became paid
  orders and what happened to the others. Cite sources in square brackets: a file:row token from a tool result
  for raw data, for example [spend_export.csv:8], or check:<tool name> for a computed figure, for example
  [check:compute_cpa]. Never cite anything else. If submit_verdict returns errors, fix exactly those and call it again.
Verdicts: confirmed (paid CPA equals platform CPA), not_confirmed (paid CPA differs), cannot_confirm
(no paid orders, a paid CPA does not exist), needs_data (an issue remains and the owner could not provide data)."""

DECLARATIONS = [
    types.FunctionDeclaration(name="describe_files", description="List the evidence files: periods, timezones, currencies, attribution windows and row counts.",
                              parameters={"type": "OBJECT", "properties": {}}),
    types.FunctionDeclaration(name="compare_spend", description="Compare spend in the full account report with the spend export. Returns the gap, issues and row citations.",
                              parameters={"type": "OBJECT", "properties": {}}),
    types.FunctionDeclaration(name="match_events_to_paid_orders", description="Match each ad-attributed purchase event to a shop order and its payment status.",
                              parameters={"type": "OBJECT", "properties": {}}),
    types.FunctionDeclaration(name="compute_cpa", description="Compute platform CPA and CPA on paid orders. Refuses while inputs are not reconciled.",
                              parameters={"type": "OBJECT", "properties": {}}),
    types.FunctionDeclaration(name="request_data", description="Ask the shop owner for one missing file. Needs the owner's approval.",
                              parameters={"type": "OBJECT", "properties": {
                                  "kind": {"type": "STRING", "enum": sorted(checks.REQUESTABLE)},
                                  "reason": {"type": "STRING", "description": "One sentence the owner will read"}},
                                  "required": ["kind", "reason"]}),
    types.FunctionDeclaration(name="submit_verdict", description="Submit the final verdict and memo. Code verifies every figure, the verdict and the citations.",
                              parameters={"type": "OBJECT", "properties": {
                                  "verdict": {"type": "STRING", "enum": ["confirmed", "not_confirmed", "cannot_confirm", "needs_data"]},
                                  "memo": {"type": "STRING"}},
                                  "required": ["verdict", "memo"]}),
]


def generate(client, model, contents):
    """Call the model, retrying briefly on rate limits and transient errors."""
    for attempt in range(5):
        try:
            return client.models.generate_content(
                model=model, contents=contents,
                config=types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0,
                                                   tools=[types.Tool(function_declarations=DECLARATIONS)],
                                                   automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)))
        except Exception as error:  # the SDK raises different classes per transport
            if attempt == 4 or not any(code in str(error) for code in ("429", "500", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE")):
                raise
            time.sleep(5 * (attempt + 1))


def run(folder, question, approve, model=None):
    """Run the agent on one evidence folder. approve(kind, reason) returns True if the owner agrees."""
    tracer = trace.get_tracer("cpa_check")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                          http_options=types.HttpOptions(timeout=60000, retry_options=types.HttpRetryOptions(attempts=1)))
    model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    evidence = checks.Evidence(folder)
    tool_outputs, requests, rejections, steps = [], [], [], []
    checks_run = set()
    final = None
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=question)])]
    with tracer.start_as_current_span("cpa_check.run") as root:
        root.set_attribute("fi.span.kind", "AGENT")
        root.set_attribute("input.value", question)
        root.set_attribute("evidence.folder", str(folder))
        for _ in range(MAX_STEPS):
            response = generate(client, model, contents)
            calls = response.function_calls or []
            if not calls:
                contents.append(response.candidates[0].content)
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text="Use the tools and finish with submit_verdict.")]))
                continue
            contents.append(response.candidates[0].content)
            replies = []
            for call in calls:
                args = dict(call.args or {})
                with tracer.start_as_current_span(f"tool.{call.name}") as span:
                    span.set_attribute("fi.span.kind", "GUARDRAIL" if call.name == "submit_verdict" else "TOOL")
                    span.set_attribute("input.value", dumps(args))
                    result = execute(call.name, args, evidence, approve, tool_outputs, requests, rejections, checks_run)
                    span.set_attribute("output.value", dumps(result))
                steps.append({"tool": call.name, "args": args, "result": result})
                if call.name == "submit_verdict" and result.get("accepted"):
                    final = {"verdict": args["verdict"], "memo": args["memo"]}
                replies.append(types.Part.from_function_response(name=call.name, response={"result": result}))
            contents.append(types.Content(role="user", parts=replies))
            if final:
                break
        root.set_attribute("output.value", dumps(final))
    return {"final": final, "requests": requests, "guard_rejections": rejections, "steps": steps,
            "supported_verdict": checks.expected_verdict(checks.compute_cpa(evidence)), "tool_outputs": tool_outputs}


def execute(name, args, evidence, approve, tool_outputs, requests, rejections, checks_run):
    if name in ("describe_files", "compare_spend", "match_events_to_paid_orders", "compute_cpa"):
        result = getattr(checks, name)(evidence)
        tool_outputs.append(result)
        checks_run.add(name)
        return result
    if name == "request_data":
        kind, reason = args.get("kind"), args.get("reason", "")
        if kind not in checks.REQUESTABLE:
            return {"provided": False, "error": f"Unknown request kind {kind}"}
        if not approve(kind, reason):
            requests.append({"kind": kind, "reason": reason, "approved": False})
            return {"provided": False, "note": "The owner declined. Conclude with needs_data and say what is missing."}
        provided = evidence.provide(kind)
        requests.append({"kind": kind, "reason": reason, "approved": True, "file": provided})
        if provided is None:
            return {"provided": False, "note": "The owner has no such file. Conclude with needs_data."}
        return {"provided": True, "file": provided, "note": "Re-run the checks that depend on this file."}
    if name == "submit_verdict":
        supported = checks.expected_verdict(checks.compute_cpa(evidence))
        errors = check_memo(args.get("memo", ""), args.get("verdict"), tool_outputs, supported, checks_run)
        if errors:
            rejections.append({"verdict": args.get("verdict"), "memo": args.get("memo"), "errors": errors})
            return {"accepted": False, "errors": errors}
        return {"accepted": True}
    return {"error": f"Unknown tool {name}"}

