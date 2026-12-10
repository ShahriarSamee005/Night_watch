"""Balances, holds, freezes, hold capacity, verdict effects (Problem Statement 10).

`available` is what is left after every approved debit, every reserved hold
and every credit so far. One Ledger per night.
"""
from __future__ import annotations


class Hold:
    __slots__ = ("seq", "account", "amount", "receiver")

    def __init__(self, seq: int, account: str, amount: int, receiver: str | None):
        self.seq = seq
        self.account = account
        self.amount = amount
        self.receiver = receiver          # the receiving A- account of an INTERNAL transfer


class Ledger:
    def __init__(self, accounts: dict[str, dict]):
        self.available: dict[str, int] = {aid: acc["balance"] for aid, acc in accounts.items()}
        self.frozen: set[str] = set()
        self.open_holds: dict[int, Hold] = {}
        self._holds_in_hour: dict[tuple, int] = {}     # Dhaka clock hour -> final HOLDs taken

    # --- money --------------------------------------------------------------

    def credit(self, account: str, amount: int) -> None:
        """Money coming in. Always credited, even into a frozen account."""
        self.available[account] += amount

    def approve(self, account: str, amount: int, receiver: str | None) -> None:
        """APPROVE on a money-out event: debit now; an INTERNAL receiver is credited now."""
        self.available[account] -= amount
        if receiver is not None and receiver in self.available:
            self.available[receiver] += amount

    def hold(self, seq: int, account: str, amount: int, receiver: str | None, hour: tuple | None) -> None:
        """A final HOLD: reserve the amount and use one unit of that hour's capacity.

        hour is None only for a HOLD that does not use analyst capacity.
        """
        self.available[account] -= amount
        self.open_holds[seq] = Hold(seq, account, amount, receiver)
        if hour is not None:
            self._holds_in_hour[hour] = self._holds_in_hour.get(hour, 0) + 1

    def holds_in_hour(self, hour: tuple) -> int:
        """Final HOLDs already taken in this hour. Never goes down, even when a hold is resolved."""
        return self._holds_in_hour.get(hour, 0)

    # --- freezes ------------------------------------------------------------

    def freeze(self, account: str) -> None:
        """Lasts for the rest of the night and cannot be undone."""
        self.frozen.add(account)

    def is_frozen(self, account: str) -> bool:
        return account in self.frozen

    # --- analyst verdicts ---------------------------------------------------

    def resolve_hold(self, ref_seq: int, verdict: str) -> str:
        """Apply a verdict to the open hold at ref_seq, if there is one.

        FRAUD releases the reserved amount to the sender. LEGIT captures it,
        and credits the receiver of an INTERNAL transfer. In every other case
        (not a HOLD, already resolved, never processed, given up, in the
        future, not a money event) there is no open hold and no money effect.
        """
        hold = self.open_holds.pop(ref_seq, None)
        if hold is None:
            return "no_effect"
        if verdict == "FRAUD":
            self.available[hold.account] += hold.amount
            return "released"
        if hold.receiver is not None and hold.receiver in self.available:
            self.available[hold.receiver] += hold.amount
        return "captured"
