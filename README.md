# Night Watch

Real-time rule engine for Byte City Bank (RUET CSE Fest 2K27, AI Hackathon, Mission 01).

One HTTP service, two endpoints:

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` receives one event and returns one response.

Python 3.11+, FastAPI, uvicorn with **one worker**. All state is in memory, per `session_id`.

## Run locally

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8765 --workers 1
```

## Rule compiler

Each rule arrives as English. `app/compiler/` turns it into a compiled rule:

1. A cache keyed by sha256 of the rule **text**. A text is translated once for the life of the process.
2. All cache misses of a ruleset go to an LLM in **one** call, by index. Rule ids and event text never go into a prompt.
3. Providers are tried in the order of `LLM_ORDER`. A 429, an error, bad JSON or 3.5 s of silence moves on to the next one at once.
4. `outcome.py` reads decision, reason, freeze and stop from the text itself and overrides the model.
5. `check.py` rejects a rule that cannot run, and asks once more when numbers or quoted values of text and rule do not line up.
6. Budget: 6.5 s per ruleset, and never later than 7.3 s after the request arrived. Past that the answer is `422 {"error":"COMPILATION_FAILED"}`.

Both providers are called over plain HTTPS with `httpx`.

| Variable | Meaning |
|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY` | keys (`GROQ_KEY`, `GEMINI_KEY` are accepted too); a provider without a key is skipped |
| `LLM_ORDER` | provider order, default `groq,gemini` |
| `GROQ_MODEL` | one model id or a comma-separated list, default `openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b` |
| `GEMINI_MODEL` | same, default `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.1-flash-lite` |
| `GROQ_REASONING_EFFORT`, `GEMINI_THINKING_LEVEL`, `GEMINI_THINKING_BUDGET`, `GEMINI_TEMPERATURE` | optional; sent only when set |

Free tiers are small: on Groq one ruleset is about 4,000 tokens and each model allows
8,000 tokens a minute. So a provider is a list of models, each with its own
rate-limit bucket. A 429 rests that model for exactly as long as the reply says and
the call moves on to the next; a rest that ends inside the budget is waited out.

For local runs put them in `.env` (never committed). With no key at all, a ruleset
that has enabled rules gets the 422 and the night runs on its default.

## Decisions

Where the documents leave a choice open, this is what the service does. Each
one is a constant in `app/config.py` or one function.

| # | Decision | Where |
|---|---|---|
| 1 | Several non-stop rules match: the most severe decision wins (DECLINE > HOLD > APPROVE) | `DECISION_SEVERITY`, `combine_matches()` |
| 2 | `reason_codes`: matched reasons in evaluation order, duplicates removed, `NONE` dropped when another reason is present, all `NONE` gives `["NONE"]`; no match gives the default reason | `combine_matches()` |
| 3 | Duplicates compare the whole event except `received_at`; same gives the stored response, different gives 409 `PAYLOAD_MISMATCH` | `PAYLOAD_IGNORED_KEYS`, `payload_key()` |
| 4 | Gap: every missing seq is given up `gap_timeout_ms` (1500) after the first later seq arrived; one wait in total | `Sequencer._schedule()` |
| 5 | If the model's answer is still doubtful after one re-ask, the best structurally valid answer is used and logged; 422 only when a rule has no usable answer | `LLM_MAX_REPLIES`, `_translate()` |
| 6 | Disabled rules are never compiled | `compile_ruleset()` |
| 7 | Global cache by sha256 of the rule text; compiling only on `SESSION_START` and `RULES_UPDATE`; one call per ruleset for all new rules; a 429 is waited out when it ends inside the 6.5 s budget, otherwise the next model is tried | `COMPILE_BUDGET_S`, `GROQ_MODEL`, `GEMINI_MODEL`, `LLM_ORDER` |

## Test

```
.venv\Scripts\python -m pytest
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765 --file-order
.venv\Scripts\python -m tests.live_compile
```

`tests/replay.py` plays a night file against a running service and compares every
graded field. `--repeat N --parallel K` runs K copies at once and reports the
slowest response.

`tests/live_compile.py` calls the real providers: Night 0 rules next to the
published JSON, eight tricky texts, and the latency of a five-rule ruleset.
The live tests in `tests/test_compiler.py` run only with `NIGHTWATCH_LIVE=1` and a key,
so a plain `pytest` never spends quota.

Four small edge nights with hand-derived answers (ledger, hold capacity,
delivery, rules) are in `tests/test_edge_nights.py`.

## Layout

| Module | Job |
|---|---|
| `app/main.py` | routes only |
| `app/config.py` | constants and policy flags (the A10 assumptions) |
| `app/validation.py` | request validation and error codes |
| `app/timeutil.py` | timestamps, Dhaka hour, minutes-since, calendar days |
| `app/sequencer.py` | per-session ordering, duplicates, gap timeout, stored responses |
| `app/session.py` | one night's state |
| `app/ledger.py` | balances, holds, freezes, hold capacity, verdicts |
| `app/pipeline.py` | the 7-step money pipeline |
| `app/keywords.py` | the keyword table as data |
| `app/facts.py` | `event.*` lookup and built-in facts |
| `app/features.py` | feature engine |
| `app/evaluator.py` | strict condition evaluation |
| `app/compiler/__init__.py` | compile a ruleset: cache, one call, budget, 422 |
| `app/compiler/outcome.py` | decision, reason, freeze, stop read from the text |
| `app/compiler/check.py` | structural check and literal cross-check |
| `app/compiler/prompt.py` | the prompt, built from `keywords.py` |
| `app/compiler/llm.py` | Gemini and Groq calls, timeouts, cooldowns |
