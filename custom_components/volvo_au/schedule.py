"""Volvo C3 charge schedule helpers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)


def charge_timer(snap: dict[str, Any]) -> dict[str, Any] | None:
    """The charging schedule as the app shows it: a change the car hasn't confirmed yet, else the car's own.

    A change waits in ``pendingGlobalChargeTimer`` (sync status SYNCING) until the car wakes and takes it, which took
    3.5 minutes on a parked XC40 (6 December). Reading only ``globalChargeTimer`` showed the old time meanwhile, and
    changing the other end of the window then sent the old time back.
    """
    reply = snap.get("global_charge_timer") or {}
    return reply.get("pendingGlobalChargeTimer") or reply.get("globalChargeTimer") or None


NOT_READ = (
    "The charging schedule hasn't been read from the car yet. Nothing was sent. Try again shortly, or give both "
    "times in the Set charging schedule action."
)


def current_schedule(snap: dict[str, Any]) -> dict[str, Any] | None:
    """Return {enabled, start_h, start_m, end_h, end_m} or None if not yet polled."""
    gct = charge_timer(snap)
    if not gct:
        return None
    start = gct.get("start") or {}
    stop = gct.get("stop") or {}
    return {
        "enabled": bool(gct.get("activated")),
        "start_h": int(start.get("hour", 0) or 0),
        "start_m": int(start.get("minute", 0) or 0),
        "end_h": int(stop.get("hour", 0) or 0),
        "end_m": int(stop.get("minute", 0) or 0),
    }


async def async_change_schedule(
    coordinator: Any, what: str, change: Callable[[dict[str, Any] | None], dict[str, Any]]
) -> None:
    """Send the schedule with one or more things changed. ``what`` names the command in an error.

    The command carries the whole schedule, so ``change`` is given the latest one (None until it has been read) and
    returns what to send, or raises.
    """
    from .button import raise_if_command_failed
    from .online import ensure_car_online
    from .sent_setting import sent_setting

    sent = sent_setting(coordinator, "charge_schedule")
    async with sent.lock:
        reading = current_schedule(coordinator.data or {})
        schedule = change(sent.latest(reading))
        ensure_car_online(coordinator)
        res = await coordinator.client.set_global_charge_timer(
            start_hour=schedule["start_h"],
            start_minute=schedule["start_m"],
            end_hour=schedule["end_h"],
            end_minute=schedule["end_m"],
            enabled=schedule["enabled"],
        )
        if res.get("ok"):
            sent.sent(schedule, reading)
        else:
            _LOGGER.warning("SetGlobalChargeTimer failed: %s", res)
    coordinator.note_command("set_global_charge_timer", res)
    raise_if_command_failed(res, what)


def changed(current: dict[str, Any] | None, **changes: Any) -> dict[str, Any]:
    """The current schedule with some of it changed; raises while it hasn't been read, as the rest would be lost."""
    if current is None:
        from homeassistant.exceptions import HomeAssistantError

        raise HomeAssistantError(NOT_READ)
    return {**current, **changes}
