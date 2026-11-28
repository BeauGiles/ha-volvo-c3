"""Engine remote start (petrol, diesel and plug-in hybrid cars): status, refusal reason and run time.

``EngineRemoteStartService/GetEngineRemoteStart`` answers ``{"engineRemoteStart": {"timestamp", "runningStatus",
"error", "startedAt", "endingAt"}}`` (the XC40 sends it too, always OFF). Start and stop are
``InvocationService/EngineStart`` with ``{1 request, 2 start, 3 runtime_minutes}``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

STATUS_OPTIONS = ("off", "starting", "running", "stopping")
ERROR_OPTIONS = (
    "none", "exceeded_max_attempt", "car_unlocked", "key_in_car", "door_open", "hood_open", "incorrect_gear",
    "person_in_car", "pedal_pressed", "low_fuel", "low_battery", "low_battery_and_fuel", "charger_plugged",
    "engine_coolant_fault", "battery_coolant_fault", "service_required", "other",
)
DEFAULT_RUNTIME = 15
MAX_RUNTIME = 15


def _record(snap: dict[str, Any]) -> dict[str, Any] | None:
    reply = (snap or {}).get("engine_remote_start")
    record = reply.get("engineRemoteStart") if isinstance(reply, dict) else None
    return record if isinstance(record, dict) else None


def status(snap: dict[str, Any]) -> str | None:
    """``off``, ``starting``, ``running`` or ``stopping``; None when the car sent nothing we know."""
    record = _record(snap)
    raw = record.get("runningStatus") if record else None
    if not isinstance(raw, str):
        return None
    key = raw.removeprefix("RUNNING_STATUS_").lower()
    return key if key in STATUS_OPTIONS else None


def error(snap: dict[str, Any]) -> str | None:
    """Why the last start was refused, ``none`` when it was not."""
    record = _record(snap)
    if record is None:
        return None
    raw = record.get("error")
    if raw in (None, "", "ERROR_TYPE_UNSPECIFIED", 0):
        return "none"
    key = str(raw).removeprefix("ERROR_TYPE_").lower()
    return key if key in ERROR_OPTIONS else "other"


def _when(value: Any) -> str | None:
    seconds = value.get("seconds") if isinstance(value, dict) else value
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(seconds, UTC).isoformat() if seconds > 0 else None


def attributes(snap: dict[str, Any]) -> dict[str, Any]:
    """Start and planned end of the current run, and when the car last reported."""
    record = _record(snap) or {}
    out = {name: _when(record.get(key)) for name, key in
           (("started_at", "startedAt"), ("ending_at", "endingAt"), ("updated_at", "timestamp"))}
    return {name: value for name, value in out.items() if value}


def runtime_limits(car: dict[str, Any] | None) -> tuple[int, int]:
    """(default, maximum) run time in minutes from the car record (8 and 15 on the XC40)."""
    car = car or {}

    def _int(key: str, fallback: int) -> int:
        value = car.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else fallback

    maximum = _int("engineRemoteStartMaxRuntimeMinutes", MAX_RUNTIME)
    return min(_int("engineRemoteStartDefaultRuntimeMinutes", DEFAULT_RUNTIME), maximum), maximum
