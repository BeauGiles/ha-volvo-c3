"""The controls of a car with one climate timer: departure time, repeat weekly and the days, as in the app."""

from __future__ import annotations

from datetime import datetime, time as dt_time, timedelta
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from . import climate_timers as ct
from .calendar import async_write_timer
from .sent_setting import sent_setting


def _schedule(timer: dict[str, Any] | None) -> tuple | None:
    if timer is None:
        return None
    return (timer["hour"], timer["minute"], timer["activated"], timer["repeat"], tuple(timer["weekdays"]))


def _next_day(now: datetime, hour: int, minute: int) -> int:
    """1..7: the day the clock next shows this time."""
    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (at if at > now else at + timedelta(days=1)).isoweekday()


def edited(
    timer: dict[str, Any] | None, now: datetime, *, departure: dt_time | None = None, repeat: bool | None = None,
    day: int | None = None, selected: bool = True, new_repeats: bool = False,
) -> dict[str, Any]:
    """The timer after one change. Only a departure time can start a new one.

    A one-off timer is set to the next time the clock shows its departure time.
    """
    if timer is None:
        if departure is None:
            raise ct.TimerError("Set the climate timer departure time first")
        timer = {"timer_id": "", "hour": 0, "minute": 0, "activated": True, "repeat": new_repeats, "weekdays": []}
    timer = dict(timer)
    if departure is not None:
        timer["hour"], timer["minute"] = departure.hour, departure.minute
    if repeat is not None:
        timer["repeat"] = repeat
    days = set(timer["weekdays"])
    if day is not None:
        if not timer["repeat"]:
            raise ct.TimerError("Turn on repeat weekly before choosing days")
        days = days | {day} if selected else days - {day}
        if not days:
            raise ct.TimerError("Choose at least one day, or turn off repeat weekly")
    if not timer["repeat"] or not days:
        days = {_next_day(now, timer["hour"], timer["minute"])}
    timer["weekdays"] = sorted(days)
    return timer


def current(coordinator: Any) -> dict[str, Any] | None:
    return ct.timer_in_slot((coordinator.data or {}).get("climate_timers"), 0)


async def async_edit(coordinator: Any, **changes: Any) -> None:
    """Change one thing about the timer. One at a time, each on top of the one before."""
    sent = sent_setting(coordinator, "single_climate_timer", _schedule)
    async with sent.lock:
        reading = current(coordinator)
        base = sent.latest(reading)
        if base is not None and not base["timer_id"]:
            # Just added: read it back for its id, or the next change would add it again.
            if reading is None:
                await coordinator.async_refresh_sections("climate_timers")
                reading = current(coordinator)
            if reading is not None:
                base = {**base, "timer_id": reading["timer_id"]}
        try:
            timer = edited(
                base, dt_util.now(), new_repeats=not ct.supports_one_off(coordinator.car_info), **changes
            )
        except ct.TimerError as err:
            raise HomeAssistantError(str(err)) from err
        await async_write_timer(
            coordinator, 0, timer_id=timer["timer_id"], hour=timer["hour"], minute=timer["minute"],
            activated=timer["activated"], repeat=timer["repeat"], weekdays=timer["weekdays"],
            what="Change climate timer" if base else "Set climate timer",
        )
        sent.sent(timer, reading)
