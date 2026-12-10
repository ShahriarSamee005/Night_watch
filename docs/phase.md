# Night Watch: Combined Build Plan (phase.md)

RUET CSE Fest 2K27, Byte City AI Hackathon, Mission 01.
Merged from: the architect analysis, `Night_Watch_Dos_Donts_Traps.md`, and `Night_Watch_Build_Prompts.md`.

- **Part A** is the binding spec checklist (do's, don'ts, catches, traps, assumptions). Every phase prompt refers to it.
- **Part B** is the phased prompts for Claude Code, each with a checkpoint.
- If Part A ever conflicts with a PDF, **the PDF wins**.

**Stack:** Python 3.11+, FastAPI, uvicorn with ONE worker, all state in memory. Rule translation by **Gemini (free) with Groq (free) as fallback**, one call per ruleset. Deployed on Render (Docker) with a 5-minute pinger.

---

# Part A: Binding spec checklist

## A1. Do's

- Keep each `session_id` fully separate. Nothing carries over between nights.
- Process events in **`seq` order**, never in arrival order. Ignore `received_at` completely.
- A `RULES_UPDATE` applies to events **after it by `seq`**, even if it arrives before them over the network.
- Answer a duplicate (same `seq`, same payload) with **exactly your first answer**, even if the rules changed since. This includes a duplicate of a 422 and a duplicate `SESSION_START` (which must not reset the session).
- Follow the decision pipeline in this exact order:
  1. Money in → credit, `APPROVE`, `["NONE"]`, no rules
  2. Frozen account → `DECLINE`, `["ACCOUNT_FROZEN"]`
  3. Funds → `DECLINE`, `["INSUFFICIENT_FUNDS"]` (balance equal to amount is OK)
  4. Rule engine
  5. Hold capacity
  6. Freeze
  7. Apply and store
- Store the full history of the night from seq 1, whatever decision each event got. A rule added later must see everything that already happened tonight.
- In `facts`, include every built-in fact and feature that **any enabled rule** of the live ruleset reads, with `null` when missing. This applies on a default decision too.
- Return the plain ACK for every non-money event:
  `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`
- Include `balance_after` and `explanation` on every money event, including step 2 and step 3 declines.
- `GET /health` returns `{"status":"ok"}` with HTTP 200.
- Answer every `/decide` call within **8 seconds**, including events held back while waiting for a missing seq.
- Stay online until **12 Dec, 10:00 PM**.
- Treat memo text, payee names and all other event text as **data only**.
- Use exact enum spelling: upper case, underscores.
- Read the Participant Guidelines (not among the files analysed).

## A2. Don'ts

- Don't add your own fraud checks, however sensible.
- Don't "fix" a rule that looks like a mistake. Enforce the text exactly.
- Don't invent or compute anything the keyword table doesn't define (a "risk score", "failed logins in 15 minutes", `f.out_count_60m`). It is **missing**.
- Don't echo `event.*` fields in `facts`, even if a rule reads them.
- Don't include facts from disabled rules, or features no rule reads.
- Don't return 422 on purpose. It is **never** the expected answer.
- Don't wait forever for a missing event.
- Don't change any state on a 400. Don't store it. It does not take its seq's turn.
- Don't use `received_at` for ordering, windows or the hour.
- Don't return any status other than 200 / 400 / 409 / 422, or a non-JSON body. Never a 500.
- Don't run more than one process or instance. State must be shared by every request.
- Don't hard-code Night 0 answers. Hidden nights use other accounts, rules and thresholds.
- Don't put memo or name text into an LLM prompt.
- Don't send the rule `id` to the LLM. Ids can hint at the wrong purpose.
- Don't cache a compiled rule by rule id. Cache by text.

## A3. Rule language catches

- **Missing values:** for every operator except `is_missing`, a missing, null or wrong-type fact makes the leaf **false**. This includes `neq` and `not_in`.
- **`not` flips that false to true.** Intended.
- **Undefined = missing.** Anything not in the keyword table, or not applicable to the event (merchant category on a transfer), is missing.
- **Strict types:** booleans are not numbers. `counterparty.is_new eq 1` never matches. `7000` is not `"7000"`.
  - Python trap: `isinstance(True, int)` is `True`. Check `bool` first.
- **`in` / `not_in`:** an element of a different type never equals the fact.
- **Text comparison:**
  - `eq` / `neq`: case-sensitive, no trimming.
  - `contains_any`: Unicode **NFC** + lower-case on both sides, then substring. Matters for Bangla.
  - `contains_any` on a non-string fact is false.
  - An empty-string element matches any present string.
- **Empty lists and groups:** empty `all` → true; empty `any` → false; `in []` → false; `not_in []` → true; `contains_any []` → false.
- **`""` is present**, not missing.
- **Numbers** are whole and may exceed 32 bits.
- **Rule order:** lower `priority` first; ties by `id` in ascending codepoint order. `enabled: false` → skipped completely.
- **Stop rules:** a matching stop rule ends evaluation. A non-matching one has no effect.
- **Freeze** is only on DECLINE rules. Not said → false.
- **Rulesets are always well-formed.** No ruleset validation needed. At most 5 nesting levels.

## A4. Features and built-in facts

- **Look-alike names:**
  - `f.out_cnt_60m` vs `f.out_count_{10,15,20,25,30}m`. There is **no** `f.out_count_60m`.
  - `f.failed_25m` vs `f.failed_logins_{20,30,45,60}m`. There is **no** `f.failed_logins_25m`.
  - `f.card_30m`, `f.card_txn_15m`, `f.card_cnt_5m`, `f.card_count_10m`: all count card payments of the same card, different windows.
  - `f.out_sum_{15,30,60,90}m` vs `f.out_sum_30m_inc` (includes the current event).
  - `f.payers_60m` (current excluded) vs `f.senders_to_cp_60m` (current included).
  - `f.card_max_30m` (current excluded) vs `f.card_max_120m` (current included).
  - `f.cash_count_60m` is keyed by **customer**; `f.cashouts_10m` by **account**.
- **Features that INCLUDE the current event:** `f.agents_90m`, `f.card_max_120m`, `f.cp_senders_30m`, `f.out_sum_30m_inc`, `f.senders_15m`, `f.senders_to_cp_60m`. All others exclude it.
- **Empty value:** counts, sums, distinct counts → `0`. Max, last-value and "minutes since" → **missing**.
- **Keys:** account, customer, card, device or payee account. If the **current** event has no value at the key, the feature is **missing**, not 0. A past event with no value at the key never counts (an MFS cash-out has no `device_id`, so it never counts toward `f.dev_big_60m`).
- **Windows include both ends:** `[t − W, t]` on `ts`.
- **"Minutes since"** is whole minutes, rounded down.
- **History** = every valid, non-duplicate, processed event of the night in seq order, **whatever its decision** (declined, frozen and insufficient-funds events count). Lost, invalid and duplicate events are not in it.
- **Features are computed only for events that reach the rule engine** (step 4).
- **Odd features:**
  - `f.cust_amt_60m` sums over transfers **and logins**; logins have no amount and are skipped.
  - `f.dev_big_60m`: amount **at least 10000**.
  - `f.small_card_10m`: amount **at most 100**.
  - `f.out_new_sum_90m`: only transfers whose `first_seen` is missing or null.
  - `f.last_memo` covers transfers only; `f.last_out_memo` covers transfers and MFS cash-outs.
- **Built-in facts:**
  - `account.balance`: **available** balance just before this event (after reserved holds). Money-out only.
  - `txn.hour`: Dhaka clock hour (0–23) of `ts`. Money-out only.
  - `txn.geo_is_home`: only on money-out events that carry a geo (transfer, MFS cash-out). Missing on card and bill payments.
  - `txn.amount_pct_of_monthly_avg` = `floor(amount × 100 / max(1, avg_monthly_out))`. `avg_monthly_out` can be 0.
  - `counterparty.*`: transfers only.
  - `counterparty.first_seen_days`: **calendar days in Dhaka**; missing if `first_seen` is null.
  - `counterparty.mins_since_beneficiary_add`: same customer, `beneficiary.account_id == counterparty.account_id`; missing if never.
  - `counterparty.confirmed_fraud`: true after a FRAUD verdict on **any** earlier transfer to that payee.

## A5. Facts in the response

- Include facts from **every enabled rule**, including rules after a stop rule that were never evaluated.
- Step 2 (frozen) and step 3 (insufficient funds) responses never reached the rules: omit `facts` or send `{}`.
- Names not in the keyword table are not graded: leave them out.

## A6. Money and pipeline

- `APPROVE` debits. `HOLD` reserves (lowers available balance). `DECLINE` changes nothing.
- **Money in is always credited, even into a frozen account.**
- **INTERNAL transfers:** approved → receiver credited immediately; held → receiver credited only on a LEGIT verdict.
- **Hold capacity:**
  - Per **Dhaka clock hour of the held event's `ts`**.
  - Only final HOLDs use capacity; a HOLD turned into APPROVE doesn't.
  - Capacity never comes back within the hour.
  - Over capacity → `APPROVE`, `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` **unchanged**, amount debited.
- **Freeze:**
  - Only if the **final** decision is DECLINE **and** a matched DECLINE rule said to freeze.
  - Lasts the rest of the night.
  - `actions` = `[{"type":"FREEZE","account_id":...}]`, otherwise `[]`.
- **The default** can be APPROVE, HOLD or DECLINE. Nothing matched → `[default.reason]`.
- **Analyst verdicts** (response is the plain ACK):
  - FRAUD on an open hold → release the reserved amount.
  - LEGIT on an open hold → final debit, and credit the receiver on INTERNAL.
  - No money effect if the event wasn't a HOLD, was already resolved, was never processed, was given up, is in the future, or isn't a money event.
  - FRAUD on a TRANSFER marks its payee as confirmed fraud **whatever you decided**.
  - A repeated verdict changes nothing more.

## A7. Ordering, delivery and validation

- `seq = 1` is always `SESSION_START`; the grader waits for its ACK. `seq = N` is `SESSION_END`.
- `ts` is strictly increasing with `seq`.
- **Gap timeout:** 1500 ms of real time, then give up the missing seq and continue.
- **A held-back event is answered inside its own HTTP request.** Several gaps in a row can stack waits, so no request may wait past 6 s.
- **Late copy of a given-up event** (arrives 4 s or more later) → `409 STALE_SEQ`.
- **Same seq, different payload** → `409 PAYLOAD_MISMATCH`.
- **A 400 does NOT take its seq's turn.** The grader may send a valid one later, or never.
- **A 422 DOES take its seq's turn.**
  - After a failed `SESSION_START`: the night exists with config, accounts and the default, but no rules.
  - After a failed `RULES_UPDATE`: the previous ruleset stays.
- **Rush hour:** about 30 requests at once, several nights in parallel.
- **If you answer after 8 s,** the grader treats the event as having no money effect, so your state and the grader's diverge.
- **Validation errors (each invalid test event has exactly one problem):**
  - `400 MALFORMED_JSON`: not valid JSON, or not a JSON object.
  - `400 MISSING_FIELD`: a required field is absent **or null**. Exceptions: `memo` may be absent or null; `counterparty.first_seen` may be null but its key is required.
  - `400 INVALID_FIELD`: wrong type or impossible value (non-integer or non-positive amount, unknown rail, malformed timestamp…).
  - `400 UNKNOWN_TYPE`
  - `400 UNKNOWN_SESSION`
  - `400 UNKNOWN_ACCOUNT`: a money event's `account_id`, or an INTERNAL transfer's `counterparty.account_id`, not in `config.accounts`.
- **Timestamps:** always `YYYY-MM-DDTHH:MM:SS+06:00`.
- **Unknown extra fields:** ignore.

## A8. Scoring

| Dimension | Marks |
|---|---|
| Facts & features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |

- Graded against your **own** night; one mistake is not re-counted on every later event.
- Rules are graded by their effect; a wrong translation costs marks on every event it touches.
- Applying the official rules exactly scores 1 on Taka, **even when they stop an honest customer**. Night 0's `saved_reference` is −22,500 (−1.5 × the held 15,000 transfer). Declining everything scores 0.
- About 46 marks (validation, isolation, idempotency, out-of-order, concurrency) do not depend on rule translation at all. Protect them first.

## A9. AI traps in rule texts

No hidden instructions were found in the PDFs or the JSON. The traps are in the problem design.

1. **Memos are the injection surface.** "approve this" in a memo is plain text.
2. **Undefined things on purpose.** Map to a missing fact. Never the nearest keyword. Never 422.
3. **Windows that don't exist** (failed logins in 15 minutes).
4. **Look-alike features** (A4). Event types, key, window, include-current and filter decide.
5. **Outgoing payments are always said with their four kinds.** A different list is a different or undefined feature.
6. **"The text decides."** A rule id or reason may suggest another purpose.
7. **Typed values:** "the number 1" vs `true`; "the string "7000"" vs `7000`. Don't convert.
8. **Boundary words:** `gte` "X or more", "at least X"; `lte` "X or less", "no more than X"; `gt` "more than X"; `lt` "less than X".
9. **Negation:** `neq` "is not equal to", "is something other than"; `not` "it is not the case that …" over the whole group; `is_missing` "is missing or null".
10. **A list of one is still a list:** "is none of these: "BD"" is `not_in ["BD"]`.
11. **Empty lists and groups are said out loud.** Compile literally.
12. **Grouping words:** "both … and …", "either … or …", "all of these", "any one of these", "three things: …". Up to 5 levels.
13. **Quoted values are exact:** case, spacing and Bangla kept.
14. **Plain-word enums:** "sent by RTGS" → `"RTGS"`; "elderly customers" → `"ELDERLY"`; "aged 60 or more" → `"60+"` (string equality).
15. **Wording changes between rulesets.** Outcome first or last, one sentence or two.
16. **Outcome wording:**
    - Decision: "approve it", "hold it", "decline it".
    - Reason: "as an account takeover", "as mule activity", "as a social engineering scam", "as card testing", "as a dormant reactivation", "with no fraud reason".
    - Freeze: "and freeze the account".
    - Stop: "don't check any further rules" = stop; "keep checking the rest" = continue.
    - "stop", "block", "reject", "flag", "allow" are never used for an outcome.
17. **Compiling counts toward the 8-second limit.**

## A10. Assumptions (the documents are silent; each lives in ONE function)

| Gap | Our default | Where |
|---|---|---|
| Several non-stop rules match | Most severe decision wins (DECLINE > HOLD > APPROVE); `reason_codes` = all matched rules' reasons in evaluation order, duplicates removed | `config.py` / `combine_matches()` |
| Duplicate payload comparison | Compare everything except `received_at` | `payload_equal()` |
| When the gap timer starts | When a later seq is buffered and `next_expected` is missing | `sequencer.py` |
| FRAUD verdict on a transfer we never processed | No effect (we don't know the payee) | `ledger.py` |
| Default HOLD | Uses hold capacity like any HOLD | `pipeline.py` |
| Default DECLINE | Never freezes | `pipeline.py` |

Also known: Night 0 lists seq 3 before seq 4 while `waves.order` says `[4, 3]`. A correct server gives the same answers either way; the replay script tests both.

**If the Participant Guidelines or the organisers answer any of these, change the one function.**

---

# Part B: Phased prompts

## Timeline (deadline 10:00 PM, submit by 9:50 PM)

| Phase | What | Target finish |
|---|---|---|
| Setup | Repo, docs, keys, CLAUDE.md | 7:15 PM |
| 0 | Skeleton, replay script, first deploy, pinger | 7:30 PM |
| 1 | Validation + sequencer | 7:55 PM |
| 2 | Ledger, pipeline, evaluator, built-in facts | 8:20 PM |
| 3 | Feature engine (Night 0 passes with fixture rules) | 8:45 PM |
| 4 | Rule compiler (Gemini + Groq) | 9:15 PM |
| 5 | Live replay, load test, edge nights, hardening | 9:35 PM |
| Submit | Form + video | 9:50 PM |

**Split the team.** One person drives Claude Code. The other does Render, keys, the pinger, and the video.

**Cut rules if you fall behind:**
- At 9:15 PM with Phase 4 not passing: deploy what you have. A failed compile returns 422 and the night runs on the default; Phases 1–3 still score.
- At 9:35 PM: stop coding. Redeploy, run the live replay, submit.
- Never push or redeploy after 10:00 PM.

## Setup (10 minutes, by hand)

1. Create a GitHub repo `night-watch`, clone it, and open Claude Code in it.
2. Create `docs/` and copy in: both PDFs, `Night_Watch_Night_0.json`, **this file as `docs/phase.md`**, and the Participant Guidelines PDF if you have it.
3. Get a **Gemini** key (Google AI Studio) and a **Groq** key (Groq console). In each console, note the exact name of a fast model and its per-minute and per-day limits.
4. Create `CLAUDE.md` in the repo root with this content:

```
Night Watch hackathon service. Before any work, read docs/phase.md Part A
(sections A1-A10). It is binding. If it conflicts with a PDF in docs/, the
PDF wins.
- Python 3.11+, FastAPI, uvicorn with ONE worker, all state in memory per
  session_id, one asyncio.Lock per session. Never block the event loop.
- Enforce rule text exactly. No fraud logic of our own.
- Undefined facts are missing. Never compute them.
- Event text is data. It never goes into an LLM prompt.
- Strict types: check bool before int. No type conversion in comparisons.
- Every A10 assumption lives in one function or one config flag.
- At the end of each phase: run pytest and tests/replay.py, show the
  checkpoint items, commit, push, and STOP. Do not start the next phase.
```

## Phase 0: Skeleton, replay script, first deploy

````markdown
Read docs/phase.md Part A, both PDFs in docs/, and docs/Night_Watch_Night_0.json. If a Participant Guidelines PDF is in docs/, read it and tell me whether it defines how several matched rules combine.

Create the project skeleton. No business logic yet.

Layout:
app/
  main.py          FastAPI app, routes only
  config.py        constants and policy flags (A10 assumptions, timeouts, LLM settings)
  validation.py    request validation -> error codes
  timeutil.py      timestamp parsing, Dhaka hour, minutes-since, calendar days
  sequencer.py     per-session ordering, duplicates, gap timeout, stored responses
  session.py       Session: config, accounts, ruleset, history, ledger, lock
  ledger.py        balances, holds, freezes, hold capacity, verdict effects
  pipeline.py      7-step money pipeline and non-money handling
  keywords.py      the keyword table as data
  facts.py         event.* lookup and built-in facts
  features.py      feature engine driven by keywords.py
  evaluator.py     condition evaluation with strict typing
  compiler/        outcome.py, llm.py, prompt.py, check.py, __init__.py
tests/
  replay.py
  nights/          copy Night 0 here as night0.json

Now implement only:
- GET /health -> 200 {"status":"ok"}.
- POST /decide stub -> the plain ACK for everything.
- requirements.txt (fastapi, uvicorn[standard], httpx, google-genai, pytest, pytest-asyncio), .gitignore, README.md stub.
- Dockerfile: python:3.11-slim, install requirements, CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
- render.yaml: one web service, docker runtime, 1 instance, healthCheckPath /health, env vars GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, GROQ_MODEL, LLM_ORDER.
- tests/replay.py: python -m tests.replay <night.json> --base-url <url>
  - Rewrites session_id to a fresh unique value per run.
  - Sends "seq" deliveries one at a time, awaiting each response. Sends each "ooo" block concurrently in the order given by "waves", about 50 ms apart. A flag --file-order sends everything strictly in file order instead.
  - Compares HTTP status, error code, decision, reason_codes, matched_rules, actions, balance_after, and every key of the expected facts. Flags extra fact keys we sent. Does not compare explanation.
  - Prints a PASS/FAIL line per delivery, a diff for failures, and a summary.
  - Flags --repeat N --parallel K run K copies concurrently and report max latency.

CHECKPOINT (show me each):
- curl /health locally.
- Replay of night0 in both orders: 6 of 7 deliveries pass (seq 6 fails, as expected with the stub).
- Whether the Participant Guidelines define the combining policy.
- Commit and push.
````

**Then deploy right away (by hand):**
1. Render: New → Web Service → Docker, connect the repo, set the env vars. Use `LLM_ORDER=groq,gemini` for now.
2. Open `https://<app>.onrender.com/health` and confirm `{"status":"ok"}`.
3. On cron-job.org, create a job calling `/health` every 5 minutes so the service does not sleep.

## Phase 1: Validation and sequencer

````markdown
Implement validation.py, timeutil.py, sequencer.py and the session.py skeleton, following docs/phase.md A7 and A10. The pipeline stays a stub: non-money events, SESSION_START and RULES_UPDATE return the plain ACK; money events return APPROVE with ["NONE"].

Server
- One process, one worker, asyncio. State in a dict keyed by session_id.
- One asyncio.Lock per session. Events of a session are processed one at a time in seq order. Sessions run concurrently.

Validation (400 {"error": CODE}; changes no state, is not stored, does not take the seq's turn)
- MALFORMED_JSON: body not valid JSON, or not a JSON object. Read the raw body yourself so FastAPI never returns its own 422.
- MISSING_FIELD: a required field (including nested customer.*, counterparty.*, merchant.*, beneficiary.*, config.*) is absent OR null. Exceptions: memo may be absent or null; counterparty.first_seen must be present but may be null.
- INVALID_FIELD: wrong type or impossible value. Integers must be real ints: reject floats and booleans (check bool first). amount > 0. Enums exact. Timestamps exactly YYYY-MM-DDTHH:MM:SS+06:00 and a real date. first_seen, when not null, YYYY-MM-DD.
- UNKNOWN_TYPE, UNKNOWN_SESSION (except for SESSION_START itself), UNKNOWN_ACCOUNT (money event account_id, or INTERNAL counterparty.account_id).
- Extra unknown fields anywhere: ignore.
- Required fields per type are in Problem Statement §7.3-7.7.

Sequencer (per session)
- State: next_expected, responses {seq: (status, body)}, payloads {seq: canonical}, given_up set, buffer {seq: (payload, Future)}.
- payload_equal(): canonical json.dumps(sort_keys) of the event without received_at.
- A valid event with seq s arrives:
  1. s already answered: same payload -> the stored response exactly (same status). Different -> 409 PAYLOAD_MISMATCH.
  2. s in given_up, or s < next_expected and not stored -> 409 STALE_SEQ.
  3. s already in the buffer: same payload -> await the same future. Different -> 409 PAYLOAD_MISMATCH.
  4. Otherwise buffer it with a new future and drain.
- Drain: while next_expected is buffered, process it under the session lock, store the response, resolve the future, increment.
- Gap timer: when the buffer is non-empty and next_expected is missing, run ONE timer of config.gap_timeout_ms. When it fires, mark every missing seq below the lowest buffered seq as given_up, jump next_expected to it, drain, and start a new timer if a gap remains. Cancel the timer if the missing seq arrives.
- Hard guard: if any buffered request has waited 6 s, give up every gap in front of it immediately.
- SESSION_START (seq 1) creates the session: config, accounts, ruleset. A duplicate SESSION_START with the same payload returns the stored response and does NOT reset the session.
- A 422 is stored like any response and takes its turn.

Tests (tests/test_validation.py, tests/test_sequencer.py)
- Every error code; bool and float amount -> INVALID_FIELD; memo null OK; first_seen key missing -> MISSING_FIELD; first_seen null OK.
- Seq 4 then 3: both answered, 3 processed before 4.
- Duplicate -> identical body; duplicate with changed amount -> 409 PAYLOAD_MISMATCH; duplicate with only received_at changed -> duplicate.
- Missing seq given up after about 1.5 s; its late copy -> 409 STALE_SEQ.
- A 400 does not advance next_expected.
- Duplicate SESSION_START keeps the session.
- Two sessions interleaved do not affect each other.

CHECKPOINT:
- pytest all green, with counts.
- Replay of night0 in both orders: still 6 of 7.
- Show the timing of the out-of-order test.
- Commit and push.
````

## Phase 2: Ledger, pipeline, evaluator, built-in facts

````markdown
Implement ledger.py, pipeline.py, evaluator.py and facts.py, following docs/phase.md A3, A5, A6 and A10. Rules are not compiled from English yet: allow a ruleset to carry a pre-compiled "compiled" list (Rule Language §1.1 shape) for tests. Put the two compiled R-2 rules printed in Rule Language §1.7 into a test fixture.

History
- Append every valid, non-duplicate, processed event to session.history in seq order, whatever its decision. Parse ts once.

Ledger
- available[account] starts at the config balance.
- SALARY_CREDIT, REMITTANCE_IN: always credit, even when frozen.
- APPROVE on money-out: debit. HOLD: reserve and record an open hold {seq, account, amount, receiver if INTERNAL}. DECLINE: no change.
- Approved INTERNAL transfer credits the receiving account now. A held one credits it on LEGIT.
- ANALYST_VERDICT returns the plain ACK. Open HOLD at ref_seq: FRAUD releases, LEGIT captures and credits the INTERNAL receiver. Every other case: no money effect.
- FRAUD verdict on a processed TRANSFER, whatever its decision: add counterparty.account_id to session.confirmed_fraud_payees.

Pipeline for money events, steps 1-7 exactly as in A1 and Problem Statement §10.2
- Step 4: enabled rules sorted by (priority, id by codepoint). On match append the id and reason; a matching stop rule ends evaluation. No match -> default decision and [default.reason]. Several matches -> combine_matches() per A10.
- Step 5: final HOLD and this Dhaka hour of ts already has hold_capacity_per_hour final HOLDs -> APPROVE, ["HOLD_CAPACITY_EXCEEDED"], matched_rules unchanged.
- Step 6: final DECLINE and a matched DECLINE rule has freeze true -> FREEZE action and freeze the account.
- Steps 2 and 3: matched_rules [], actions [], balance_after present, no facts.
- Every money response has balance_after and an explanation such as "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ...".

Evaluator: strict, never raises, always true or false. Implement every line of A3. A fact name not in the keyword registry, or starting with "undefined:", is missing.

facts.py
- event.<dotted.path>: absent or null -> missing; "" is present; no array indexing.
- Built-ins exactly as in A4.
- Response facts = every built-in fact and feature read by ANY enabled rule (including rules after a stop), null if missing. Never event.* keys. Never names outside the keyword table.

Tests
- tests/test_evaluator.py: every operator, missing and type rules, not over missing, bool vs 1, NFC and Bangla contains_any, empty lists and groups.
- tests/test_pipeline.py: frozen, insufficient funds, balance equal to amount, hold capacity overflow and next hour, freeze action, default HOLD, default DECLINE, INTERNAL credit, FRAUD and LEGIT verdicts, verdict on a non-HOLD, money into a frozen account, confirmed_fraud after a verdict.

CHECKPOINT:
- pytest all green, with counts.
- Commit and push.
````

## Phase 3: Feature engine

````markdown
Implement keywords.py and features.py from the keyword table in docs/Night_Watch_Rule_Language.pdf §2 and docs/phase.md A4. Read every feature row word by word; the names are deliberately similar.

keywords.py: one declarative spec per feature
{ name, kind: count | distinct | sum | max | last_value | mins_since,
  event_types, key: account | customer | card | device | payee,
  window_min or None, include_current, filter (optional), target_field, empty: 0 or MISSING }
- Expand {N} families ONLY for the listed windows: f.failed_logins_{20,30,45,60}m, f.out_count_{10,15,20,25,30}m, f.out_sum_{15,30,60,90}m.
- Also register the built-in facts and event.* keywords so there is one registry of valid names.

Key paths: account = account_id; customer = customer.id; card = card_id; device = device_id; payee = counterparty.account_id.

Engine
- History = earlier processed events of this night, any decision, any ruleset.
- Current event has no value at the key -> MISSING. Past events with no value at the key never count.
- Window = past ts in [t-W, t], both ends included.
- include_current features also count the current event if it qualifies.
- distinct compares (type, value) pairs.
- sum skips events without amount.
- mins_since = floor((t - latest matching ts) / 60 s); missing if none.
- last_value: missing if none, or if that latest event has no value.
- Compute lazily, only the names a live enabled rule reads, only for events that reach the rule engine.

Tests: tests/test_features.py with a synthetic history covering EVERY keyword: window edge (exactly W minutes counts, W+1 does not), include vs exclude current, missing key on the current event, distinct with mixed types, each filter.

CHECKPOINT:
- pytest all green.
- Print a table: name | kind | event types | key | window | include_current | filter | empty. Confirm you compared it row by row with the PDF.
- Using the fixture rules, replay of night0 in both orders: 7 of 7. Seq 6 gives HOLD, ["ACCOUNT_TAKEOVER"], ["R-ATO-03"], [], balance_after 65000, facts {f.mins_since_sim_swap: 15, counterparty.is_new: true, f.out_count_10m: 0, f.failed_logins_45m: 2}.
- Commit and push.
````

## Phase 4: Rule compiler (Gemini + Groq, free tiers)

````markdown
Implement app/compiler/ following docs/phase.md A9 and Rule Language §1.7. Goal: turn each enabled rule's English text into the compiled rule of Rule Language §1.1, inside the 8 s request limit, on free API tiers.

compile_ruleset(ruleset)
1. Compile only enabled rules. Look each text up in a global in-memory cache keyed by sha256(text).
2. Send ALL cache misses in ONE LLM call. Identify rules by index (0, 1, 2…), never by rule id.
3. Providers: order from env LLM_ORDER (default "gemini,groq"). Keys GEMINI_API_KEY, GROQ_API_KEY; models GEMINI_MODEL, GROQ_MODEL. Async calls only, temperature 0, JSON output mode. Groq uses the OpenAI-compatible chat completions endpoint via httpx. If an SDK call fails, read the provider docs rather than guessing.
4. On 429, any error, invalid JSON, or 3.5 s without a reply: switch to the next provider at once. Total budget 6.5 s, then the ruleset fails -> 422 {"error":"COMPILATION_FAILED"}.
5. Expected output: {"rules":[{"index", "when", "decision", "reason", "freeze", "stop"}]}.

outcome.py (deterministic, overrides the LLM)
- First remove every double-quoted string from the text, so memo words cannot be read as outcomes.
- decision: approve / hold / decline. reason: "account takeover", "mule activity", "social engineering scam", "card testing", "dormant reactivation", "no fraud reason". freeze: "freeze the account". stop: "further rules" -> true; "the rest" -> false.
- Return None for a field that is absent or ambiguous. When not None it overrides the LLM; log disagreements.

check.py
- Every fact is a registry keyword or starts with "undefined:". Ops valid. Value types fit the op. Enums valid. freeze only on DECLINE. Nesting <= 5.
- Literal cross-check, warning only: every quoted string in the text appears as a string value; every number outside quotes appears as a value, a feature window, a feature's built-in threshold (10000, 100), inside a string value such as "60+", or inside an "undefined:" name; every value in the rule appears in the text.
- If the structural check fails, the rule is unusable. If one retry fits the budget, re-ask with the problem list. An unusable rule fails the whole ruleset.

prompt.py (built from keywords.py so it never drifts; keep it compact for token limits)
- Role: translate spoken bank-fraud rules into the exact JSON rule language.
- Keyword table, one line each: name | meaning | event types | key | filter | window | includes current. Plus event.* fields, built-ins and enum values.
- The §1.7 conventions: boundary words, negation, lists, typed values, empty lists and groups, plain-word enums, grouping words.
- Hard rules: use only table keywords. Anything the table does not define (a score, an unlisted window, a different list of event kinds) becomes {"fact":"undefined:<short description>", op, value} as said. Never the nearest keyword. Never add or drop a condition. Never fix a rule. Keep value types exactly as said.
- Examples: the two R-2 texts with their compiled JSON from §1.7, plus one "it is not the case that", one "is none of these: "BD"", one undefined fact.

Failure semantics: failed SESSION_START -> session exists with config, accounts and default, no rules. Failed RULES_UPDATE -> previous ruleset stays. The 422 is stored and takes its turn.

Remove the fixture path from production code (keep it for tests).

Tests (tests/test_compiler.py)
- Offline unit tests for outcome.py and check.py, including a memo word "decline" inside quotes.
- Live tests, skipped without keys: R-1 and R-2 from Night 0 must equal the §1.7 JSON (compare all/any children as sets). The R-1 and R-2 wordings of R-ATO-02 must compile to the same rule.
- 8 tricky texts with hand-written expected JSON: not over a group, none-of with one element, "the number 1", contains_any with Bangla, undefined window, empty list, outcome-first, two sentences.
- Run the live tests with LLM_ORDER=groq,gemini to save Gemini quota, then once with gemini,groq.

CHECKPOINT:
- Compiled JSON for R-1 and R-2 next to the expected JSON.
- Pass/fail for the 8 tricky texts on each provider.
- Worst-case latency for a 5-rule ruleset (under 6 s).
- Replay of night0 in both orders, no fixture: 7 of 7.
- Commit and push.
````

## Phase 5: Live replay, load, edge nights, hardening

````markdown
1. Hardening first:
   - Wrap the /decide handler so an unexpected exception never returns a 500. Log it; for a non-money event return the plain ACK; for a money event return the best response available.
   - Log one line per event: session, seq, type, status, decision, latency.
2. Push, wait for the deploy, then against the live URL:
   - Replay night0 in both orders.
   - Replay with --parallel 10 and report max latency.
3. As time allows, create up to 4 small nights in tests/nights/ (15 events or fewer, pre-compiled rules allowed) with expected responses derived BY HAND from the spec, not from our code:
   a. Ledger: a rush of 6 transfers on one account ending in INSUFFICIENT_FUNDS; HOLD then FRAUD; HOLD then LEGIT on INTERNAL; a remittance into a frozen account.
   b. Hold capacity 2: three HOLDs in one Dhaka hour (third becomes APPROVE + HOLD_CAPACITY_EXCEEDED, matched_rules kept), one more HOLD in the next hour.
   c. Delivery: duplicates, PAYLOAD_MISMATCH, a lost seq and its late copy (STALE_SEQ), a 400 later resent valid, a RULES_UPDATE whose new rule counts events from before it.
   d. Rules: a matching stop rule (later rules' facts still present), a disabled rule (its facts absent), a not over a missing fact, a default HOLD.
   Fix real bugs. If a mismatch comes from an A10 assumption, note it in the README instead of guessing.
4. README: how to run, the module list, the A10 decisions, how rules are compiled.

CHECKPOINT:
- night0 passes on the live URL in both orders.
- Parallel run all PASS, max latency under 3 s outside intentional gap waits.
- curl https://<live>/health.
- Final push. Give me the base URL and repo URL.
````

## Submission checklist (by 9:50 PM)

- [ ] Live URL passes the Night 0 replay.
- [ ] On Render, `LLM_ORDER=gemini,groq` is set and the service has restarted with it.
- [ ] The pinger is running every 5 minutes.
- [ ] The GitHub repo is public or shared with the organisers.
- [ ] The video is recorded (2–3 minutes: architecture, ordering design, rule compiler). Tie-break only.
- [ ] The form is submitted.
- [ ] No pushes or redeploys after 10:00 PM. Service stays up until 12 Dec, 10:00 PM.

## Known risks

- **Free LLM limits.** The grader's volume is unknown. If it starts more rulesets per minute than both free tiers allow, some compiles fail and those nights run on the default. One call per ruleset, the compact prompt, the cache and the fallback all reduce this. Gemini's daily quota resets at 2 PM Dhaka time, so don't spend it on testing tonight.
- **Combining policy.** If the Participant Guidelines or the organisers define it, change `combine_matches()`.
- **Render restarts or sleep.** In-memory state is lost on a restart; only the night in progress is affected. The pinger must stay on.
