"""Remembers when each one-off climate timer is due, so one that has just run isn't taken for next week's.

The car switches a one-off timer off a few seconds after its climate ends, and Home Assistant sees that at its next
read. In between the timer still says it is on, and its next day worked out from the clock is a week away (25 Dec 2026:
an XC40's 08:30 Friday timer showed 1 January for 10 minutes). Pure Python, and copied between Volvo C3 and Polestar
C3: change both together.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, time, timedelta
from typing import NamedTuple

# How long a timer still on after its due time counts as finished. After that the car is taken at its word: it didn't
# run the timer, or it was set again in the app for next week.
FINISHED_FOR = timedelta(hours=1)
# The longest a car runs a timer's climate before the timer is due.
RUNS_BEFORE = timedelta(minutes=30)


class OneOff(NamedTuple):
    """A one-off timer that is switched on. ``days`` are Python weekday numbers; none means any day."""

    timer_id: str
    hour: int
    minute: int
    days: frozenset[int]


def next_due(timer: OneOff, now: datetime) -> datetime:
    """The next of the timer's days, from ``now`` (in the car's time zone)."""
    at = time(hour=timer.hour, minute=timer.minute, tzinfo=now.tzinfo)
    due = [datetime.combine(now.date() + timedelta(days=offset), at) for offset in range(8)]
    return next(when for when in due if when >= now and (not timer.days or when.weekday() in timer.days))


class OneOffTimers:
    def __init__(self) -> None:
        self._due: dict[str, tuple[OneOff, datetime]] = {}

    def update(self, timers: Iterable[OneOff], now: datetime) -> None:
        """Take the one-off timers that are on now. A new or changed one is due on the next of its days."""
        known, self._due = self._due, {}
        for timer in timers:
            before = known.get(timer.timer_id)
            keep = before is not None and before[0] == timer and now - before[1] < FINISHED_FOR
            self._due[timer.timer_id] = before if keep else (timer, next_due(timer, now))

    def finished(self, now: datetime) -> frozenset[str]:
        """Timers whose time has passed, though the car still says they are on."""
        return frozenset(timer_id for timer_id, (_, due) in self._due.items() if due < now)

    def just_ran(self, now: datetime) -> frozenset[str]:
        """Timers that can have started a climate that ends now."""
        return frozenset(timer_id for timer_id, (_, due) in self._due.items() if due - now <= RUNS_BEFORE)

    def forget(self, timer_id: str) -> None:
        """The timer was set again from Home Assistant: work out its day afresh."""
        self._due.pop(timer_id, None)
