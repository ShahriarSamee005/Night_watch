"""The keyword table as data (Rule Language 2).

One registry of every name a rule may read. Anything outside it is missing.
The feature rows were transcribed from the PDF one by one; the names are
deliberately similar, so tests/test_features.py re-checks every row against
the PDF text.
"""
from __future__ import annotations

from dataclasses import dataclass

# Event fields: read from the current event by dotted path.
EVENT_KEYWORDS = frozenset({
    "event.type", "event.amount", "event.account_id",
    "event.customer.id", "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo",
    "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country",
    "event.entry_mode", "event.biller_category", "event.source", "event.source_country",
    "event.success", "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
})

BUILTIN_FACTS = frozenset({
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})

EVENT_TYPE_NAMES = {
    "LOGIN": "login", "DEVICE_CHANGE": "device change", "SIM_SWAP": "SIM swap",
    "PASSWORD_RESET": "password reset", "BENEFICIARY_ADD": "beneficiary add", "TRANSFER": "transfer",
    "MFS_CASHOUT": "MFS cash-out", "CARD_TXN": "card payment", "BILL_PAY": "bill payment",
    "SALARY_CREDIT": "salary credit", "REMITTANCE_IN": "incoming remittance",
    "ANALYST_VERDICT": "analyst verdict",
}

# The key a past event must share with the current event, as an event path.
KEY_PATHS = {
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}


@dataclass(frozen=True)
class Feature:
    """One feature row of the keyword table."""
    name: str
    kind: str                         # count | distinct | sum | max | last_value | mins_since
    event_types: tuple[str, ...]      # the event types that count
    key: str                          # account | customer | card | device | payee
    window_min: int | None            # minutes before this event, both ends included; None = no window
    include_current: bool = False     # "the current event also counts if it qualifies"
    filter: dict | None = None        # one leaf of the rule language on the counted event
    target: str | None = None         # event path measured by distinct / sum / max / last_value
    empty: int | None = 0             # value when nothing counts: 0, or None for missing


# name -> Feature. Every feature of the contest; there are no others.
FEATURES: dict[str, Feature] = {}

_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")      # the four kinds of outgoing payment
_FAILED = {"fact": "event.success", "op": "eq", "value": False}
_WORKED = {"fact": "event.success", "op": "eq", "value": True}
_EMPTY_BY_KIND = {"count": 0, "distinct": 0, "sum": 0, "max": None, "last_value": None, "mins_since": None}


def _feature(name, kind, event_types, key, window_min, *, include_current=False, filter=None, target=None):
    FEATURES[name] = Feature(name, kind, tuple(event_types), key, window_min, include_current, filter,
                             target, _EMPTY_BY_KIND[kind])


_feature("f.agents_90m", "distinct", ["MFS_CASHOUT"], "account", 90, include_current=True, target="agent_id")
_feature("f.bills_20m", "count", ["BILL_PAY"], "account", 20)
_feature("f.card_30m", "count", ["CARD_TXN"], "card", 30)
_feature("f.card_cnt_5m", "count", ["CARD_TXN"], "card", 5)
_feature("f.card_count_10m", "count", ["CARD_TXN"], "card", 10)
_feature("f.card_max_120m", "max", ["CARD_TXN"], "card", 120, include_current=True, target="amount")
_feature("f.card_max_30m", "max", ["CARD_TXN"], "card", 30, target="amount")
_feature("f.card_txn_15m", "count", ["CARD_TXN"], "card", 15)
_feature("f.cash_count_60m", "count", ["MFS_CASHOUT"], "customer", 60)
_feature("f.cash_max_45m", "max", ["MFS_CASHOUT"], "account", 45, target="amount")
_feature("f.cashouts_10m", "count", ["MFS_CASHOUT"], "account", 10)
_feature("f.cp_senders_30m", "distinct", ["TRANSFER"], "payee", 30, include_current=True, target="account_id")
_feature("f.cust_amt_60m", "sum", ["TRANSFER", "LOGIN"], "customer", 60, target="amount")
_feature("f.dev_big_60m", "count", ["TRANSFER", "MFS_CASHOUT"], "device", 60,
         filter={"fact": "event.amount", "op": "gte", "value": 10000})
_feature("f.dev_fail_30m", "count", ["LOGIN"], "device", 30, filter=_FAILED)
_feature("f.dev_people_60m", "distinct", ["LOGIN", "TRANSFER"], "device", 60, target="customer.id")
_feature("f.devices_60m", "distinct", ["LOGIN"], "customer", 60, target="device_id")
_feature("f.failed_25m", "count", ["LOGIN"], "customer", 25, filter=_FAILED)
for _n in (20, 30, 45, 60):                       # no other window is defined
    _feature(f"f.failed_logins_{_n}m", "count", ["LOGIN"], "customer", _n, filter=_FAILED)
_feature("f.last_memo", "last_value", ["TRANSFER"], "account", None, target="memo")
_feature("f.last_out_memo", "last_value", ["TRANSFER", "MFS_CASHOUT"], "account", None, target="memo")
_feature("f.last_reset_method", "last_value", ["PASSWORD_RESET"], "customer", None, target="method")
_feature("f.mins_since_device_change", "mins_since", ["DEVICE_CHANGE"], "customer", None)
_feature("f.mins_since_fail", "mins_since", ["LOGIN"], "customer", None, filter=_FAILED)
_feature("f.mins_since_login", "mins_since", ["LOGIN"], "customer", None, filter=_WORKED)
_feature("f.mins_since_out", "mins_since", _OUT, "account", None)
_feature("f.mins_since_reset", "mins_since", ["PASSWORD_RESET"], "customer", None)
_feature("f.mins_since_sim_swap", "mins_since", ["SIM_SWAP"], "customer", None)
_feature("f.new_device", "last_value", ["DEVICE_CHANGE"], "customer", None, target="new_device_id")
_feature("f.out_cnt_60m", "count", _OUT, "account", 60)
for _n in (10, 15, 20, 25, 30):                   # no other window is defined
    _feature(f"f.out_count_{_n}m", "count", _OUT, "account", _n)
_feature("f.out_new_sum_90m", "sum", ["TRANSFER"], "account", 90, target="amount",
         filter={"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None})
_feature("f.out_sum_30m_inc", "sum", _OUT, "account", 30, include_current=True, target="amount")
for _n in (15, 30, 60, 90):                       # no other window is defined
    _feature(f"f.out_sum_{_n}m", "sum", _OUT, "account", _n, target="amount")
_feature("f.payers_60m", "distinct", ["TRANSFER"], "payee", 60, target="account_id")
_feature("f.senders_15m", "distinct", ["TRANSFER"], "payee", 15, include_current=True, target="account_id")
_feature("f.senders_to_cp_60m", "distinct", ["TRANSFER"], "payee", 60, include_current=True, target="account_id")
_feature("f.small_card_10m", "count", ["CARD_TXN"], "card", 10,
         filter={"fact": "event.amount", "op": "lte", "value": 100})
_feature("f.tr_max_60m", "max", ["TRANSFER"], "account", 60, target="amount")


def feature_table() -> list[tuple[str, ...]]:
    """Rows of name | kind | event types | key | window | include_current | filter | empty."""
    rows = []
    for spec in sorted(FEATURES.values(), key=lambda s: s.name):
        what = spec.kind if spec.target is None else f"{spec.kind}({spec.target})"
        flt = "-" if spec.filter is None else (
            f"{spec.filter['fact'][6:]} {spec.filter['op']}"
            + ("" if spec.filter["op"] == "is_missing" else f" {str(spec.filter['value']).lower()}"))
        rows.append((spec.name, what, ",".join(spec.event_types), spec.key,
                     "-" if spec.window_min is None else str(spec.window_min),
                     "yes" if spec.include_current else "no", flt,
                     "missing" if spec.empty is None else str(spec.empty)))
    return rows


def kind_of(name) -> str | None:
    """'event', 'builtin' or 'feature' for a keyword of the table; None for anything else."""
    if not isinstance(name, str):
        return None
    if name in EVENT_KEYWORDS:
        return "event"
    if name in BUILTIN_FACTS:
        return "builtin"
    if name in FEATURES:
        return "feature"
    return None


def is_response_fact(name) -> bool:
    """Facts echoed in a response: built-in facts and features, never event.* or unknown names."""
    return kind_of(name) in ("builtin", "feature")
