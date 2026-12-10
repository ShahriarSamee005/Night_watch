"""FastAPI app: routes only.

The body of /decide is read raw and parsed here, so the framework never
returns its own 422 for a bad request body.
"""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import compiler, config
from .session import registry
from .validation import MALFORMED_JSON, parse_body, validate_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

if config.RULE_FIXTURES:
    compiler.load_fixture_file(config.RULE_FIXTURES)

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


def _error(code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=400)


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    event = parse_body(await request.body())
    if event is None:
        return _error(MALFORMED_JSON)
    error = validate_event(event, registry.get)
    if error:
        return _error(error)          # no state changed, nothing stored, seq's turn not taken

    if event["type"] == "SESSION_START":
        session = registry.get_or_create(event)
    else:
        session = registry.get(event["session_id"])
    status, body = await session.sequencer.submit(event)
    return JSONResponse(body, status_code=status)
