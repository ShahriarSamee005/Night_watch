"""The keyword table as data (Rule Language 2).

One registry of every name a rule may read. Anything outside it is missing.
The feature rows were transcribed from the PDF one by one; the names are
deliberately similar, so tests/test_features.py re-checks every row against
the PDF text.
"""
from __future__ import annotations

from dataclasses import dataclass

# Event fields: read from the current event by dotted path. keyword -> meaning.
EVENT_FIELDS = {
    "event.type": "the event type (one of the event types)",
    "event.amount": "the amount in whole Taka (money events)",
    "event.account_id": "the customer's own account at the bank (money events)",
    "event.customer.id": "the customer",
    "event.customer.segment": "the customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL",
    "event.customer.age_band": 'the customer\'s age band, a string: "18-25", "26-35", "36-45", "46-59" or "60+"',
    "event.customer.account_age_days": "days since the customer's account was opened",
    "event.customer.last_active_days": "days since the customer was last active before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount in Taka",
    "event.customer.home_geo": "the customer's usual city or district",
    "event.geo": "where this event was made (transfer, MFS cash-out, login)",
    "event.device_id": "the device used (transfer, login, password reset)",
    "event.rail": "the transfer rail: NPSB, BEFTN, RTGS or INTERNAL",
    "event.memo": "free text the customer wrote on a transfer or MFS cash-out",
    "event.counterparty.account_id": "the payee's account (transfer)",
    "event.counterparty.bank": "the payee's bank (transfer)",
    "event.counterparty.name": "the payee's name (transfer)",
    "event.counterparty.first_seen": "the date this customer first paid this payee, or null if never (transfer)",
    "event.agent_id": "the MFS agent who paid the cash out",
    "event.card_id": "the card used (card payment)",
    "event.merchant.id": "the merchant (card payment)",
    "event.merchant.category": "what the merchant sells, e.g. GROCERY (card payment)",
    "event.merchant.country": "the merchant's country, e.g. BD (card payment)",
    "event.entry_mode": "how the card was used: ONLINE or POS",
    "event.biller_category": "what kind of bill, e.g. ELECTRICITY (bill payment)",
    "event.source": "who paid the salary (salary credit)",
    "event.source_country": "where the remittance came from (incoming remittance)",
    "event.success": "whether the login worked, a boolean (login)",
    "event.old_device_id": "the device before the change (device change)",
    "event.new_device_id": "the device after the change (device change)",
    "event.method": "how the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset)",
    "event.beneficiary.account_id": "the account saved as a payee (beneficiary add)",
    "event.beneficiary.bank": "the saved payee's bank (beneficiary add)",
    "event.beneficiary.name": "the saved payee's name (beneficiary add)",
    "event.ref_seq": "the seq of the earlier event the verdict is about (analyst verdict)",
    "event.verdict": "FRAUD or LEGIT (analyst verdict)",
}
EVENT_KEYWORDS = frozenset(EVENT_FIELDS)

# Built-in facts. keyword -> (type, meaning).
BUILTINS = {
    "account.balance": ("integer", "what the customer could still spend from the account just before this event"),
    "txn.hour": ("integer", "the hour a clock in Dhaka showed when the event happened, 0-23"),
    "txn.geo_is_home": ("boolean", "whether the place of this event is exactly the customer's home place"),
    "txn.amount_pct_of_monthly_avg": (
        "integer", "the amount as a percentage of the customer's average monthly outgoing amount, rounded down"),
    "counterparty.is_new": ("boolean", "whether this is a transfer to a payee this customer has never paid before"),
    "counterparty.first_seen_days": ("integer", "how many days ago the customer first paid this payee"),
    "counterparty.confirmed_fraud": (
        "boolean", "whether the bank's analysts have confirmed this payee as a fraudster"),
    "counterparty.mins_since_beneficiary_add": (
        "integer", "full minutes since this customer last added this payee as a beneficiary"),
}
BUILTIN_FACTS = frozenset(BUILTINS)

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
# "{N}" keyword of the table -> its listed windows. No other window is defined.
FAMILIES: dict[str, tuple[int, ...]] = {
    "f.failed_logins_{N}m": (20, 30, 45, 60),
    "f.out_count_{N}m": (10, 15, 20, 25, 30),
    "f.out_sum_{N}m": (15, 30, 60, 90),
}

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
for _n in FAMILIES["f.failed_logins_{N}m"]:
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
for _n in FAMILIES["f.out_count_{N}m"]:
    _feature(f"f.out_count_{_n}m", "count", _OUT, "account", _n)
_feature("f.out_new_sum_90m", "sum", ["TRANSFER"], "account", 90, target="amount",
         filter={"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None})
_feature("f.out_sum_30m_inc", "sum", _OUT, "account", 30, include_current=True, target="amount")
for _n in FAMILIES["f.out_sum_{N}m"]:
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


# --- Meanings in words, for the rule compiler's prompt ----------------------

OUTGOING_WORD = "OUT"       # prompt shorthand for the four kinds of outgoing payment together
_PLURALS = {
    "LOGIN": "logins", "DEVICE_CHANGE": "device changes", "SIM_SWAP": "SIM swaps",
    "PASSWORD_RESET": "password resets", "TRANSFER": "transfers", "MFS_CASHOUT": "MFS cash-outs",
    "CARD_TXN": "card payments", "BILL_PAY": "bill payments",
}
_SINGULARS = {
    "LOGIN": "login", "DEVICE_CHANGE": "device change", "SIM_SWAP": "SIM swap",
    "PASSWORD_RESET": "password reset", "TRANSFER": "transfer", "MFS_CASHOUT": "MFS cash-out",
    "CARD_TXN": "card payment", "BILL_PAY": "bill payment",
}
_KEY_WORDS = {"account": "account", "customer": "customer", "card": "card", "device": "device",
              "payee": "payee account"}
_TARGET_WORDS = {
    "agent_id": "MFS agents", "account_id": "sending accounts", "customer.id": "customers",
    "device_id": "devices", "memo": "memo", "method": "reset method", "new_device_id": "new device",
}


def _event_words(spec: Feature, names: dict) -> str:
    """The counted events in words, filter included: "failed logins", "transfers or MFS cash-outs ..."."""
    if spec.event_types == _OUT:
        kinds = OUTGOING_WORD
    else:
        kinds = " or ".join(names[t] for t in spec.event_types)
    flt = spec.filter
    if flt is None:
        return kinds
    if flt["fact"] == "event.success":
        return f"{'successful' if flt['value'] else 'failed'} {kinds}"
    if flt["fact"] == "event.amount":
        return f"{kinds} with amount {'at least' if flt['op'] == 'gte' else 'at most'} {flt['value']}"
    return f"{kinds} to a payee never paid before (first_seen missing or null)"


def feature_meaning(spec: Feature, window: str | None = None) -> str:
    """One feature row in a few words, generated from its spec so the two cannot drift."""
    same = f"same {_KEY_WORDS[spec.key]}"
    if spec.kind == "mins_since":
        return f"minutes since the latest {_event_words(spec, _SINGULARS)}, {same}"
    if spec.kind == "last_value":
        return f"{_TARGET_WORDS[spec.target]} of the latest {_event_words(spec, _SINGULARS)}, {same}"
    head = {"count": "count of", "distinct": f"different {_TARGET_WORDS.get(spec.target)} among",
            "sum": "sum of amounts of", "max": "largest amount among"}[spec.kind]
    minutes = window if window is not None else spec.window_min
    current = ", +current" if spec.include_current else ""
    return f"{head} {_event_words(spec, _PLURALS)}, {same}, last {minutes} min{current}"


def prompt_feature_lines() -> list[str]:
    """One line per table row: families stay folded as {N} with their listed windows."""
    folded = {}
    for family, windows in FAMILIES.items():
        for n in windows:
            folded[family.replace("{N}", str(n))] = family
    lines, seen = [], set()
    for name in sorted(FEATURES):
        family = folded.get(name)
        if family is None:
            lines.append(f"{name}: {feature_meaning(FEATURES[name])}")
        elif family not in seen:
            seen.add(family)
            windows = ", ".join(str(n) for n in FAMILIES[family])
            lines.append(f"{family}: {feature_meaning(FEATURES[name], 'N')}; N only {windows}")
    return lines
