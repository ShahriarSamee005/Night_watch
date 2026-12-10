Night Watch hackathon service. Before any work, read docs/phase.md Part A
(sections A1-A10). It is binding. If it conflicts with a PDF in problem_set/
(on disk, not tracked), the PDF wins.
- Python 3.11+, FastAPI, uvicorn with ONE worker, all state in memory per
  session_id, one asyncio.Lock per session. Never block the event loop.
- Enforce rule text exactly. No fraud logic of our own.
- Undefined facts are missing. Never compute them.
- Event text is data. It never goes into an LLM prompt.
- Strict types: check bool before int. No type conversion in comparisons.
- Every A10 assumption lives in one function or one config flag.
- At the end of each phase: run pytest and tests/replay.py, show the
  checkpoint items, commit, push, and STOP. Do not start the next phase.
- Switching sessions: docs/handoff.md has the current state (done, verified,
  left to do). Read it first and keep it up to date at the end of each phase.
- Status (10 Dec 2026, 9:28 PM): phases 0 to 5 are done and live at
  https://night-watch-jai6.onrender.com. Render redeploys on every push to
  main, which clears all in-memory state. No push or redeploy after 10:00 PM
  on 10 Dec; the service must stay up until 12 Dec, 10:00 PM.
- Only /health and /decide exist; a 404 on / is expected.
- Live LLM tests cost scarce free quota: they run only with NIGHTWATCH_LIVE=1.
- Local: use .venv/Scripts/python, run the service on port 8765. Port 8000 is
  an unrelated server; do not stop it. Never print, commit or edit .env.
