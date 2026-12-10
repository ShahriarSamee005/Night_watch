"""Feature engine: every keyword of the table (Rule Language 1.6 and 2; docs/phase.md A4).

Three layers:
1. every spec in keywords.py is re-derived from the PDF's own wording;
2. hand-worked histories check the value of every feature, including the
   look-alikes, window edges, include/exclude current, filters and keys;
3. Night 0 end to end, compared with the published expected responses.
"""
import itertools
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import compiler, features, keywords
from app.facts import MISSING
from app.pipeline import Record
from tests.conftest import (PLAIN_ACK, card_txn, reads, ruleset, session_start, transfer)
from tests.replay import compare

HERE = Path(__file__).parent
NOW = datetime(2026, 12, 10, 23, 0, 0)
_seq = itertools.count(1)


def stamp(minutes: float = 0, seconds: float = 0) -> str:
    return (NOW - timedelta(minutes=minutes, seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S") + "+06:00"


def rec(etype: str, minutes: float = 0, seconds: float = 0, cid="C-1", **fields) -> Record:
    """A history record `minutes` (and seconds) before NOW."""
    return Record({"seq": next(_seq), "type": etype, "ts": stamp(minutes, seconds),
                   "customer": {"id": cid}, **fields})


def payee(account_id="X-1", first_seen=None) -> dict:
    return {"account_id": account_id, "first_seen": first_seen}


def value(name: str, history, current):
    got = features.compute(name, SimpleNamespace(history=history), current)
    return None if got is MISSING else got


def values(names, history, current) -> dict:
    return {name: value(name, history, current) for name in names}


# === 1. The table, re-derived from the PDF text ============================

def pdf_rows():
    rows = []
    for line in (HERE / "fixtures" / "feature_table_pdf.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, meaning = line.split(" | ", 1)
            rows.append((name, meaning))
    return rows


def spec_from_wording(meaning: str) -> dict:
    """What one row of the PDF says, read from its words alone."""
    target = None
    if meaning.startswith("Number of different values of event."):
        kind, target = "distinct", re.match(r"Number of different values of event\.([a-z_.]+)", meaning).group(1)
    elif meaning.startswith("Number of earlier"):
        kind = "count"
    elif meaning.startswith("Sum of event.amount"):
        kind, target = "sum", "amount"
    elif meaning.startswith("Largest event.amount"):
        kind, target = "max", "amount"
    elif meaning.startswith("The event."):
        kind, target = "last_value", re.match(r"The event\.([a-z_.]+) of the latest earlier", meaning).group(1)
    elif meaning.startswith("Whole minutes, rounded down, from the latest earlier"):
        kind = "mins_since"
    else:
        raise AssertionError(f"unrecognised wording: {meaning}")

    types = tuple(re.search(r"\(([A-Z_]+(?:, [A-Z_]+)*)\)", meaning).group(1).split(", "))
    key = re.search(r"of the same (account|customer|card|device|payee account) \(", meaning).group(1).split()[0]
    window = re.search(r"whose time is in the (\d+|N) minutes before this event", meaning)
    if window:
        assert "(both ends of the window included)" in meaning

    include_current = "The current event also counts if it qualifies." in meaning
    if kind in ("last_value", "mins_since"):
        assert window is None and "current event" not in meaning
    else:
        assert include_current != ("The current event does not count." in meaning)

    flt = None
    if m := re.search(r"whose event\.amount is at least (\d+)", meaning):
        flt = {"fact": "event.amount", "op": "gte", "value": int(m.group(1))}
    elif m := re.search(r"whose event\.amount is at most (\d+)", meaning):
        flt = {"fact": "event.amount", "op": "lte", "value": int(m.group(1))}
    elif m := re.search(r"whose event\.success equals (true|false)", meaning):
        flt = {"fact": "event.success", "op": "eq", "value": m.group(1) == "true"}
    elif "whose event.counterparty.first_seen is missing or null" in meaning:
        flt = {"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None}
    assert meaning.count("whose event.") == (1 if flt else 0)

    if "0 if none." in meaning:
        empty = 0
    else:
        assert "Missing if" in meaning
        empty = None
    family = re.search(r"N is ([0-9, or]+); no other window is defined", meaning)
    return {"kind": kind, "target": target, "event_types": types, "key": key,
            "window": window.group(1) if window else None, "include_current": include_current,
            "filter": flt, "empty": empty,
            "family": [int(n) for n in re.findall(r"\d+", family.group(1))] if family else None}


def test_every_feature_spec_matches_the_pdf_wording():
    expected = {}
    for name, meaning in pdf_rows():
        row = spec_from_wording(meaning)
        if "{N}" in name:
            assert row["window"] == "N" and row["family"]
            for n in row["family"]:
                expected[name.replace("{N}", str(n))] = {**row, "window": n}
        else:
            assert row["family"] is None
            expected[name] = {**row, "window": int(row["window"]) if row["window"] else None}

    assert len(pdf_rows()) == 39 and len(expected) == 49
    assert set(keywords.FEATURES) == set(expected)
    for name, row in expected.items():
        spec = keywords.FEATURES[name]
        got = {"kind": spec.kind, "target": spec.target, "event_types": spec.event_types, "key": spec.key,
               "window": spec.window_min, "include_current": spec.include_current, "filter": spec.filter,
               "empty": spec.empty}
        want = {k: v for k, v in row.items() if k != "family"}
        assert got == want, name


def test_only_the_listed_windows_exist():
    for absent in ("f.out_count_60m", "f.out_count_5m", "f.failed_logins_25m", "f.failed_logins_15m",
                   "f.out_sum_10m", "f.out_sum_120m", "f.card_count_30m", "f.out_cnt_30m", "f.risk_score"):
        assert absent not in keywords.FEATURES and keywords.kind_of(absent) is None
        assert value(absent, [], rec("TRANSFER", account_id="A-1", amount=1)) is None
    assert {n for n in keywords.FEATURES if n.startswith("f.failed_logins_")} == {
        "f.failed_logins_20m", "f.failed_logins_30m", "f.failed_logins_45m", "f.failed_logins_60m"}
    assert {n for n in keywords.FEATURES if n.startswith("f.out_count_")} == {
        "f.out_count_10m", "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m"}
    assert {n for n in keywords.FEATURES if re.fullmatch(r"f\.out_sum_\d+m", n)} == {
        "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m"}


# === 2. Engine mechanics for every feature =================================

ALL_KEYS = {"account_id": "A-1", "card_id": "K-1", "device_id": "D-1", "agent_id": "AG-0",
            "counterparty": {"account_id": "X-9", "first_seen": None}}


def qualifying(spec, minutes, seconds, amount, tag) -> Record:
    """An event that counts for `spec`: right type, same keys, passes the filter."""
    fields = json.loads(json.dumps(ALL_KEYS))
    fields.update(amount=amount, success=False, memo=f"memo {tag}", method=f"METHOD-{tag}",
                  new_device_id=f"D-new-{tag}")
    if spec.filter and spec.filter["fact"] == "event.success":
        fields["success"] = spec.filter["value"]
    cid = "C-1"
    if spec.target == "customer.id":
        cid = f"C-target-{tag}"                     # the key here is the device, so this is free to vary
    elif spec.target in ("agent_id", "device_id", "account_id"):
        fields[spec.target] = f"target-{tag}"
    return rec(spec.event_types[0], minutes, seconds, cid=cid, **fields)


def bystander() -> Record:
    """A current event that has every key but is of no counted type."""
    return rec("SESSION_END", **json.loads(json.dumps(ALL_KEYS)))


@pytest.mark.parametrize("name", sorted(n for n, s in keywords.FEATURES.items() if s.window_min is not None))
def test_window_includes_both_ends_exactly(name):
    spec = keywords.FEATURES[name]
    w = spec.window_min
    low, mid, high = (10000, 20000, 90000) if spec.filter and spec.filter["op"] == "gte" else (50, 70, 100)
    history = [qualifying(spec, w + 1, 0, high, "a"),      # W + 1 minutes: outside
               qualifying(spec, w, 1, high, "b"),          # W minutes and 1 second: outside
               qualifying(spec, w, 0, low, "c"),           # exactly W minutes: inside
               qualifying(spec, 0, 0, mid, "d")]           # the same second as this event: inside
    want = {"count": 2, "distinct": 2, "sum": low + mid, "max": mid}[spec.kind]
    assert value(name, history, bystander()) == want


@pytest.mark.parametrize("name", sorted(keywords.FEATURES))
def test_empty_value_and_missing_key(name):
    spec = keywords.FEATURES[name]
    assert value(name, [], bystander()) == spec.empty                      # 0, or missing
    no_keys = rec("SESSION_END", cid=None)
    no_keys.event.pop("customer")
    history = [qualifying(spec, 1, 0, 50, "a")]
    assert value(name, history, no_keys) is None                           # no value at the key: missing, not 0


@pytest.mark.parametrize("name", sorted(keywords.FEATURES))
def test_other_key_other_type_and_keyless_past_events_never_count(name):
    spec = keywords.FEATURES[name]
    amount = 20000 if spec.filter and spec.filter["op"] == "gte" else 50
    other_key = qualifying(spec, 1, 0, amount, "a")
    path = keywords.KEY_PATHS[spec.key].split(".")
    node = other_key.event
    for part in path[:-1]:
        node = node[part]
    node[path[-1]] = "SOMEONE-ELSE"
    keyless = qualifying(spec, 1, 0, amount, "b")
    node = keyless.event
    for part in path[:-1]:
        node = node[part]
    del node[path[-1]]
    wrong_type = qualifying(spec, 1, 0, amount, "c")
    wrong_type.type = "SESSION_END"
    assert value(name, [other_key, keyless, wrong_type], bystander()) == spec.empty


def test_distinct_counts_values_of_different_types_as_different():
    cash = lambda agent: rec("MFS_CASHOUT", 5, account_id="A-1", amount=10, agent_id=agent)
    history = [cash("7"), cash(7), cash(True), cash("7"), cash(7), cash(1), cash(None)]
    current = rec("TRANSFER", account_id="A-1", amount=10)
    assert value("f.agents_90m", history, current) == 4            # "7", 7, true, 1; null has no value


# --- outgoing payments, keyed by account ------------------------------------

def outgoing_history():
    out = lambda etype, m, amount, **f: rec(etype, m, account_id="A-1", amount=amount, **f)
    return [
        out("TRANSFER", 91, 1000, counterparty=payee("X-1"), device_id="D-1", memo="first"),
        out("TRANSFER", 90, 2000, counterparty=payee("X-1", "2026-01-01"), device_id="D-1", memo="second"),
        out("BILL_PAY", 61, 300),
        out("CARD_TXN", 60, 400, card_id="K-1"),
        out("MFS_CASHOUT", 31, 500, agent_id="AG-1", memo="cash"),
        out("TRANSFER", 30, 600, counterparty=payee("X-2"), device_id="D-1", memo="gift"),
        out("BILL_PAY", 26, 70),
        out("BILL_PAY", 25, 80),
        out("CARD_TXN", 21, 90, card_id="K-1"),
        out("MFS_CASHOUT", 20, 110, agent_id="AG-2", memo="cash 2"),
        out("TRANSFER", 16, 120, counterparty=payee("X-3"), device_id="D-1", memo="rent"),
        out("CARD_TXN", 15, 130, card_id="K-1"),
        out("BILL_PAY", 11, 140),
        out("MFS_CASHOUT", 10, 150, agent_id="AG-1"),                                   # no memo
        rec("TRANSFER", 5, cid="C-2", account_id="A-2", amount=99999, counterparty=payee("X-3"),
            device_id="D-9", memo="other account"),
        out("SALARY_CREDIT", 4, 5000),                                                  # money in
        rec("LOGIN", 3, device_id="D-1", success=True),
    ]


OUTGOING = ("f.out_count_10m", "f.out_count_15m", "f.out_count_20m", "f.out_count_25m", "f.out_count_30m",
            "f.out_cnt_60m", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_30m_inc", "f.out_sum_60m",
            "f.out_sum_90m", "f.out_new_sum_90m", "f.mins_since_out", "f.tr_max_60m", "f.bills_20m",
            "f.cashouts_10m", "f.cash_max_45m", "f.last_memo", "f.last_out_memo", "f.agents_90m")


def test_outgoing_payment_features_on_a_transfer():
    current = rec("TRANSFER", account_id="A-1", amount=1000, counterparty=payee("X-4"), device_id="D-1", memo="now")
    assert values(OUTGOING, outgoing_history(), current) == {
        "f.out_count_10m": 1, "f.out_count_15m": 3, "f.out_count_20m": 5, "f.out_count_25m": 7,
        "f.out_count_30m": 9, "f.out_cnt_60m": 11,
        "f.out_sum_15m": 420, "f.out_sum_30m": 1490, "f.out_sum_30m_inc": 2490,     # 1490 + this 1000
        "f.out_sum_60m": 2390, "f.out_sum_90m": 4690,
        "f.out_new_sum_90m": 720,           # 600 + 120: transfers to never-paid payees only
        "f.mins_since_out": 10, "f.tr_max_60m": 600, "f.bills_20m": 1, "f.cashouts_10m": 1,
        "f.cash_max_45m": 500, "f.last_memo": "rent",
        "f.last_out_memo": None,            # the latest one is the cash-out at -10, which has no memo
        "f.agents_90m": 2,                  # AG-1, AG-2; a transfer is not a cash-out, so it adds none
    }


def test_outgoing_payment_features_on_a_cash_out_and_on_another_account():
    cash_out = rec("MFS_CASHOUT", account_id="A-1", amount=40, agent_id="AG-3")
    got = values(OUTGOING, outgoing_history(), cash_out)
    assert got["f.agents_90m"] == 3                     # the current cash-out counts: AG-1, AG-2, AG-3
    assert got["f.out_sum_30m_inc"] == 1530             # 1490 + this 40
    assert got["f.out_sum_30m"] == 1490 and got["f.cashouts_10m"] == 1 and got["f.cash_max_45m"] == 500
    same_agent = rec("MFS_CASHOUT", account_id="A-1", amount=40, agent_id="AG-1")
    assert value("f.agents_90m", outgoing_history(), same_agent) == 2

    other = rec("TRANSFER", cid="C-2", account_id="A-2", amount=1, counterparty=payee("X-4"), device_id="D-9")
    assert values(OUTGOING, outgoing_history(), other) == {
        "f.out_count_10m": 1, "f.out_count_15m": 1, "f.out_count_20m": 1, "f.out_count_25m": 1,
        "f.out_count_30m": 1, "f.out_cnt_60m": 1, "f.out_sum_15m": 99999, "f.out_sum_30m": 99999,
        "f.out_sum_30m_inc": 100000, "f.out_sum_60m": 99999, "f.out_sum_90m": 99999,
        "f.out_new_sum_90m": 99999, "f.mins_since_out": 5, "f.tr_max_60m": 99999, "f.bills_20m": 0,
        "f.cashouts_10m": 0, "f.cash_max_45m": None, "f.last_memo": "other account",
        "f.last_out_memo": "other account", "f.agents_90m": 0}


# --- logins, keyed by customer or device ------------------------------------

def login_history():
    log = lambda m, device, ok, cid="C-1": rec("LOGIN", m, cid=cid, device_id=device, success=ok)
    send = lambda m, amount, device, cid, account: rec("TRANSFER", m, cid=cid, account_id=account, amount=amount,
                                                       device_id=device, counterparty=payee("X-1"))
    return [
        send(70, 9000, "D-9", "C-1", "A-1"),
        send(62, 50000, "D-1", "C-4", "A-4"),
        log(61, "D-1", False), log(60, "D-2", False),
        send(55, 10000, "D-1", "C-3", "A-3"),            # exactly 10000: "at least 10000"
        send(54, 9999, "D-1", "C-3", "A-3"),
        send(50, 2500, "D-9", "C-1", "A-1"),
        log(46, "D-1", False), log(45, "D-3", False), log(40, "D-1", True), log(31, "D-1", False),
        log(30, "D-1", False), log(26, "D-4", False), log(25, "D-1", False), log(21, "D-1", False),
        log(20, "D-1", False),
        log(12, "D-1", False, cid="C-2"),
        rec("MFS_CASHOUT", 10, account_id="A-1", amount=20000, agent_id="AG-1"),      # carries no device_id
        log(7, "D-1", True),
    ]


LOGINS = ("f.failed_logins_20m", "f.failed_25m", "f.failed_logins_30m", "f.failed_logins_45m",
          "f.failed_logins_60m", "f.mins_since_fail", "f.mins_since_login", "f.dev_fail_30m", "f.devices_60m",
          "f.dev_people_60m", "f.cust_amt_60m", "f.dev_big_60m", "f.cash_count_60m")


def test_login_and_device_features():
    current = rec("TRANSFER", account_id="A-1", amount=100, device_id="D-1", counterparty=payee("X-1"))
    assert values(LOGINS, login_history(), current) == {
        "f.failed_logins_20m": 1, "f.failed_25m": 3, "f.failed_logins_30m": 5, "f.failed_logins_45m": 7,
        "f.failed_logins_60m": 9,
        "f.mins_since_fail": 20,            # this customer's latest failed login, not C-2's at -12
        "f.mins_since_login": 7,            # successful logins only
        "f.dev_fail_30m": 5,                # device D-1, any customer: -30, -25, -21, -20, -12
        "f.devices_60m": 4,                 # D-2, D-1, D-3, D-4
        "f.dev_people_60m": 3,              # C-3 (transfers), C-1, C-2
        "f.cust_amt_60m": 2500,             # the transfer at -50; logins have no amount and are skipped
        "f.dev_big_60m": 1,                 # only the 10000 at -55; the cash-out has no device
        "f.cash_count_60m": 1,
    }


def test_device_features_are_missing_without_a_device_and_customer_ones_are_not():
    card = rec("CARD_TXN", account_id="A-1", amount=100, card_id="K-1")
    got = values(LOGINS, login_history(), card)
    assert got["f.dev_fail_30m"] is None and got["f.dev_people_60m"] is None and got["f.dev_big_60m"] is None
    assert got["f.failed_logins_45m"] == 7 and got["f.devices_60m"] == 4 and got["f.cust_amt_60m"] == 2500


# --- cards, keyed by card ---------------------------------------------------

def card_history():
    pay = lambda m, amount, card="K-1": rec("CARD_TXN", m, account_id="A-1", amount=amount, card_id=card)
    return [pay(121, 5000), pay(120, 3000), pay(31, 800), pay(30, 100), pay(16, 101), pay(15, 60), pay(11, 50),
            pay(10, 100), pay(8, 7, card="K-2"), pay(6, 40), pay(5, 30)]


CARDS = ("f.card_cnt_5m", "f.card_count_10m", "f.card_txn_15m", "f.card_30m", "f.small_card_10m",
         "f.card_max_30m", "f.card_max_120m")


def test_card_features():
    big = rec("CARD_TXN", account_id="A-1", amount=4000, card_id="K-1")
    assert values(CARDS, card_history(), big) == {
        "f.card_cnt_5m": 1, "f.card_count_10m": 3, "f.card_txn_15m": 5, "f.card_30m": 7,
        "f.small_card_10m": 3,              # 100 (exactly "at most 100"), 40, 30
        "f.card_max_30m": 101,              # the current 4000 does not count
        "f.card_max_120m": 4000,            # the current 4000 counts
    }
    small = rec("CARD_TXN", account_id="A-1", amount=10, card_id="K-1")
    assert value("f.card_max_120m", card_history(), small) == 3000      # the one at exactly -120
    assert value("f.card_max_30m", card_history(), small) == 101

    other_card = rec("CARD_TXN", account_id="A-1", amount=10, card_id="K-2")
    assert values(CARDS, card_history(), other_card) == {
        "f.card_cnt_5m": 0, "f.card_count_10m": 1, "f.card_txn_15m": 1, "f.card_30m": 1, "f.small_card_10m": 1,
        "f.card_max_30m": 7, "f.card_max_120m": 10}
    first_use = rec("CARD_TXN", account_id="A-1", amount=10, card_id="K-new")
    assert value("f.card_max_30m", card_history(), first_use) is None
    assert value("f.card_max_120m", card_history(), first_use) == 10

    transfer_event = rec("TRANSFER", account_id="A-1", amount=10, device_id="D-1", counterparty=payee())
    assert values(CARDS, card_history(), transfer_event) == dict.fromkeys(CARDS)     # no card: all missing


# --- payees, keyed by payee account -----------------------------------------

def payee_history():
    send = lambda m, account, to="X-9": rec("TRANSFER", m, account_id=account, amount=10, device_id="D-1",
                                            counterparty=payee(to))
    return [send(61, "A-1"), send(60, "A-2"), send(31, "A-3"), send(30, "A-2"), send(16, "A-4"), send(15, "A-2"),
            send(5, "A-5", to="X-8")]


PAYEES = ("f.payers_60m", "f.senders_to_cp_60m", "f.cp_senders_30m", "f.senders_15m")


def test_payee_features_include_or_exclude_the_current_transfer():
    send = lambda account, to="X-9": rec("TRANSFER", account_id=account, amount=10, device_id="D-1",
                                         counterparty=payee(to))
    assert values(PAYEES, payee_history(), send("A-6")) == {
        "f.payers_60m": 3,                  # A-2, A-3, A-4; current excluded
        "f.senders_to_cp_60m": 4,           # the same window, plus the current sender A-6
        "f.cp_senders_30m": 3,              # A-2, A-4, plus A-6
        "f.senders_15m": 2}                 # A-2, plus A-6
    assert values(PAYEES, payee_history(), send("A-2")) == {
        "f.payers_60m": 3, "f.senders_to_cp_60m": 3, "f.cp_senders_30m": 2, "f.senders_15m": 1}
    assert values(PAYEES, payee_history(), send("A-6", to="X-8")) == {
        "f.payers_60m": 1, "f.senders_to_cp_60m": 2, "f.cp_senders_30m": 2, "f.senders_15m": 2}
    assert values(PAYEES, payee_history(), send("A-6", to="X-never")) == {
        "f.payers_60m": 0, "f.senders_to_cp_60m": 1, "f.cp_senders_30m": 1, "f.senders_15m": 1}
    card = rec("CARD_TXN", account_id="A-6", amount=10, card_id="K-1")
    assert values(PAYEES, payee_history(), card) == dict.fromkeys(PAYEES)            # no payee: all missing


# --- SIM swaps, resets, device changes, keyed by customer -------------------

def customer_history():
    cash = lambda m, cid="C-1", account="A-1": rec("MFS_CASHOUT", m, cid=cid, account_id=account, amount=10,
                                                   agent_id="AG-1")
    return [
        cash(61), cash(59),
        rec("PASSWORD_RESET", 50, device_id="D-1", method="SMS_OTP"),
        rec("DEVICE_CHANGE", 44, old_device_id="D-1", new_device_id="D-7"),
        rec("PASSWORD_RESET", 33, device_id="D-1", method="CALL_CENTER"),
        rec("SIM_SWAP", 15),
        rec("DEVICE_CHANGE", 12, 30, old_device_id="D-7", new_device_id="D-8"),
        rec("PASSWORD_RESET", 5, cid="C-2", device_id="D-2", method="EMAIL"),
        cash(3),
        rec("SIM_SWAP", 2, cid="C-2"),
        cash(1, cid="C-2", account="A-2"),
    ]


CUSTOMER = ("f.last_reset_method", "f.mins_since_reset", "f.mins_since_device_change", "f.new_device",
            "f.mins_since_sim_swap", "f.cash_count_60m")


def test_customer_event_features():
    mine = rec("TRANSFER", account_id="A-1", amount=10, device_id="D-1", counterparty=payee())
    assert values(CUSTOMER, customer_history(), mine) == {
        "f.last_reset_method": "CALL_CENTER", "f.mins_since_reset": 33,
        "f.mins_since_device_change": 12,       # 12 minutes 30 seconds, rounded down
        "f.new_device": "D-8", "f.mins_since_sim_swap": 15,
        "f.cash_count_60m": 2}                  # -59 and -3; -61 is outside; C-2's is another customer
    theirs = rec("TRANSFER", cid="C-2", account_id="A-2", amount=10, device_id="D-2", counterparty=payee())
    assert values(CUSTOMER, customer_history(), theirs) == {
        "f.last_reset_method": "EMAIL", "f.mins_since_reset": 5, "f.mins_since_device_change": None,
        "f.new_device": None, "f.mins_since_sim_swap": 2, "f.cash_count_60m": 1}


def test_minutes_since_rounds_down():
    current = rec("TRANSFER", account_id="A-1", amount=10)
    assert value("f.mins_since_sim_swap", [rec("SIM_SWAP", 0, 59)], current) == 0
    assert value("f.mins_since_sim_swap", [rec("SIM_SWAP", 1, 0)], current) == 1
    assert value("f.mins_since_sim_swap", [rec("SIM_SWAP", 59, 59)], current) == 59
    assert value("f.mins_since_sim_swap", [rec("SIM_SWAP", 600, 1)], current) == 600      # no window


def test_latest_means_latest_in_time_then_later_seq():
    current = rec("TRANSFER", account_id="A-1", amount=10)
    send = lambda m, memo: rec("TRANSFER", m, account_id="A-1", amount=10, memo=memo)
    back_in_time = [send(5, "newer ts, lower seq"), send(9, "older ts, higher seq")]
    assert value("f.last_memo", back_in_time, current) == "newer ts, lower seq"
    assert value("f.mins_since_out", back_in_time, current) == 5
    same_second = [send(5, "first"), send(5, "second")]
    assert value("f.last_memo", same_second, current) == "second"


def test_last_value_is_missing_when_the_latest_event_has_no_value():
    current = rec("TRANSFER", account_id="A-1", amount=10)
    send = lambda m, **f: rec("TRANSFER", m, account_id="A-1", amount=10, **f)
    assert value("f.last_memo", [send(9, memo="older"), send(5, memo=None)], current) is None
    assert value("f.last_memo", [send(9, memo="older"), send(5)], current) is None
    assert value("f.last_memo", [send(9, memo="older"), send(5, memo="")], current) == ""    # "" is present
    cash = rec("MFS_CASHOUT", 2, account_id="A-1", amount=10, agent_id="AG-1", memo="cash memo")
    history = [send(9, memo="transfer memo"), cash]
    assert value("f.last_memo", history, current) == "transfer memo"          # transfers only
    assert value("f.last_out_memo", history, current) == "cash memo"          # transfers and cash-outs
    changes = [rec("DEVICE_CHANGE", 9, new_device_id="D-7"), rec("DEVICE_CHANGE", 5, new_device_id=None)]
    assert value("f.new_device", changes, current) is None
    assert value("f.mins_since_device_change", changes, current) == 5


# === 3. Through the service =================================================

async def body(client, event) -> dict:
    response = await client.post("/decide", json=event)
    assert response.status_code == 200, response.text
    return response.json()


async def test_history_keeps_every_processed_event_whatever_its_decision(client):
    names = ("f.out_count_30m", "f.out_sum_30m", "f.out_sum_30m_inc", "f.mins_since_out")
    await body(client, session_start("S-1", ruleset=ruleset(reads("R-1", *names))))
    first = await body(client, transfer("S-1", 2, amount=999999))                 # declined for funds
    assert first["reason_codes"] == ["INSUFFICIENT_FUNDS"] and not first.get("facts")
    bad = transfer("S-1", 3, amount=5)
    del bad["rail"]
    assert (await client.post("/decide", json=bad)).status_code == 400            # invalid: not in history
    await body(client, transfer("S-1", 2, amount=999999))                         # duplicate: not in history
    second = await body(client, transfer("S-1", 3, amount=100))
    assert second["facts"] == {"f.out_count_30m": 1, "f.out_sum_30m": 999999, "f.out_sum_30m_inc": 1000099,
                               "f.mins_since_out": 1}
    third = await body(client, card_txn("S-1", 4, amount=50))
    assert third["facts"] == {"f.out_count_30m": 2, "f.out_sum_30m": 1000099, "f.out_sum_30m_inc": 1000149,
                              "f.mins_since_out": 1}


@pytest.mark.parametrize("file_order", [True, False])
async def test_night0_end_to_end_matches_every_expected_response(client, file_order):
    import asyncio

    from tests.replay import build_steps
    compiler.load_fixture_file(HERE / "fixtures" / "night0_rules.json")
    night = json.loads((HERE / "nights" / "night0.json").read_text(encoding="utf-8"))

    async def deliver(delivery, delay=0.0):
        await asyncio.sleep(delay)
        response = await client.post("/decide", json=delivery["event"])
        return delivery, response

    results = []
    for step in build_steps(night, file_order):
        results += await asyncio.gather(*(deliver(d, 0.05 * i) for i, (_, d) in enumerate(step)))
    assert len(results) == 7
    for delivery, response in results:
        problems = compare(delivery["status"], delivery["body"], response.status_code, response.json())
        assert problems == [], (delivery["event"]["seq"], problems)
    seq6 = next(r.json() for d, r in results if d["event"]["seq"] == 6)
    assert seq6["facts"] == {"f.mins_since_sim_swap": 15, "counterparty.is_new": True, "f.out_count_10m": 0,
                             "f.failed_logins_45m": 2}
    assert seq6["decision"] == "HOLD" and seq6["balance_after"] == 65000
    assert PLAIN_ACK == results[0][1].json()
