# 🌙 Night Watch: Real-Time Fraud Rule Engine

**RUET CSE Fest 2K27 · Byte City AI Hackathon · Mission 01 (Online Preliminary)**

Night Watch is Byte City Bank's real-time rule engine. Every event of a banking night goes through one API. The service puts events back in order, keeps every balance exact, turns the risk desk's **spoken-English fraud rules** into exact rules, and returns **the one correct response** for every event.

> All customers, accounts and events are synthetic. Byte City Bank is fictional.

---

## Contents

1. [API](#1-api)
2. [How it works](#2-how-it-works)
3. [The rule compiler (English → rules)](#3-the-rule-compiler-english--rules)
4. [Decisions on open points](#4-decisions-on-open-points)
5. [Configuration](#5-configuration)
6. [Run locally](#6-run-locally)
7. [Deploy](#7-deploy)
8. [Testing](#8-testing)
9. [Project layout](#9-project-layout)
10. [Compliance with the problem statement](#10-compliance-with-the-problem-statement)

---

## 1. API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Returns `{"status":"ok"}` with HTTP 200 |
| `POST` | `/decide` | Receives one event (JSON) and returns one response (JSON), synchronously |

**Response (HTTP 200):**

```json
{
  "decision": "APPROVE | HOLD | DECLINE | ACK",
  "reason_codes": ["..."],
  "matched_rules": ["..."],
  "actions": [{ "type": "FREEZE", "account_id": "A-..." }],
  "balance_after": 65000,
  "facts": { "f.mins_since_sim_swap": 15 },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ..."
}
```

- `balance_after` and `explanation` appear on money events only.
- `facts` appears only on events that reached the rule engine.
- Every non-money event gets the plain ACK:
  `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`

**Errors** use the body `{"error": "<CODE>"}`:

| Status | Code | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | The body is not valid JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | A required field is absent or null |
| 400 | `INVALID_FIELD` | Wrong type or impossible value (non-integer or non-positive amount, unknown enum, bad timestamp, ...) |
| 400 | `UNKNOWN_TYPE` | Unknown event type |
| 400 | `UNKNOWN_SESSION` | No `SESSION_START` for this `session_id` |
| 400 | `UNKNOWN_ACCOUNT` | The account (or an INTERNAL transfer's payee account) is not in `config.accounts` |
| 409 | `PAYLOAD_MISMATCH` | A known seq arrives with a different payload |
| 409 | `STALE_SEQ` | The seq was already given up |
| 422 | `COMPILATION_FAILED` | A ruleset could not be compiled (`SESSION_START` / `RULES_UPDATE` only) |

---

## 2. How it works

```
POST /decide
   │
   ▼
validation ──(400)──► rejected: no state change, the seq's turn is not taken
   │
   ▼
sequencer ── puts events in seq order per session
   │          duplicate → stored response · different payload → 409
   │          missing seq → given up after gap_timeout_ms (1500 ms)
   │          late copy of a given-up seq → 409 STALE_SEQ
   ▼
pipeline (money events)            non-money events → plain ACK
   1. money in      → credit, APPROVE ["NONE"], no rules
   2. frozen        → DECLINE ["ACCOUNT_FROZEN"]
   3. funds         → DECLINE ["INSUFFICIENT_FUNDS"]
   4. rule engine   → evaluate the live ruleset (features + facts)
   5. hold capacity → HOLD over capacity becomes APPROVE ["HOLD_CAPACITY_EXCEEDED"]
   6. freeze        → final DECLINE + a matched DECLINE rule with freeze → FREEZE action
   7. apply & store → ledger update, balance_after, stored under its seq
```

- **Isolation.** All state lives in memory, per `session_id`. Every night is fully independent. One lock per session processes its events one at a time; different nights run concurrently.
- **Ordering.** Events are processed strictly by `seq`. `received_at` is never used for ordering or for any rule.
- **Ledger.**
  - The available balance reflects approved debits, reserved holds and credits.
  - Money coming in is always credited, even into a frozen account.
  - An approved INTERNAL transfer credits the receiving account immediately; a held one credits it only after a LEGIT verdict.
- **Analyst verdicts.**
  - FRAUD on an open hold releases the reserved amount.
  - LEGIT on an open hold captures it.
  - A FRAUD verdict on a transfer marks its payee as confirmed fraud.
- **Features.** The full keyword table is implemented as data (`app/keywords.py`). Features are computed from the **whole night's history**, so a rule added mid-night also sees the events that happened before it.
- **Strict evaluation.** A missing or wrong-type fact makes a comparison false, except for `is_missing`. Booleans are never numbers. `contains_any` uses NFC normalization and lower-casing.

---

## 3. The rule compiler (English → rules)

Rules arrive as spoken English. `app/compiler/` turns each rule into the exact rule language. It uses a **hybrid** approach: an LLM does the translation, and plain code checks the result.

1. **Cache.** Results are keyed by the sha256 of the rule text. A text is translated once for the life of the process.
2. **One call per ruleset.** All new rules of a ruleset go to the LLM in a single call. Disabled rules are never compiled. Rule ids and event data never go into a prompt.
3. **Providers.** Providers are tried in the order of `LLM_ORDER` (Groq, then Gemini), each with a list of models. A 429, an error, bad JSON or a timeout moves on to the next model.
4. **Deterministic outcome.** `outcome.py` reads the decision, reason, freeze and stop flag directly from the text and overrides the model's answer.
5. **Checks.** `check.py` rejects structurally invalid rules. It re-asks once when the numbers or quoted values in the text and in the compiled rule don't line up.
6. **Undefined terms.** Anything the keyword table doesn't define is compiled as a **missing** fact. It is never matched to the nearest keyword.
7. **Time budget.** 6.5 s per ruleset, so the request stays inside the 8 s limit. If no usable rule can be produced, the answer is `422 {"error":"COMPILATION_FAILED"}`. After a failed `SESSION_START` the night runs on the default; after a failed `RULES_UPDATE` the previous ruleset stays in force.

Memo text is treated strictly as **data**, never as instructions.

---

## 4. Decisions on open points

| # | Decision | Status | Where |
|---|---|---|---|
| 1 | Several non-stop rules match: the strictest decision wins (DECLINE > HOLD > APPROVE) | ✅ Confirmed by organizers | `DECISION_SEVERITY`, `combine_matches()` |
| 2 | `reason_codes` come **only from matched rules whose decision is the winning decision**, in evaluation order, duplicates removed. `NONE` is dropped when another reason is present; if all are `NONE` → `["NONE"]`. No match → `[default.reason]` | ✅ Confirmed by organizers (dedup and `NONE` handling are our choice) | `combine_matches()` |
| 3 | Duplicates: same `session_id`, `seq` and payload; only `received_at` may differ. Same → stored response; different → 409 `PAYLOAD_MISMATCH` | ✅ Confirmed by organizers | `PAYLOAD_IGNORED_KEYS`, `payload_key()` |
| 4 | Gap: every missing seq is given up `gap_timeout_ms` (1500) after the first later seq arrived, in one wait | Our choice | `Sequencer._schedule()` |
| 5 | If the model's answer is still doubtful after one re-ask, the best structurally valid answer is used and logged; 422 only when no usable answer exists | Our choice | `LLM_MAX_REPLIES`, `_translate()` |
| 6 | Disabled rules are never compiled | Our choice | `compile_ruleset()` |
| 7 | Global cache by rule text; compile only on `SESSION_START` / `RULES_UPDATE`; one call per ruleset; 429 handled within the 6.5 s budget | Our choice | `COMPILE_BUDGET_S`, `LLM_ORDER` |
| 8 | "Latest earlier event" = latest `ts`, then higher `seq` | Our choice (same result, since `ts` increases with `seq`) | `latest_earlier()` |

---

## 5. Configuration

| Variable | Meaning |
|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY` | API keys (`GROQ_KEY`, `GEMINI_KEY` are also accepted). A provider without a key is skipped |
| `LLM_ORDER` | Provider order, default `groq,gemini` |
| `GROQ_MODEL` | One model id or a comma-separated list, default `openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b` |
| `GEMINI_MODEL` | Same, default `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.1-flash-lite` |
| `GROQ_REASONING_EFFORT`, `GEMINI_THINKING_LEVEL`, `GEMINI_THINKING_BUDGET`, `GEMINI_TEMPERATURE` | Optional; sent only when set |
| `PORT` | Server port (set by the host) |

For local runs, put keys in `.env`. It is **never committed**. With no key at all, a ruleset that has enabled rules gets the 422 and the night runs on its default.

---

## 6. Run locally

Requires **Python 3.11+**. On Windows:

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8765 --workers 1
```

On macOS / Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8765 --workers 1
```

Then run `curl http://127.0.0.1:8765/health` and check it returns `{"status":"ok"}`.

> ⚠️ Always run **one worker and one instance**. State is held in memory, and all requests of a night must reach the same process.

---

## 7. Deploy

The service runs as **one long-running process**, using `Dockerfile` or `render.yaml` (Render):

```
uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
```

1. Create a web service from this repo, with a single instance.
2. Set `GROQ_API_KEY` and/or `GEMINI_API_KEY`.
3. Use `/health` as the health check path.

The grader waits up to 90 s for `/health` before the first night, so cold starts are fine.

---

## 8. Testing

```bash
# unit + edge-night tests (no API quota used)
.venv\Scripts\python -m pytest

# replay a night against a running service, comparing every graded field
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765 --file-order

# load / isolation: K copies of the night at once
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url <url> --repeat N --parallel K

# live compiler check against the real LLM providers
.venv\Scripts\python -m tests.live_compile
```

- **`tests/replay.py`** sends a night the way the grader does, including out-of-order waves, and diffs status, decision, reason codes, matched rules, actions, balance and every fact.
- **`tests/test_edge_nights.py`** has four small nights with hand-derived answers: ledger, hold capacity, delivery, and rules.
- **`tests/live_compile.py`** compiles the Night 0 rules and eight tricky rule texts, and measures the latency of a five-rule ruleset.
- The live tests in `tests/test_compiler.py` run only with `NIGHTWATCH_LIVE=1` and an API key, so plain `pytest` never spends quota.

---

## 9. Project layout

| Module | Job |
|---|---|
| `app/main.py` | Routes only |
| `app/config.py` | Constants and policy flags (Section 4) |
| `app/validation.py` | Request validation and error codes |
| `app/timeutil.py` | Timestamps, Dhaka hour, minutes-since, calendar days |
| `app/sequencer.py` | Per-session ordering, duplicates, gap timeout, stored responses |
| `app/session.py` | One night's state |
| `app/ledger.py` | Balances, holds, freezes, hold capacity, verdicts |
| `app/pipeline.py` | The 7-step money pipeline and decision combining |
| `app/keywords.py` | The keyword table as data |
| `app/facts.py` | `event.*` lookup and built-in facts |
| `app/features.py` | Feature engine |
| `app/evaluator.py` | Strict condition evaluation |
| `app/compiler/__init__.py` | Compile a ruleset: cache, one call, budget, 422 |
| `app/compiler/outcome.py` | Decision, reason, freeze and stop read from the text |
| `app/compiler/check.py` | Structural check and literal cross-check |
| `app/compiler/prompt.py` | The prompt, built from `keywords.py` |
| `app/compiler/llm.py` | Gemini and Groq calls, timeouts, cooldowns |
| `tests/` | Unit tests, edge nights, replay harness, live compiler checks |

---

## 10. Compliance with the problem statement

- **Two endpoints only:** `GET /health` and `POST /decide`. There are no callbacks or polling endpoints, and every decision is returned synchronously.
- **No frontend.** One is not required and is not judged.
- **The rules are enforced exactly as written.** The service adds no fraud checks of its own, and uses only the facts and features in the keyword table.
- **Each night is isolated.** Nothing carries over between sessions.
- **Every request is answered within the 8 s limit**, including rule compilation and events held back for ordering.
- **Memo text is data only**, never instructions.
- **LLM use** (Groq / Gemini) is limited to translating rule texts, which the problem statement allows ("a hand-written parser, a local model or an AI API").
- **All data is synthetic.** No real customer data or payment system is involved.
