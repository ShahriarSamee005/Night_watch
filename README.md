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

## Test

```
.venv\Scripts\python -m pytest
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765
.venv\Scripts\python -m tests.replay tests/nights/night0.json --base-url http://127.0.0.1:8765 --file-order
```

`tests/replay.py` plays a night file against a running service and compares every
graded field. `--repeat N --parallel K` runs K copies at once and reports the
slowest response.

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
| `app/compiler/` | English rule text to compiled rule |

Status: Phase 0 (skeleton). `/decide` answers the plain ACK for everything.
