"""Parking climate timers: the gateway's GetTimers reply, and conversions to and from calendar events.

Ported from the Polestar integration's calendar (the same chronos ParkingClimateTimerService), working on the
gateway's JSON instead of decoded protobuf. Pure module: no Home Assistant imports, so it is easy to test.
"""

from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta, tzinfo
from typing import Any

from dateutil.rrule import DAILY, WEEKLY, rrulestr

# Three calendars at most, like the Polestar integration; fewer when the car allows fewer timers.
CALENDAR_SLOTS = 3

WEEKDAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")  # enum values 1..7
_RRULE_CODES = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class TimerError(ValueError):
    """A calendar event that cannot be turned into a car timer."""


def max_timers(car: dict[str, Any] | None) -> int:
    """How many timers the car allows (the XC40 says 8), or 0 when it has no weekday timers."""
    car = car or {}
    if car.get("supportsParkingClimatizationWeekdayTimers") is False:
        return 0
    value = car.get("parkingClimatizationMaxNumberOfTimers")
    if isinstance(value, int) and not isinstance(value, bool):
        return max(value, 0)
    return CALENDAR_SLOTS  # not stated: offer the usual three


def slot_count(car: dict[str, Any] | None) -> int:
    return min(max_timers(car), CALENDAR_SLOTS)


def slot_label(slot: int, maximum: int, prefix: str) -> str:
    """Name of a slot, without a number when the car has only one timer (as in the Polestar integration)."""
    return prefix if maximum == 1 else f"{prefix} {slot + 1}"


def _weekday(value: Any) -> int | None:
    """1..7 from ``"SATURDAY"``, ``"WEEKDAY_SATURDAY"`` or a number."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 1 <= value <= 7 else None
    if isinstance(value, str):
        name = value.upper().removeprefix("WEEKDAY_")
        if name in WEEKDAYS:
            return WEEKDAYS.index(name) + 1
    return None


def parse_timer(raw: dict[str, Any]) -> dict[str, Any] | None:
    """One timer: timer_id, index, hour, minute, activated, repeat, weekdays (1..7)."""
    if not isinstance(raw, dict) or not raw.get("timerId"):
        return None
    ready = raw.get("readyAt") or {}

    def _int(v: Any) -> int:
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    days = [d for d in (_weekday(v) for v in raw.get("weekdays") or []) if d is not None]
    return {
        "timer_id": str(raw["timerId"]),
        "index": _int(raw.get("index")),
        "hour": _int(ready.get("hour")),
        "minute": _int(ready.get("minute")),
        "activated": bool(raw.get("activated")),
        "repeat": bool(raw.get("repeat")),
        "weekdays": sorted(set(days)),
    }


def timers(reply: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Timers with pending changes applied (pending replaces, pending delete removes), by index."""
    reply = reply or {}
    deleted = {t["timer_id"] for t in map(parse_timer, reply.get("pendingDeleteParkingClimateTimers") or []) if t}
    merged: dict[str, dict[str, Any]] = {}
    for key in ("parkingClimateTimers", "pendingParkingClimateTimers"):
        for t in map(parse_timer, reply.get(key) or []):
            if t and t["timer_id"] not in deleted:
                merged[t["timer_id"]] = t
    return sorted(merged.values(), key=lambda t: (t["index"], t["timer_id"]))


def timer_in_slot(reply: dict[str, Any] | None, slot: int) -> dict[str, Any] | None:
    return next((t for t in timers(reply) if t["index"] == slot), None)


def attributes(timer: dict[str, Any]) -> dict[str, Any]:
    """Entity attributes, the same keys as the Polestar integration."""
    return {
        "timer_id": timer["timer_id"],
        "index": timer["index"],
        "ready_at": f"{timer['hour']:02d}:{timer['minute']:02d}",
        "activated": timer["activated"],
        "repeat": timer["repeat"],
        "weekdays": [WEEKDAYS[d - 1].lower() for d in timer["weekdays"]],
    }


def rrule(timer: dict[str, Any]) -> str | None:
    """A recurrence rule for Home Assistant's calendar editor, or None for a one-off timer."""
    if not timer["repeat"]:
        return None
    if not timer["weekdays"] or len(timer["weekdays"]) == 7:
        return "FREQ=DAILY"
    return "FREQ=WEEKLY;BYDAY=" + ",".join(_RRULE_CODES[d - 1] for d in timer["weekdays"])


def occurrences(timer: dict[str, Any] | None, start: datetime, end: datetime, tz: tzinfo) -> list[datetime]:
    """When an activated timer is next ready, within [start, end]."""
    if not timer or not timer["activated"]:
        return []
    at = dt_time(hour=timer["hour"], minute=timer["minute"], tzinfo=tz)
    days = {d - 1 for d in timer["weekdays"]}  # Python weekday numbers
    out: list[datetime] = []
    day: date = start.astimezone(tz).date()
    last = end.astimezone(tz).date()
    while day <= last:
        when = datetime.combine(day, at)
        if (not days or day.weekday() in days) and start <= when <= end:
            out.append(when)
            if not timer["repeat"]:
                break
        day += timedelta(days=1)
    return out


def from_event(start: Any, rrule_text: str | None) -> tuple[int, int, bool, list[int]]:
    """(hour, minute, repeat, weekdays) from a calendar event's start and recurrence rule."""
    if not isinstance(start, datetime):
        raise TimerError("A climate timer needs a start time, not an all-day event")
    if not rrule_text:
        return start.hour, start.minute, False, [start.weekday() + 1]
    rule = rrulestr(rrule_text, dtstart=start)
    if getattr(rule, "_interval", 1) != 1:
        raise TimerError("Only timers that repeat every day or every week are supported")
    if getattr(rule, "_until", None) is not None or getattr(rule, "_count", None) not in (None, 0, 1):
        raise TimerError("Climate timers can't have an end date or a number of repeats")
    if getattr(rule, "_count", None) == 1:
        return start.hour, start.minute, False, [start.weekday() + 1]
    if rule._freq == DAILY:
        return start.hour, start.minute, True, list(range(1, 8))
    if rule._freq != WEEKLY:
        raise TimerError("Only timers that repeat every day or every week are supported")
    days = sorted({int(getattr(d, "weekday", d)) + 1 for d in (getattr(rule, "_byweekday", None) or [start.weekday()])})
    return start.hour, start.minute, True, days
