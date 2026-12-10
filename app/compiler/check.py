"""Checks on one compiled rule before it is trusted.

structural_problems(): the rule cannot be run as it is. The rule is unusable.
literal_warnings():    the rule may not say what the text says. Worth one more
                       ask if there is time, but never a reason to fail.

Only shape is checked. A value whose type does not fit its fact or operator
("the number 1" on a boolean) is a legal rule that never matches, so it is
kept exactly as said.
"""
from __future__ import annotations

import re

from .. import keywords
from ..validation import AGE_BANDS, ENTRY_MODES, EVENT_TYPES, RAILS, SEGMENTS, VERDICTS
from .outcome import DECISIONS, REASONS, quoted_strings, without_quotes

OPS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
LIST_OPS = ("in", "not_in", "contains_any")
UNDEFINED = "undefined:"
MAX_DEPTH = 12          # a guard against runaway output, not a validator: real rules nest 5 deep at most

_PLAIN_ENUMS = RAILS | SEGMENTS | AGE_BANDS | ENTRY_MODES | VERDICTS | EVENT_TYPES
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?![\w])")
_DIGITS = re.compile(r"\d+")


def is_whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalise(condition):
    """Tidy model output without changing meaning: 60.0 -> 60, a missing is_missing value -> true."""
    if isinstance(condition, dict):
        if "fact" in condition:
            leaf = {"fact": condition.get("fact"), "op": condition.get("op"), "value": _whole(condition.get("value"))}
            if leaf["op"] == "is_missing":
                leaf["value"] = True                    # ignored by the evaluator
            return leaf
        for group in ("all", "any"):
            if group in condition and isinstance(condition[group], list):
                return {group: [normalise(child) for child in condition[group]]}
        if "not" in condition:
            return {"not": normalise(condition["not"])}
    return condition


def _whole(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_whole(item) for item in value]
    return value


def leaves(condition) -> list[dict]:
    if not isinstance(condition, dict):
        return []
    if "fact" in condition:
        return [condition]
    if "not" in condition:
        return leaves(condition["not"])
    found = []
    for group in ("all", "any"):
        for child in condition.get(group) or []:
            found += leaves(child)
    return found


def structural_problems(compiled: dict) -> list[str]:
    """Why this compiled rule cannot be used. Empty means usable."""
    problems: list[str] = []
    if not isinstance(compiled, dict):
        return ["the rule is not a JSON object"]
    _condition(compiled.get("when"), 1, problems)
    then = compiled.get("then")
    if not isinstance(then, dict):
        return problems + ["the outcome is missing"]
    if then.get("decision") not in DECISIONS:
        problems.append(f"decision must be one of {', '.join(DECISIONS)}")
    if then.get("reason") not in REASONS:
        problems.append(f"reason must be one of {', '.join(REASONS)}")
    if not isinstance(then.get("freeze", False), bool):
        problems.append("freeze must be true or false")
    elif then.get("freeze") and then.get("decision") != "DECLINE":
        problems.append("freeze is only allowed on a DECLINE rule")
    if not isinstance(compiled.get("stop"), bool):
        problems.append("stop must be true or false")
    return problems


def _condition(condition, depth: int, problems: list[str]) -> None:
    if depth > MAX_DEPTH:
        problems.append("the condition is nested too deeply")
        return
    if not isinstance(condition, dict):
        problems.append("a condition must be an object with fact/op/value, all, any or not")
        return
    if "fact" in condition:
        fact, op = condition.get("fact"), condition.get("op")
        if not isinstance(fact, str) or not fact:
            problems.append("a leaf needs a fact keyword")
        if op not in OPS:
            problems.append(f"unknown operator {op!r}")
            return
        value = condition.get("value")
        if op in LIST_OPS and not isinstance(value, list):
            problems.append(f"the value of {op} must be a list")
        if op not in LIST_OPS and isinstance(value, (list, dict)):
            problems.append(f"the value of {op} must be a single value")
        if isinstance(value, float) or (isinstance(value, list) and any(isinstance(v, (float, dict, list))
                                                                        for v in value)):
            problems.append("values are whole numbers, strings, true, false or null")
        return
    if "not" in condition:
        _condition(condition["not"], depth + 1, problems)
        return
    for group in ("all", "any"):
        if group in condition:
            if not isinstance(condition[group], list):
                problems.append(f"{group} must hold a list of conditions")
                return
            for child in condition[group]:
                _condition(child, depth + 1, problems)
            return
    problems.append("a condition must be an object with fact/op/value, all, any or not")


def unknown_facts(condition) -> list[str]:
    """Facts that are neither table keywords nor marked undefined."""
    return [leaf["fact"] for leaf in leaves(condition)
            if isinstance(leaf.get("fact"), str) and not leaf["fact"].startswith(UNDEFINED)
            and keywords.kind_of(leaf["fact"]) is None]


def mark_undefined(condition):
    """A fact the table does not define reads as missing; say so in its name."""
    for leaf in leaves(condition):
        fact = leaf.get("fact")
        if isinstance(fact, str) and not fact.startswith(UNDEFINED) and keywords.kind_of(fact) is None:
            leaf["fact"] = UNDEFINED + fact
    return condition


def literal_warnings(text: str, compiled: dict) -> list[str]:
    """Places where the literals of the text and of the rule do not line up."""
    warnings: list[str] = []
    when = compiled.get("when")
    rule_leaves = leaves(when)
    quoted = quoted_strings(text)
    text_numbers = set(_NUMBER.findall(without_quotes(text)))
    quoted_numbers = {n for q in quoted for n in _NUMBER.findall(q)}

    values = []
    for leaf in rule_leaves:
        if leaf.get("op") == "is_missing":
            continue
        value = leaf.get("value")
        values += value if isinstance(value, list) else [value]
    strings = [v for v in values if isinstance(v, str)]
    numbers = [v for v in values if is_whole(v)]

    for name in unknown_facts(when):
        warnings.append(f'"{name}" is not a keyword of the table: use the exact keyword, or '
                        f'"undefined:<description>" if the table has none that fits exactly')

    # Everything quoted in the text is a value of the rule, exactly.
    for q in quoted:
        if q not in strings:
            warnings.append(f'the quoted value "{q}" of the text is not a value of the rule (copy it exactly)')

    # Every number of the text shows up somewhere in the rule.
    accounted = {str(n) for n in numbers}
    for s in strings:
        accounted.update(_DIGITS.findall(s))
    for leaf in rule_leaves:
        fact = leaf.get("fact")
        if not isinstance(fact, str):
            continue
        spec = keywords.FEATURES.get(fact)
        if spec is not None:
            if spec.window_min is not None:
                accounted.add(str(spec.window_min))
            if spec.filter is not None and is_whole(spec.filter.get("value")):
                accounted.add(str(spec.filter["value"]))
        elif fact.startswith(UNDEFINED) or keywords.kind_of(fact) is None:
            accounted.update(_DIGITS.findall(fact))
    for n in sorted(text_numbers):
        if n not in accounted and n.lstrip("-") not in accounted:
            warnings.append(f"the number {n} of the text is not used in the rule (as a value or as a feature's window)")

    # Every value of the rule is said in the text.
    for n in numbers:
        if str(n) not in text_numbers and str(n) not in quoted_numbers:
            warnings.append(f"the value {n} of the rule is not a number of the text")
    for s in strings:
        if s not in quoted and s not in _PLAIN_ENUMS:
            warnings.append(f'the value "{s}" of the rule is not quoted in the text and is not a published enum value')

    # A feature with a window: that window is said in the text.
    for leaf in rule_leaves:
        spec = keywords.FEATURES.get(leaf.get("fact")) if isinstance(leaf.get("fact"), str) else None
        if spec is not None and spec.window_min is not None and str(spec.window_min) not in text_numbers:
            warnings.append(f"{spec.name} looks at {spec.window_min} minutes, but the text never says "
                            f"{spec.window_min}: if no keyword has the window of the text, the fact is undefined")
    return list(dict.fromkeys(warnings))
