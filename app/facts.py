"""event.* lookup and built-in facts (Rule Language 1.5).

A FactContext resolves fact names for ONE event, just before that event is
applied. A value is either a JSON value or MISSING. null is missing; "" is
present. Nothing here ever raises.
"""
from __future__ import annotations

from . import keywords
from .timeutil import calendar_days, dhaka_hour, parse_date, whole_minutes
from .validation import MONEY_OUT_TYPES


class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING = _Missing()
_GEO_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT"})     # the money-out events that carry a geo


def event_path(event: dict, path: str):
    """A field of the event by dotted path. Absent or null is MISSING. No array indexing."""
    node = event
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return MISSING
        node = node[part]
    return MISSING if node is None else node


class FactContext:
    def __init__(self, session, record):
        self.session = session
        self.record = record
        self.event = record.event
        self._cache: dict[str, object] = {}

    def get(self, name):
        """The value of a keyword for this event, or MISSING."""
        if not isinstance(name, str):
            return MISSING
        if name not in self._cache:
            try:
                value = self._resolve(name)
            except Exception:           # a fact never raises; it is missing instead
                value = MISSING
            self._cache[name] = MISSING if value is None else value
        return self._cache[name]

    def _resolve(self, name: str):
        kind = keywords.kind_of(name)
        if kind == "event":
            return event_path(self.event, name[len("event."):])
        if kind == "builtin":
            return _BUILTINS[name](self)
        if kind == "feature":
            from . import features          # imported here: features itself imports this module
            return features.compute(name, self.session, self.record)
        return MISSING                  # not in the keyword table

    def response_facts(self, names) -> dict:
        """The facts object of a response: null for a missing value."""
        out = {}
        for name in names:
            value = self.get(name)
            out[name] = None if value is MISSING else value
        return out


# --- built-in facts ---------------------------------------------------------

def _account_balance(ctx: FactContext):
    if ctx.record.type not in MONEY_OUT_TYPES:
        return MISSING
    return ctx.session.ledger.available.get(ctx.event.get("account_id"), MISSING)


def _txn_hour(ctx: FactContext):
    if ctx.record.type not in MONEY_OUT_TYPES:
        return MISSING
    return dhaka_hour(ctx.record.ts)


def _txn_geo_is_home(ctx: FactContext):
    if ctx.record.type not in _GEO_TYPES:
        return MISSING
    geo = event_path(ctx.event, "geo")
    home = event_path(ctx.event, "customer.home_geo")
    if geo is MISSING or home is MISSING:
        return MISSING
    return type(geo) is type(home) and geo == home


def _txn_amount_pct(ctx: FactContext):
    if ctx.record.type not in MONEY_OUT_TYPES:
        return MISSING
    amount = event_path(ctx.event, "amount")
    average = event_path(ctx.event, "customer.avg_monthly_out")
    if not _is_number(amount) or not _is_number(average):
        return MISSING
    return amount * 100 // max(1, average)


def _counterparty_is_new(ctx: FactContext):
    if ctx.record.type != "TRANSFER":
        return MISSING
    return event_path(ctx.event, "counterparty.first_seen") is MISSING


def _counterparty_first_seen_days(ctx: FactContext):
    if ctx.record.type != "TRANSFER":
        return MISSING
    first_seen = parse_date(event_path(ctx.event, "counterparty.first_seen"))
    if first_seen is None:
        return MISSING
    return calendar_days(first_seen, ctx.record.ts)


def _counterparty_confirmed_fraud(ctx: FactContext):
    if ctx.record.type != "TRANSFER":
        return MISSING
    payee = event_path(ctx.event, "counterparty.account_id")
    if payee is MISSING:
        return MISSING
    return payee in ctx.session.confirmed_fraud_payees


def _counterparty_mins_since_beneficiary_add(ctx: FactContext):
    if ctx.record.type != "TRANSFER":
        return MISSING
    payee = event_path(ctx.event, "counterparty.account_id")
    customer = event_path(ctx.event, "customer.id")
    if payee is MISSING or customer is MISSING:
        return MISSING
    for past in reversed(ctx.session.history):          # latest first
        if (past.type == "BENEFICIARY_ADD"
                and _same(event_path(past.event, "customer.id"), customer)
                and _same(event_path(past.event, "beneficiary.account_id"), payee)):
            return whole_minutes(past.ts, ctx.record.ts)
    return MISSING


def _is_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, int)


def _same(a, b) -> bool:
    """Equal values of the same type (true is not 1)."""
    return type(a) is type(b) and a == b


_BUILTINS = {
    "account.balance": _account_balance,
    "txn.hour": _txn_hour,
    "txn.geo_is_home": _txn_geo_is_home,
    "txn.amount_pct_of_monthly_avg": _txn_amount_pct,
    "counterparty.is_new": _counterparty_is_new,
    "counterparty.first_seen_days": _counterparty_first_seen_days,
    "counterparty.confirmed_fraud": _counterparty_confirmed_fraud,
    "counterparty.mins_since_beneficiary_add": _counterparty_mins_since_beneficiary_add,
}
