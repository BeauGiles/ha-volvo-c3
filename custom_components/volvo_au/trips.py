"""Tells a real trip from the car briefly reporting that it is driving.

Getting in, or opening a door with the car on, can report DRIVING for a few seconds without the car moving (21 Dec
2026: an XC40 did it 5 times in a day, for 4 to 36 seconds). Each one looked like a trip ending, with 5 minutes of quick
updates and two reads of the parked location. A short one now counts only once the odometer has moved, which can
arrive a little after the car stops. Pure Python, and copied between Volvo C3 and Polestar C3: change both together.
"""

from __future__ import annotations

SHORT_TRIP_SECONDS = 60.0
# How long after a short trip a higher odometer reading still makes it a real one.
ODOMETER_WAIT_SECONDS = 300.0


class TripWatch:
    def __init__(self) -> None:
        self._started_at: float | None = None
        self._start_odometer: float | None = None
        self._pending_until: float | None = None

    def started(self, now: float, odometer: float | None) -> None:
        """The car began driving. After a short trip still waiting on the odometer, both count as one."""
        pending = self._pending_until is not None and now < self._pending_until
        if not (pending and self._start_odometer is not None):
            self._start_odometer = odometer
        self._started_at, self._pending_until = now, None

    def ended(self, now: float, odometer: float | None) -> bool:
        """The car stopped driving. True for a real trip; False when it was short and the odometer hasn't moved yet.

        When the start or the odometer isn't known, it counts as real."""
        started, self._started_at = self._started_at, None
        if (
            started is None or now - started >= SHORT_TRIP_SECONDS
            or self._start_odometer is None or odometer is None or odometer > self._start_odometer
        ):
            self._pending_until = None
            return True
        self._pending_until = now + ODOMETER_WAIT_SECONDS
        return False

    def moved(self, now: float, odometer: float | None) -> bool:
        """After a short trip: True once, when the odometer shows the car did move."""
        if self._pending_until is None:
            return False
        if now >= self._pending_until:
            self._pending_until = None
            return False
        if odometer is None or self._start_odometer is None or odometer <= self._start_odometer:
            return False
        self._pending_until = None
        return True
