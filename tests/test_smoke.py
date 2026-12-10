"""Smoke tests: /health, and the replay script's own logic."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from tests.replay import build_steps, compare, rewrite_session

PLAIN_ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
NIGHT0 = json.loads((Path(__file__).parent / "nights" / "night0.json").read_text(encoding="utf-8"))


def test_health():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_compare_passes_the_expected_body():
    delivery = NIGHT0["deliveries"][5]
    assert compare(delivery["status"], delivery["body"], 200, delivery["body"]) == []


def test_compare_is_strict_about_types_and_extra_facts():
    expected = {**PLAIN_ACK, "decision": "HOLD", "balance_after": 65000,
                "facts": {"counterparty.is_new": True, "f.out_count_10m": 0}}
    got = {**PLAIN_ACK, "decision": "HOLD", "balance_after": 65000.0,
           "facts": {"counterparty.is_new": 1, "f.out_count_10m": 0, "event.amount": 15000}}
    problems = compare(200, expected, 200, got)
    assert any(p.startswith("balance_after") for p in problems)
    assert any(p.startswith("facts.counterparty.is_new") for p in problems)
    assert any("extra key" in p for p in problems)
    assert len(problems) == 3


def test_compare_checks_error_code_and_status():
    assert compare(400, {"error": "MISSING_FIELD"}, 400, {"error": "MISSING_FIELD"}) == []
    assert len(compare(400, {"error": "MISSING_FIELD"}, 200, PLAIN_ACK)) == 2


def test_wave_order_and_file_order():
    by_wave = [[d["event"]["seq"] for _, d in step] for step in build_steps(NIGHT0, file_order=False)]
    assert by_wave == [[1], [2], [4, 3], [5], [6], [7]]
    in_file = [[d["event"]["seq"] for _, d in step] for step in build_steps(NIGHT0, file_order=True)]
    assert in_file == [[1], [2], [3], [4], [5], [6], [7]]


def test_session_id_is_rewritten_without_touching_the_file():
    event = NIGHT0["deliveries"][0]["event"]
    assert rewrite_session(event, "abc")["session_id"] == "S-014-abc"
    assert event["session_id"] == "S-014"


async def test_one_log_line_per_event_without_event_text(client):
    import logging
    from tests.conftest import session_start, transfer

    lines = []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    logger = logging.getLogger("nightwatch.main")
    handler, level = Collect(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        await client.post("/decide", json=session_start("S-LOG"))
        await client.post("/decide", json=dict(transfer("S-LOG", 2, amount=10), memo="SECRET-MEMO-TEXT"))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    lines = [line for line in lines if line.startswith("event ")]
    assert len(lines) == 2
    assert "session=S-LOG seq=2 type=TRANSFER status=200" in lines[1]
    assert "SECRET-MEMO-TEXT" not in " ".join(lines)
