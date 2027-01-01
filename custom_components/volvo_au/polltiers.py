"""Slow-poll tiers: readers whose data rarely changes are re-read on a longer cadence than the main poll.

Pure Python (no Home Assistant imports) so it can be tested on its own.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

# Seconds between real reads. The charge limits and schedules are changed in the Volvo app without any push to us, so they
# are re-read every 5 minutes (and straight after a change from Home Assistant). Anything not listed is
# read on every poll.
SLOW_TTLS: dict[str, float] = {
    "software_info": 3600.0,
    "ota_schedule": 3600.0,
    "weather": 900.0,
    # Outside air quality and pollen: the provider updates about hourly.
    "air_quality": 3600.0,
    # Slow-changing car state: every 15 minutes while parked, every poll while the car is awake (IN_USE_TTLS).
    "health": 900.0,
    "fuel": 900.0,
    # The last parked position only changes after a trip; the coordinator drops it from the cache when one ends and
    # re-reads it 1 and 3 minutes later. Not read more often in use: during a drive it is still the previous spot.
    "location": 1800.0,
    # Charge and timer settings only change when someone changes them (a command here re-reads its own at once):
    # every 30 minutes while parked, unplugged and quiet; every 5 while in use or plugged in (_SETTINGS_ACTIVE).
    "target_soc": 1800.0,
    "amp_limit": 1800.0,
    "global_charge_timer": 1800.0,
    "climate_timers": 1800.0,
    "climate_timer_settings": 1800.0,
    "engine_remote_start": 300.0,
    # Only cars that have it; every poll while in use (a session is 30 minutes).
    "manual_preconditioning": 300.0,
    # Saved in the app, rarely changed; "at a location" is asked every poll once there is one.
    "charge_locations": 900.0,
    # A privacy setting that almost never changes.
    "data_sharing": 86400.0,
    # Charge now overriding the charge timer: hourly while unplugged, every poll while plugged in (PLUGGED_IN_TTLS).
    "charge_now": 3600.0,
    # Car record field 92 (software install time) over raw gRPC; also re-read when an install completes.
    "software_installed": 21600.0,
    # The car's pictures: one request for all of them, once a day (they only change with a new paint or trim).
    "car_images": 86400.0,
}

SETTINGS = ("target_soc", "amp_limit", "global_charge_timer", "climate_timers", "climate_timer_settings")

_SETTINGS_ACTIVE = {name: 300.0 for name in SETTINGS}

# While someone is using the car (or the climate runs) these readers follow the main poll (0) or a shorter tier.
# Health (service and warning lights) every 5 minutes: on a 29 Nov drive reading it every poll was a quarter of
# the requests.
IN_USE_TTLS: dict[str, float] = {
    **_SETTINGS_ACTIVE,
    "weather": 300.0,
    "health": 300.0,
    "fuel": 0.0,
    "engine_remote_start": 0.0,
    "manual_preconditioning": 0.0,
}

# A section whose live stream has proven it pushes updates is polled only as a safety net, at most this often
# (a pushed update counts as a read).
STREAMED_POLL_SECONDS = 1800.0

# A section whose live stream delivered a line this recently isn't polled either, pushed updates or not: each
# connection opens with the car's current state, and parked streams reconnect about every 7 minutes.
STREAM_FRESH_SECONDS = 600.0

# While a charger is connected.
PLUGGED_IN_TTLS: dict[str, float] = {**_SETTINGS_ACTIVE, "charge_now": 0.0}

# A car that has said it is unreachable (power saving, no internet) for this long is polled at UNREACHABLE_FACTOR
# times the idle interval, capped at UNREACHABLE_MAX_SECONDS. Live streams still show it waking up.
UNREACHABLE_AFTER_SECONDS = 3600.0
UNREACHABLE_FACTOR = 3
UNREACHABLE_MAX_SECONDS = 1800.0

# "Too many requests" (HTTP 429 / gRPC RESOURCE_EXHAUSTED): pause polling for this long, doubling each time it
# happens again, up to the maximum. A Retry-After header from Volvo wins when it is longer.
RATE_LIMIT_START_SECONDS = 300.0
RATE_LIMIT_MAX_SECONDS = 3600.0


def call_name(path: str, vin: str = "") -> str:
    """The name a request is counted under in diagnostics (api_calls).

    A gRPC path (/package.Service/Method) by its method; a REST path by its whole path without the VIN, so
    /air-quality/current-conditions/{vin} isn't counted as "{vin}" and /car-information/car as "car".
    """
    segments = [s for s in path.split("?", 1)[0].split("/") if s and s not in ("{vin}", vin)]
    if not segments:
        return path
    if "." in segments[0]:
        return segments[-1]
    return "/".join(segments)


class RateLimit:
    """Tracks a "too many requests" pause. Pure Python, clock injectable for tests."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.until = 0.0
        self._next = RATE_LIMIT_START_SECONDS
        self.hits = 0

    def hit(self, retry_after: float | None = None) -> float:
        """Volvo said slow down. Returns the pause in seconds."""
        now = self._clock()
        if now < self.until:
            return self.until - now  # already paused: don't double again for the same burst of replies
        pause = max(self._next, retry_after or 0.0)
        self.until = now + pause
        self._next = min(self._next * 2, RATE_LIMIT_MAX_SECONDS)
        self.hits += 1
        return pause

    def remaining(self) -> float:
        return max(0.0, self.until - self._clock())

    def success(self) -> None:
        """A normal poll went through: the next limit starts from the shortest pause again."""
        if self._clock() >= self.until:
            self._next = RATE_LIMIT_START_SECONDS

# After a command only what it changes is re-read, at these delays (seconds), stopping as soon as it changes.
# When every section involved has a live stream that has proven it pushes, the
# stream does the work and these are only a fallback.
POST_COMMAND_DELAYS: tuple[int, ...] = (3, 5, 10, 15, 30, 60)
STREAMED_POST_COMMAND_DELAYS: tuple[int, ...] = (10, 60)

# Client method -> the snapshot sections it changes. An empty tuple changes nothing we can read (horn,
# flash); a method that isn't listed gets a full refresh at the delays above.
_EXTERIOR = ("exterior",)
COMMAND_SECTIONS: dict[str, tuple[str, ...]] = {
    "lock": _EXTERIOR,
    "unlock": _EXTERIOR,
    "unlock_tailgate": _EXTERIOR,
    "reduced_alarm": _EXTERIOR,
    "window_control": _EXTERIOR,
    "sunroof_control": _EXTERIOR,
    "tailgate_control": _EXTERIOR,
    "flash": (),
    "honk": (),
    "honk_and_flash": (),
    "engine_remote_start": ("engine_remote_start", "availability"),
    "engine_remote_stop": ("engine_remote_start", "availability"),
    "charge_start": ("battery", "charge_now"),
    "charge_stop": ("battery", "charge_now"),
    "set_amp_limit": ("amp_limit",),
    "manual_preconditioning_start": ("manual_preconditioning",),
    "manual_preconditioning_stop": ("manual_preconditioning",),
    "create_charge_location": ("charge_locations",),
    "update_charge_location": ("charge_locations",),
    "delete_charge_location": ("charge_locations",),
    "set_target_soc": ("target_soc",),
    "set_global_charge_timer": ("global_charge_timer",),
    "climatization_start": ("parking_climatization",),
    "climatization_stop": ("parking_climatization",),
    "precleaning_start": ("pre_cleaning",),
    "precleaning_stop": ("pre_cleaning",),
    "set_climate_timer": ("climate_timers",),
    "delete_climate_timer": ("climate_timers",),
    "set_climate_timer_settings": ("climate_timer_settings",),
}

# For POST_TRIP_SECONDS after a trip the car counts as active, whether or not it is locked;
# the doors and locks stream shows the lock. The parked location is re-read at these delays (seconds) after the
# trip ends, since Volvo may only update it a little after parking. 0.5.13 and earlier re-read the exterior every
# 10 s instead and ended the window when the car locked, which could leave the new parked spot 15 minutes late.
POST_TRIP_SECONDS = 300
POST_TRIP_LOCATION_READS: tuple[int, ...] = (60, 180)


# Volvo gives every message a new random ``id`` and a timestamp, so these differ with nothing about the car changed.
_MESSAGE_KEYS = frozenset({"id", "vin", "timestamp"})


def _without_message_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: _without_message_keys(v)
            for k, v in value.items()
            if k not in _MESSAGE_KEYS and not k.endswith("Timestamp")
        }
    if isinstance(value, list):
        return [_without_message_keys(v) for v in value]
    return value


def sections_changed(before: dict[str, Any], data: dict[str, Any] | None) -> bool:
    """True when any section differs from what it was when the command was sent (the car has reported back).

    A new message id or timestamp alone doesn't count: with them the first read always looked like a change, and the
    later ones were never made.
    """
    data = data or {}
    return any(_without_message_keys(data.get(name)) != _without_message_keys(value) for name, value in before.items())


def merge_sections(data: dict[str, Any] | None, fresh: dict[str, Any]) -> dict[str, Any]:
    """A targeted read merged into the snapshot. A section that failed keeps its previous value."""
    data = dict(data or {})
    for name, value in fresh.items():
        failed = isinstance(value, dict) and "_error" in value
        if failed and data.get(name) and "_error" not in data[name]:
            continue
        data[name] = value
    return data


# Readers whose cache must be dropped when we change the value ourselves.
INVALIDATED_BY: dict[str, tuple[str, ...]] = {
    "set_target_soc": ("target_soc",),
    "set_amp_limit": ("amp_limit",),
    "set_global_charge_timer": ("global_charge_timer",),
}


# A read counts as made at the start of the poll it belongs to, and a read made between polls (a command's
# follow-up read, the Refresh button, a pushed stream line) as made at the poll before it. So a tier stays on the
# poll grid: with 10 minute polls an hourly reader is read every 6th poll, not every 7th. Comparing the real read
# time instead let every reader slip one poll each time (6 December: hourly reads came every 70 minutes, 30 minute
# reads every 40). Home Assistant can start a poll up to a second short of the interval, hence the slack.
POLL_GRID_SLACK_SECONDS = 5.0


class PollGrid:
    """The start times of recent scheduled polls. Pure Python, no clock of its own."""

    def __init__(self, keep: int = 64) -> None:
        self._starts: list[float] = []
        self._keep = keep

    def poll_started(self, at: float) -> None:
        if not self._starts or at > self._starts[-1]:
            self._starts.append(at)
            del self._starts[: -self._keep]

    def snap(self, at: float) -> float:
        """The start of the latest poll at or before ``at``; ``at`` itself when there is none."""
        for start in reversed(self._starts):
            if start <= at:
                return start
        return at

    def fresh(self, read_at: float, ttl: float, now: float) -> bool:
        """A reader read at ``read_at`` isn't due yet at ``now``."""
        return now - self.snap(read_at) < ttl - POLL_GRID_SLACK_SECONDS


class SlowTiers:
    def __init__(
        self,
        ttls: dict[str, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
        in_use_ttls: dict[str, float] | None = None,
    ) -> None:
        self._ttls = SLOW_TTLS if ttls is None else ttls
        self._in_use_ttls = IN_USE_TTLS if in_use_ttls is None else in_use_ttls
        self._clock = clock
        self._store: dict[str, tuple[float, Any]] = {}
        self.grid = PollGrid()
        # Set by the coordinator from the latest data: the car is awake (IN_USE_TTLS), a charger is connected
        # (PLUGGED_IN_TTLS).
        self.in_use = False
        self.plugged_in = False
        # The Settings check interval option: how often SETTINGS are read while parked and unplugged.
        self.settings_seconds: float | None = None

    def ttl(self, name: str) -> float:
        if self.plugged_in and name in PLUGGED_IN_TTLS:
            return PLUGGED_IN_TTLS[name]
        if self.in_use and name in self._in_use_ttls:
            return self._in_use_ttls[name]
        if self.settings_seconds is not None and name in SETTINGS:
            return self.settings_seconds
        return self._ttls.get(name, 0.0)

    def is_slow(self, name: str) -> bool:
        return name in self._ttls

    def cached(self, name: str) -> tuple[bool, Any]:
        """(fresh, value). ``fresh`` is False when the reader is due, the value may still be a stale fallback."""
        entry = self._store.get(name)
        if entry is None:
            return False, None
        stored_at, value = entry
        return self.grid.fresh(stored_at, self.ttl(name), self._clock()), value

    def poll_started(self) -> None:
        """A scheduled poll is about to decide which readers are due."""
        self.grid.poll_started(self._clock())

    def has(self, name: str) -> bool:
        return name in self._store

    def put(self, name: str, value: Any) -> None:
        self._store[name] = (self._clock(), value)

    def invalidate(self, *names: str) -> None:
        for name in names:
            self._store.pop(name, None)

    def expire_all(self) -> None:
        """Make every slow reader due on the next poll (the Refresh button). Values stay as stale fallbacks."""
        self._store = {name: (float("-inf"), value) for name, (_, value) in self._store.items()}


# Usage modes in which someone is using the car. Not INACTIVE: a Polestar 2 and an XC40 report it while charging
# and for about 10 minutes after parking (28-29 Nov 2026 dumps), so counting it polled every minute all night on
# the charger.
AWAKE_MODES = frozenset(
    f"USAGE_MODE_{m}" for m in ("CONVENIENCE", "ACTIVE", "DRIVING", "ENGINE_ON", "ENGINE_OFF")
)


def _usage_mode(snap: dict[str, Any]) -> str:
    avail = ((snap.get("availability") or {}).get("availability") or {}) if isinstance(snap, dict) else {}
    um = avail.get("usageMode")
    return um if isinstance(um, str) else ""


def _running(section: dict[str, Any] | None, key: str) -> bool:
    rs = ((section or {}).get(key) or {}).get("runningStatus", "")
    return bool(rs) and rs not in ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED")


_CHARGING = ("CHARGING_STATUS_CHARGING", "CHARGING_STATUS_SMART_CHARGING")


def car_awake(snap: dict[str, Any]) -> bool:
    """Someone is using the car (by usage mode), or the climate or air purification runs."""
    try:
        return (
            _usage_mode(snap) in AWAKE_MODES
            or _running(snap.get("parking_climatization"), "parkingClimatization")
            or _running(snap.get("pre_cleaning"), "preCleaning")
        )
    except Exception:  # noqa: BLE001
        return False


def active_reason(snap: dict[str, Any], *, charging_counts: bool = True) -> str | None:
    """Why the car counts as active (see is_active), or None when it doesn't. Shown in diagnostics."""
    try:
        batt = (snap.get("battery") or {}).get("battery") or {}
        if charging_counts and batt.get("chargingStatus") in _CHARGING:
            return "charging"

        ext = (snap.get("exterior") or {}).get("exterior") or {}
        for key, v in ext.items():
            # Something open doesn't count: it can stay open for hours with nobody at the car (21 Dec 2026: a window, 2
            # hours, at twice the reconnects). Opening or closing it keeps the streams quick for 5 minutes instead
            # (LOOKOUT_STREAMS in coordinator.py).
            if not isinstance(v, str):
                continue
            # Alarm status enum ends with _TRIGGERED (exterior field 15, CarAlarmStatus).
            if v.endswith("_TRIGGERED"):
                return f"alarm: {key}"

        um = _usage_mode(snap)
        if um in AWAKE_MODES:
            return f"usage mode {um.removeprefix('USAGE_MODE_').lower()}"
        if _running(snap.get("parking_climatization"), "parkingClimatization"):
            return "climate running"
        if _running(snap.get("pre_cleaning"), "preCleaning"):
            return "air purification running"
    except Exception:  # noqa: BLE001
        pass
    return None


def is_active(snap: dict[str, Any], *, charging_counts: bool = True) -> bool:
    """Heuristic: is something happening that needs the faster poll?

    Charging, the alarm, the climate or air purification running, or the car
    being used. A car that is merely plugged in (not charging), unlocked, INACTIVE, or left with a
    door, window, bonnet or boot open is **not** active: it can sit like that all night, and nothing changes quickly (a live stream still reports any change).
    ``charging_counts=False`` when a proven battery stream already pushes the charge level.
    """
    return active_reason(snap, charging_counts=charging_counts) is not None


def plugged_in(snap: dict[str, Any]) -> bool:
    """A charger is connected (or the car is charging)."""
    batt = ((snap.get("battery") or {}).get("battery") or {}) if isinstance(snap, dict) else {}
    return (
        batt.get("chargerConnectionStatus") == "CHARGER_CONNECTION_STATUS_CONNECTED"
        or batt.get("chargingStatus") in _CHARGING
    )


def unreachable(snap: dict[str, Any]) -> bool:
    """The car says it cannot be reached (power saving, no internet, service mode), not just that it is in use."""
    avail = ((snap.get("availability") or {}).get("availability") or {}) if isinstance(snap, dict) else {}
    if avail.get("availabilityStatus") != "AVAILABILITY_STATUS_UNAVAILABLE":
        return False
    return avail.get("unavailableReason") != "UNAVAILABLE_REASON_CAR_IN_USE"


# Usage modes that mean a trip is under way. An XC40 goes DRIVING -> INACTIVE as soon as it is parked and only
# reaches ABANDONED some 7-10 minutes later (28 Nov 2026 dumps), so the trip ends when the car leaves these.
_TRIP_MODES = ("USAGE_MODE_DRIVING", "USAGE_MODE_ENGINE_ON")


def odometer_metres(snap: dict[str, Any]) -> int | None:
    reading = ((snap.get("odometer") or {}).get("odometer") or {}) if isinstance(snap, dict) else {}
    try:
        return int(reading["odometerMeters"])
    except (KeyError, TypeError, ValueError):
        return None


def on_a_trip(snap: dict[str, Any]) -> bool | None:
    """True while the car is being driven, False once it isn't, None when there is no usable usage mode.

    None (no availability reading, or UNSPECIFIED / UNKNOWN) must not be taken as the end of a trip.
    """
    avail = ((snap.get("availability") or {}).get("availability") or {}) if isinstance(snap, dict) else {}
    um = avail.get("usageMode")
    if not isinstance(um, str) or not um.startswith("USAGE_MODE_") or um.endswith(("_UNSPECIFIED", "_UNKNOWN")):
        return None
    return um in _TRIP_MODES


# Saved poll intervals equal to the defaults before 0.5.14 (300/60) are moved to the new ones once. The options form
# saves every field on Submit, so an untouched form would otherwise keep the old defaults for good. A marker stops
# the move from undoing a later deliberate choice of 300/60 (the options flow keeps it).
OLD_DEFAULT_INTERVALS = (300, 60)
INTERVALS_MIGRATED = "intervals_0_5_14"


def migrated_interval_options(options: dict[str, Any], idle: int, active: int) -> dict[str, Any] | None:
    """The options with the old default intervals replaced and the marker set, or None when already done."""
    if options.get(INTERVALS_MIGRATED):
        return None
    options = dict(options)
    if (options.get("idle_interval"), options.get("active_interval")) == OLD_DEFAULT_INTERVALS:
        options["idle_interval"], options["active_interval"] = idle, active
    options[INTERVALS_MIGRATED] = True
    return options
