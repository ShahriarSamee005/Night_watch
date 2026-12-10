# Night Watch: handoff for a new Claude session

Last updated: 10 Dec 2026, 9:17 PM Bangladesh time. Live at
https://night-watch-jai6.onrender.com (Render, native Python). Latest commit on
`main`, pushed to `origin` (github.com/ShahriarSamee005/Night_watch).

Read this file, then `CLAUDE.md`, then `docs/phase.md` Part A (binding). If any
of them conflicts with a PDF in `problem_set/`, the PDF wins.

## 1. What this is

RUET CSE Fest 2K27, Byte City AI Hackathon, Mission 01 "Night Watch", online
preliminary. One HTTP service with `GET /health` and `POST /decide`: a
real-time bank fraud rule engine. Each "night" is a session of events sent in
seq order (with duplicates, out-of-order and lost events). Rules arrive as
English text and must be compiled to a JSON rule language.

Deadlines (Bangladesh time, 10 Dec 2026):

- 9:15 PM: if Phase 4 were not passing, deploy what exists. (It passes.)
- 9:35 PM: stop coding, redeploy, run the live replay, submit.
- 9:50 PM: submit by now. 10:00 PM: submissions lock.
- Never push or redeploy after 10:00 PM.
- The service must stay up until 12 Dec, 10:00 PM.

## 2. Where things stand

| Phase | State | Commit |
|---|---|---|
| 0 skeleton, replay script, deploy files | done | `b336bab` |
| 1 validation, time helpers, sequencer | done | `8868d55` |
| 2 ledger, 7-step pipeline, evaluator, built-in facts | done | `b2c97b2` |
| 3 feature engine (49 `f.*` facts) | done | `39c9c64` |
| 4 rule compiler (Groq + Gemini) | done, verified live | `5a1c6ca`, `2ac13a1` |
| quick fixes before deploy | done | `77dea94` |
| audit (sections A, B, C): no failing item | done | `3185970` |
| 5 per-event log line, live replay, four edge nights (`tests/test_edge_nights.py`) | done | see git log |

Last verified results (9:07 PM):

- pytest: 376 passed, 4 skipped (the opt-in live tests).
- Night 0 replay, fixtures off, real compiler: 7 of 7 in wave order and file
  order, for both `LLM_ORDER=groq,gemini` and `gemini,groq`.
- Seq 6: HOLD, `["ACCOUNT_TAKEOVER"]`, `["R-ATO-03"]`, `[]`, balance 65000,
  facts `f.mins_since_sim_swap` 15, `counterparty.is_new` true,
  `f.out_count_10m` 0, `f.failed_logins_45m` 2.
- 30 parallel copies: 210 of 210, max latency about 90 ms.
- Live compile check: Night 0 rules equal the published JSON on both
  providers; 8 tricky texts: Gemini 8 of 8, Groq 7 of 8. The Groq miss
  ("equals the number 1") got a prompt fix that was NOT re-run live.

## 3. What is left

Live checks at 9:15 PM against the Render URL: Night 0 7 of 7 in both orders,
210 of 210 in parallel, and an edge night (duplicate, changed payload, lost
seq, late copy, out of order, bad input) all as expected. After any redeploy,
re-run the replay. Remaining: pinger, submission, no push after 10:00 PM.

On the user's side (most urgent):

1. Render deploy. Their form: native Python 3 runtime, build
   `pip install -r requirements.txt`, start
   `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, free plan,
   Singapore, health check `/health`, one instance.
2. Render env vars: `GROQ_API_KEY`, `GEMINI_API_KEY`, `LLM_ORDER=groq,gemini`,
   `PYTHON_VERSION=3.12.10`. Leave `GROQ_MODEL` and `GEMINI_MODEL` unset, or
   paste the full comma lists from section 5. Never a single model.
3. A pinger on `/health` every 5 minutes, so the free instance does not sleep
   and lose its in-memory nights and rule cache.
4. Submit by 9:50 PM.

On Claude's side:

1. As soon as there is a Render URL, replay against it:
   `.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url https://<host>`
   plus `--file-order` and `--repeat 3 --parallel 10`.
2. Phase 5, only when the user says "Start Phase 5", and cut to what protects
   the score: one log line per event (session, seq, type, status, decision,
   ms); a few edge nights through the replay script (lost seq, duplicate with
   changed payload, frozen account, hold capacity across the hour).
3. Not verified: the Docker build has never been run (no local Docker). The
   user is deploying the native Python route, so it is not on the critical
   path.

Open question: the user's pasted fix list mentioned "section B and C of an
earlier audit prompt". No such prompt was ever given. Ignore unless pasted.

## 4. How the service works

- FastAPI, uvicorn with ONE worker, all state in memory per `session_id`.
  Statuses are only 200, 400, 409, 422. Never a 500.
- `app/main.py`: reads the raw body; bad JSON is 400 `MALFORMED_JSON`.
- `app/validation.py`: field checks, 400 `MISSING_FIELD` / `INVALID_FIELD`.
- `app/sequencer.py`: per-session seq order under one asyncio.Lock; stored
  answers for duplicates; 409 `PAYLOAD_MISMATCH` and `STALE_SEQ`; gap timeout
  1500 ms from the oldest buffered arrival; always answers, even if
  processing and its fallback both fail.
- `app/pipeline.py`: the 7-step money pipeline, `combine_matches()`,
  `_install_ruleset()`.
- `app/evaluator.py`: strict ops eq, neq, gt, gte, lt, lte, in, not_in,
  contains_any, is_missing. Missing, null or wrong type makes a leaf false.
  Bool is checked before int. No type conversion.
- `app/keywords.py`: the 36 `event.*` fields, 8 built-ins, 49 features.
- `app/features.py`, `app/facts.py`: feature engine, window `[t-W, t]`.
- `app/compiler/`: `outcome.py` (decision, reason, freeze, stop parsed from
  the text, overrides the model), `check.py` (structure and literal checks),
  `prompt.py` (about 3,000 tokens), `llm.py` (HTTPS calls with httpx, no SDK),
  `__init__.py` (cache by sha256 of the rule text, one call per ruleset,
  in-flight sharing, re-ask once, 6.5 s budget, reply within 7.3 s).
  A ruleset that cannot be compiled gets 422 `COMPILATION_FAILED` and the
  previous ruleset stays.

A10 assumptions, each in one place:

- `combine_matches()`: most severe decision wins; all matched reasons in
  order, deduped; "NONE" dropped when any other reason matched.
- `payload_key()`: ignores `received_at`.
- `Sequencer._schedule()`: the gap timer.
- `latest_earlier()` in `app/features.py`: latest ts, ties go to later seq.
- FRAUD verdict on an unprocessed transfer has no effect; default HOLD uses
  capacity; default DECLINE never freezes (config flags).

## 5. LLM providers and quota

- Order `groq,gemini`. Groq is faster and fails fast on 429; Gemini is the
  fallback and was erratic today (503s, 3.5 s timeouts).
- Groq models: `openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b`.
- Gemini models: `gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.1-flash-lite`.
- Each model is its own rate-limit bucket. Groq free tier: about 8,000 tokens
  a minute per model; one ruleset costs about 4,000. A 429 rests the model
  for as long as the reply says.
- Live tests are opt-in: `NIGHTWATCH_LIVE=1`. `python -m tests.live_compile`
  costs 2 to 3 calls per provider; use `--latency-runs 0`. Be frugal.
- Keys: local `.env` (gitignored) uses the names `groq_key` and `gemini_key`;
  `app/config.py` accepts those and `GROQ_API_KEY` / `GEMINI_API_KEY`. Never
  print, commit or edit the keys.

## 6. Local toolchain (Windows 11)

- Python: `.venv/Scripts/python` (3.12.10). No `gh`, no Docker.
- Port 8000 is an unrelated Apache server: do NOT stop it. Run the service on
  port 8765:
  `.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --workers 1`
- Stop only your own server, by the PID listening on 127.0.0.1:8765.
- Tests: `.venv\Scripts\python -m pytest -q -p no:logging` (about 14 s).
- PDFs are read with `pdftotext`; `problem_set/` is on disk but not tracked.

## 7. Rules that must not be broken

- Enforce rule text exactly; no fraud logic of our own.
- Undefined facts are missing; never compute them.
- Event text (memos, names) is data and never goes into an LLM prompt. Rule
  ids never go to the LLM either.
- At the end of each phase: run pytest and `tests/replay.py`, show the
  checkpoint items, commit, push, and STOP. Do not start the next phase
  unasked.
- Commit messages end with
  `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
