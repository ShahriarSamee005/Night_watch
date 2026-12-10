"""Condition evaluation with strict typing (Rule Language 1.3, 1.4).

Every condition is exactly true or false; nothing ever raises. For every
operator except is_missing, a fact that is missing, null or of a type the
operator or value does not accept makes the leaf false, including neq and
not_in. A surrounding not then turns that false into true, on purpose.
"""
from __future__ import annotations

import unicodedata

from .facts import MISSING

_SCALARS = ("string", "number", "boolean")


def json_type(value) -> str:
    """JSON type name. bool is checked first: in Python True is an int."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    if isinstance(value, list):
        return "array"
    return "object"


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def compare(fact, op, value) -> bool:
    """One leaf: fact (a JSON value or MISSING) against value by operator op."""
    if fact is None:
        fact = MISSING
    if op == "is_missing":
        return fact is MISSING              # value is ignored
    if fact is MISSING:
        return False
    fact_type = json_type(fact)

    if op in ("eq", "neq"):
        if fact_type not in _SCALARS or json_type(value) != fact_type:
            return False
        return (fact == value) if op == "eq" else (fact != value)

    if op in ("gt", "gte", "lt", "lte"):
        if fact_type != "number" or json_type(value) != "number":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value

    if op in ("in", "not_in"):
        if fact_type not in _SCALARS or not isinstance(value, list):
            return False
        # An element of a different type never equals the fact.
        found = any(json_type(item) == fact_type and item == fact for item in value)
        return found if op == "in" else not found

    if op == "contains_any":
        if fact_type != "string" or not isinstance(value, list):
            return False
        haystack = _fold(fact)
        return any(isinstance(item, str) and _fold(item) in haystack for item in value)

    return False                             # unknown operator


def _evaluate(condition, get_fact) -> bool:
    if not isinstance(condition, dict):
        return False
    if "fact" in condition:
        return compare(get_fact(condition.get("fact")), condition.get("op"), condition.get("value"))
    if "all" in condition:
        children = condition["all"]
        return isinstance(children, list) and all(_evaluate(child, get_fact) for child in children)
    if "any" in condition:
        children = condition["any"]
        return isinstance(children, list) and any(_evaluate(child, get_fact) for child in children)
    if "not" in condition:
        return not _evaluate(condition["not"], get_fact)
    return False


def evaluate(condition, get_fact) -> bool:
    """True or false, never an error. get_fact(name) returns a JSON value or MISSING."""
    try:
        return _evaluate(condition, get_fact)
    except Exception:
        return False


def fact_names(condition) -> list[str]:
    """Every fact name a condition reads, in order of first appearance."""
    names: list[str] = []

    def walk(node, depth: int = 0) -> None:
        if not isinstance(node, dict) or depth > 32:
            return
        if "fact" in node:
            name = node["fact"]
            if isinstance(name, str) and name not in names:
                names.append(name)
            return
        for key in ("all", "any"):
            if isinstance(node.get(key), list):
                for child in node[key]:
                    walk(child, depth + 1)
        if "not" in node:
            walk(node["not"], depth + 1)

    walk(condition)
    return names
