"""Session: one simulated night. Config, accounts, ruleset, history, ledger, lock.

Nothing is shared between sessions. A session is created by its
SESSION_START and lives in memory for the life of the process.
"""
from __future__ import annotations

import asyncio

from . import compiler, pipeline
from .ledger import Ledger
from .sequencer import Sequencer


class Session:
    def __init__(self, start_event: dict):
        cfg = start_event["config"]
        self.session_id: str = start_event["session_id"]
        self.config: dict = cfg
        self.hold_capacity_per_hour: int = cfg["hold_capacity_per_hour"]
        # account_id -> {account_id, customer_id, balance} as sent (opening balances).
        self.accounts: dict[str, dict] = {a["account_id"]: a for a in cfg["accounts"]}
        self.ledger = Ledger(self.accounts)
        # The live ruleset. Starts with the default only; the rules arrive when
        # SESSION_START is processed and compiles, and RULES_UPDATE replaces them.
        self.ruleset: compiler.LiveRuleset = compiler.default_only(cfg["rules"])
        # Every valid, non-duplicate, processed event in seq order, whatever its decision.
        self.history: list[pipeline.Record] = []
        self.records: dict[int, pipeline.Record] = {}
        # Payee accounts confirmed as fraudsters by a FRAUD verdict on a transfer.
        self.confirmed_fraud_payees: set[str] = set()
        self.lock = asyncio.Lock()
        self.sequencer = Sequencer(
            process=lambda event: pipeline.process_event(self, event),
            fallback=lambda event: pipeline.fallback_response(self, event),
            gap_timeout_ms=cfg["gap_timeout_ms"],
            lock=self.lock,
        )


class SessionRegistry:
    def __init__(self):
        self._sessions: dict[str, Session] = {}

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def get_or_create(self, start_event: dict) -> Session:
        """A repeated SESSION_START never resets the night: the first one wins."""
        session = self._sessions.get(start_event["session_id"])
        if session is None:
            session = Session(start_event)
            self._sessions[session.session_id] = session
        return session

    def clear(self) -> None:
        for session in self._sessions.values():
            session.sequencer.close()
        self._sessions.clear()

    def __len__(self) -> int:
        return len(self._sessions)


registry = SessionRegistry()
