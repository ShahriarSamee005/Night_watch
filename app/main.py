"""FastAPI app: routes only.

Phase 0 stub: /health works, /decide answers the plain ACK for everything.
The body is never declared as a FastAPI model, so the framework cannot
return its own 422 for a bad request body.
"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


def plain_ack() -> dict:
    """The one correct response to every non-money event (Problem Statement 8.2)."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    await request.body()
    return JSONResponse(plain_ack())
