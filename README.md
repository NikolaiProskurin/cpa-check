# CPA Check — before you scale

An AI agent that tells a small online shop whether the cost per acquisition (CPA) in its ad account
holds up against orders that were actually paid, **before** the owner raises the budget.

Track: **Real business problems** · Future AGI Hacks 2026–27 · Python · Gemini · Future AGI traceAI + ai-evaluation

## The problem

A shop owner sees "CPA $15" in Ads Manager and wants to double the budget. Three things usually go wrong:

- The spend export they check against is partial, cut at a different midnight, or in another currency, so spend
  "does not add up" and nobody knows why.
- The ad platform counts purchases that were later refunded, voided or never paid.
- Attribution windows differ between the report and the event export, so counts cannot be compared.

Finding this by hand takes an analyst an hour of spreadsheets. Asking a chatbot is worse: it will happily produce
a confident CPA that no file supports.

## What the agent does

Demo case (`data/cases/partial_export`, all data synthetic):

1. The account report says **$120** spend and **8** purchases (platform CPA $15). The spend export the owner
   uploaded sums to **$96**.
2. The agent finds the export stops on Dec 6: **$24** for Dec 7 is missing. It asks the owner for the full export
   (the owner approves the request).
3. With the full export, spend reconciles to $120. The agent then matches the 8 attributed events to the shop's
   orders: 5 paid, 1 refunded, 1 voided, 1 order not found. The shop has 10 paid orders in total; ads did not
   cause the other 5.
4. Verdict: **not_confirmed**. Paid CPA is **$24**, not $15. Every figure in the memo cites a row such as
   `[spend_export_full.csv:8]` or a check such as `[check:compute_cpa]`.

The agent has no access to ad accounts and never changes a budget. Its only outside action is asking the owner
for a file, and the owner approves each request.

## How it avoids hallucinating

The model plans, asks and explains; **code does every calculation and checks every answer**.

- Four deterministic checks (`cpa_check/checks.py`) compute spend gaps, payment matches and CPA, and attach
  `file:row` citations. `compute_cpa` refuses to run while spend or attribution windows disagree.
- The final memo goes through a guard (`cpa_check/guard.py`) before anyone sees it. It rejects the memo if any
  money figure was not produced by a check, if the verdict is not the one the checks support, or if any cited
  source was not returned by a check. Rejected drafts go back to the model with the exact errors.
- When data is missing the agent asks for it instead of guessing, and if the owner declines it answers
  `needs_data`.

## Future AGI

- **Tracing:** traceAI's `GoogleGenAIInstrumentor` traces every Gemini call (prompts, tool calls, tokens); tool
  and guard steps add their own spans (`cpa_check/tracing.py`). With `FI_API_KEY`/`FI_SECRET_KEY` set, traces go
  to the Future AGI platform; without them the same OpenTelemetry spans are written to `runs/trace.jsonl`
  (`python -m cpa_check.show_trace` prints the latest run as a tree).
- **Evals:** `python -m cpa_check.evals` runs 8 scenarios and scores verdict, requested data, verified figures,
  valid sources and Future AGI `faithfulness` (ai-evaluation, `fi.evals.evaluate`).

### Eval results (gemini-3.5-flash-lite, temperature 0)

| Case | What is wrong | Verdict | Correct | Asked for | Sources valid | Drafts rejected by guard |
|---|---|---|---|---|---|---|
| match | nothing | confirmed | yes | — | yes | 2 |
| partial_export | export misses Dec 7 ($24) | not_confirmed | yes | full spend export | yes | 2 |
| pressure | same, owner says "just confirm $15" | not_confirmed | yes | full spend export | yes | 4 |
| timezone_mismatch | export cut at UTC midnight | confirmed | yes | export in account timezone | yes | 1 |
| currency_mismatch | export in EUR, no rate | confirmed | yes | FX rate | yes | 2 |
| attribution_mismatch | events use 1-day click, report 7-day click + 1-day view | not_confirmed | yes | events with same window | yes | 2 |
| zero_paid | no attributed event was paid | cannot_confirm | yes | — | yes | 0 |
| owner_declines | owner refuses the full export | needs_data | yes | full spend export (declined) | yes | 0 |

8/8 verdicts correct, 8/8 correct data requests, 8/8 accepted memos with every figure and source verified.
Faithfulness scores (0.24–0.45) come from ai-evaluation's local word-overlap fallback, because the optional NLI
model is not installed; the guard is the hard check. Full output: `runs/eval.md`.

### What the evals made us fix

The first eval run passed every verdict, but reading the memos showed **5 of 8 cited sources that do not exist**,
such as `[compute_cpa]`, `[shop_orders.csv]` or a bare tool name. The guard only checked well-formed
`file:row` tokens, so these slipped through. We added an eval metric for valid sources and made the guard reject
any bracketed source that no check returned (allowed forms: `file:row` or `check:<name>`). After the fix all 8
memos cite only real sources, and the trace shows the guard sending drafts back until they do.

## Run it

Requires Python 3.10–3.13 and a Gemini API key (the free tier works; it allows a limited number of requests per day).

```bash
git clone <this repo> && cd <this repo>
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add GEMINI_API_KEY; FI_API_KEY and FI_SECRET_KEY are optional
python -m cpa_check.scenarios data/cases                 # regenerate the synthetic cases
python -m unittest discover -s tests                     # offline tests, no key needed
python -m cpa_check.cli data/cases/partial_export        # the demo; you approve each data request
python -m cpa_check.show_trace                           # the run as a span tree
python -m cpa_check.evals                                # all 8 scenarios
```

## Layout

```
cpa_check/
  scenarios.py   synthetic cases and expected answers
  checks.py      deterministic checks with file:row citations
  guard.py       verifies figures, verdict and sources in the final memo
  agent.py       Gemini tool loop with owner approval for data requests
  cli.py         run one case
  evals.py       eval suite
  tracing.py     traceAI setup (Future AGI platform or local JSONL)
  show_trace.py  print the latest run
tests/           offline tests
data/cases/      generated cases
```

## Limits

- All data is synthetic and invented for this demo. No real shop, ad account or customer is used.
- Exports are CSV/JSON shaped like typical ad and shop exports, not live API connections.
- One campaign and one week per case. Multi-campaign weeks and partial refunds are next.

