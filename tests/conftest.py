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
    """A timestamp that rises with seq: 22:00 plus seq minutes (seq below 60)."""
    return f"2026-12-10T22:{seq:02d}:00+06:00"


def customer(cid: str = "C-1") -> dict:
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
            "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1}


def envelope(sid: str, seq: int, etype: str) -> dict:
    return {"session_id": sid, "seq": seq, "type": etype, "ts": ts(seq), "received_at": ts(seq)}


# --- rulesets with pre-compiled rules (Rule Language 1.1) -------------------

def rule(rule_id: str, when, decision: str = "HOLD", reason: str = "ACCOUNT_TAKEOVER",
         freeze: bool = False, stop: bool = False, priority: int = 10, enabled: bool = True):
    """(rule as the grader sends it, the same rule compiled)."""
    then = {"decision": decision, "reason": reason}
    if freeze:
        then["freeze"] = True
    return ({"id": rule_id, "priority": priority, "enabled": enabled, "text": f"spoken text of {rule_id}"},
            {"id": rule_id, "when": when, "then": then, "stop": stop})


def ruleset(*rules, default=("APPROVE", "NONE"), version: str = "R-T") -> dict:
    return {"version": version, "default": {"decision": default[0], "reason": default[1]},
            "rules": [meta for meta, _ in rules], "compiled": [compiled for _, compiled in rules]}


def leaf(fact: str, op: str, value=None) -> dict:
    return {"fact": fact, "op": op, "value": value}


def reads(rule_id: str, *facts: str, **kwargs):
    """A rule that reads the given facts and can never match."""
    return rule(rule_id, {"all": [leaf("event.type", "eq", "NEVER")] + [leaf(f, "is_missing") for f in facts]},
                **kwargs)


# --- events -----------------------------------------------------------------

def session_start(sid: str = "S-1", accounts=None, gap_timeout_ms: int = 1500, ruleset=None,
                  hold_capacity: int = 5) -> dict:
    if accounts is None:
        accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}]
    return {**envelope(sid, 1, "SESSION_START"), "config": {
        "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": hold_capacity, "gap_timeout_ms": gap_timeout_ms,
        "accounts": accounts, "rules": ruleset if ruleset is not None else RULESET}}


def rules_update(sid: str, seq: int, new_ruleset: dict, **extra) -> dict:
    return {**envelope(sid, seq, "RULES_UPDATE"), "rules": new_ruleset, **extra}


def login(sid: str, seq: int, success: bool = True, cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "LOGIN"), "customer": customer(cid),
            "device_id": "D-1", "geo": "Dhaka", "success": success, **extra}


def sim_swap(sid: str, seq: int, cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "SIM_SWAP"), "customer": customer(cid), **extra}


def beneficiary_add(sid: str, seq: int, payee: str = "X-771", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "BENEFICIARY_ADD"), "customer": customer(cid),
            "beneficiary": {"account_id": payee, "bank": "Eastern Bank", "name": "Rakib Traders"}, **extra}


def transfer(sid: str, seq: int, amount: int = 1000, account: str = "A-1", rail: str = "NPSB",
             payee: str = "X-771", first_seen=None, cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "TRANSFER"), "customer": customer(cid), "account_id": account,
            "rail": rail, "device_id": "D-1", "geo": "Dhaka", "amount": amount,
            "counterparty": {"account_id": payee, "bank": "Eastern Bank", "name": "Rakib Traders",
                             "first_seen": first_seen},
            "memo": "invest bonus", **extra}


def card_txn(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "CARD_TXN"), "customer": customer(cid), "account_id": account,
            "amount": amount, "card_id": "K-1", "entry_mode": "ONLINE",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, **extra}


def mfs_cashout(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "MFS_CASHOUT"), "customer": customer(cid), "account_id": account,
            "amount": amount, "agent_id": "AG-1", "geo": "Rajshahi", **extra}


def bill_pay(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "BILL_PAY"), "customer": customer(cid), "account_id": account,
            "amount": amount, "biller_category": "ELECTRICITY", **extra}


def salary(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "SALARY_CREDIT"), "customer": customer(cid), "account_id": account,
            "amount": amount, "source": "ACME Ltd", **extra}


def remittance(sid: str, seq: int, amount: int = 500, account: str = "A-1", cid: str = "C-1", **extra) -> dict:
    return {**envelope(sid, seq, "REMITTANCE_IN"), "customer": customer(cid), "account_id": account,
            "amount": amount, "source_country": "MY", **extra}


def verdict(sid: str, seq: int, ref_seq: int, value: str, **extra) -> dict:
    return {**envelope(sid, seq, "ANALYST_VERDICT"), "ref_seq": ref_seq, "verdict": value, **extra}


def session_end(sid: str, seq: int) -> dict:
    return envelope(sid, seq, "SESSION_END")
