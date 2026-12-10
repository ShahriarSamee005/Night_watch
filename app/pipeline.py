"""The 7-step money pipeline and non-money handling (Problem Statement 10.2).

Phase 1 stub: every processed event is appended to the history; non-money
events get the plain ACK and money events get APPROVE with ["NONE"]. The real
pipeline arrives in Phase 2.
"""
from __future__ import annotations

from .validation import MONEY_TYPES


def plain_ack() -> dict:
    """The one correct response to every non-money event (Problem Statement 8.2)."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def process_event(session, event: dict) -> tuple[int, dict]:
    """Process one valid, new event in its turn. Called under the session lock."""
    session.history.append(event)
    etype = event["type"]
    if etype == "SESSION_START":
        session.ruleset = event["config"]["rules"]
    elif etype == "RULES_UPDATE":
        session.ruleset = event["rules"]
    if etype in MONEY_TYPES:
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    return 200, plain_ack()


def fallback_response(event: dict) -> tuple[int, dict]:
    """Best available answer if processing ever raises. Never a 500."""
    if event.get("type") in MONEY_TYPES:
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    return 200, plain_ack()
