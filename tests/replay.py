"""Replay a night file against a running Night Watch service.

    python -m tests.replay <night.json> --base-url <url>
        [--file-order] [--repeat N] [--parallel K] [--stagger-ms 50]

Default delivery: "seq" deliveries one at a time, awaiting each response; each
other block (for example "ooo") concurrently, in the order its entry in
"waves" gives, about 50 ms apart. --file-order sends everything strictly one
at a time in file order.

Compared: HTTP status, error code, decision, reason_codes, matched_rules,
actions, balance_after and every expected fact. Extra fact keys are flagged.
explanation is not compared.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

CLIENT_TIMEOUT_S = 10.0          # a little past the grader's 8 s, so we can see a late answer
HEALTH_TIMEOUT_S = 90.0
GRADED_FIELDS = ("decision", "reason_codes", "matched_rules", "actions")
_ABSENT = object()


@dataclass
class Result:
    index: int
    seq: object
    etype: str
    wave: str
    status: object
    latency_ms: float
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- comparison -------------------------------------------------------------

def same(a, b) -> bool:
    """JSON equality with strict types: true is not 1, and 5 is not 5.0."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def show(value) -> str:
    return "<absent>" if value is _ABSENT else json.dumps(value, ensure_ascii=False)


def compare(exp_status, exp_body, status, body) -> list[str]:
    """Return the list of differences; empty means the delivery passed."""
    problems: list[str] = []
    exp_body = exp_body if isinstance(exp_body, dict) else {}
    if status != exp_status:
        problems.append(f"status: expected {exp_status}, got {status}")
    if not isinstance(body, dict):
        problems.append(f"body: expected a JSON object, got {show(body)}")
        return problems

    if "error" in exp_body:
        if not same(body.get("error", _ABSENT), exp_body["error"]):
            problems.append(f"error: expected {show(exp_body['error'])}, got {show(body.get('error', _ABSENT))}")
        return problems
    if "error" in body:
        problems.append(f"error: expected none, got {show(body['error'])}")

    for key in GRADED_FIELDS:
        if key in exp_body and not same(body.get(key, _ABSENT), exp_body[key]):
            problems.append(f"{key}: expected {show(exp_body[key])}, got {show(body.get(key, _ABSENT))}")

    exp_balance = exp_body.get("balance_after")
    got_balance = body.get("balance_after")
    if exp_balance is not None:
        if not same(got_balance, exp_balance):
            problems.append(f"balance_after: expected {show(exp_balance)}, got {show(body.get('balance_after', _ABSENT))}")
    elif got_balance is not None:
        problems.append(f"balance_after: expected absent or null, got {show(got_balance)}")

    exp_facts = exp_body.get("facts") or {}
    got_facts = body.get("facts")
    if got_facts is None:
        got_facts = {}
    if not isinstance(got_facts, dict):
        problems.append(f"facts: expected an object, got {show(got_facts)}")
        return problems
    for name, value in exp_facts.items():
        if name not in got_facts:
            problems.append(f"facts.{name}: expected {show(value)}, got <absent>")
        elif not same(got_facts[name], value):
            problems.append(f"facts.{name}: expected {show(value)}, got {show(got_facts[name])}")
    for name, value in got_facts.items():
        if name not in exp_facts:
            problems.append(f"facts.{name}: extra key we sent (value {show(value)})")
    return problems


# --- delivery plan ----------------------------------------------------------

def _seq_of(delivery) -> object:
    event = delivery.get("event")
    return event.get("seq") if isinstance(event, dict) else None


def _order_block(group, wave, block, waves):
    """Put one concurrent block in the send order its wave entry gives."""
    entry = None
    if isinstance(block, int) and 0 <= block < len(waves) and waves[block].get("kind") == wave:
        entry = waves[block]
    if entry is None:
        seqs = sorted(str(_seq_of(d)) for _, d in group)
        for cand in waves:
            order = cand.get("order")
            if cand.get("kind") == wave and isinstance(order, list) and sorted(map(str, order)) == seqs:
                entry = cand
                break
    order = entry.get("order") if entry else None
    if not isinstance(order, list):
        return group
    remaining = list(group)
    ordered = []
    for seq in order:
        for item in remaining:
            if _seq_of(item[1]) == seq:
                ordered.append(item)
                remaining.remove(item)
                break
    return ordered + remaining


def build_steps(night: dict, file_order: bool) -> list[list[tuple[int, dict]]]:
    """A step is a list of deliveries sent together; a list of one is sent alone."""
    indexed = list(enumerate(night["deliveries"]))
    if file_order:
        return [[item] for item in indexed]
    waves = night.get("waves") or []
    steps = []
    i = 0
    while i < len(indexed):
        delivery = indexed[i][1]
        wave = delivery.get("wave", "seq")
        if wave == "seq":
            steps.append([indexed[i]])
            i += 1
            continue
        block = delivery.get("block")
        j = i
        while (j < len(indexed) and indexed[j][1].get("wave", "seq") == wave
               and indexed[j][1].get("block") == block):
            j += 1
        steps.append(_order_block(indexed[i:j], wave, block, waves))
        i = j
    return steps


def rewrite_session(event, suffix: str):
    """Give every session_id of this run a fresh unique value."""
    if not isinstance(event, dict):
        return event
    event = copy.deepcopy(event)
    if isinstance(event.get("session_id"), str):
        event["session_id"] = f"{event['session_id']}-{suffix}"
    return event


# --- sending ----------------------------------------------------------------

async def deliver(client: httpx.AsyncClient, base_url: str, index: int, delivery: dict, suffix: str) -> Result:
    event = rewrite_session(delivery.get("event"), suffix)
    if isinstance(event, str):
        payload = event.encode("utf-8")          # a raw body, for malformed-JSON deliveries
    else:
        payload = json.dumps(event, ensure_ascii=False).encode("utf-8")
    etype = event.get("type", "?") if isinstance(event, dict) else "<raw>"
    seq = event.get("seq") if isinstance(event, dict) else None
    result = Result(index, seq, str(etype), delivery.get("wave", "seq"), None, 0.0)

    started = time.perf_counter()
    try:
        response = await client.post(f"{base_url}/decide", content=payload,
                                     headers={"Content-Type": "application/json"})
    except httpx.HTTPError as exc:
        result.latency_ms = (time.perf_counter() - started) * 1000
        result.problems.append(f"request failed: {type(exc).__name__}: {exc}")
        return result
    result.latency_ms = (time.perf_counter() - started) * 1000
    result.status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = response.text[:80]
    result.problems = compare(delivery.get("status"), delivery.get("body"), response.status_code, body)
    if result.latency_ms > 8000:
        result.problems.append(f"latency: {result.latency_ms:.0f} ms is past the 8 s limit")
    return result


async def run_copy(client: httpx.AsyncClient, base_url: str, night: dict, file_order: bool,
                   stagger_s: float) -> list[Result]:
    suffix = uuid.uuid4().hex[:10]
    results: list[Result] = []
    for step in build_steps(night, file_order):
        if len(step) == 1:
            index, delivery = step[0]
            results.append(await deliver(client, base_url, index, delivery, suffix))
            continue

        async def later(position: int, index: int, delivery: dict) -> Result:
            await asyncio.sleep(position * stagger_s)
            return await deliver(client, base_url, index, delivery, suffix)

        results.extend(await asyncio.gather(
            *(later(pos, index, delivery) for pos, (index, delivery) in enumerate(step))))
    return results


# --- reporting --------------------------------------------------------------

def print_results(results: list[Result], only_failures: bool) -> None:
    for r in sorted(results, key=lambda r: r.index):
        if only_failures and r.ok:
            continue
        mark = "PASS" if r.ok else "FAIL"
        print(f"  {mark}  seq {str(r.seq):>3}  {r.etype:<16} wave={r.wave:<4} "
              f"status={r.status}  {r.latency_ms:6.0f} ms")
        for problem in r.problems:
            print(f"          - {problem}")


async def main_async(args) -> int:
    night = json.loads(Path(args.night).read_text(encoding="utf-8"))
    base_url = args.base_url.rstrip("/")
    order = "file order" if args.file_order else "waves"
    total_copies = args.repeat * args.parallel
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=64)

    async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT_S, limits=limits) as client:
        try:
            health = await client.get(f"{base_url}/health", timeout=HEALTH_TIMEOUT_S)
            print(f"health: {health.status_code} {health.text.strip()[:80]}")
        except httpx.HTTPError as exc:
            print(f"health: FAILED ({type(exc).__name__}: {exc})")
            return 2

        print(f"night {night.get('night', '?')} | {len(night['deliveries'])} deliveries | order: {order} | "
              f"{args.repeat} round(s) x {args.parallel} parallel")
        all_copies: list[list[Result]] = []
        for _ in range(args.repeat):
            all_copies.extend(await asyncio.gather(
                *(run_copy(client, base_url, night, args.file_order, args.stagger_ms / 1000)
                  for _ in range(args.parallel))))

    failed_copies = 0
    for number, results in enumerate(all_copies, 1):
        passed = sum(r.ok for r in results)
        if passed != len(results):
            failed_copies += 1
        if total_copies == 1:
            print_results(results, only_failures=False)
        else:
            slowest = max(r.latency_ms for r in results)
            print(f" copy {number}: {passed}/{len(results)} passed, max {slowest:.0f} ms")
            print_results(results, only_failures=True)

    flat = [r for results in all_copies for r in results]
    passed = sum(r.ok for r in flat)
    max_latency = max((r.latency_ms for r in flat), default=0.0)
    print(f"SUMMARY: {passed}/{len(flat)} deliveries passed | "
          f"{total_copies - failed_copies}/{total_copies} copies clean | max latency {max_latency:.0f} ms")
    return 0 if passed == len(flat) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay a night against a Night Watch service.")
    parser.add_argument("night", help="path to a night JSON file")
    parser.add_argument("--base-url", required=True, help="for example http://127.0.0.1:8000")
    parser.add_argument("--file-order", action="store_true",
                        help="send every delivery one at a time in file order")
    parser.add_argument("--repeat", type=int, default=1, help="number of rounds")
    parser.add_argument("--parallel", type=int, default=1, help="copies run at once in each round")
    parser.add_argument("--stagger-ms", type=float, default=50.0,
                        help="gap between sends inside a concurrent block")
    args = parser.parse_args()
    import os
    if os.environ.get("NIGHTWATCH_RULE_FIXTURES"):
        print("!" * 78 + "\n!! WARNING: NIGHTWATCH_RULE_FIXTURES is set. It is a test-only variable and the\n"
              "!! service ignores it: rules are compiled by the real compiler. Unset it.\n" + "!" * 78,
              file=sys.stderr)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
