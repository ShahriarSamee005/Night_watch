"""Timestamp parsing, Dhaka hour, minutes-since, calendar days.

Every timestamp of the contest is YYYY-MM-DDTHH:MM:SS+06:00, so a parsed
timestamp is kept as a naive datetime on the Dhaka wall clock. Bangladesh has
no daylight saving, so differences between two of them are exact.
"""
from __future__ import annotations

import re
from datetime import date, datetime

# [0-9] on purpose: \d would also accept Bangla digits.
_TS = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\+06:00")
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")


def parse_ts(text) -> datetime | None:
    """Dhaka wall-clock datetime, or None unless text is exactly the contest format and a real date."""
    if not isinstance(text, str):
        return None
    match = _TS.fullmatch(text)
    if match is None:
        return None
    try:
        return datetime(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def parse_date(text) -> date | None:
    """A YYYY-MM-DD calendar date, or None."""
    if not isinstance(text, str):
        return None
    match = _DATE.fullmatch(text)
    if match is None:
        return None
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def dhaka_hour(ts: datetime) -> int:
    """The hour a clock in Dhaka showed, 0-23."""
    return ts.hour


def hour_bucket(ts: datetime) -> tuple[int, int, int, int]:
    """One Dhaka clock hour, for hold capacity. Includes the date: nights cross midnight."""
    return (ts.year, ts.month, ts.day, ts.hour)


def whole_minutes(earlier: datetime, later: datetime) -> int:
    """Whole minutes from earlier to later, rounded down."""
    return int((later - earlier).total_seconds() // 60)


def calendar_days(first: date, ts: datetime) -> int:
    """Days from a calendar date to the Dhaka date of ts."""
    return (ts.date() - first).days
