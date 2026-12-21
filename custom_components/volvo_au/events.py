"""A rolling history of stream, usage mode and poll events, for the diagnostics download.

Diagnostics are otherwise a snapshot of now. This keeps what happened over the last day (when a stream connected,
what usage mode it reported, when the availability loop woke or was skipped), so a download right after a problem
shows what led up to it without debug logging having been turned on first. Kept in memory: a restart or reload
starts it empty. Routine stream reconnects (every 2 minutes or so) are left out, as the stream counts already cover
them and they used to push out most of the day. Never holds the VIN, a position or other identifiers: only stream names, enum names and counts.
"""

from __future__ import annotations

import re
import time
from collections import Counter, deque
from datetime import UTC, datetime
from typing import Any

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


# The server ends a healthy stream after about 2 minutes; sooner than this is worth a line.
EARLY_CLOSE_SECONDS = 100.0


class StreamLog:
    """Decides which stream connects and closes belong in the history: the first connect, a close that came early, and
    the connect after an early close or a failure. The routine ones only go to the debug log."""

    def __init__(self) -> None:
        self._settled: set[str] = set()

    def opened(self, name: str) -> bool:
        return name not in self._settled

    def closed(self, name: str, seconds: float) -> bool:
        if seconds >= EARLY_CLOSE_SECONDS:
            self._settled.add(name)
            return False
        self._settled.discard(name)
        return True

    def failed(self, name: str) -> None:
        self._settled.discard(name)


_NOT_SENT = object()
_ENUM_NAME = re.compile(r"[A-Z]+(_[A-Z0-9]+)+")


class FieldWatch:
    """Notices when a field nobody has mapped yet appears, changes or goes away, so its meaning can be worked out from
    what else happened at that moment. Only small numbers and enum names are shown: anything else could identify the
    car, so only the fact that it changed is recorded."""

    MAX_LINES_PER_FIELD = 20  # one that changes with every message (a timestamp) would fill the history

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, Any]] = {}
        self._lines: Counter[str] = Counter()

    def changes(self, section: str, fields: dict[str, Any]) -> list[str]:
        """Lines for what differs from the section's last reading. The first reading only sets the baseline."""
        before = self._seen.get(section)
        self._seen[section] = dict(fields)
        if before is None or before == fields:
            return []
        out = []
        for name in sorted(before.keys() | fields.keys()):
            old, new = before.get(name, _NOT_SENT), fields.get(name, _NOT_SENT)
            if old == new:
                continue
            key = f"{section}.{name}"
            self._lines[key] += 1
            if self._lines[key] > self.MAX_LINES_PER_FIELD:
                continue
            last = " (further changes not listed)" if self._lines[key] == self.MAX_LINES_PER_FIELD else ""
            out.append(f"unmapped field {key}: {self._show(old)} -> {self._show(new)}{last}")
        return out

    @staticmethod
    def _show(value: Any) -> str:
        if value is _NOT_SENT:
            return "not sent"
        if isinstance(value, int) and abs(value) < 10_000:
            return str(value)
        if isinstance(value, str) and _ENUM_NAME.fullmatch(value):
            return value
        return "(a value)"
