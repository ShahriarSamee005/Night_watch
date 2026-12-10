"""Shared fixtures and event builders.

The async client talks to the app in-process, on the test's own event loop,
so the sequencer's futures and timers behave as they do in production.
"""
import httpx
import pytest

from app.main import app
from app.session import registry

PLAIN_ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
RULESET = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}


@pytest.fixture
async def client():
    registry.clear()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://night") as http:
        yield http
    registry.clear()


def ts(seq: int) -> str:
    """A timestamp that rises with seq: 22:00 plus seq minutes."""
    return f"2026-12-10T22:{seq:02d}:00+06:00"


def customer(cid: str = "C-1") -> dict:
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
            "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1}


def envelope(sid: str, seq: int, etype: str) -> dict:
    return {"session_id": sid, "seq": seq, "type": etype, "ts": ts(seq), "received_at": ts(seq)}


def session_start(sid: str = "S-1", accounts=None, gap_timeout_ms: int = 1500, ruleset=None) -> dict:
    if accounts is None:
        accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}]
    return {**envelope(sid, 1, "SESSION_START"), "config": {
        "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5, "gap_timeout_ms": gap_timeout_ms,
        "accounts": accounts, "rules": ruleset if ruleset is not None else RULESET}}


def login(sid: str, seq: int, success: bool = True, cid: str = "C-1") -> dict:
    return {**envelope(sid, seq, "LOGIN"), "customer": customer(cid),
            "device_id": "D-1", "geo": "Dhaka", "success": success}


def sim_swap(sid: str, seq: int, cid: str = "C-1") -> dict:
    return {**envelope(sid, seq, "SIM_SWAP"), "customer": customer(cid)}


def transfer(sid: str, seq: int, amount: int = 1000, account: str = "A-1", rail: str = "NPSB",
             payee: str = "X-771", first_seen=None, cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "TRANSFER"), "customer": customer(cid), "account_id": account,
            "rail": rail, "device_id": "D-1", "geo": "Dhaka", "amount": amount,
            "counterparty": {"account_id": payee, "bank": "Eastern Bank", "name": "Rakib Traders",
                             "first_seen": first_seen},
            "memo": "invest bonus", **extra}


def card_txn(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1") -> dict:
    return {**envelope(sid, seq, "CARD_TXN"), "customer": customer(cid), "account_id": account,
            "amount": amount, "card_id": "K-1", "entry_mode": "ONLINE",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}}


def session_end(sid: str, seq: int) -> dict:
    return envelope(sid, seq, "SESSION_END")
