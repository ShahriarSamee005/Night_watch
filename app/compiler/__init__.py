"""Rule compiler: English rule text -> compiled rule (Rule Language 1.7).

compile_ruleset() turns the ruleset JSON of a SESSION_START or RULES_UPDATE
into a LiveRuleset the pipeline can run, or returns None when it cannot
(-> 422 COMPILATION_FAILED).

Until the LLM compiler of Phase 4 exists, a rule's compiled form comes from:
  1. a "compiled" list carried in the ruleset itself (tests), matched by id;
  2. the text cache, which a fixture file can preload (dev and tests).
The cache is keyed by the rule TEXT, never by rule id.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .. import keywords
from ..evaluator import fact_names

log = logging.getLogger("nightwatch.compiler")


@dataclass
class Rule:
    id: str
    priority: int
    when: object
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass
class LiveRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[Rule] = field(default_factory=list)        # enabled only, in evaluation order
    fact_names: list[str] = field(default_factory=list)    # facts echoed in every response


# sha256(text) -> {"when": ..., "then": {...}, "stop": ...}
_cache: dict[str, dict] = {}


def _text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_put(text: str, compiled: dict) -> None:
    _cache[_text_key(text)] = compiled


def cache_get(text: str) -> dict | None:
    return _cache.get(_text_key(text))


def load_fixture_file(path: str | Path) -> int:
    """Preload the text cache from a JSON list of {"text", "when", "then", "stop"}."""
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    for entry in entries:
        cache_put(entry["text"], {k: entry[k] for k in ("when", "then", "stop")})
    return len(entries)


def default_only(ruleset: dict) -> LiveRuleset:
    """A ruleset with no rules: every event that reaches the rule engine gets the default."""
    default = ruleset.get("default") or {}
    return LiveRuleset(str(ruleset.get("version", "")), default.get("decision", "APPROVE"),
                       default.get("reason", "NONE"))


def _build_rule(meta: dict, compiled: dict) -> Rule:
    then = compiled.get("then") or {}
    return Rule(id=meta["id"], priority=meta["priority"], when=compiled.get("when"),
                decision=then["decision"], reason=then["reason"],
                freeze=then.get("freeze") is True, stop=compiled.get("stop") is True)


async def compile_ruleset(ruleset: dict) -> LiveRuleset | None:
    """Compile every enabled rule. None means the whole ruleset failed."""
    carried = {}
    for item in ruleset.get("compiled") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            carried[item["id"]] = item

    live = default_only(ruleset)
    for meta in ruleset["rules"]:
        if not meta["enabled"]:
            continue                                    # a disabled rule is skipped completely
        compiled = carried.get(meta["id"]) or cache_get(meta["text"])
        if compiled is None:
            log.warning("cannot compile ruleset %s: no compiled form for one rule", live.version)
            return None
        try:
            live.rules.append(_build_rule(meta, compiled))
        except (KeyError, TypeError):
            log.warning("cannot compile ruleset %s: unusable compiled rule", live.version)
            return None

    # Lower priority first; ties by id in ascending codepoint order.
    live.rules.sort(key=lambda rule: (rule.priority, rule.id))
    for rule in live.rules:
        for name in fact_names(rule.when):
            if keywords.is_response_fact(name) and name not in live.fact_names:
                live.fact_names.append(name)
    return live
