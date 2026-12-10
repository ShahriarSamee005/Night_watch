"""Pipeline, ledger and built-in facts (Problem Statement 10; docs/phase.md A5, A6, A10).

Rule texts are already in the compiler's cache (tests/conftest.py rule());
expected values are worked out by hand from the statement.
"""
import asyncio
from pathlib import Path

from app.session import registry
from tests.conftest import (PLAIN_ACK, load_rule_fixture, beneficiary_add, bill_pay, card_txn, leaf, login, mfs_cashout, reads,
                            remittance, rule, rules_update, ruleset, salary, session_start, transfer, verdict)

SID = "S-1"
ALWAYS = {"all": []}
FREEZE_A1 = [{"type": "FREEZE", "account_id": "A-1"}]


async def post(client, event):
    return await client.post("/decide", json=event)


async def body(client, event) -> dict:
    response = await post(client, event)
    assert response.status_code == 200, response.text
    return response.json()


async def start(client, rules=None, **kwargs):
    assert await body(client, session_start(SID, ruleset=rules, **kwargs)) == PLAIN_ACK


def expect(got: dict, decision, reasons, matched, actions, balance):
    assert (got["decision"], got["reason_codes"], got["matched_rules"], got["actions"], got["balance_after"]) == \
           (decision, reasons, matched, actions, balance), got
    assert isinstance(got["explanation"], str) and got["explanation"]


# --- steps 1 to 3 -----------------------------------------------------------

async def test_money_in_is_credited_without_rules_even_into_a_frozen_account(client):
    await start(client, ruleset(rule("R-1", ALWAYS, decision="DECLINE", reason="MULE_ACTIVITY", freeze=True, stop=True)))
    got = await body(client, salary(SID, 2, amount=2500))
    expect(got, "APPROVE", ["NONE"], [], [], 82500)
    assert "facts" not in got
    expect(await body(client, remittance(SID, 3, amount=500)), "APPROVE", ["NONE"], [], [], 83000)

    expect(await body(client, transfer(SID, 4, amount=10)), "DECLINE", ["MULE_ACTIVITY"], ["R-1"], FREEZE_A1, 83000)
    expect(await body(client, remittance(SID, 5, amount=100)), "APPROVE", ["NONE"], [], [], 83100)
    frozen = await body(client, transfer(SID, 6, amount=10))
    expect(frozen, "DECLINE", ["ACCOUNT_FROZEN"], [], [], 83100)
    assert not frozen.get("facts")
    expect(await body(client, card_txn(SID, 7, amount=10)), "DECLINE", ["ACCOUNT_FROZEN"], [], [], 83100)
    # A freeze is per account: A-2 still reaches the rules.
    expect(await body(client, card_txn(SID, 8, amount=10, account="A-2", cid="C-2")),
           "DECLINE", ["MULE_ACTIVITY"], ["R-1"], [{"type": "FREEZE", "account_id": "A-2"}], 5000)


async def test_insufficient_funds_and_balance_equal_to_amount(client):
    await start(client)
    short = await body(client, card_txn(SID, 2, amount=5001, account="A-2", cid="C-2"))
    expect(short, "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 5000)
    assert not short.get("facts")
    exact = await body(client, card_txn(SID, 3, amount=5000, account="A-2", cid="C-2"))
    expect(exact, "APPROVE", ["NONE"], [], [], 0)
    assert exact["facts"] == {}                     # reached the rules; no rule reads anything
    expect(await body(client, bill_pay(SID, 4, amount=1, account="A-2", cid="C-2")),
           "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 0)
    expect(await body(client, salary(SID, 5, amount=1, account="A-2", cid="C-2")), "APPROVE", ["NONE"], [], [], 1)
    expect(await body(client, mfs_cashout(SID, 6, amount=1, account="A-2", cid="C-2")), "APPROVE", ["NONE"], [], [], 0)


async def test_funds_are_checked_before_rules_and_frozen_before_funds(client):
    await start(client, ruleset(rule("R-1", ALWAYS, decision="DECLINE", reason="CARD_TESTING", freeze=True)))
    expect(await body(client, transfer(SID, 2, amount=80001)), "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 80000)
    expect(await body(client, transfer(SID, 3, amount=80000)), "DECLINE", ["CARD_TESTING"], ["R-1"], FREEZE_A1, 80000)
    expect(await body(client, transfer(SID, 4, amount=80001)), "DECLINE", ["ACCOUNT_FROZEN"], [], [], 80000)


# --- step 5: hold capacity --------------------------------------------------

async def test_hold_capacity_per_dhaka_clock_hour(client):
    hold = rule("R-H", leaf("event.amount", "gte", 100), decision="HOLD", reason="MULE_ACTIVITY")
    await start(client, ruleset(hold), hold_capacity=2)
    held = ("HOLD", ["MULE_ACTIVITY"], ["R-H"], [])
    over = ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [])       # matched_rules unchanged

    expect(await body(client, transfer(SID, 2, amount=100)), *held, 79900)
    expect(await body(client, transfer(SID, 3, amount=100)), *held, 79800)
    expect(await body(client, transfer(SID, 4, amount=100)), *over, 79700)   # debited
    # Capacity never comes back in the hour, not even when an analyst resolves a hold.
    assert await body(client, verdict(SID, 5, 2, "FRAUD")) == PLAIN_ACK      # releases 100
    expect(await body(client, transfer(SID, 6, amount=100)), *over, 79700)
    expect(await body(client, transfer(SID, 7, amount=99)), "APPROVE", ["NONE"], [], [], 79601)
    # A new clock hour has fresh capacity; a HOLD turned into APPROVE used none.
    expect(await body(client, transfer(SID, 8, amount=100, ts="2026-12-10T23:00:00+06:00")), *held, 79501)
    expect(await body(client, transfer(SID, 9, amount=100, ts="2026-12-10T23:30:00+06:00")), *held, 79401)
    expect(await body(client, transfer(SID, 10, amount=100, ts="2026-12-10T23:59:59+06:00")), *over, 79301)
    expect(await body(client, transfer(SID, 11, amount=100, ts="2026-12-11T00:00:00+06:00")), *held, 79201)


async def test_zero_capacity_turns_every_hold_into_approve(client):
    await start(client, ruleset(rule("R-H", ALWAYS, decision="HOLD")), hold_capacity=0)
    expect(await body(client, transfer(SID, 2, amount=100)), "APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 79900)


# --- step 6: freeze ---------------------------------------------------------

async def test_freeze_needs_a_final_decline_and_a_matched_decline_rule_that_freezes(client):
    await start(client, ruleset(
        rule("R-D", leaf("event.amount", "gte", 50000), decision="DECLINE", reason="ACCOUNT_TAKEOVER",
             freeze=True, priority=10),
        rule("R-N", leaf("event.amount", "gte", 20000), decision="DECLINE", reason="MULE_ACTIVITY", priority=20)))
    expect(await body(client, transfer(SID, 2, amount=20000)), "DECLINE", ["MULE_ACTIVITY"], ["R-N"], [], 80000)
    expect(await body(client, transfer(SID, 3, amount=10)), "APPROVE", ["NONE"], [], [], 79990)
    expect(await body(client, transfer(SID, 4, amount=60000)),
           "DECLINE", ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"], ["R-D", "R-N"], FREEZE_A1, 79990)
    expect(await body(client, transfer(SID, 5, amount=10)), "DECLINE", ["ACCOUNT_FROZEN"], [], [], 79990)


# --- the default ------------------------------------------------------------

async def test_default_hold_reserves_and_uses_capacity(client):
    await start(client, ruleset(default=("HOLD", "MULE_ACTIVITY")), hold_capacity=1)
    got = await body(client, transfer(SID, 2, amount=100))
    expect(got, "HOLD", ["MULE_ACTIVITY"], [], [], 79900)
    assert got["facts"] == {}
    expect(await body(client, transfer(SID, 3, amount=100)), "APPROVE", ["HOLD_CAPACITY_EXCEEDED"], [], [], 79800)
    assert await body(client, verdict(SID, 4, 2, "FRAUD")) == PLAIN_ACK
    expect(await body(client, salary(SID, 5, amount=1)), "APPROVE", ["NONE"], [], [], 79901)


async def test_default_decline_never_freezes(client):
    await start(client, ruleset(default=("DECLINE", "NONE")))
    expect(await body(client, transfer(SID, 2, amount=100)), "DECLINE", ["NONE"], [], [], 80000)
    expect(await body(client, transfer(SID, 3, amount=100)), "DECLINE", ["NONE"], [], [], 80000)


# --- rule engine ------------------------------------------------------------

async def test_a_matching_stop_rule_ends_evaluation_and_a_non_matching_one_does_nothing(client):
    await start(client, ruleset(
        rule("R-A", leaf("event.amount", "gte", 1000), decision="APPROVE", reason="NONE", stop=True, priority=5),
        rule("R-B", leaf("event.amount", "gte", 100), decision="DECLINE", reason="MULE_ACTIVITY", priority=10)))
    expect(await body(client, transfer(SID, 2, amount=1000)), "APPROVE", ["NONE"], ["R-A"], [], 79000)
    expect(await body(client, transfer(SID, 3, amount=100)), "DECLINE", ["MULE_ACTIVITY"], ["R-B"], [], 79000)
    expect(await body(client, transfer(SID, 4, amount=99)), "APPROVE", ["NONE"], [], [], 78901)


async def test_several_matches_most_severe_wins_and_reasons_keep_order_without_duplicates(client):
    await start(client, ruleset(
        rule("R-1", ALWAYS, decision="HOLD", reason="ACCOUNT_TAKEOVER", priority=10),
        rule("R-2", leaf("event.amount", "gte", 500), decision="DECLINE", reason="MULE_ACTIVITY", priority=20),
        rule("R-3", ALWAYS, decision="HOLD", reason="ACCOUNT_TAKEOVER", priority=30),
        rule("R-4", ALWAYS, decision="APPROVE", reason="NONE", priority=40)))
    expect(await body(client, transfer(SID, 2, amount=500)),
           "DECLINE", ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"], ["R-1", "R-2", "R-3", "R-4"], [], 80000)
    expect(await body(client, transfer(SID, 3, amount=499)),
           "HOLD", ["ACCOUNT_TAKEOVER"], ["R-1", "R-3", "R-4"], [], 79501)


async def test_none_is_dropped_from_reason_codes_when_a_real_reason_matched(client):
    await start(client, ruleset(
        rule("R-A", ALWAYS, decision="APPROVE", reason="NONE", priority=10),
        rule("R-H", leaf("event.amount", "gte", 500), decision="HOLD", reason="ACCOUNT_TAKEOVER", priority=20),
        rule("R-A2", ALWAYS, decision="APPROVE", reason="NONE", priority=30)))
    expect(await body(client, transfer(SID, 2, amount=500)),
           "HOLD", ["ACCOUNT_TAKEOVER"], ["R-A", "R-H", "R-A2"], [], 79500)
    # Every matched reason is NONE: reason_codes is ["NONE"].
    expect(await body(client, transfer(SID, 3, amount=100)), "APPROVE", ["NONE"], ["R-A", "R-A2"], [], 79400)


async def test_rule_order_is_priority_then_id_by_codepoint_and_disabled_rules_are_skipped(client):
    await start(client, ruleset(
        rule("R-b", ALWAYS, reason="CARD_TESTING", priority=10),
        rule("R-B", ALWAYS, reason="MULE_ACTIVITY", priority=10),
        rule("R-off", ALWAYS, decision="DECLINE", reason="DORMANT_REACTIVATION", priority=1, enabled=False),
        rule("R-A", ALWAYS, reason="SOCIAL_ENGINEERING_SCAM", priority=10),
        rule("R-9", ALWAYS, reason="ACCOUNT_TAKEOVER", priority=-5)))
    expect(await body(client, transfer(SID, 2, amount=1)), "HOLD",
           ["ACCOUNT_TAKEOVER", "SOCIAL_ENGINEERING_SCAM", "MULE_ACTIVITY", "CARD_TESTING"],
           ["R-9", "R-A", "R-B", "R-b"], [], 79999)


async def test_rules_never_run_on_non_money_events(client):
    await start(client, ruleset(rule("R-1", ALWAYS, decision="DECLINE", reason="MULE_ACTIVITY", freeze=True)))
    assert await body(client, login(SID, 2)) == PLAIN_ACK
    assert await body(client, beneficiary_add(SID, 3)) == PLAIN_ACK
    assert not registry.get(SID).ledger.frozen


# --- facts in the response --------------------------------------------------

async def test_facts_cover_every_enabled_rule_even_after_a_stop(client):
    await start(client, ruleset(
        rule("R-1", {"all": [leaf("counterparty.is_new", "eq", True), leaf("event.amount", "gte", 5000)]},
             decision="HOLD", stop=True, priority=10),
        reads("R-2", "txn.hour", "account.balance", priority=20),
        reads("R-3", "txn.geo_is_home", priority=30, enabled=False),
        reads("R-4", "undefined:risk score", "f.no_such_feature", "event.memo", "risk.score",
              "txn.amount_pct_of_monthly_avg", priority=40)))
    stopped = await body(client, transfer(SID, 2, amount=6000))
    expect(stopped, "HOLD", ["ACCOUNT_TAKEOVER"], ["R-1"], [], 74000)
    assert stopped["facts"] == {"counterparty.is_new": True, "txn.hour": 22, "account.balance": 80000,
                                "txn.amount_pct_of_monthly_avg": 20}
    default = await body(client, transfer(SID, 3, amount=100))
    expect(default, "APPROVE", ["NONE"], [], [], 73900)
    assert default["facts"] == {"counterparty.is_new": True, "txn.hour": 22, "account.balance": 74000,
                                "txn.amount_pct_of_monthly_avg": 0}
    card = await body(client, card_txn(SID, 4, amount=500))
    assert card["facts"] == {"counterparty.is_new": None, "txn.hour": 22, "account.balance": 73900,
                             "txn.amount_pct_of_monthly_avg": 1}


async def test_built_in_fact_values(client):
    names = ("txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
             "counterparty.first_seen_days", "counterparty.confirmed_fraud",
             "counterparty.mins_since_beneficiary_add", "account.balance")
    await start(client, ruleset(reads("R-F", *names)))
    await body(client, beneficiary_add(SID, 2, payee="X-771"))                 # 22:02, this customer
    await body(client, beneficiary_add(SID, 3, payee="X-771", cid="C-2"))      # 22:03, another customer
    await body(client, beneficiary_add(SID, 4, payee="X-000"))                 # another payee

    known = await body(client, transfer(SID, 6, amount=1000, payee="X-771", first_seen="2026-12-01",
                                        ts="2026-12-10T22:06:59+06:00"))
    assert known["facts"] == {
        "txn.hour": 22, "txn.geo_is_home": False, "txn.amount_pct_of_monthly_avg": 3,
        "counterparty.is_new": False, "counterparty.first_seen_days": 9, "counterparty.confirmed_fraud": False,
        "counterparty.mins_since_beneficiary_add": 4, "account.balance": 80000}

    new_payee = transfer(SID, 7, amount=250, payee="X-999", geo="Rajshahi")
    new_payee["customer"]["avg_monthly_out"] = 0
    assert (await body(client, new_payee))["facts"] == {
        "txn.hour": 22, "txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 25000,
        "counterparty.is_new": True, "counterparty.first_seen_days": None, "counterparty.confirmed_fraud": False,
        "counterparty.mins_since_beneficiary_add": None, "account.balance": 79000}

    assert (await body(client, mfs_cashout(SID, 8, amount=100)))["facts"] == {
        "txn.hour": 22, "txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 0,
        "counterparty.is_new": None, "counterparty.first_seen_days": None, "counterparty.confirmed_fraud": None,
        "counterparty.mins_since_beneficiary_add": None, "account.balance": 78750}

    after_midnight = await body(client, bill_pay(SID, 9, amount=500, ts="2026-12-11T00:30:00+06:00"))
    assert after_midnight["facts"]["txn.hour"] == 0
    assert after_midnight["facts"]["txn.geo_is_home"] is None                 # a bill payment carries no geo
    assert after_midnight["facts"]["account.balance"] == 78650

    next_day = await body(client, transfer(SID, 10, amount=1, first_seen="2026-12-10",
                                           ts="2026-12-11T00:31:00+06:00"))
    assert next_day["facts"]["counterparty.first_seen_days"] == 1             # calendar days in Dhaka
    assert next_day["facts"]["account.balance"] == 78150
    assert next_day["facts"]["counterparty.mins_since_beneficiary_add"] == 149   # 22:02 -> 00:31


# --- INTERNAL transfers and analyst verdicts --------------------------------

async def test_approved_internal_transfer_credits_the_receiver_now(client):
    await start(client)
    expect(await body(client, transfer(SID, 2, amount=1000, rail="INTERNAL", payee="A-2")),
           "APPROVE", ["NONE"], [], [], 79000)
    expect(await body(client, card_txn(SID, 3, amount=6000, account="A-2", cid="C-2")), "APPROVE", ["NONE"], [], [], 0)


async def test_held_internal_transfer_credits_the_receiver_only_on_legit(client):
    await start(client, ruleset(rule("R-H", leaf("event.rail", "eq", "INTERNAL"), decision="HOLD", reason="MULE_ACTIVITY")))
    expect(await body(client, transfer(SID, 2, amount=1000, rail="INTERNAL", payee="A-2")),
           "HOLD", ["MULE_ACTIVITY"], ["R-H"], [], 79000)
    expect(await body(client, card_txn(SID, 3, amount=5001, account="A-2", cid="C-2")),
           "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 5000)
    assert await body(client, verdict(SID, 4, 2, "LEGIT")) == PLAIN_ACK
    expect(await body(client, card_txn(SID, 5, amount=6000, account="A-2", cid="C-2")), "APPROVE", ["NONE"], [], [], 0)
    # Captured: the sender stays debited.
    expect(await body(client, transfer(SID, 6, amount=79000)), "APPROVE", ["NONE"], [], [], 0)


async def test_fraud_verdict_releases_the_hold_once(client):
    await start(client, ruleset(rule("R-H", leaf("event.amount", "gte", 1000), decision="HOLD")))
    expect(await body(client, transfer(SID, 2, amount=1000)), "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 79000)
    assert await body(client, verdict(SID, 3, 2, "FRAUD")) == PLAIN_ACK
    expect(await body(client, transfer(SID, 4, amount=10)), "APPROVE", ["NONE"], [], [], 79990)
    assert await body(client, verdict(SID, 5, 2, "FRAUD")) == PLAIN_ACK       # repeated: nothing more
    assert await body(client, verdict(SID, 6, 2, "LEGIT")) == PLAIN_ACK       # already resolved
    expect(await body(client, transfer(SID, 7, amount=10)), "APPROVE", ["NONE"], [], [], 79980)


async def test_verdicts_with_no_money_effect(client):
    await start(client, ruleset(rule("R-H", leaf("event.amount", "gte", 1000), decision="HOLD")))
    expect(await body(client, transfer(SID, 2, amount=10)), "APPROVE", ["NONE"], [], [], 79990)
    assert await body(client, login(SID, 3)) == PLAIN_ACK
    for seq, ref, value in ((4, 2, "FRAUD"),     # was not a HOLD
                            (5, 3, "LEGIT"),     # not a money event
                            (6, 8, "FRAUD"),     # still in the future
                            (7, 1, "LEGIT")):    # SESSION_START
        assert await body(client, verdict(SID, seq, ref, value)) == PLAIN_ACK
    expect(await body(client, transfer(SID, 8, amount=1000)), "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 78990)
    expect(await body(client, transfer(SID, 9, amount=10)), "APPROVE", ["NONE"], [], [], 78980)
    assert set(registry.get(SID).ledger.open_holds) == {8}                    # the early verdict resolved nothing


async def test_fraud_verdict_on_a_transfer_marks_its_payee_whatever_we_decided(client):
    await start(client, ruleset(rule("R-CF", leaf("counterparty.confirmed_fraud", "eq", True),
                                     decision="DECLINE", reason="MULE_ACTIVITY")))
    clean = await body(client, transfer(SID, 2, amount=100, payee="X-771"))
    expect(clean, "APPROVE", ["NONE"], [], [], 79900)
    assert clean["facts"] == {"counterparty.confirmed_fraud": False}
    assert await body(client, verdict(SID, 3, 2, "FRAUD")) == PLAIN_ACK       # an APPROVED transfer: no money effect
    marked = await body(client, transfer(SID, 4, amount=100, payee="X-771"))
    expect(marked, "DECLINE", ["MULE_ACTIVITY"], ["R-CF"], [], 79900)
    assert marked["facts"] == {"counterparty.confirmed_fraud": True}
    assert (await body(client, transfer(SID, 5, amount=100, payee="X-999")))["facts"] == {"counterparty.confirmed_fraud": False}
    assert (await body(client, card_txn(SID, 6, amount=100)))["facts"] == {"counterparty.confirmed_fraud": None}

    # Declined for funds, never reached the rules: a FRAUD verdict still marks the payee.
    expect(await body(client, transfer(SID, 7, amount=999999, payee="X-555")),
           "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 79700)
    assert await body(client, verdict(SID, 8, 7, "FRAUD")) == PLAIN_ACK
    expect(await body(client, transfer(SID, 9, amount=1, payee="X-555")), "DECLINE", ["MULE_ACTIVITY"], ["R-CF"], [], 79700)
    # LEGIT marks nobody; neither does a FRAUD verdict on a card payment.
    assert await body(client, verdict(SID, 10, 5, "LEGIT")) == PLAIN_ACK
    assert await body(client, verdict(SID, 11, 6, "FRAUD")) == PLAIN_ACK
    expect(await body(client, transfer(SID, 12, amount=1, payee="X-999")), "APPROVE", ["NONE"], [], [], 79699)


# --- rulesets: updates, duplicates, 422 -------------------------------------

async def test_rules_update_applies_by_seq_and_duplicates_keep_their_first_answer(client):
    await start(client)
    decline_all = ruleset(rule("R-D", ALWAYS, decision="DECLINE", reason="CARD_TESTING"), version="R-2")

    async def later(event, delay):
        await asyncio.sleep(delay)
        return await body(client, event)

    # seq 3 arrives before the RULES_UPDATE at seq 2, but is judged under the new ruleset.
    after, update = await asyncio.gather(later(transfer(SID, 3, amount=100), 0.0),
                                         later(rules_update(SID, 2, decline_all), 0.05))
    assert update == PLAIN_ACK
    expect(after, "DECLINE", ["CARD_TESTING"], ["R-D"], [], 80000)

    first = await post(client, transfer(SID, 4, amount=100))
    assert await body(client, rules_update(SID, 5, ruleset(version="R-3"))) == PLAIN_ACK
    again = await post(client, transfer(SID, 4, amount=100))
    assert again.content == first.content and again.json()["decision"] == "DECLINE"
    expect(await body(client, transfer(SID, 6, amount=100)), "APPROVE", ["NONE"], [], [], 79900)


async def test_compilation_failure_is_a_422_that_takes_its_turn(client):
    uncompilable = {"version": "R-X", "default": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
                    "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": "words nobody has compiled"}]}
    failed = await post(client, session_start(SID, ruleset=uncompilable))
    assert failed.status_code == 422 and failed.json() == {"error": "COMPILATION_FAILED"}
    again = await post(client, session_start(SID, ruleset=uncompilable))
    assert again.status_code == 422 and again.content == failed.content

    # The night exists with its config and accounts but no rules: the default applies.
    got = await body(client, transfer(SID, 2, amount=100))
    expect(got, "HOLD", ["MULE_ACTIVITY"], [], [], 79900)
    assert got["facts"] == {}

    good = ruleset(rule("R-G", leaf("event.amount", "gte", 10), decision="DECLINE", reason="CARD_TESTING"))
    assert await body(client, rules_update(SID, 3, good)) == PLAIN_ACK
    expect(await body(client, transfer(SID, 4, amount=100)), "DECLINE", ["CARD_TESTING"], ["R-G"], [], 79900)

    # A failed RULES_UPDATE leaves the previous ruleset in force.
    failed_update = await post(client, rules_update(SID, 5, uncompilable))
    assert failed_update.status_code == 422 and failed_update.json() == {"error": "COMPILATION_FAILED"}
    assert (await post(client, rules_update(SID, 5, uncompilable))).status_code == 422
    expect(await body(client, transfer(SID, 6, amount=100)), "DECLINE", ["CARD_TESTING"], ["R-G"], [], 79900)
    assert registry.get(SID).sequencer.next_expected == 7


async def test_a_disabled_rule_is_never_compiled(client):
    only_disabled = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                     "rules": [{"id": "R-off", "priority": 1, "enabled": False, "text": "words nobody has compiled"}]}
    assert await body(client, session_start(SID, ruleset=only_disabled)) == PLAIN_ACK
    expect(await body(client, transfer(SID, 2, amount=100)), "APPROVE", ["NONE"], [], [], 79900)


async def test_night0_rule_texts_compile_from_the_fixture(client):
    assert load_rule_fixture() == 3
    import json
    night = json.loads((Path(__file__).parent / "nights" / "night0.json").read_text(encoding="utf-8"))
    bodies = [await body(client, delivery["event"]) for delivery in night["deliveries"]]
    assert bodies[0] == PLAIN_ACK and bodies[4] == PLAIN_ACK
    live = registry.get("S-014").ruleset
    assert [r.id for r in live.rules] == ["R-ATO-02", "R-ATO-03"]
    assert (live.rules[0].decision, live.rules[0].freeze, live.rules[0].stop) == ("DECLINE", True, True)
    assert (live.rules[1].decision, live.rules[1].freeze, live.rules[1].stop) == ("HOLD", False, False)
    assert bodies[5]["facts"]["counterparty.is_new"] is True


async def test_duplicate_session_start_returns_the_stored_ack_and_resets_nothing(client):
    rules = ruleset(rule("R-H", leaf("event.amount", "gte", 500), decision="HOLD", reason="ACCOUNT_TAKEOVER"))
    first = await post(client, session_start(SID, ruleset=rules))
    assert (first.status_code, first.json()) == (200, PLAIN_ACK)
    expect(await body(client, transfer(SID, 2, amount=1000)), "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 79000)
    session = registry.get(SID)
    before = (dict(session.ledger.available), len(session.history), session.ruleset, session.sequencer.next_expected)

    again = await post(client, session_start(SID, ruleset=rules))
    assert again.status_code == 200 and again.content == first.content
    assert registry.get(SID) is session
    assert (dict(session.ledger.available), len(session.history), session.ruleset,
            session.sequencer.next_expected) == before
    # Balance, rules and history carry on from where they were.
    expect(await body(client, transfer(SID, 3, amount=600)), "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 78400)
    assert [r.seq for r in session.history] == [1, 2, 3]
