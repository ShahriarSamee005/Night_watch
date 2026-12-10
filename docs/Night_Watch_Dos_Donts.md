# Night Watch: Do's, Don'ts, Catches and Traps (combined)

RUET CSE Fest 2K27, Byte City AI Hackathon, Mission 01.
Combined from both chats, both teammates' files and the build plan.
Sources of truth: `Night_Watch_Problem_Statement.pdf`, `Night_Watch_Rule_Language.pdf`, `Night_Watch_Night_0.json`. **If this file conflicts with a PDF, the PDF wins.**

Sections A1–A10 are the spec rules (identical to Part A of `phase.md`). Section B is the build and deployment rules.

---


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

# B. Build and deployment rules

## B1. Do's

- Run **one process, one uvicorn worker, one instance**. All state lives in memory, keyed by `session_id`, with one lock per session.
- Deploy in Phase 0 and check the live `/health`, so hosting problems show up early.
- Keep a pinger calling `/health` every 5 minutes for the whole 48 hours.
- Run the Night 0 replay (both delivery orders) after every phase and before submitting.
- Keep every A10 assumption in one function or one config flag, so a clarification is a one-line change.
- Derive expected answers for your own test nights **by hand from the spec**, not from your code.
- Translate rules with **one LLM call per ruleset**, at temperature 0, in JSON mode, with a fallback provider.
- Cache compiled rules by the **text** of the rule.
- Parse the outcome (decision, reason, freeze, stop) with plain code and let it override the LLM.
- Strip quoted strings from the rule text before reading the outcome words.
- Keep the LLM prompt compact: one line per keyword.
- Keep API keys in environment variables on the host.
- Test on Groq during development; switch to `LLM_ORDER=gemini,groq` on the live service before submitting.
- Log one line per event: session, seq, type, status, decision, latency.
- Submit the form by **9:50 PM**, even if the last phase isn't finished.

## B2. Don'ts

- Don't commit API keys to the repo. It will be public or shared with the organisers.
- Don't let the framework return its own errors. Read the raw body yourself so bad JSON gives `400 MALFORMED_JSON`, never a default 422 or 500.
- Don't make blocking network calls inside the event loop.
- Don't call the LLM per event. It runs only on `SESSION_START` and `RULES_UPDATE`.
- Don't send rule ids, memos or payee names to the LLM.
- Don't let a compile run past about 6.5 seconds; the request limit is 8.
- Don't fire one LLM call per rule in parallel on a free tier. It hits the per-minute limit.
- Don't spend Gemini's daily quota on testing tonight. It resets at 2 PM Dhaka time, after evaluation has begun.
- Don't start the next phase until the current checkpoint passes.
- Don't keep coding after 9:35 PM. Redeploy, replay live, submit.
- Don't push or redeploy after **10:00 PM**.
- Don't turn off the service or the pinger before **12 Dec, 10:00 PM**.

## B3. If you fall behind

- **9:15 PM, compiler not passing:** deploy what you have. A failed compile returns 422 and the night runs on the default decision; validation, ordering, duplicates, concurrency and isolation still score.
- **9:35 PM:** stop, redeploy, run the live replay, submit.
