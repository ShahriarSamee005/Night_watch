"""Per-session ordering, duplicates, gap timeout, stored responses.

Events of one night are processed one at a time, in seq order, by a single
drain task holding the session lock. A request whose turn has not come waits
on a future inside its own HTTP request.

A10 assumptions that live here:
- payload_key(): what "the same payload" means for a duplicate.
- _schedule(): when the gap timer starts. A missing seq is given up
  gap_timeout after the first later seq of that gap was buffered.
"""
from __future__ import annotations

import asyncio
import json
import logging

from . import config

log = logging.getLogger("nightwatch.sequencer")

PAYLOAD_MISMATCH = (409, {"error": "PAYLOAD_MISMATCH"})
STALE_SEQ = (409, {"error": "STALE_SEQ"})


def payload_key(event: dict) -> str:
    """Canonical form of an event for duplicate detection (everything except received_at)."""
    kept = {k: v for k, v in event.items() if k not in config.PAYLOAD_IGNORED_KEYS}
    return json.dumps(kept, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def payload_equal(a: dict, b: dict) -> bool:
    return payload_key(a) == payload_key(b)


# If both processing and its fallback raise: a well-formed answer, so the night never stalls.
LAST_RESORT = (200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []})


class _Pending:
    __slots__ = ("event", "key", "future", "arrived")

    def __init__(self, event: dict, key: str, future: asyncio.Future, arrived: float):
        self.event = event
        self.key = key
        self.future = future
        self.arrived = arrived


class Sequencer:
    def __init__(self, process, fallback, gap_timeout_ms: int, lock: asyncio.Lock):
        self._process = process            # async (event) -> (status, body)
        self._fallback = fallback          # (event) -> (status, body), if _process ever raises
        self._lock = lock
        # Hard guard: no gap may hold a request back longer than MAX_REQUEST_WAIT_S.
        self.gap_timeout_s = min(max(gap_timeout_ms, 0) / 1000.0, config.MAX_REQUEST_WAIT_S)
        self.next_expected = 1
        self.responses: dict[int, tuple[int, dict]] = {}
        self.payloads: dict[int, str] = {}
        self.pending: dict[int, _Pending] = {}     # buffered or being processed
        self.given_up = 0                          # how many seqs were skipped
        self._drain_task: asyncio.Task | None = None
        self.current_arrival: float | None = None   # arrival of the event being processed
        self._timer: asyncio.TimerHandle | None = None

    async def submit(self, event: dict) -> tuple[int, dict]:
        """Take a valid event and return its response, waiting for its turn if needed."""
        seq = event["seq"]
        key = payload_key(event)

        stored = self.responses.get(seq)
        if stored is not None:
            # A duplicate gets exactly the first answer, whatever has changed since.
            return stored if self.payloads[seq] == key else PAYLOAD_MISMATCH
        if seq < self.next_expected:
            # The night moved past this seq without it (given up).
            return STALE_SEQ

        entry = self.pending.get(seq)
        if entry is None:
            loop = asyncio.get_running_loop()
            entry = _Pending(event, key, loop.create_future(), loop.time())
            self.pending[seq] = entry
            self._schedule()
        elif entry.key != key:
            return PAYLOAD_MISMATCH
        # shield: a disconnecting client must not cancel the shared future.
        return await asyncio.shield(entry.future)

    def _schedule(self) -> None:
        """Decide what happens next: drain now, wait on a gap, or nothing."""
        if self._drain_task is not None:
            return                          # the drain reschedules when it finishes
        self._cancel_timer()
        if not self.pending:
            return
        loop = asyncio.get_running_loop()
        if self.next_expected in self.pending:
            self._drain_task = loop.create_task(self._drain())
            return
        # next_expected is missing and something later is buffered: a gap.
        oldest = min(entry.arrived for entry in self.pending.values())
        delay = max(0.0, oldest + self.gap_timeout_s - loop.time())
        self._timer = loop.call_later(delay, self._give_up_gap)

    def _give_up_gap(self) -> None:
        """The gap timer fired: skip every missing seq below the lowest buffered one."""
        self._timer = None
        if self._drain_task is None and self.pending and self.next_expected not in self.pending:
            lowest = min(self.pending)
            log.info("gap timeout: giving up seq %d..%d", self.next_expected, lowest - 1)
            self.given_up += lowest - self.next_expected
            self.next_expected = lowest
        self._schedule()

    async def _drain(self) -> None:
        try:
            async with self._lock:
                while True:
                    seq = self.next_expected
                    entry = self.pending.get(seq)
                    if entry is None:
                        break
                    self.current_arrival = entry.arrived     # loop time; the 8 s limit runs from here
                    try:
                        result = await self._process(entry.event)
                    except Exception:  # never a 500, never a stuck request
                        log.exception("processing failed for seq %s", seq)
                        try:
                            result = self._fallback(entry.event)
                        except Exception:  # even the fallback failed: still answer, still move on
                            log.exception("fallback failed for seq %s", seq)
                            result = LAST_RESORT
                    self.responses[seq] = result
                    self.payloads[seq] = entry.key
                    del self.pending[seq]
                    self.next_expected = seq + 1
                    if not entry.future.done():
                        entry.future.set_result(result)
                    await asyncio.sleep(0)   # let responses go out and other nights run
        finally:
            # No await between the loop's last check and here, so no event can slip in unseen.
            self._drain_task = None
            self._schedule()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def close(self) -> None:
        """Stop timers and tasks (tests and shutdown only)."""
        self._cancel_timer()
        task, self._drain_task = self._drain_task, None
        self.pending.clear()
        if task is not None:
            task.cancel()
