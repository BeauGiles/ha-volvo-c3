"""Rules for the live update streams (pure Python, no Home Assistant imports).

Volvo's gateway answers each ``Get...`` state call with a stream of JSON lines. Until now we read the first
line and hung up. A live stream keeps the connection open and applies every further line. We do not know
whether Volvo pushes more lines for a given car, so the policy below watches what happens and gives up on a
stream that only ever sends one line (polling carries on regardless).
"""

from __future__ import annotations

from datetime import datetime, timezone

# A connection that lasted at least this long, or delivered a second line, proves the stream pushes updates.
PROVEN_AFTER_SECONDS = 120.0
# A connection that closed sooner than this having sent at most one line is a snapshot, not a stream.
SNAPSHOT_ONLY_BELOW_SECONDS = 60.0
BACKOFF_START = 30.0
BACKOFF_MAX = 600.0
# Volvo ends each stream connection after about 2 minutes even while it is healthy (29 Nov 2026 diagnostics: 6
# connections per stream in 13.5 minutes), and every reconnect is a request. While the car is parked and nothing is
# happening, wait this long before reconnecting; the first line of the new connection is the current state, so a
# change in the gap is only delayed, not lost. Activity (a command, the car waking, plugging in) ends the wait early.
PARKED_RECONNECT_SECONDS = 300.0
# Lookout stream: while parked it still reconnects after LOOKOUT_RECONNECT_SECONDS, so a door, lock, unlock or the
# alarm shows within about 30 s, and wakes the other streams. Doors and locks only: getting in
# unlocks the car first, so usage mode (0.5.11-0.5.13) mostly saw the same moment twice.
LOOKOUT_STREAMS = frozenset({"exterior"})
LOOKOUT_RECONNECT_SECONDS = 30.0
# Plugging in doesn't show on the doors and locks stream (19 Dec 2026: a Polestar 2 charging for 3 minutes before
# Home Assistant showed it), so the battery stream reconnects this soon while parked. Activity still ends the wait.
# It isn't a lookout: a battery percent change is not someone at the car, so it doesn't wake the other streams.
BATTERY_PARKED_RECONNECT_SECONDS = 30.0
# Climate started from the phone or by a timer shows on no other stream, so that one waits this long while parked.
CLIMATE_PARKED_RECONNECT_SECONDS = 60.0
# The odometer and air purification don't change while parked and untouched, so they wait this long. A trip ending and
# climate starting wake every stream, so they end the wait at once.
QUIET_PARKED_RECONNECT_SECONDS = 900.0
# A door or lock change keeps every stream live for this long: someone is at the car.
LOOKOUT_LIVELY_SECONDS = 180.0
# While parked, how long each stream waits before reconnecting; PARKED_RECONNECT_SECONDS if not listed.
PARKED_WAITS = {
    "battery": BATTERY_PARKED_RECONNECT_SECONDS,
    "parking_climatization": CLIMATE_PARKED_RECONNECT_SECONDS,
    "odometer": QUIET_PARKED_RECONNECT_SECONDS,
    "pre_cleaning": QUIET_PARKED_RECONNECT_SECONDS,
}
# The streams charging alone keeps live; the rest keep their parked waits. A battery update arrives every few seconds
# to minutes while charging, and waking every stream for each one reconnected them all every 2 minutes (19 Dec 2026).
# The charging error stream has its own rule (VolvoCoordinator._errors_matter).
CHARGING_STREAMS = frozenset({"battery", "parking_climatization"})
# Streams that don't change while the car is driven (Home Assistant history 26-29 Nov 2026: the odometer, cabin air
# quality and parking climate changed only at the start or end of a trip, on an XC40 and a Polestar 2). While
# driving they wait instead of reconnecting every 2 minutes, and reconnect as soon as the trip ends; the first
# reading of the new connection is the current state. The 30 minute poll safety net still covers a long drive.
DRIVING_PAUSED_STREAMS = frozenset({"odometer", "parking_climatization", "pre_cleaning"})
DRIVING_RECHECK_SECONDS = 15.0  # a timer, not a request

# A stream connection that has delivered nothing for this many idle poll intervals is restarted after the next good
# poll (the gateway may be keeping it open with blank keep-alive lines).
STALE_POLL_INTERVALS = 3

# Snapshot key -> service path. Same calls as the one-off readers in volvo_api.py.
STREAMS: dict[str, str] = {
    "battery": "/services.vehiclestates.battery.BatteryService/GetBattery",
    "odometer": "/services.vehiclestates.odometer.OdometerService/GetOdometer",
    "exterior": "/services.vehiclestates.exterior.ExteriorService/GetExterior",
    "availability": "/services.vehiclestates.availability.AvailabilityService/GetAvailability",
    "parking_climatization": (
        "/services.vehiclestates.parkingclimatization.ParkingClimatizationService/GetParkingClimatization"
    ),
    "pre_cleaning": "/services.vehiclestates.precleaning.PreCleaningService/GetPreCleaning",
}
# Snapshot key -> VolvoClient method that yields parsed messages. Empty: the parked location was streamed in
# 0.5.8-0.5.12 (VolvoClient.stream_parked_locations), but it pushed twice in a day of driving and parking while
# each reconnect was a request (200-700 a day). It is polled instead: every poll while in use and for 5 minutes
# after a trip, every 15 minutes while parked.
GRPC_STREAMS: dict[str, str] = {}


class StreamPolicy:
    """Decides what to do after a stream connection ends."""

    def __init__(self) -> None:
        # proven: the connection behaves like a stream (a second line, or open for PROVEN_AFTER_SECONDS).
        # pushed: Volvo has actually pushed an update on it (a second line). Only this lets the poll rely on it.
        self.proven = False
        self.pushed = False
        self.snapshot_only = False
        self._backoff = BACKOFF_START
        # For diagnostics: whether a connection is open, how many lines arrived, and when the newest did.
        self.connected = False
        self.connections = 0
        self.updates = 0
        self.pushed_updates = 0  # lines after the first of a connection: updates Volvo pushed, not the opening state
        self.last_update: float | None = None  # epoch seconds
        self.last_connection_seconds: float | None = None  # how long the last connection stayed open
        self.last_end_healthy = False  # the last connection ended normally (Volvo closed a working stream)

    def connection_opened(self) -> None:
        self.connected = True
        self.connections += 1

    def line_received(self, line_in_connection: int, now: float) -> None:
        """A line arrived. The first of each connection is the current state; a second one is a pushed update,
        which proves the stream right away rather than only when the connection ends (which may be never)."""
        self.updates += 1
        self.last_update = now
        if line_in_connection >= 2:
            self.pushed_updates += 1
            self.proven = True
            self.pushed = True

    def summary(self) -> dict:
        return {
            "proven": self.proven,
            "pushes_updates": self.pushed,
            "snapshot_only": self.snapshot_only,
            "connected": self.connected,
            "connections": self.connections,
            "lines_received": self.updates,
            "pushed_updates": self.pushed_updates,
            "last_connection_s": (
                round(self.last_connection_seconds) if self.last_connection_seconds is not None else None
            ),
            "last_line_at": (
                datetime.fromtimestamp(self.last_update, tz=timezone.utc).isoformat() if self.last_update else None
            ),
        }

    def connection_ended(self, lines: int, seconds: float) -> float | None:
        """Seconds to wait before reconnecting, or None to stop (this stream is a snapshot only)."""
        self.connected = False
        self.last_connection_seconds = seconds
        self.last_end_healthy = lines >= 2 or seconds >= PROVEN_AFTER_SECONDS
        if self.last_end_healthy:
            self.proven = True
            self._backoff = BACKOFF_START  # a healthy session: start the backoff over, and don't count this end
            return BACKOFF_START
        if not self.proven and lines <= 1 and seconds < SNAPSHOT_ONLY_BELOW_SECONDS:
            self.snapshot_only = True
            return None
        delay = self._backoff
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)
        return delay

    def silent_connection_ended(self, seconds: float) -> None:
        """For the charging error stream, which says nothing while all is well: only keeps the counts. Its listener
        decides when to reconnect, and a short, empty connection doesn't make it a one-off snapshot."""
        self.connected = False
        self.last_connection_seconds = seconds
        if seconds >= PROVEN_AFTER_SECONDS:
            self.proven = True

    def connection_went_quiet(self, lines: int, seconds: float) -> float:
        """The connection timed out after a long silence. For a stream that has delivered, that is a normal end
        (nothing changed on a parked car), so reconnect at once; otherwise it counts as a failure."""
        self.connected = False
        self.last_connection_seconds = seconds
        if lines >= 1 and (self.proven or seconds >= PROVEN_AFTER_SECONDS):
            self.proven = True
            self._backoff = BACKOFF_START
            return 0.0
        return self.connection_failed()

    def connection_failed(self) -> float:
        """Seconds to wait after an error (a refused or broken connection)."""
        self.connected = False
        delay = self._backoff
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)
        return delay
