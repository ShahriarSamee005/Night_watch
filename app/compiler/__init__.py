"""Rule compiler: English rule text -> compiled rule (Rule Language 1.7).

compile_ruleset() turns the ruleset JSON of a SESSION_START or RULES_UPDATE
into a LiveRuleset the pipeline can run, or returns None when it cannot
(-> 422 COMPILATION_FAILED).

How a text is compiled:
  1. A global cache keyed by sha256(text), never by rule id. A text is
     translated once for the life of the process, whatever night says it.
  2. All cache misses of a ruleset go to an LLM in ONE call, by index.
     Providers are tried in order; a failure moves on to the next at once.
  3. outcome.py reads decision, reason, freeze and stop from the text itself
     and overrides the model. check.py rejects rules that cannot run and
     asks once more when the literals of text and rule do not line up.
  4. Nights that say the same text at the same moment share one call.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, field

from .. import config, keywords
from ..evaluator import fact_names
from . import check, llm, outcome, prompt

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
# sha256(text) -> the task that is translating it right now
_inflight: dict[str, asyncio.Task] = {}


def _text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_put(text: str, compiled: dict) -> None:
    _cache[_text_key(text)] = compiled


def cache_get(text: str) -> dict | None:
    return _cache.get(_text_key(text))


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


async def compile_ruleset(ruleset: dict, reply_by: float | None = None) -> LiveRuleset | None:
    """Compile every enabled rule. None means the whole ruleset failed.

    `reply_by` is a loop time: the answer must be decided by then, even if the
    request already spent part of its 8 seconds waiting for its turn.
    """
    live = default_only(ruleset)
    enabled = [meta for meta in ruleset["rules"] if meta["enabled"]]    # a disabled rule is skipped completely
    texts = list(dict.fromkeys(meta["text"] for meta in enabled))

    loop = asyncio.get_running_loop()
    deadline = loop.time() + config.COMPILE_BUDGET_S
    if reply_by is not None:
        deadline = min(deadline, reply_by)
    if not await _ensure_compiled(texts, deadline):
        log.warning("cannot compile ruleset %s", live.version)
        return None

    for meta in enabled:
        try:
            live.rules.append(_build_rule(meta, cache_get(meta["text"])))
        except (AttributeError, KeyError, TypeError):
            log.warning("cannot compile ruleset %s: unusable compiled rule", live.version)
            return None

    # Lower priority first; ties by id in ascending codepoint order.
    live.rules.sort(key=lambda rule: (rule.priority, rule.id))
    for rule in live.rules:
        for name in fact_names(rule.when):
            if keywords.is_response_fact(name) and name not in live.fact_names:
                live.fact_names.append(name)
    return live


async def _ensure_compiled(texts: list[str], deadline: float) -> bool:
    """True when every text is in the cache before the deadline."""
    loop = asyncio.get_running_loop()
    asked: set[str] = set()                 # texts this request already sent to a model itself
    while True:
        missing = [text for text in texts if cache_get(text) is None]
        if not missing:
            return True
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        waits = {_inflight[key] for text in missing if (key := _text_key(text)) in _inflight}
        fresh = [text for text in missing if _text_key(text) not in _inflight and text not in asked]
        if fresh and llm.providers() and remaining >= config.LLM_MIN_ATTEMPT_S:
            asked.update(fresh)
            work = loop.create_task(_translate_batch(fresh, deadline))
            for text in fresh:
                _inflight[_text_key(text)] = work
            waits.add(work)
        if not waits:
            return False                    # nothing left to try or to wait for
        # The work is never cancelled: a call that outlives this request still fills the cache.
        await asyncio.wait(waits, timeout=remaining)


async def _translate_batch(texts: list[str], deadline: float) -> None:
    try:
        await _translate(texts, deadline)
    except Exception:
        log.exception("rule translation failed")
    finally:
        for text in texts:
            _inflight.pop(_text_key(text), None)


async def _translate(texts: list[str], deadline: float) -> None:
    """Fill the cache for as many of `texts` as possible. Starts no attempt after the deadline."""
    loop = asyncio.get_running_loop()
    system = prompt.system_prompt()
    pending = list(texts)
    problems: dict[str, list[str]] = {}             # text -> what was wrong with the last translation
    spare: dict[str, tuple[int, dict]] = {}         # text -> (warnings, usable rule) kept in case nothing better comes
    replies = 0
    used: dict[str, int] = {}                       # attempts per "kind:model" entry in this ruleset

    while pending and replies < config.LLM_MAX_REPLIES:
        left = deadline - loop.time()
        if left < config.LLM_MIN_ATTEMPT_S:
            break
        candidates = [name for name in llm.providers() if used.get(name, 0) < config.LLM_MAX_TRIES_PER_MODEL]
        if not candidates:
            break
        # The least used entry that is not resting: a failure hands over at once, and a re-ask
        # goes to another model when there is one (a second opinion).
        ready = sorted((name for name in candidates if llm.ready_in(name) <= 0), key=lambda name: used.get(name, 0))
        if not ready:
            wait = min(llm.ready_in(name) for name in candidates)
            if wait + config.LLM_MIN_ATTEMPT_S > left:
                break
            await asyncio.sleep(wait + 0.05)        # a rate limit that ends within the budget is worth the wait
            continue
        name = ready[0]
        used[name] = used.get(name, 0) + 1
        notes = {index: problems[text] for index, text in enumerate(pending) if text in problems}
        try:
            raw = await llm.complete(name, system, prompt.user_prompt(pending, notes), config.LLM_PROVIDER_TIMEOUT_S)
        except llm.ProviderError as exc:
            log.warning("compile: %s", exc)
            continue
        items = _parse_reply(raw, len(pending))
        if not items:
            log.warning("compile: %s did not reply with usable JSON: %.300s", name, raw)
            continue
        replies += 1

        still = []
        for index, text in enumerate(pending):
            compiled, hard, soft = _assemble(text, items.get(index))
            if hard:
                log.info("compile: %s gave an unusable rule (%s): %s", name, "; ".join(hard),
                         json.dumps(items.get(index), ensure_ascii=False))
                problems[text] = hard
                still.append(text)
            elif soft:
                log.info("compile: %s gave a doubtful rule (%s): %s", name, "; ".join(soft),
                         json.dumps(compiled, ensure_ascii=False))
                if text not in spare or len(soft) < spare[text][0]:
                    spare[text] = (len(soft), compiled)
                problems[text] = soft
                still.append(text)
            else:
                _accept(text, compiled, name)
        pending = still

    for text in pending:
        if text in spare:               # usable, but its literals do not all line up with the text
            log.warning("compile: accepting a rule with open questions: %s", "; ".join(problems.get(text, [])))
            _accept(text, spare[text][1], "spare")
        else:
            log.warning("compile: no usable rule for one text: %s", "; ".join(problems.get(text, ["no reply"])))


def _accept(text: str, compiled: dict, source: str) -> None:
    check.mark_undefined(compiled["when"])
    cache_put(text, compiled)
    log.info("compiled (%s) %.60s... -> %s", source, text, json.dumps(compiled, ensure_ascii=False))


def _json_objects(raw: str):
    """Every JSON object in the reply, outermost first. Survives stray text, wrappers and a cut-off end."""
    decoder = json.JSONDecoder()
    at = raw.find("{")
    while at != -1:
        try:
            value, end = decoder.raw_decode(raw, at)
        except ValueError:
            at = raw.find("{", at + 1)              # broken here: look inside for whole objects
            continue
        yield value
        at = raw.find("{", end)


def _parse_reply(raw: str, count: int) -> dict[int, dict] | None:
    """index -> the model's rule object, or None when the reply holds no rule at all."""
    found: list[dict] = []
    for value in _json_objects(raw):
        if not isinstance(value, dict):
            continue
        if isinstance(value.get("rules"), list):
            found += [item for item in value["rules"] if isinstance(item, dict)]
        elif "when" in value:
            found.append(value)                     # a bare rule: a reply for one rule, or a salvaged piece
    if not found:
        return None
    items: dict[int, dict] = {}
    for position, item in enumerate(found):
        index = item.get("index", position)
        if isinstance(index, str) and index.isdigit():
            index = int(index)
        if check.is_whole(index) and 0 <= index < count and index not in items:
            items[index] = item
    return items or None


def _assemble(text: str, item) -> tuple[dict | None, list[str], list[str]]:
    """(compiled rule, structural problems, literal warnings) for one model answer."""
    if not isinstance(item, dict):
        return None, ["no translation came back for this rule"], []
    said = outcome.parse_outcome(text)
    then = {}
    for part in ("decision", "reason"):
        model = item.get(part)
        model = model.strip().upper() if isinstance(model, str) else model
        if said[part] is not None and model != said[part]:
            log.warning("compile: the text says %s %s, the model said %r; the text wins", part, said[part], model)
        then[part] = said[part] if said[part] is not None else model
    if item.get("freeze") is not None and item.get("freeze") != said["freeze"]:
        log.warning("compile: the text says freeze %s, the model said %r; the text wins", said["freeze"],
                    item.get("freeze"))
    then["freeze"] = said["freeze"] and then["decision"] == "DECLINE"       # only a DECLINE rule can freeze
    stop = item.get("stop")
    if said["stop"] is not None:
        if stop is not None and stop != said["stop"]:
            log.warning("compile: the text says stop %s, the model said %r; the text wins", said["stop"], stop)
        stop = said["stop"]

    compiled = {"when": check.normalise(item.get("when")), "then": then, "stop": stop}
    hard = check.structural_problems(compiled)
    if hard:
        return None, hard, []
    return compiled, [], check.literal_warnings(text, compiled)
