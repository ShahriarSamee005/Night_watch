"""The 7-step money pipeline and non-money handling (Problem Statement 10.2).

process_event() runs one valid, new event in its turn, under the session
lock. It is the only place that changes a night's state.

A10 assumptions that live here:
- combine_matches(): what several matched rules add up to.
- config.DEFAULT_HOLD_USES_CAPACITY: a default HOLD uses analyst capacity.
- A default DECLINE never freezes: only a matched DECLINE rule can.
- _apply_verdict(): a FRAUD verdict on a transfer we never processed has no
  effect, because we do not know its payee.
"""
from __future__ import annotations

import json

from . import compiler, config
from .evaluator import evaluate
from .facts import FactContext
from .timeutil import hour_bucket, parse_ts
from .validation import MONEY_IN_TYPES, MONEY_OUT_TYPES, MONEY_TYPES

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


class Record:
    """One processed event of the night's history, with its ts parsed once."""
    __slots__ = ("event", "seq", "type", "ts")

    def __init__(self, event: dict):
        self.event = event
        self.seq = event["seq"]
        self.type = event["type"]
        self.ts = parse_ts(event["ts"])


def plain_ack() -> dict:
    """The one correct response to every non-money event (Problem Statement 8.2)."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def combine_matches(matched: list) -> tuple[str, list[str]]:
    """A10: several matched rules -> (decision, reason_codes).

    The most severe decision wins (DECLINE > HOLD > APPROVE). reason_codes are
    the reasons of the matched rules whose decision is the winning one, in
    evaluation order, duplicates removed (confirmed by the organizers).
    "NONE" is dropped when any other reason is present; if every such
    reason is "NONE", reason_codes is ["NONE"].
    """
    decision = max((rule.decision for rule in matched), key=config.DECISION_SEVERITY.__getitem__)
    reasons: list[str] = []
    for rule in matched:
        if rule.decision != decision:
            continue
        if rule.reason not in reasons:
            reasons.append(rule.reason)
    real = [reason for reason in reasons if reason != "NONE"]
    return decision, real or ["NONE"]


async def process_event(session, event: dict) -> tuple[int, dict]:
    record = Record(event)
    etype = record.type
    try:
        if etype in MONEY_TYPES:
            return 200, _decide_money(session, record)
        if etype == "SESSION_START":
            return await _install_ruleset(session, event["config"]["rules"])
        if etype == "RULES_UPDATE":
            return await _install_ruleset(session, event["rules"])
        if etype == "ANALYST_VERDICT":
            _apply_verdict(session, event)
        return 200, plain_ack()
    finally:
        # History is every processed event, in seq order, whatever its decision.
        session.history.append(record)
        session.records[record.seq] = record


async def _install_ruleset(session, ruleset: dict) -> tuple[int, dict]:
    """A complete new ruleset for the events that follow. On failure the old one stays."""
    # Compiling counts towards the 8 seconds of this request, and so does any
    # time it already spent waiting for a gap in front of it.
    arrived = session.sequencer.current_arrival
    reply_by = None if arrived is None else arrived + config.COMPILE_REPLY_BY_S
    live = await compiler.compile_ruleset(ruleset, reply_by)
    if live is None:
        # After a failed SESSION_START the session still has its default-only ruleset.
        return COMPILATION_FAILED
    session.ruleset = live
    return 200, plain_ack()


def _apply_verdict(session, event: dict) -> None:
    ref_seq, verdict = event["ref_seq"], event["verdict"]
    session.ledger.resolve_hold(ref_seq, verdict)
    referred = session.records.get(ref_seq)       # None: never processed, given up or in the future
    if verdict == "FRAUD" and referred is not None and referred.type == "TRANSFER":
        # The payee is a fraudster whatever we decided about that transfer.
        session.confirmed_fraud_payees.add(referred.event["counterparty"]["account_id"])


def _decide_money(session, record: Record) -> dict:
    event, ledger = record.event, session.ledger
    account, amount = event["account_id"], event["amount"]

    # 1. Money coming in: always credited, no rules.
    if record.type in MONEY_IN_TYPES:
        ledger.credit(account, amount)
        return _money_response("APPROVE", ["NONE"], [], [], ledger.available[account],
                               "APPROVE: incoming money credited; rules do not apply.")
    # 2. Frozen account.
    if ledger.is_frozen(account):
        return _money_response("DECLINE", ["ACCOUNT_FROZEN"], [], [], ledger.available[account],
                               f"DECLINE: account {account} is frozen for the rest of the night.")
    # 3. Funds. A balance equal to the amount is enough.
    if ledger.available[account] < amount:
        return _money_response("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], ledger.available[account],
                               f"DECLINE: available balance {ledger.available[account]} is lower "
                               f"than the amount {amount}.")

    # 4. Rule engine.
    ruleset = session.ruleset
    context = FactContext(session, record)
    matched = []
    for rule in ruleset.rules:
        if evaluate(rule.when, context.get):
            matched.append(rule)
            if rule.stop:
                break
    if matched:
        decision, reasons = combine_matches(matched)
        uses_capacity = True
        why = f"by {', '.join(rule.id for rule in matched)}"
    else:
        decision, reasons = ruleset.default_decision, [ruleset.default_reason]
        uses_capacity = config.DEFAULT_HOLD_USES_CAPACITY
        why = "by default, no rule matched"
    matched_ids = [rule.id for rule in matched]
    # Facts of every enabled rule, also the ones after a stop that were never evaluated.
    facts = context.response_facts(ruleset.fact_names)

    # 5. Hold capacity, per Dhaka clock hour of the held event.
    hour = hour_bucket(record.ts)
    counts_as_hold = decision == "HOLD" and uses_capacity
    if counts_as_hold and ledger.holds_in_hour(hour) >= session.hold_capacity_per_hour:
        explanation = (f"APPROVE: rules said HOLD {why} ({', '.join(reasons)}), but this hour's "
                       f"analyst capacity of {session.hold_capacity_per_hour} is used up")
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
    else:
        explanation = f"{decision} {why} ({', '.join(reasons)})"

    # 6. Freeze: the final decision is DECLINE and a matched DECLINE rule says freeze.
    actions = []
    if decision == "DECLINE" and any(rule.decision == "DECLINE" and rule.freeze for rule in matched):
        actions = [{"type": "FREEZE", "account_id": account}]
        ledger.freeze(account)
        explanation += f"; account {account} frozen"

    # 7. Apply the money effect.
    receiver = event["counterparty"]["account_id"] if event.get("rail") == "INTERNAL" else None
    if decision == "APPROVE":
        ledger.approve(account, amount, receiver)
    elif decision == "HOLD":
        ledger.hold(record.seq, account, amount, receiver, hour if counts_as_hold else None)

    if facts:
        shown = ", ".join(f"{name}={json.dumps(value, ensure_ascii=False)}" for name, value in facts.items())
        explanation += f"; facts: {shown}"
    return _money_response(decision, reasons, matched_ids, actions, ledger.available[account],
                           explanation + ".", facts)


def _money_response(decision, reasons, matched_ids, actions, balance_after, explanation, facts=None) -> dict:
    body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched_ids,
            "actions": actions, "balance_after": balance_after}
    if facts is not None:
        body["facts"] = facts
    body["explanation"] = explanation
    return body


def fallback_response(session, event: dict) -> tuple[int, dict]:
    """Best available answer if processing ever raises: the pipeline without the rule engine."""
    if event.get("type") not in MONEY_TYPES:
        return 200, plain_ack()
    ledger, account, amount = session.ledger, event["account_id"], event["amount"]
    note = "internal error; rules could not be evaluated."
    if event["type"] in MONEY_IN_TYPES:
        ledger.credit(account, amount)
        return 200, _money_response("APPROVE", ["NONE"], [], [], ledger.available[account], "APPROVE: " + note)
    if ledger.is_frozen(account):
        return 200, _money_response("DECLINE", ["ACCOUNT_FROZEN"], [], [], ledger.available[account],
                                    "DECLINE: " + note)
    if ledger.available[account] < amount:
        return 200, _money_response("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], ledger.available[account],
                                    "DECLINE: " + note)
    receiver = event["counterparty"]["account_id"] if event.get("rail") == "INTERNAL" else None
    ledger.approve(account, amount, receiver)
    return 200, _money_response("APPROVE", ["NONE"], [], [], ledger.available[account], "APPROVE: " + note)
