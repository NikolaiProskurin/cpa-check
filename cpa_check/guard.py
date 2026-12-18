"""Guardrail on the agent's final memo: no figure, verdict or source may be invented.

Checks run in code before anything reaches the person:
1. Every money figure or percentage in the memo was produced by a check in this run.
2. The verdict is the one the checks support (confirmed / not_confirmed / cannot_confirm / needs_data).
3. The memo cites at least one file:row that a check returned.
4. Every bracketed source is either a file:row a check returned or check:<name> of a check that ran.
   (Added after the first eval run: 5 of 8 memos cited tool names and bare file names as sources.)
"""
import json
import re

DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?\b|\b(?:Dec(?:ember)?|Jan(?:uary)?)\s+\d{1,2}(?:,\s*\d{4})?")
CITATION = re.compile(r"[\w.]+\.(?:csv|json):[\w]+")
BRACKETED = re.compile(r"\[([^\]]+)\]")
FIGURE = re.compile(r"(?<![\w#:.-])(\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*\.\d+|\d+(?:\.\d+)?\s?%|\d[\d,]*\s?(?:USD|EUR))")


def numbers_in(value, found):
    if isinstance(value, bool):
        return found
    if isinstance(value, (int, float)):
        found.add(round(float(value), 2))
    elif isinstance(value, dict):
        for item in value.values():
            numbers_in(item, found)
    elif isinstance(value, list):
        for item in value:
            numbers_in(item, found)
    return found


def citations_in(value, found):
    if isinstance(value, str):
        found.update(CITATION.findall(value))
    elif isinstance(value, dict):
        for item in value.values():
            citations_in(item, found)
    elif isinstance(value, list):
        for item in value:
            citations_in(item, found)
    return found


def invalid_sources(memo, known_citations, checks_run):
    """Bracketed sources that no check returned, such as [compute_cpa] or [shop_orders.csv]."""
    allowed = set(known_citations) | {f"check:{name}" for name in checks_run}
    return [token.strip() for group in BRACKETED.findall(memo) for token in group.split(",")
            if token.strip() and token.strip() not in allowed]


def check_memo(memo, verdict, tool_outputs, supported_verdict, checks_run=()):
    errors = []
    allowed = set()
    for output in tool_outputs:
        numbers_in(output, allowed)
    text = DATE.sub(" ", memo)
    for match in FIGURE.finditer(text):
        raw = match.group(1)
        value = float(re.sub(r"[^\d.]", "", raw) or 0)
        if not any(abs(value - figure) <= 0.01 for figure in allowed):
            errors.append(f"Figure {raw.strip()} was not produced by any check")
    if verdict != supported_verdict:
        errors.append(f"Verdict '{verdict}' is not supported by the checks; they support '{supported_verdict}'")
    known_citations = set()
    for output in tool_outputs:
        citations_in(output, known_citations)
    cited = set(CITATION.findall(memo))
    if not cited & known_citations:
        errors.append("Memo must cite at least one file:row returned by a check, for example " + next(iter(sorted(known_citations)), "spend_export.csv:2"))
    unknown = invalid_sources(memo, known_citations, checks_run)
    if unknown:
        errors.append("These sources were not returned by any check: " + ", ".join(unknown)
                      + ". Cite file:row from tool results, or check:<name> for a computed figure (checks run: "
                      + ", ".join(sorted(checks_run)) + ").")
    return errors


def dumps(value):
    return json.dumps(value, ensure_ascii=False)

