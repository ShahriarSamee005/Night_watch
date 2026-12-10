"""Four small edge nights (docs/phase.md Phase 5, item 3).

Every expected response is worked out by hand from the statement, not from the
code. Rule texts are already in the compiler's cache (tests/conftest.py rule()).
"""
import asyncio

from tests.conftest import (PLAIN_ACK, card_txn, leaf, login, reads, remittance, rule, rules_update, ruleset,
                            session_start, transfer, verdict)

SID = "S-EDGE"


async def post(client, event):
    return await client.post("/decide", json=event)


async def body(client, event) -> dict:
    response = await post(client, event)
    assert response.status_code == 200, response.text
    return response.json()


def expect(got, decision, reasons, matched, actions, balance):
    assert (got["decision"], got["reason_codes"], got["matched_rules"], got["actions"], got["balance_after"]) == \
           (decision, reasons, matched, actions, balance), got


async def test_night_a_ledger(client):
    rules = ruleset(rule("R-H", leaf("event.amount", "eq", 3000), decision="HOLD", reason="ACCOUNT_TAKEOVER"),
                    rule("R-F", leaf("event.amount", "eq", 1999), decision="DECLINE", reason="MULE_ACTIVITY", freeze=True))
    assert await body(client, session_start(SID, ruleset=rules)) == PLAIN_ACK          # A-1 80000, A-2 5000
    for seq, left in ((2, 65000), (3, 50000), (4, 35000), (5, 20000), (6, 5000)):
        expect(await body(client, transfer(SID, seq, amount=15000)), "APPROVE", ["NONE"], [], [], left)
    expect(await body(client, transfer(SID, 7, amount=15000)), "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 5000)
    # HOLD then FRAUD: reserved, then released.
    expect(await body(client, transfer(SID, 8, amount=3000)), "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 2000)
    assert await body(client, verdict(SID, 9, 8, "FRAUD")) == PLAIN_ACK
    expect(await body(client, transfer(SID, 10, amount=1)), "APPROVE", ["NONE"], [], [], 4999)
    # HOLD then LEGIT on INTERNAL: the receiver is credited only now.
    expect(await body(client, transfer(SID, 11, amount=3000, rail="INTERNAL", payee="A-2")),
           "HOLD", ["ACCOUNT_TAKEOVER"], ["R-H"], [], 1999)
    assert await body(client, verdict(SID, 12, 11, "LEGIT")) == PLAIN_ACK
    expect(await body(client, card_txn(SID, 13, amount=8000, account="A-2", cid="C-2")), "APPROVE", ["NONE"], [], [], 0)
    # Freeze, then a remittance into the frozen account is still credited.
    expect(await body(client, transfer(SID, 14, amount=1999)), "DECLINE", ["MULE_ACTIVITY"], ["R-F"],
           [{"type": "FREEZE", "account_id": "A-1"}], 1999)
    expect(await body(client, remittance(SID, 15, amount=500)), "APPROVE", ["NONE"], [], [], 2499)


async def test_night_b_hold_capacity_two(client):
    hold = rule("R-H", leaf("event.amount", "gte", 100), decision="HOLD", reason="MULE_ACTIVITY")
    assert await body(client, session_start(SID, ruleset=ruleset(hold), hold_capacity=2)) == PLAIN_ACK
    at = "2026-12-10T22:%02d:00+06:00"
    expect(await body(client, transfer(SID, 2, amount=100, ts=at % 10)), "HOLD", ["MULE_ACTIVITY"], ["R-H"], [], 79900)
    expect(await body(client, transfer(SID, 3, amount=100, ts=at % 20)), "HOLD", ["MULE_ACTIVITY"], ["R-H"], [], 79800)
    expect(await body(client, transfer(SID, 4, amount=100, ts=at % 59)),
           "APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-H"], [], 79700)
    expect(await body(client, transfer(SID, 5, amount=100, ts="2026-12-10T23:00:00+06:00")),
           "HOLD", ["MULE_ACTIVITY"], ["R-H"], [], 79600)


async def test_night_c_delivery(client):
    assert await body(client, session_start(SID, gap_timeout_ms=300)) == PLAIN_ACK
    first = await post(client, transfer(SID, 2, amount=100))
    expect(first.json(), "APPROVE", ["NONE"], [], [], 79900)
    again = await post(client, dict(transfer(SID, 2, amount=100), received_at="2026-12-10T22:59:59+06:00"))
    assert (again.status_code, again.content) == (200, first.content)                  # not debited twice
    changed = await post(client, transfer(SID, 2, amount=101))
    assert (changed.status_code, changed.json()) == (409, {"error": "PAYLOAD_MISMATCH"})
    # Seq 3 is lost: seq 4 is answered after the gap timeout, and the late copy of 3 is stale.
    assert await asyncio.wait_for(body(client, login(SID, 4)), 2) == PLAIN_ACK
    late = await post(client, login(SID, 3))
    assert (late.status_code, late.json()) == (409, {"error": "STALE_SEQ"})
    # A 400 does not take the seq's turn: the same seq sent again, valid, is processed.
    bad = await post(client, dict(transfer(SID, 5, amount=100), amount=True))
    assert (bad.status_code, bad.json()) == (400, {"error": "INVALID_FIELD"})
    expect(await body(client, transfer(SID, 5, amount=100)), "APPROVE", ["NONE"], [], [], 79800)
    # A new rule counts the events from before it arrived: seq 2 and seq 5.
    new = ruleset(rule("R-C", leaf("f.out_count_10m", "gte", 2), decision="HOLD", reason="MULE_ACTIVITY"), version="R-2")
    assert await body(client, rules_update(SID, 6, new)) == PLAIN_ACK
    got = await body(client, transfer(SID, 7, amount=100))
    expect(got, "HOLD", ["MULE_ACTIVITY"], ["R-C"], [], 79700)
    assert got["facts"] == {"f.out_count_10m": 2}


async def test_night_d_rules(client):
    rules = ruleset(
        rule("R-1", leaf("event.amount", "gte", 100), decision="HOLD", reason="CARD_TESTING", stop=True, priority=1),
        reads("R-2", "f.failed_logins_45m", priority=2),
        reads("R-off", "f.mins_since_sim_swap", priority=3, enabled=False),
        rule("R-not", {"not": leaf("counterparty.first_seen_days", "gte", 0)}, decision="DECLINE",
             reason="MULE_ACTIVITY", priority=4),
        default=("HOLD", "NONE"))
    assert await body(client, session_start(SID, ruleset=rules)) == PLAIN_ACK
    # A stop rule matches: later rules are not evaluated, but their facts are still shown.
    got = await body(client, transfer(SID, 2, amount=100))
    expect(got, "HOLD", ["CARD_TESTING"], ["R-1"], [], 79900)
    assert got["facts"] == {"f.failed_logins_45m": 0, "counterparty.first_seen_days": None}   # no disabled rule's fact
    # not over a missing fact is true; a matched DECLINE without freeze does not freeze.
    expect(await body(client, transfer(SID, 3, amount=50)), "DECLINE", ["MULE_ACTIVITY"], ["R-not"], [], 79900)
    # Nothing matches: the default HOLD reserves the amount.
    expect(await body(client, transfer(SID, 4, amount=50, first_seen="2026-12-01")), "HOLD", ["NONE"], [], [], 79850)
