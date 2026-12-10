"""Validation: every 400 code, and what must NOT be rejected (Problem Statement 7, 8.4)."""
import copy

import pytest

from app.session import registry
from app.timeutil import calendar_days, parse_date, parse_ts, whole_minutes
from tests.conftest import (PLAIN_ACK, card_txn, customer, envelope, login, session_start,
                            sim_swap, transfer)

SID = "S-1"


async def started(client, **kwargs):
    response = await client.post("/decide", json=session_start(SID, **kwargs))
    assert response.status_code == 200 and response.json() == PLAIN_ACK
    return registry.get(SID)


def without(event: dict, path: str) -> dict:
    event = copy.deepcopy(event)
    node = event
    *parents, leaf = path.split(".")
    for parent in parents:
        node = node[parent]
    del node[leaf]
    return event


def with_value(event: dict, path: str, value) -> dict:
    event = copy.deepcopy(event)
    node = event
    *parents, leaf = path.split(".")
    for parent in parents:
        node = node[parent]
    node[leaf] = value
    return event


async def expect_error(client, event, code):
    response = await client.post("/decide", json=event)
    assert response.status_code == 400, response.text
    assert response.json() == {"error": code}


# --- MALFORMED_JSON ---------------------------------------------------------

@pytest.mark.parametrize("raw", [b"{not json", b"", b"[1, 2]", b'"a string"', b"42", b"null",
                                 b'{"seq": NaN}', b'{"a": 1,}', b"\xff\xfe\xfa"])
async def test_malformed_json(client, raw):
    response = await client.post("/decide", content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


# --- MISSING_FIELD ----------------------------------------------------------

@pytest.mark.parametrize("path", ["session_id", "seq", "type", "ts", "received_at", "customer",
                                  "customer.id", "customer.segment", "customer.avg_monthly_out",
                                  "account_id", "amount", "rail", "device_id", "geo", "counterparty",
                                  "counterparty.account_id", "counterparty.bank", "counterparty.name",
                                  "counterparty.first_seen"])
async def test_missing_field_absent_on_transfer(client, path):
    await started(client)
    await expect_error(client, without(transfer(SID, 2), path), "MISSING_FIELD")


@pytest.mark.parametrize("path", ["seq", "ts", "customer", "customer.home_geo", "amount",
                                  "counterparty", "counterparty.name", "rail"])
async def test_missing_field_null_on_transfer(client, path):
    await started(client)
    await expect_error(client, with_value(transfer(SID, 2), path, None), "MISSING_FIELD")


async def test_missing_field_on_other_types(client):
    await started(client)
    await expect_error(client, without(card_txn(SID, 2), "merchant.country"), "MISSING_FIELD")
    await expect_error(client, without(card_txn(SID, 2), "entry_mode"), "MISSING_FIELD")
    await expect_error(client, without(login(SID, 2), "success"), "MISSING_FIELD")
    await expect_error(client, without(sim_swap(SID, 2), "customer"), "MISSING_FIELD")
    beneficiary_add = {**envelope(SID, 2, "BENEFICIARY_ADD"), "customer": customer(),
                       "beneficiary": {"account_id": "X-1", "bank": "B"}}
    await expect_error(client, beneficiary_add, "MISSING_FIELD")
    await expect_error(client, {**envelope(SID, 2, "ANALYST_VERDICT"), "verdict": "FRAUD"}, "MISSING_FIELD")
    await expect_error(client, {**envelope(SID, 2, "RULES_UPDATE"), "rules": None}, "MISSING_FIELD")


@pytest.mark.parametrize("path", ["config", "config.night_start", "config.hold_capacity_per_hour",
                                  "config.gap_timeout_ms", "config.accounts", "config.rules"])
async def test_missing_field_in_session_config(client, path):
    await expect_error(client, without(session_start(SID), path), "MISSING_FIELD")
    assert registry.get(SID) is None          # a rejected SESSION_START creates no night


async def test_missing_field_in_account_entry(client):
    start = session_start(SID, accounts=[{"account_id": "A-1", "customer_id": "C-1"}])
    await expect_error(client, start, "MISSING_FIELD")


# --- INVALID_FIELD ----------------------------------------------------------

@pytest.mark.parametrize("path,value", [
    ("amount", 100.5), ("amount", 1000.0), ("amount", True), ("amount", 0), ("amount", -5),
    ("amount", "1000"), ("rail", "SWIFT"), ("rail", "npsb"), ("seq", "2"), ("seq", True),
    ("seq", 0), ("seq", 2.0), ("session_id", 14), ("type", 7),
    ("ts", "2026-12-10 23:20:00"), ("ts", "2026-12-10T23:20:00Z"), ("ts", "2026-12-10T23:20:00+05:00"),
    ("ts", "2026-13-10T23:20:00+06:00"), ("ts", "2026-02-30T23:20:00+06:00"),
    ("ts", "2026-12-10T24:00:00+06:00"), ("ts", "2026-12-10T23:20:00.000+06:00"), ("ts", 1765387200),
    ("received_at", "yesterday"), ("customer", "C-1"), ("customer.segment", "salaried"),
    ("customer.age_band", "60 +"), ("customer.account_age_days", "1460"),
    ("customer.avg_monthly_out", 30000.5), ("customer.last_active_days", False),
    ("device_id", 12), ("geo", ["Dhaka"]), ("counterparty", []), ("counterparty.account_id", 771),
    ("counterparty.first_seen", "10-12-2026"), ("counterparty.first_seen", "2026-02-31"),
    ("counterparty.first_seen", 20261210), ("memo", 5),
])
async def test_invalid_field_on_transfer(client, path, value):
    await started(client)
    await expect_error(client, with_value(transfer(SID, 2), path, value), "INVALID_FIELD")


async def test_invalid_field_on_other_types(client):
    await started(client)
    await expect_error(client, with_value(login(SID, 2), "success", "false"), "INVALID_FIELD")
    await expect_error(client, with_value(login(SID, 2), "success", 0), "INVALID_FIELD")
    await expect_error(client, with_value(card_txn(SID, 2), "entry_mode", "online"), "INVALID_FIELD")
    await expect_error(client, with_value(card_txn(SID, 2), "merchant", "M-1"), "INVALID_FIELD")
    verdict = {**envelope(SID, 2, "ANALYST_VERDICT"), "ref_seq": 1, "verdict": "MAYBE"}
    await expect_error(client, verdict, "INVALID_FIELD")
    await expect_error(client, {**verdict, "verdict": "FRAUD", "ref_seq": "1"}, "INVALID_FIELD")
    await expect_error(client, {**envelope(SID, 2, "RULES_UPDATE"), "rules": "none"}, "INVALID_FIELD")


async def test_invalid_field_in_session_config(client):
    await expect_error(client, with_value(session_start(SID), "config.gap_timeout_ms", "1500"), "INVALID_FIELD")
    await expect_error(client, with_value(session_start(SID), "config.accounts", {}), "INVALID_FIELD")
    await expect_error(client, with_value(session_start(SID), "config.night_end", "4 AM"), "INVALID_FIELD")
    bad_balance = session_start(SID, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 8.5}])
    await expect_error(client, bad_balance, "INVALID_FIELD")
    assert registry.get(SID) is None


# --- UNKNOWN_* --------------------------------------------------------------

async def test_unknown_type(client):
    await started(client)
    await expect_error(client, {**envelope(SID, 2, "REFUND"), "customer": customer()}, "UNKNOWN_TYPE")
    await expect_error(client, {**envelope(SID, 2, "login"), "customer": customer()}, "UNKNOWN_TYPE")


async def test_unknown_session(client):
    await started(client)
    await expect_error(client, login("S-never-started", 2), "UNKNOWN_SESSION")
    await expect_error(client, transfer("S-never-started", 2), "UNKNOWN_SESSION")
    assert registry.get("S-never-started") is None


async def test_unknown_account(client):
    await started(client)
    await expect_error(client, transfer(SID, 2, account="A-404"), "UNKNOWN_ACCOUNT")
    await expect_error(client, card_txn(SID, 2, account="A-404"), "UNKNOWN_ACCOUNT")
    await expect_error(client, transfer(SID, 2, rail="INTERNAL", payee="A-404"), "UNKNOWN_ACCOUNT")
    salary = {**envelope(SID, 2, "SALARY_CREDIT"), "customer": customer(), "account_id": "A-404",
              "amount": 5, "source": "ACME"}
    await expect_error(client, salary, "UNKNOWN_ACCOUNT")


async def test_external_payee_is_not_an_unknown_account(client):
    await started(client)
    assert (await client.post("/decide", json=transfer(SID, 2, rail="NPSB", payee="X-anything"))).status_code == 200
    assert (await client.post("/decide", json=transfer(SID, 3, rail="INTERNAL", payee="A-2"))).status_code == 200


# --- What must be accepted --------------------------------------------------

async def test_memo_may_be_null_or_absent_and_first_seen_may_be_null(client):
    await started(client)
    assert (await client.post("/decide", json=with_value(transfer(SID, 2), "memo", None))).status_code == 200
    assert (await client.post("/decide", json=without(transfer(SID, 3), "memo"))).status_code == 200
    assert (await client.post("/decide", json=transfer(SID, 4, first_seen=None))).status_code == 200
    assert (await client.post("/decide", json=transfer(SID, 5, first_seen="2026-11-01"))).status_code == 200


async def test_unknown_extra_fields_are_ignored(client):
    await started(client)
    event = transfer(SID, 2, channel="APP", risk_score=None)
    event["customer"]["nickname"] = "Rakib"
    event["counterparty"]["branch"] = 12.5
    assert (await client.post("/decide", json=event)).status_code == 200


async def test_zero_and_empty_values_are_present(client):
    await started(client)
    event = with_value(with_value(transfer(SID, 2), "customer.avg_monthly_out", 0), "memo", "")
    assert (await client.post("/decide", json=event)).status_code == 200


async def test_a_400_changes_no_state(client):
    session = await started(client)
    for bad in (without(transfer(SID, 2), "amount"), with_value(transfer(SID, 2), "amount", 1.5),
                transfer(SID, 2, account="A-404")):
        assert (await client.post("/decide", json=bad)).status_code == 400
    assert session.sequencer.next_expected == 2
    assert session.sequencer.responses.keys() == {1}
    assert not session.sequencer.pending
    assert [r.seq for r in session.history] == [1]


# --- timeutil ---------------------------------------------------------------

def test_parse_ts_is_exact():
    assert parse_ts("2026-12-10T23:20:00+06:00").hour == 23
    for bad in ("2026-12-10T23:20:00+0600", "2026-12-10T23:20:00", "2026-12-10T23:20+06:00",
                " 2026-12-10T23:20:00+06:00", "২০২৬-12-10T23:20:00+06:00", None, 5):
        assert parse_ts(bad) is None


def test_minutes_and_calendar_days():
    earlier, later = parse_ts("2026-12-10T23:05:00+06:00"), parse_ts("2026-12-10T23:20:59+06:00")
    assert whole_minutes(earlier, later) == 15
    assert whole_minutes(earlier, parse_ts("2026-12-11T00:04:59+06:00")) == 59
    # One minute past midnight is already the next calendar day in Dhaka.
    assert calendar_days(parse_date("2026-12-10"), parse_ts("2026-12-11T00:01:00+06:00")) == 1
    assert calendar_days(parse_date("2026-12-10"), parse_ts("2026-12-10T23:59:59+06:00")) == 0


# --- never a 500, never the framework's own 422 ------------------------------

@pytest.mark.parametrize("headers", [{}, {"Content-Type": "text/plain"}, {"Content-Type": "application/xml"}])
async def test_bad_json_is_400_malformed_json_whatever_the_content_type(client, headers):
    for raw in (b"{not json", b"", b'{"seq": "1"'):
        response = await client.post("/decide", content=raw, headers=headers)
        assert (response.status_code, response.json()) == (400, {"error": "MALFORMED_JSON"})


async def test_no_code_path_returns_a_500(client, monkeypatch):
    import app.main as main
    from app import pipeline
    from tests.conftest import login, session_start

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    # A failure while checking the request is a 400.
    monkeypatch.setattr(main, "validate_event", boom)
    response = await client.post("/decide", json=session_start("S-500"))
    assert (response.status_code, response.json()) == (400, {"error": "INVALID_FIELD"})
    monkeypatch.undo()

    # A failure while processing still gets a normal answer, and the night goes on.
    assert (await client.post("/decide", json=session_start("S-500"))).status_code == 200
    monkeypatch.setattr(pipeline, "_decide_money", boom)
    monkeypatch.setattr(pipeline, "plain_ack", boom)
    response = await client.post("/decide", json=login("S-500", 2))
    assert response.status_code in (200, 400)
    monkeypatch.undo()
    assert (await client.post("/decide", json=login("S-500", 3))).status_code == 200

    # A failure in the sequencer itself is still not a 500.
    monkeypatch.setattr(main.registry, "get", boom)
    response = await client.post("/decide", json=login("S-500", 4))
    assert response.status_code == 400
    # Unknown routes and methods are the framework's 404/405, not a 500.
    assert (await client.get("/decide")).status_code == 405
    assert (await client.get("/nope")).status_code == 404


def test_no_api_key_is_committed_and_env_is_ignored():
    import re
    import subprocess
    from pathlib import Path
    root = Path(__file__).parent.parent
    assert ".env" in (root / ".gitignore").read_text(encoding="utf-8").split()
    listed = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True)
    if listed.returncode != 0:
        pytest.skip("not a git checkout")
    files = listed.stdout.split("\n")
    assert not any(Path(f).name.startswith(".env") for f in files if f)
    secret = re.compile(r"gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{30,}")
    for name in files:
        path = root / name
        if name and path.is_file() and path.suffix not in (".pdf", ".png", ".jpg"):
            assert not secret.search(path.read_text(encoding="utf-8", errors="ignore")), name


def test_deploy_files_match_the_tested_python_and_never_set_fixtures():
    import sys
    from pathlib import Path
    root = Path(__file__).parent.parent
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    assert f"FROM python:{sys.version_info.major}.{sys.version_info.minor}-slim" in docker
    for name in ("Dockerfile", "render.yaml"):
        assert "NIGHTWATCH_RULE_FIXTURES" not in (root / name).read_text(encoding="utf-8"), name
    for path in (root / "app").rglob("*.py"):
        assert "NIGHTWATCH_RULE_FIXTURES" not in path.read_text(encoding="utf-8"), path
