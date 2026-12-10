"""Sequencer: seq order, duplicates, gap timeout, stale copies, isolation (docs/phase.md A7)."""
import asyncio
import time

from app.sequencer import payload_equal
from app.session import registry
from tests.conftest import PLAIN_ACK, login, session_end, session_start, sim_swap, transfer

SID = "S-1"


async def post(client, event):
    return await client.post("/decide", json=event)


async def timed_post(client, event, delay: float, zero: float):
    """Send after `delay` seconds; return (response, seconds from zero until answered)."""
    await asyncio.sleep(delay)
    response = await post(client, event)
    return response, time.perf_counter() - zero


def seqs(session) -> list[int]:
    return [record.seq for record in session.history]


async def test_seq_4_then_3_are_processed_in_seq_order(client, capsys):
    await post(client, session_start(SID))
    await post(client, login(SID, 2))
    zero = time.perf_counter()
    (r4, t4), (r3, t3) = await asyncio.gather(
        timed_post(client, sim_swap(SID, 4), 0.0, zero),
        timed_post(client, login(SID, 3), 0.05, zero))
    assert r4.status_code == 200 and r4.json() == PLAIN_ACK
    assert r3.status_code == 200 and r3.json() == PLAIN_ACK
    assert seqs(registry.get(SID)) == [1, 2, 3, 4]
    assert 0.04 <= t4 < 0.5, "seq 4 must be held until seq 3 has arrived, and no longer"
    with capsys.disabled():
        print(f"\n  [timing] out-of-order: seq 4 sent at 0 ms and answered at {t4 * 1000:.0f} ms; "
              f"seq 3 sent at 50 ms and answered at {t3 * 1000:.0f} ms")


async def test_missing_seq_is_given_up_after_the_gap_timeout_and_its_late_copy_is_stale(client, capsys):
    await post(client, session_start(SID, gap_timeout_ms=1500))
    zero = time.perf_counter()
    response = await post(client, login(SID, 3))            # seq 2 never arrived
    waited = time.perf_counter() - zero
    assert response.status_code == 200 and response.json() == PLAIN_ACK
    assert 1.4 <= waited < 2.2
    session = registry.get(SID)
    assert seqs(session) == [1, 3]
    assert session.sequencer.next_expected == 4

    late = await post(client, login(SID, 2))
    assert late.status_code == 409 and late.json() == {"error": "STALE_SEQ"}
    assert seqs(session) == [1, 3]
    again = await post(client, login(SID, 2))               # and it stays stale
    assert again.status_code == 409 and again.json() == {"error": "STALE_SEQ"}
    with capsys.disabled():
        print(f"\n  [timing] gap: seq 3 held {waited * 1000:.0f} ms waiting for lost seq 2 (timeout 1500 ms)")


async def test_one_wait_covers_every_gap_in_front_of_a_request(client):
    await post(client, session_start(SID, gap_timeout_ms=300))
    zero = time.perf_counter()
    (r9, t9), (r5, t5) = await asyncio.gather(
        timed_post(client, login(SID, 9), 0.0, zero),        # 2..8 missing
        timed_post(client, login(SID, 5), 0.2, zero))        # arrives inside the wait
    assert r9.status_code == 200 and r5.status_code == 200
    assert seqs(registry.get(SID)) == [1, 5, 9]
    assert t9 < 0.6, "seq 9 waits one timeout in total, not one per gap"
    for lost in (2, 3, 4, 6, 7, 8):
        assert (await post(client, login(SID, lost))).json() == {"error": "STALE_SEQ"}


async def test_duplicate_gets_exactly_the_first_answer(client):
    await post(client, session_start(SID))
    first = await post(client, transfer(SID, 2, amount=1000))
    again = await post(client, transfer(SID, 2, amount=1000))
    assert again.status_code == first.status_code == 200
    assert again.content == first.content
    session = registry.get(SID)
    assert seqs(session) == [1, 2] and session.sequencer.next_expected == 3


async def test_duplicate_with_only_received_at_changed_is_a_duplicate(client):
    await post(client, session_start(SID))
    first = await post(client, transfer(SID, 2))
    later_copy = {**transfer(SID, 2), "received_at": "2026-12-10T23:59:59+06:00"}
    again = await post(client, later_copy)
    assert again.status_code == 200 and again.content == first.content
    assert payload_equal(transfer(SID, 2), later_copy)


async def test_same_seq_with_a_different_payload_is_a_mismatch(client):
    await post(client, session_start(SID))
    first = await post(client, transfer(SID, 2, amount=1000))
    changed = await post(client, transfer(SID, 2, amount=1001))
    assert changed.status_code == 409 and changed.json() == {"error": "PAYLOAD_MISMATCH"}
    other_type = await post(client, login(SID, 2))
    assert other_type.status_code == 409 and other_type.json() == {"error": "PAYLOAD_MISMATCH"}
    assert not payload_equal(transfer(SID, 2, amount=1), transfer(SID, 2, amount=True))
    # The stored answer is untouched.
    assert (await post(client, transfer(SID, 2, amount=1000))).content == first.content
    assert seqs(registry.get(SID)) == [1, 2]


async def test_duplicate_and_mismatch_of_a_buffered_event(client):
    await post(client, session_start(SID))
    zero = time.perf_counter()
    held, copy, changed, missing = await asyncio.gather(
        timed_post(client, transfer(SID, 3, amount=700), 0.0, zero),
        timed_post(client, transfer(SID, 3, amount=700), 0.02, zero),
        timed_post(client, transfer(SID, 3, amount=701), 0.04, zero),
        timed_post(client, login(SID, 2), 0.1, zero))
    assert held[0].status_code == 200 and copy[0].content == held[0].content
    assert changed[0].status_code == 409 and changed[0].json() == {"error": "PAYLOAD_MISMATCH"}
    assert changed[1] < 0.09, "a mismatch is answered at once, not held"
    assert missing[0].status_code == 200
    assert seqs(registry.get(SID)) == [1, 2, 3]


async def test_a_400_does_not_take_its_seqs_turn(client):
    await post(client, session_start(SID))
    session = registry.get(SID)
    bad = transfer(SID, 2)
    del bad["amount"]
    assert (await post(client, bad)).status_code == 400
    assert session.sequencer.next_expected == 2 and 2 not in session.sequencer.responses
    good = await post(client, transfer(SID, 2))            # the valid event for seq 2 comes later
    assert good.status_code == 200
    assert session.sequencer.next_expected == 3 and seqs(session) == [1, 2]


async def test_duplicate_session_start_keeps_the_session(client):
    first = await post(client, session_start(SID))
    await post(client, login(SID, 2))
    session = registry.get(SID)
    again = await post(client, session_start(SID))
    assert again.status_code == 200 and again.content == first.content
    assert registry.get(SID) is session
    assert session.sequencer.next_expected == 3 and seqs(session) == [1, 2]
    other = await post(client, session_start(SID, gap_timeout_ms=900))
    assert other.status_code == 409 and other.json() == {"error": "PAYLOAD_MISMATCH"}
    assert registry.get(SID) is session and seqs(session) == [1, 2]


async def test_two_sessions_interleaved_do_not_affect_each_other(client):
    accounts_a = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100}]
    accounts_b = [{"account_id": "A-9", "customer_id": "C-9", "balance": 900}]
    await post(client, session_start("S-A", accounts=accounts_a, gap_timeout_ms=600))
    await post(client, session_start("S-B", accounts=accounts_b, gap_timeout_ms=600))
    zero = time.perf_counter()
    held_a, b2, b3, a2 = await asyncio.gather(
        timed_post(client, login("S-A", 3), 0.0, zero),                       # S-A waits for its seq 2
        timed_post(client, transfer("S-B", 2, account="A-9", cid="C-9"), 0.05, zero),
        timed_post(client, login("S-B", 3, cid="C-9"), 0.1, zero),
        timed_post(client, login("S-A", 2), 0.3, zero))
    assert b2[0].status_code == 200 and b3[0].status_code == 200
    assert b2[1] < 0.25 and b3[1] < 0.25, "S-B is not delayed by the gap in S-A"
    assert held_a[0].status_code == 200 and 0.27 <= held_a[1] < 0.6     # a sleep may wake a tick early
    assert seqs(registry.get("S-A")) == [1, 2, 3]
    assert seqs(registry.get("S-B")) == [1, 2, 3]
    # The same seq and the same account id mean nothing across nights.
    wrong_night = await post(client, transfer("S-A", 4, account="A-9"))
    assert wrong_night.status_code == 400 and wrong_night.json() == {"error": "UNKNOWN_ACCOUNT"}


async def test_rush_of_thirty_requests_in_reverse_order(client):
    await post(client, session_start(SID))
    events = [transfer(SID, seq, amount=seq) for seq in range(2, 32)]
    zero = time.perf_counter()
    responses = await asyncio.gather(*(post(client, event) for event in reversed(events)))
    elapsed = time.perf_counter() - zero
    assert all(r.status_code == 200 for r in responses)
    assert seqs(registry.get(SID)) == list(range(1, 32))
    assert elapsed < 1.0
    end = await post(client, session_end(SID, 32))
    assert end.json() == PLAIN_ACK
