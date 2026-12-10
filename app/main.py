"""FastAPI app: routes only.

The body of /decide is read raw and parsed here, so the framework never
returns its own 422 for a bad request body.
"""
import logging
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import compiler, config
from .session import registry
from .validation import INVALID_FIELD, MALFORMED_JSON, parse_body, validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("nightwatch.main")


app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


def _error(code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=400)


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    try:
        event = parse_body(await request.body())
        if event is None:
            return _error(MALFORMED_JSON)
        error = validate_event(event, registry.get)
    except Exception:  # a request we cannot even check is a bad request, never a 500
        log.exception("could not read a request")
        return _error(INVALID_FIELD)
    if error:
        return _error(error)          # no state changed, nothing stored, seq's turn not taken

    try:
        if event["type"] == "SESSION_START":
            session = registry.get_or_create(event)
        else:
            session = registry.get(event["session_id"])
        started = time.monotonic()
        status, body = await session.sequencer.submit(event)
    except Exception:  # last resort: the sequencer already turns processing errors into answers
        log.exception("could not answer a request")
        return _error(INVALID_FIELD)
    _log_event(event, status, body, started)
    return JSONResponse(body, status_code=status)


def _log_event(event: dict, status: int, body: dict, started: float) -> None:
    """One line per answered event. Ids and codes only: never memo, names or rule text."""
    try:
        log.info("event session=%s seq=%s type=%s status=%s decision=%s reasons=%s rules=%s ms=%d",
                 event.get("session_id"), event.get("seq"), event.get("type"), status,
                 body.get("decision", body.get("error")), body.get("reason_codes"),
                 body.get("matched_rules"), (time.monotonic() - started) * 1000)
    except Exception:  # logging must never change an answer
        pass


@app.exception_handler(Exception)
async def never_a_500(request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error", exc_info=exc)
    return _error(INVALID_FIELD)
