"""The keyword table as data (Rule Language 2).

One registry of every name a rule may read. Anything outside it is missing.
The feature rows (f.*) are added in Phase 3.
"""
from __future__ import annotations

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

# name -> feature spec. Filled in Phase 3.
FEATURES: dict[str, dict] = {}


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
