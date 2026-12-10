"""Feature engine driven by keywords.py (Rule Language 1.6).

A feature is computed from the night's history: every valid, non-duplicate
event already processed, in seq order, whatever decision it got and whatever
ruleset was live. Features are computed lazily, only for the names a live
enabled rule reads, and only for events that reach the rule engine.
"""
from __future__ import annotations

import json
from datetime import timedelta

from . import keywords
from .evaluator import compare, json_type
from .facts import MISSING, event_path
from .timeutil import whole_minutes


def _is_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, int)


def _same(a, b) -> bool:
    """The same value of the same type (true is not 1)."""
    return json_type(a) == json_type(b) and a == b


def _identity(value) -> tuple[str, str]:
    """Distinct counting: values of different types differ."""
    return json_type(value), json.dumps(value, sort_keys=True, ensure_ascii=False)


def latest_earlier(history, qualifies):
    """The "latest earlier event": the qualifying history event with the latest ts.

    Assumption (the PDFs do not say which one wins if ts and seq disagree):
    latest means latest in time; among equal ts, the one later in seq order.
    When ts never goes back as seq grows, this is simply the last one in the
    history.
    """
    found = None
    for rec in history:                     # seq order, so >= keeps the later seq on a tie
        if qualifies(rec) and (found is None or rec.ts >= found.ts):
            found = rec
    return found


def compute(name: str, session, record):
    """The value of feature `name` for the event in `record`, or MISSING."""
    spec = keywords.FEATURES.get(name)
    if spec is None:
        return MISSING                      # not in the keyword table: never computed
    key_path = keywords.KEY_PATHS[spec.key]
    key_value = event_path(record.event, key_path)
    if key_value is MISSING:
        return MISSING                      # the current event has no value at the key

    def qualifies(rec) -> bool:
        """Right event type, same key value, passes the filter. Not the window."""
        if rec.type not in spec.event_types:
            return False
        value = event_path(rec.event, key_path)
        if value is MISSING or not _same(value, key_value):
            return False                    # a past event with no value at the key never counts
        if spec.filter is not None:
            fact = event_path(rec.event, spec.filter["fact"][len("event."):])
            if not compare(fact, spec.filter["op"], spec.filter.get("value")):
                return False
        return True

    now = record.ts

    # Latest earlier event: no window, the current event never counts.
    if spec.kind in ("last_value", "mins_since"):
        rec = latest_earlier(session.history, qualifies)
        if rec is None:
            return MISSING
        if spec.kind == "mins_since":
            return whole_minutes(rec.ts, now)
        return event_path(rec.event, spec.target)              # MISSING if that event has none

    # Windowed: ts in [now - W, now], both ends included.
    start = now - timedelta(minutes=spec.window_min)
    counted = [rec for rec in session.history if start <= rec.ts <= now and qualifies(rec)]
    if spec.include_current and qualifies(record):
        counted.append(record)

    if spec.kind == "count":
        return len(counted)
    values = [event_path(rec.event, spec.target) for rec in counted]
    if spec.kind == "distinct":
        return len({_identity(value) for value in values if value is not MISSING})
    amounts = [value for value in values if _is_number(value)]     # events without it are skipped
    if spec.kind == "sum":
        return sum(amounts)
    if spec.kind == "max":
        return max(amounts) if amounts else MISSING
    return MISSING
