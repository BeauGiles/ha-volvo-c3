"""Sends a climate start once more when the car took it but never began.

A Polestar 2 and an XC40 both dropped a start sent about 3 seconds after a charging schedule change (24 Dec 2026, twice
each): the answer was "sent" or "success", the climate never ran, and nothing said so. The same start worked about 15
seconds after the change. Pure Python, and copied between Volvo C3 and Polestar C3: change both together.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

# The cars showed "start attempt" 3 to 14 seconds after a start they acted on.
RETRY_AFTER_SECONDS = 20.0
# After the second start. Long, because a climate that did start has taken well over a minute to show.
GIVE_UP_AFTER_SECONDS = 100.0

NEVER_STARTED = "the climate never started, even after a second try"


def never_started_reason(errors: list[str]) -> str:
    """Why the start is shown as failed, with the errors the car reports."""
    if not errors:
        return NEVER_STARTED
    return f"{NEVER_STARTED} (the car reports: {', '.join(e.replace('_', ' ') for e in errors)})"


class StartsInFlight:
    """Keeps starts and stops in the order they were asked for, whichever is answered first.

    A stop asked for while a start is unanswered must be sent although the car says the climate is off, and the
    start's answer must not undo it. Likewise a stop's answer must not undo a start asked for after it.
    """

    def __init__(self) -> None:
        self.pending = 0
        self.starts = 0  # starts sent, to tell whether one came while a stop was being sent
        self.stops = 0  # stops asked for, to tell whether one came while a start was being sent

    @contextmanager
    def sending(self) -> Iterator[None]:
        self.pending += 1
        self.starts += 1
        try:
            yield
        finally:
            self.pending -= 1


class ClimateStartWatch:
    """Follows the last climate start sent, until the car begins it or something else ends the wait."""

    def __init__(self) -> None:
        self._current: object | None = None

    def begin(self) -> object:
        """A start was accepted. Replaces the one being followed; pass the answer to ``follow``."""
        self._current = object()
        return self._current

    def end(self) -> None:
        """Stop following: the car began, a stop was asked for, or the failure is already shown."""
        self._current = None

    @property
    def waiting(self) -> bool:
        return self._current is not None

    def following(self, start: object) -> bool:
        return self._current is start

    async def follow(
        self,
        start: object,
        *,
        still_off: Callable[[], Awaitable[bool]],
        resend: Callable[[], Awaitable[bool]],
        failed: Callable[[], None],
    ) -> None:
        """Send ``start`` again if the car hasn't begun it, then call ``failed`` if it still doesn't.

        ``still_off`` reads the climate from the car and is True only when that says off: with no fresh reading
        nothing is sent or reported. ``resend`` returns whether the second start was accepted (it shows its own
        failure).
        """
        await asyncio.sleep(RETRY_AFTER_SECONDS)
        if not await self._never_began(start, still_off):
            return
        if not await resend():
            if self.following(start):
                self.end()
            return
        await asyncio.sleep(GIVE_UP_AFTER_SECONDS)
        if await self._never_began(start, still_off):
            self.end()
            failed()

    async def _never_began(self, start: object, still_off: Callable[[], Awaitable[bool]]) -> bool:
        if not self.following(start):
            return False
        off = await still_off()
        if not self.following(start):  # ended during the read
            return False
        if not off:
            self.end()
        return off
