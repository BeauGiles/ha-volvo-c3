"""Manual fast-charging battery preconditioning (EXPERIMENTAL: no test car has it).

Battery field 29 of a raw GetBattery reply: {1 status, 2 unavailable_reason, 3 ending_at, 4 started_at}, from the
Volvo app's message definitions. Pure module: no Home Assistant imports.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .chronos import fields

FLAG = "supportsRemoteManualFastChargingBatteryPreconditioning"

STATUS = {1: "off", 2: "finished", 3: "on", 4: "temperature_optimal", 5: "unavailable"}
REASONS = {
    1: "status_fault", 2: "charging_in_progress", 3: "low_energy", 4: "preconditioning_planned",
    5: "preconditioning_in_progress",
}


def _message(data: bytes, number: int) -> bytes | None:
    return next((v for n, wire, v in fields(data) if n == number and wire == 2), None)


def _time(data: bytes | None) -> str | None:
    seconds = next((v for n, wire, v in fields(data or b"") if n == 1 and wire == 0), 0)
    return datetime.fromtimestamp(seconds, UTC).isoformat() if seconds else None


def from_reply(reply: bytes | None) -> dict[str, Any] | None:
    """The preconditioning state, {} when the battery doesn't send it, None without a battery."""
    battery = _message(reply or b"", 3)
    if battery is None:
        return None
    state = _message(battery, 29)
    if state is None:
        return {}
    values = {n: v for n, wire, v in fields(state) if wire == 0}
    return {
        "status": STATUS.get(values.get(1, 0)),
        "unavailable_reason": REASONS.get(values.get(2, 0)),
        "ending_at": _time(_message(state, 3)),
        "started_at": _time(_message(state, 4)),
    }
