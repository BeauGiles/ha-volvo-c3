"""Parking climate settings: temperature and seat or steering wheel heating, for cars that support them.

EXPERIMENTAL: written from the C3 ``ClimatizationStart`` message that Polestar uses (the same service on the same
backend) and the capability flags in Volvo's car record. The XC40 and EX40 do not offer these settings, so none of this
has been run against a real car that does. Pure Python (no Home Assistant imports) so it can be tested on its own.
"""

from __future__ import annotations

import struct
from datetime import UTC, datetime
from typing import Any

# The car's own flag for each setting, and the field that says how many levels it has (when it says).
TEMPERATURE_FLAG = "supportsParkingClimatizationCompartmentTemperatureSettings"
SEATS = {
    # name: (flag, levels key, request field)
    "front_right_seat": ("supportsParkingClimatizationFrontSeatsSettings", "parkingClimatizationFrontSeatsSettingLevels", 4),
    "front_left_seat": ("supportsParkingClimatizationFrontSeatsSettings", "parkingClimatizationFrontSeatsSettingLevels", 5),
    "rear_right_seat": ("supportsParkingClimatizationRearSeatsSettings", "parkingClimatizationRearSeatsSettingLevels", 6),
    "rear_left_seat": ("supportsParkingClimatizationRearSeatsSettings", "parkingClimatizationRearSeatsSettingLevels", 7),
    "steering_wheel": ("supportsParkingClimatizationSteeringWheelSettings", "parkingClimatizationSteeringWheelSettingLevels", 8),
}
# C3 HeatingIntensity: OFF = 1, LEVEL1 = 2, LEVEL2 = 3, LEVEL3 = 4
_INTENSITY = {"off": 1, "level1": 2, "level2": 3, "level3": 4}
DEFAULT_TEMPERATURE = 21.0
DEFAULT_LIMITS = (16.0, 28.0)


def supported(car: dict[str, Any] | None, flag: str) -> bool:
    """True only when the car's record says so (the XC40 says false; a missing flag means no)."""
    return (car or {}).get(flag) is True


def seat_options(car: dict[str, Any] | None, levels_key: str) -> list[str]:
    """``off`` plus one option per level (the record's level count when it is a number, else three)."""
    value = (car or {}).get(levels_key)
    count = value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 3 else 3
    return ["off"] + [f"level{n}" for n in range(1, count + 1)]


def temperature_limits(car: dict[str, Any] | None) -> tuple[float, float]:
    low = (car or {}).get("parkingClimatizationCompartmentTemperatureMinLimit")
    high = (car or {}).get("parkingClimatizationCompartmentTemperatureMaxLimit")
    if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low < high:
        return float(low), float(high)
    return DEFAULT_LIMITS


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        out.append(b | (0x80 if value else 0))
        if not value:
            return bytes(out)


def start_message(vin: str, temperature: float | None = None, seats: dict[str, str] | None = None) -> bytes:
    """ClimatizationStartRequest: {1 = request {1 = vin}, 2 = start, 3 = temperature (float32), 4..8 = heating levels}."""
    inner = _varint(1 << 3 | 2) + _varint(len(vin)) + vin.encode("ascii")
    out = _varint(1 << 3 | 2) + _varint(len(inner)) + inner + _varint(2 << 3) + _varint(1)
    if temperature is not None:
        out += _varint(3 << 3 | 5) + struct.pack("<f", float(temperature))
    for name, level in sorted(((n, lv) for n, lv in (seats or {}).items() if n in SEATS), key=lambda item: SEATS[item[0]][2]):
        if level in _INTENSITY:
            out += _varint(SEATS[name][2] << 3) + _varint(_INTENSITY[level])
    return out


def running_temperature(snap: dict[str, Any] | None) -> float | None:
    """The cabin temperature a running climate is aiming for, as the car reports it; None when it is not running.

    The XC40 sends ``requestedCompartmentTemperatureCelsius`` only while the climate runs (22 in its climate-on dump,
    29 Nov 2026). The Climate target temperature number shows it then.
    """
    pc = ((snap or {}).get("parking_climatization") or {}).get("parkingClimatization") or {}
    if pc.get("runningStatus") not in ("RUNNING_STATUS_ON", "RUNNING_STATUS_PENDING"):
        return None
    value = pc.get("requestedCompartmentTemperatureCelsius")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# A stop sent while the car has not yet begun a just-sent start is accepted, but the car can then start anyway: seen on
# a Polestar 2 on the same backend, 30 Nov 2026 (stop 7 s after start, the car went "start attempt" 3 s later and ran).
# Such a stop is sent again if the car reports the climate starting within EARLY_STOP_WATCH of it. That car ignored a stop
# while it was starting too (25 Dec 2026: stop 2 s after start and again at "start attempt", and it ran), so the stop is
# sent again once the climate runs.
CLIMATE_START_LAG = 60.0
EARLY_STOP_WATCH = 90.0
_NOT_RUNNING = ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED")


def _status(snap: dict[str, Any] | None) -> str | None:
    pc = ((snap or {}).get("parking_climatization") or {}).get("parkingClimatization") or {}
    return pc.get("runningStatus")


def starting_or_running(snap: dict[str, Any] | None) -> bool:
    """The car reports the climate starting (PENDING) or running."""
    status = _status(snap)
    return bool(status) and status not in _NOT_RUNNING


class EarlyStopWatch:
    """Remembers a climate stop sent before the car was running a just-sent start, to send it again if it runs."""

    def __init__(self) -> None:
        self.started_at: float | None = None
        self.stop_at: float | None = None
        self.seen_starting = False  # a stop was sent while the car reported it starting

    def started(self, now: float) -> None:
        self.started_at = now
        self.stop_at = None  # a new start overrides an earlier stop

    def stopped(self, now: float, snap: dict[str, Any] | None) -> None:
        """A stop was accepted. ``snap`` is the data as it was when the stop was sent."""
        started = self.started_at
        self.seen_starting = _status(snap) == "RUNNING_STATUS_PENDING"
        not_begun = started is not None and now - started < CLIMATE_START_LAG and not starting_or_running(snap)
        self.started_at = None
        self.stop_at = now if self.seen_starting or not_begun else None

    def should_resend(self, now: float, snap: dict[str, Any] | None) -> bool:
        """True when the car reports the climate starting soon after an early stop, and again when it reports it
        running (once each)."""
        at = self.stop_at
        if at is None:
            return False
        if now - at > EARLY_STOP_WATCH:
            self.stop_at = None
            return False
        if not starting_or_running(snap):
            if self.seen_starting and _status(snap) == "RUNNING_STATUS_OFF":
                self.stop_at = None  # the stop worked: a later start is someone else's
            return False
        if _status(snap) == "RUNNING_STATUS_PENDING":
            if self.seen_starting:
                return False
            self.seen_starting = True
        else:
            self.stop_at = None
        return True


# --- The climate's state, harmonised with Polestar C3 ---------------------------------------------------------------

_ACTIONS = ("cooling_fast", "cooling", "heating", "ventilation_only", "ventilation", "not_required", "neutral")
_ACTION_WORDS = {
    "cooling_fast": "cooling",
    "ventilation": "ventilating",
    "ventilation_only": "ventilating",
    "not_required": "ventilating",
    "neutral": "ventilating",
}


def climate_action(climatization: dict | None) -> str | None:
    """Heating, cooling or ventilating while the climate runs, from the parking climatisation record.

    Reads ``ventilation`` (``VENTILATION_COOLING`` on an XC40, Nov 2026; NEUTRAL is fans only, so ventilating), then
    ``heatOrCoolAction`` and the running-status variants (``RUNNING_STATUS_ON_HEATING`` ...). Returns None while the
    climate is off (the car keeps its last ventilation then) or when the car says nothing.
    """
    if not isinstance(climatization, dict):
        return None
    if not str(climatization.get("runningStatus") or "").startswith("RUNNING_STATUS_ON"):
        return None
    ventilation = climatization.get("ventilation")
    if isinstance(ventilation, str):
        # The gateway sends VENTILATION_COOLING / _HEATING ...; drop the prefix so it is not read as "ventilating".
        ventilation = ventilation.upper().removeprefix("VENTILATION_")
    for raw in (ventilation, climatization.get("heatOrCoolAction"), climatization.get("runningStatus")):
        if not isinstance(raw, str):
            continue
        text = raw.lower().replace("_", "")
        for action in _ACTIONS:
            if action.replace("_", "") in text:
                return _ACTION_WORDS.get(action, action)
    return None


# The Climate running status, request type and action sensors' states. "undefined" is the car not saying.
RUNNING_STATUS_OPTIONS = ("undefined", "idle", "start_attempt", "active")
REQUEST_TYPE_OPTIONS = ("undefined", "now_from_hmi", "now_from_remote", "timer", "keep_climate")
ACTION_OPTIONS = ("off", "heating", "cooling", "ventilating")
_RUNNING_STATUS = {"RUNNING_STATUS_ON": "active", "RUNNING_STATUS_PENDING": "start_attempt", "RUNNING_STATUS_OFF": "idle"}
START_REASONS = {
    "START_REASON_MANUALLY_FROM_CAR": "now_from_hmi",
    "START_REASON_REMOTE": "now_from_remote",
    "START_REASON_TIMER": "timer",
    "START_REASON_KEEP_CLIMATE": "keep_climate",
}
# ParkingClimatization ErrorType and WarningType, by name and by number (as the app's proto has them).
_ERRORS = ("fuel_low", "battery_low", "not_connected_to_power", "no_start_needed", "service_required",
           "temporarily_not_available", "persistent_error_detected", "reached_max_runtime")
_WARNINGS = ("battery_low", "run_time_nearing_limit")


def record(snap: dict[str, Any] | None) -> dict[str, Any] | None:
    """The car's parkingClimatization record, or None when Volvo has not sent one."""
    pc = ((snap or {}).get("parking_climatization") or {}).get("parkingClimatization")
    return pc if isinstance(pc, dict) and pc else None


def running_status(pc: dict[str, Any] | None) -> str | None:
    """``active``, ``start_attempt`` (Volvo's PENDING), ``idle`` (off) or ``undefined`` (the car didn't say)."""
    if pc is None:
        return None
    status = str(pc.get("runningStatus") or "")
    if status.startswith("RUNNING_STATUS_ON"):
        return "active"
    return _RUNNING_STATUS.get(status, "undefined")


def start_reason(pc: dict[str, Any] | None) -> str | None:
    """What started the running climate (car, app, timer, keep climate); ``undefined`` while it is off."""
    status = running_status(pc)
    if status is None:
        return None
    if status not in ("active", "start_attempt"):
        return "undefined"
    return START_REASONS.get(str(pc.get("startReason") or ""), "undefined")


def action_state(pc: dict[str, Any] | None) -> str | None:
    """The Climate action sensor: ``off``, or what the running climate is doing (None when the car didn't say)."""
    status = running_status(pc)
    if status is None:
        return None
    if status != "active":
        return "off"
    return climate_action(pc)


def _when(value: Any) -> str | None:
    seconds = value.get("seconds") if isinstance(value, dict) else value
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(seconds, UTC).isoformat() if seconds > 0 else None


def _names(values: Any, prefix: str, known: tuple[str, ...]) -> list[str]:
    """``["ERROR_TYPE_BATTERY_LOW"]`` (or the numbers) as ``["battery_low"]``, without UNSPECIFIED."""
    out: list[str] = []
    for value in values if isinstance(values, list) else ():
        if isinstance(value, int) and not isinstance(value, bool):
            name = known[value - 1] if 0 < value <= len(known) else (f"{prefix.lower()}{value}" if value else "")
        else:
            name = str(value or "").upper().removeprefix(prefix).lower()
        if name and name != "unspecified" and name not in out:
            out.append(name)
    return out


def attributes(pc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Attributes for the Climate switch.

    ``start_reason``, ``action``, ``target_temperature``, ``started_at`` and ``ends_at`` describe the running climate,
    so they are left out while it is off. ``errors`` and ``warnings`` stay while the car reports them: they say why it
    refused or stopped the climate.
    """
    if not pc:
        return None
    attrs: dict[str, Any] = {"runtime_left_minutes": pc.get("runtimeLeftMinutes")}
    reason = start_reason(pc)
    if reason and reason != "undefined":
        attrs["start_reason"] = reason
    running = running_status(pc) == "active"
    if running:
        if action := climate_action(pc):
            attrs["action"] = action
        target = pc.get("requestedCompartmentTemperatureCelsius")
        if isinstance(target, (int, float)) and not isinstance(target, bool):
            attrs["target_temperature"] = float(target)
    current = pc.get("currentCompartmentTemperatureCelsius")
    if isinstance(current, (int, float)) and not isinstance(current, bool):
        attrs["current_temperature"] = float(current)
    if running:
        for name, key in (("started_at", "startedAt"), ("ends_at", "endingAt")):
            if stamp := _when(pc.get(key)):
                attrs[name] = stamp
    if errors := _names(pc.get("errors"), "ERROR_TYPE_", _ERRORS):
        attrs["errors"] = errors
    if warnings := _names(pc.get("warnings"), "WARNING_TYPE_", _WARNINGS):
        attrs["warnings"] = warnings
    return attrs
