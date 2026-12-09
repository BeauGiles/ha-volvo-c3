"""Climate timer settings: the temperature, heating and battery preconditioning every parking climate timer uses.

EXPERIMENTAL: written from Polestar C3, which reads and sets these through the same C3 ParkingClimateTimerService
(GetTimerSettings, SetTimerSettings), and the Volvo app 7.7.0, which has both calls. Only cars whose record has
``supportsParkingClimatizationTimerSettings`` get them; the XC40 says false, so none of this has been run against a
real Volvo. Pure Python (no Home Assistant imports) so it can be tested on its own.

TimerSettings: 1 seat_heating_intensity {1 front left, 2 front right, 3 rear left, 4 rear right},
2 steering_wheel_heating_intensity, 3 requested_compartment_temperature_celsius (float),
4 is_compartment_temperature_requested, 5 battery_preconditioning. GetTimerSettings answers {1 timer_settings,
2 pending_timer_settings, 3 updated_at}; a pending change is what the app shows until the car takes it.
"""

from __future__ import annotations

import struct
from typing import Any

FLAG = "supportsParkingClimatizationTimerSettings"

# Intensity: I_UNDEFINED 0, I_OFF 1, I_LEVEL1 2, I_LEVEL2 3, I_LEVEL3 4.
HEATING = {"off": 1, "level1": 2, "level2": 3, "level3": 4}
# BatteryPreconditioning: BP_UNDEFINED 0, BP_OFF 1, BP_WHEN_PLUGGED 2, BP_ON 3.
PRECONDITIONING = {"off": 1, "when_plugged": 2, "on": 3}

# name: (gateway JSON key inside seatHeatingIntensity, proto field)
SEATS = {
    "front_left_seat": ("frontRowLeftSeat", 1),
    "front_right_seat": ("frontRowRightSeat", 2),
    "rear_left_seat": ("rearRowLeftSeat", 3),
    "rear_right_seat": ("rearRowRightSeat", 4),
}
FIELDS = (*SEATS, "steering_wheel", "temperature", "temperature_requested", "battery_preconditioning")


def _enum(value: Any, names: dict[str, int]) -> str | None:
    """An enum the gateway sends as a name (``I_LEVEL2``, ``BP_WHEN_PLUGGED``) or a number; None when undefined."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return next((k for k, v in names.items() if v == value), None)
    if isinstance(value, str):
        tail = value.upper()
        for name in sorted(names, key=len, reverse=True):  # longest first
            if tail.endswith(name.upper()):
                return name
    return None


def parse(reply: dict[str, Any] | None) -> dict[str, Any] | None:
    """{front_left_seat .. steering_wheel, temperature, temperature_requested, battery_preconditioning}, or None.

    Heating levels are ``off``/``level1``..``level3`` and preconditioning ``off``/``when_plugged``/``on``, None when
    the car leaves one undefined. Prefers the pending settings, as the app does.
    """
    if not isinstance(reply, dict):
        return None
    settings = reply.get("pendingTimerSettings") or reply.get("timerSettings")
    if not isinstance(settings, dict):
        return None
    seats = settings.get("seatHeatingIntensity") or {}
    out: dict[str, Any] = {name: _enum(seats.get(key), HEATING) for name, (key, _f) in SEATS.items()}
    out["steering_wheel"] = _enum(settings.get("steeringWheelHeatingIntensity"), HEATING)
    temp = settings.get("requestedCompartmentTemperatureCelsius")
    out["temperature"] = float(temp) if isinstance(temp, (int, float)) and not isinstance(temp, bool) else None
    out["temperature_requested"] = settings.get("isCompartmentTemperatureRequested") is True
    out["battery_preconditioning"] = _enum(settings.get("batteryPreconditioning"), PRECONDITIONING)
    return out


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        out.append(b | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number: int, wire: int) -> bytes:
    return _varint(number << 3 | wire)


def encode(settings: dict[str, Any]) -> bytes:
    """A TimerSettings message with every field, as Polestar C3 sends it (the server keeps a missing field)."""
    seats = b"".join(
        _field(proto, 0) + _varint(HEATING.get(settings.get(name), 0)) for name, (_k, proto) in SEATS.items()
    )
    out = _field(1, 2) + _varint(len(seats)) + seats
    out += _field(2, 0) + _varint(HEATING.get(settings.get("steering_wheel"), 0))
    out += _field(3, 5) + struct.pack("<f", float(settings.get("temperature") or 0.0))
    out += _field(4, 0) + _varint(1 if settings.get("temperature_requested") else 0)
    out += _field(5, 0) + _varint(PRECONDITIONING.get(settings.get("battery_preconditioning"), 0))
    return out


def updated(current: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The current settings with one or more changed. Setting a temperature also asks for it, as the app does."""
    out = {name: current.get(name) for name in FIELDS} | changes
    if changes.get("temperature") is not None:
        out["temperature_requested"] = True
    return out
