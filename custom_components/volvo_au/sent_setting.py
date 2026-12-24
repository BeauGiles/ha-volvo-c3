"""Remembers a setting just sent, so the next change is made on top of it.

The charging schedule and the climate timer settings are each sent as a whole. The reading shows a change only once it
has been read back, so building the next change on the reading alone sent the first one's old value again: start 11:00,
then stop 14:00 a second later, put the old start back. Pure Python, and copied between Volvo C3 and Polestar C3: change
both together.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

# The reads after a command run for about 2 minutes. After that the reading decides, whatever it says.
KEEP_SECONDS = 120.0


class SentSetting:
    """What the next change to one setting is built on. Hold ``lock`` from ``latest`` until ``sent``."""

    def __init__(self, key: Callable[[Any], Any] = lambda value: value) -> None:
        self.lock = asyncio.Lock()
        self._key = key  # what has to match for two values to be the same setting
        self._value: Any = None
        self._until = float("-inf")
        self._replaced: list[Any] = []  # the reading before the first change, and each change since but the last

    def latest(self, reading: Any) -> Any:
        """The value just sent while the reading is still behind it, else the reading.

        A reading that is neither what was replaced nor what was sent is a change made elsewhere, such as in the app.
        """
        if time.monotonic() >= self._until:
            return reading
        key = self._key(reading)
        if key == self._key(self._value) or key in self._replaced:
            return self._value
        return reading

    def sent(self, value: Any, reading: Any) -> None:
        """``value`` was accepted; ``reading`` is the reading it was made from."""
        following = time.monotonic() < self._until and self._key(reading) in (*self._replaced, self._key(self._value))
        self._replaced = [*self._replaced, self._key(self._value)] if following else [self._key(reading)]
        self._value, self._until = value, time.monotonic() + KEEP_SECONDS


def sent_setting(owner: Any, name: str, key: Callable[[Any], Any] = lambda value: value) -> SentSetting:
    """The ``SentSetting`` for ``name`` kept on ``owner`` (a coordinator)."""
    return owner.__dict__.setdefault("_sent_settings", {}).setdefault(name, SentSetting(key))
