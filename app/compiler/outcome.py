"""The outcome of a rule, read from its text without any model (Rule Language 1.7).

The desk always says the outcome with fixed words, so it can be read exactly.
Whatever this parser finds overrides the LLM. A field it cannot read for
sure (absent, or said in two different ways) is None, and the LLM's value
stands.
"""
from __future__ import annotations

import re

DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE")

# "…" or “…”: memo words, names, places. Never part of the outcome.
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')

_DECISION_WORDS = {
    "APPROVE": re.compile(r"\bapprove[ds]?\b"),
    "HOLD": re.compile(r"\b(?:hold|holds|held)\b"),
    "DECLINE": re.compile(r"\bdecline[ds]?\b"),
}
_DECISION_IT = re.compile(r"\b(approve|hold|decline)\s+it\b")
_REASON_WORDS = {
    "ACCOUNT_TAKEOVER": re.compile(r"\baccount\s+takeover\b"),
    "MULE_ACTIVITY": re.compile(r"\bmule\s+activity\b"),
    "SOCIAL_ENGINEERING_SCAM": re.compile(r"\bsocial\s+engineering\s+scam\b"),
    "CARD_TESTING": re.compile(r"\bcard\s+testing\b"),
    "DORMANT_REACTIVATION": re.compile(r"\bdormant\s+reactivation\b"),
    "NONE": re.compile(r"\bno\s+fraud\s+reason\b"),
}
_FREEZE = re.compile(r"\b(?:freeze|freezes|freezing|frozen)\b")
_STOP = re.compile(r"\bfurther\s+rules?\b")
_CONTINUE = re.compile(r"\bthe\s+rest\b")


def quoted_strings(text: str) -> list[str]:
    """The contents of every double-quoted string of the text, in order."""
    return [m.group(0)[1:-1] for m in _QUOTED.finditer(text)]


def without_quotes(text: str) -> str:
    """The text with every double-quoted string removed, so memo words cannot be read as outcomes."""
    return _QUOTED.sub(" ", text)


def _only(found: list[str]):
    return found[0] if len(found) == 1 else None


def parse_outcome(text: str) -> dict:
    """{"decision", "reason", "freeze", "stop"}; None where the text is not certain."""
    plain = without_quotes(text).lower().replace("’", "'")
    # "approve it", "hold it", "decline it" first; the bare word only if that form is not used.
    decision = _only(list(dict.fromkeys(m.group(1).upper() for m in _DECISION_IT.finditer(plain))))
    if decision is None and not _DECISION_IT.search(plain):
        decision = _only([name for name, pattern in _DECISION_WORDS.items() if pattern.search(plain)])
    reason = _only([name for name, pattern in _REASON_WORDS.items() if pattern.search(plain)])
    stops, continues = bool(_STOP.search(plain)), bool(_CONTINUE.search(plain))
    return {
        "decision": decision,
        "reason": reason,
        # Freeze is said or it is false; "not said means false".
        "freeze": bool(_FREEZE.search(plain)),
        "stop": None if stops == continues else stops,
    }
