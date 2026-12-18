"""A rolling history of stream, usage mode and poll events, for the diagnostics download.

Diagnostics are otherwise a snapshot of now. This keeps what happened over the last day (when a stream connected,
what usage mode it reported, when the availability loop woke or was skipped), so a download right after a problem
shows what led up to it without debug logging having been turned on first. Kept in memory: a restart or reload
starts it empty. Never holds the VIN, a position or other identifiers: only stream names, enum names and counts.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import UTC, datetime

MAX_EVENTS = 5000
MAX_AGE_SECONDS = 24 * 60 * 60


class EventHistory:
    """The last MAX_AGE_SECONDS of events, at most MAX_EVENTS of them (oldest dropped first)."""

    def __init__(self, max_events: int = MAX_EVENTS, max_age: float = MAX_AGE_SECONDS) -> None:
        self._events: deque[tuple[float, str]] = deque(maxlen=max_events)
        self._max_age = max_age

    def add(self, line: str, now: float | None = None) -> None:
        self._events.append((time.time() if now is None else now, line))

    def lines(self, now: float | None = None) -> list[str]:
        """Oldest first, each as '<local ISO time> <event>'."""
        cutoff = (time.time() if now is None else now) - self._max_age
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()
        return [
            f"{datetime.fromtimestamp(at, UTC).astimezone().isoformat(timespec='seconds')} {line}"
            for at, line in self._events
        ]

    def __len__(self) -> int:
        return len(self._events)
