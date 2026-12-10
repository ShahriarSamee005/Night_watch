"""Request validation -> error codes (Problem Statement 7 and 8.4).

A 400 changes no state, is not stored and does not take its seq's turn, so
nothing here touches a session. Each invalid test event has exactly one
problem; fields are checked in the order the statement lists them.
"""
from __future__ import annotations

import json

from .timeutil import parse_date, parse_ts

MALFORMED_JSON = "MALFORMED_JSON"
MISSING_FIELD = "MISSING_FIELD"
INVALID_FIELD = "INVALID_FIELD"
UNKNOWN_TYPE = "UNKNOWN_TYPE"
UNKNOWN_SESSION = "UNKNOWN_SESSION"
UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"

MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_TYPES = MONEY_OUT_TYPES | MONEY_IN_TYPES
EVENT_TYPES = MONEY_TYPES | frozenset({
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "DEVICE_CHANGE", "LOGIN", "PASSWORD_RESET",
    "RULES_UPDATE", "SESSION_END", "SESSION_START", "SIM_SWAP",
})

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})

_ABSENT = object()


def is_int(value) -> bool:
    """A real JSON integer. bool is checked first: isinstance(True, int) is True in Python."""
    return not isinstance(value, bool) and isinstance(value, int)


_CHECKS = {
    "str": lambda v: isinstance(v, str),
    "int": is_int,
    "nonneg": lambda v: is_int(v) and v >= 0,
    "pos": lambda v: is_int(v) and v > 0,
    "bool": lambda v: isinstance(v, bool),
    "ts": lambda v: parse_ts(v) is not None,
    "obj": lambda v: isinstance(v, dict),
    "list": lambda v: isinstance(v, list),
}

# (dotted path, kind). A parent block is always listed before its children.
_ENVELOPE = [("session_id", "str"), ("seq", "pos"), ("type", "str"), ("ts", "ts"), ("received_at", "ts")]
_CUSTOMER = [
    ("customer", "obj"), ("customer.id", "str"), ("customer.segment", SEGMENTS),
    ("customer.age_band", AGE_BANDS), ("customer.account_age_days", "nonneg"),
    ("customer.last_active_days", "nonneg"), ("customer.avg_monthly_out", "nonneg"),
    ("customer.home_geo", "str"),
]
_MONEY = [("account_id", "str"), ("amount", "pos")]
_TYPE_FIELDS = {
    "ANALYST_VERDICT": [("ref_seq", "pos"), ("verdict", VERDICTS)],
    "BENEFICIARY_ADD": _CUSTOMER + [("beneficiary", "obj"), ("beneficiary.account_id", "str"),
                                    ("beneficiary.bank", "str"), ("beneficiary.name", "str")],
    "BILL_PAY": _CUSTOMER + _MONEY + [("biller_category", "str")],
    "CARD_TXN": _CUSTOMER + _MONEY + [("card_id", "str"), ("merchant", "obj"), ("merchant.id", "str"),
                                      ("merchant.category", "str"), ("merchant.country", "str"),
                                      ("entry_mode", ENTRY_MODES)],
    "DEVICE_CHANGE": _CUSTOMER + [("old_device_id", "str"), ("new_device_id", "str")],
    "LOGIN": _CUSTOMER + [("device_id", "str"), ("geo", "str"), ("success", "bool")],
    "MFS_CASHOUT": _CUSTOMER + _MONEY + [("agent_id", "str"), ("geo", "str")],
    "PASSWORD_RESET": _CUSTOMER + [("device_id", "str"), ("method", "str")],
    "REMITTANCE_IN": _CUSTOMER + _MONEY + [("source_country", "str")],
    "RULES_UPDATE": [("rules", "obj")],
    "SALARY_CREDIT": _CUSTOMER + _MONEY + [("source", "str")],
    "SESSION_END": [],
    "SESSION_START": [("config", "obj"), ("config.night_start", "ts"), ("config.night_end", "ts"),
                      ("config.hold_capacity_per_hour", "nonneg"), ("config.gap_timeout_ms", "nonneg"),
                      ("config.accounts", "list"), ("config.rules", "obj")],
    "SIM_SWAP": _CUSTOMER,
    "TRANSFER": _CUSTOMER + _MONEY + [("rail", RAILS), ("device_id", "str"), ("geo", "str"),
                                      ("counterparty", "obj"), ("counterparty.account_id", "str"),
                                      ("counterparty.bank", "str"), ("counterparty.name", "str")],
}
_ACCOUNT = [("account_id", "str"), ("customer_id", "str"), ("balance", "int")]
_RULESET = [("default", "obj"), ("default.decision", DECISIONS), ("default.reason", "str"), ("rules", "list")]
_RULE = [("id", "str"), ("priority", "int"), ("enabled", "bool"), ("text", "str")]


def _reject_constant(name: str):
    raise ValueError(f"{name} is not JSON")


def parse_body(raw: bytes) -> dict | None:
    """The request body as a JSON object, or None (-> 400 MALFORMED_JSON)."""
    try:
        event = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None
    return event if isinstance(event, dict) else None


def _check(value, kind) -> str | None:
    if value is _ABSENT or value is None:
        return MISSING_FIELD
    if isinstance(kind, frozenset):
        ok = isinstance(value, str) and value in kind
    else:
        ok = _CHECKS[kind](value)
    return None if ok else INVALID_FIELD


def _check_fields(obj: dict, specs) -> str | None:
    for path, kind in specs:
        node = obj
        *parents, leaf = path.split(".")
        for parent in parents:
            node = node[parent]
        error = _check(node.get(leaf, _ABSENT), kind)
        if error:
            return error
    return None


def _check_list(items: list, specs) -> str | None:
    for item in items:
        if item is None:
            return MISSING_FIELD
        if not isinstance(item, dict):
            return INVALID_FIELD
        error = _check_fields(item, specs)
        if error:
            return error
    return None


def _check_ruleset(ruleset: dict) -> str | None:
    """Only what the service itself needs to run; rulesets are always well-formed."""
    return _check_fields(ruleset, _RULESET) or _check_list(ruleset["rules"], _RULE)


def _check_special(event: dict, etype: str) -> str | None:
    """The fields that do not follow the plain 'required and typed' pattern."""
    if etype in ("TRANSFER", "MFS_CASHOUT"):
        memo = event.get("memo")                     # may be absent or null
        if memo is not None and not isinstance(memo, str):
            return INVALID_FIELD
    if etype == "TRANSFER":
        counterparty = event["counterparty"]
        if "first_seen" not in counterparty:         # the key is required, null is allowed
            return MISSING_FIELD
        first_seen = counterparty["first_seen"]
        if first_seen is not None and parse_date(first_seen) is None:
            return INVALID_FIELD
    elif etype == "SESSION_START":
        config = event["config"]
        return _check_list(config["accounts"], _ACCOUNT) or _check_ruleset(config["rules"])
    elif etype == "RULES_UPDATE":
        return _check_ruleset(event["rules"])
    return None


def validate_event(event: dict, get_session) -> str | None:
    """Return an error code for a 400, or None when the event is valid.

    get_session(session_id) returns the night's Session or None.
    """
    error = _check_fields(event, _ENVELOPE)
    if error:
        return error
    etype = event["type"]
    if etype not in EVENT_TYPES:
        return UNKNOWN_TYPE
    error = _check_fields(event, _TYPE_FIELDS[etype]) or _check_special(event, etype)
    if error:
        return error

    if etype == "SESSION_START":
        # seq 1 is always SESSION_START; it is the event that creates the night.
        return None if event["seq"] == 1 else INVALID_FIELD
    session = get_session(event["session_id"])
    if session is None:
        return UNKNOWN_SESSION
    if etype in MONEY_TYPES:
        if event["account_id"] not in session.accounts:
            return UNKNOWN_ACCOUNT
        if (etype == "TRANSFER" and event["rail"] == "INTERNAL"
                and event["counterparty"]["account_id"] not in session.accounts):
            return UNKNOWN_ACCOUNT
    return None
