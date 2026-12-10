"""Feature engine driven by keywords.py (Rule Language 1.6).

Not implemented yet (Phase 3). No feature is registered in keywords.FEATURES,
so nothing calls compute() until then.
"""
from __future__ import annotations


def compute(name: str, session, record):
    """The value of feature `name` for this event, or facts.MISSING."""
    from .facts import MISSING
    return MISSING
