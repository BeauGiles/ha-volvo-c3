"""Slow-poll tiers: readers whose data rarely changes are re-read on a longer cadence than the main poll.

Pure Python (no Home Assistant imports) so it can be tested on its own.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

# Seconds between real reads. The charge limits and schedule are changed in the Volvo app without any push to us, so they are
# re-read on nearly every poll. Anything not listed is read on every poll.
SLOW_TTLS: dict[str, float] = {
    "software_info": 3600.0,
    "ota_schedule": 3600.0,
    "weather": 900.0,
    "target_soc": 120.0,
    "amp_limit": 120.0,
    "global_charge_timer": 120.0,
    "climate_timers": 120.0,
    "engine_remote_start": 120.0,
    # Saved in the app, rarely changed; "at a location" is asked every poll once there is one.
    "charge_locations": 900.0,
    "data_sharing": 3600.0,
    # Car record field 92 (software install time) over raw gRPC; also re-read when an install completes.
    "software_installed": 21600.0,
}

# After a command only what it changes is re-read, at these delays (seconds), stopping as soon as it changes
# (ported from Polestar C3). When every section involved has a live stream that has proven it pushes, the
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
    "set_target_soc": ("target_soc",),
    "set_global_charge_timer": ("global_charge_timer",),
    "climatization_start": ("parking_climatization",),
    "climatization_stop": ("parking_climatization",),
    "precleaning_start": ("pre_cleaning",),
    "precleaning_stop": ("pre_cleaning",),
    "set_climate_timer": ("climate_timers",),
    "delete_climate_timer": ("climate_timers",),
}

# After a trip, only the exterior is re-read (every POST_TRIP_LOCK_EVERY seconds, for up to POST_TRIP_SECONDS)
# until the car is centrally locked. Before 30 Nov 2026 this was a full 5 s poll for the whole 5 minutes.
POST_TRIP_SECONDS = 300
POST_TRIP_LOCK_EVERY = 10


def sections_changed(before: dict[str, Any], data: dict[str, Any] | None) -> bool:
    """True when any section differs from what it was when the command was sent (the car has reported back)."""
    data = data or {}
    return any(data.get(name) != value for name, value in before.items())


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


class SlowTiers:
    def __init__(self, ttls: dict[str, float] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttls = SLOW_TTLS if ttls is None else ttls
        self._clock = clock
        self._store: dict[str, tuple[float, Any]] = {}

    def is_slow(self, name: str) -> bool:
        return name in self._ttls

    def cached(self, name: str) -> tuple[bool, Any]:
        """(fresh, value). ``fresh`` is False when the reader is due, the value may still be a stale fallback."""
        entry = self._store.get(name)
        if entry is None:
            return False, None
        stored_at, value = entry
        return self._clock() - stored_at < self._ttls.get(name, 0.0), value

    def has(self, name: str) -> bool:
        return name in self._store

    def put(self, name: str, value: Any) -> None:
        self._store[name] = (self._clock(), value)

    def invalidate(self, *names: str) -> None:
        for name in names:
            self._store.pop(name, None)


def is_active(snap: dict[str, Any]) -> bool:
    """Heuristic: is something happening that needs the faster poll?

    Charging, a door, window or lock open, the alarm, the climate or air purification running, or the car
    being used. A car that is merely plugged in (not charging) is **not** active: it can sit on a charger all
    night, and nothing changes quickly.
    """
    try:
        batt = (snap.get("battery") or {}).get("battery") or {}
        if batt.get("chargingStatus", "").startswith("CHARGING_STATUS_CHARGING"):
            return True

        ext = (snap.get("exterior") or {}).get("exterior") or {}
        for v in ext.values():
            if not isinstance(v, str):
                continue
            # Door/hood/tailgate/window/lock status enums end with _OPEN / _UNLOCKED
            if v.endswith("_OPEN") or v.endswith("_UNLOCKED") or v.endswith("_AJAR"):
                return True
            # Alarm status enum ends with _TRIGGERED (AlarmStatus.ALARM_STATUS_TRIGGERED).
            # Scanned by suffix like the rest of this loop since the exact flat
            # JSON key it's exposed under (binary_sensor.py's _alarm() guesses
            # "alarmStatus") isn't confirmed yet against a live payload.
            if v.endswith("_TRIGGERED"):
                return True

        pc = (snap.get("parking_climatization") or {}).get("parkingClimatization") or {}
        rs = pc.get("runningStatus", "")
        if rs and rs not in ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED"):
            return True

        pre = (snap.get("pre_cleaning") or {}).get("preCleaning") or {}
        rs2 = pre.get("runningStatus", "")
        if rs2 and rs2 not in ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED"):
            return True

        avail = (snap.get("availability") or {}).get("availability") or {}
        um = avail.get("usageMode", "")
        if um and um not in (
            "USAGE_MODE_ABANDONED",
            "USAGE_MODE_UNSPECIFIED",
            "USAGE_MODE_UNKNOWN",
        ):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


# Usage modes that mean a trip is under way. An XC40 goes DRIVING -> INACTIVE as soon as it is parked and only
# reaches ABANDONED some 7-10 minutes later (28 Nov 2026 dumps), so the trip ends when the car leaves these.
_TRIP_MODES = ("USAGE_MODE_DRIVING", "USAGE_MODE_ENGINE_ON")


def on_a_trip(snap: dict[str, Any]) -> bool | None:
    """True while the car is being driven, False once it isn't, None when there is no usable usage mode.

    None (no availability reading, or UNSPECIFIED / UNKNOWN) must not be taken as the end of a trip.
    """
    avail = ((snap.get("availability") or {}).get("availability") or {}) if isinstance(snap, dict) else {}
    um = avail.get("usageMode")
    if not isinstance(um, str) or not um.startswith("USAGE_MODE_") or um.endswith(("_UNSPECIFIED", "_UNKNOWN")):
        return None
    return um in _TRIP_MODES
