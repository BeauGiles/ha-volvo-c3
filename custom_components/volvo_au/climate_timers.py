"""Parking climate timers: the gateway's GetTimers reply, and conversions to and from calendar events.

Built on the chronos ParkingClimateTimerService, working on the
gateway's JSON instead of decoded protobuf. Pure module: no Home Assistant imports, so it is easy to test.
"""

from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta, tzinfo
from typing import Any

from dateutil.rrule import DAILY, WEEKLY, rrulestr

from .one_off_timers import OneOff

# One calendar and switch per timer the car allows, at most eight (the app's limit too).
MAX_SLOTS = 8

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
    return 3  # not stated: offer three, as before the car record was read


def slot_count(car: dict[str, Any] | None) -> int:
    return min(max_timers(car), MAX_SLOTS)


def supports_repeat(car: dict[str, Any] | None) -> bool:
    """Weekly repeating timers (None = not stated, so allow)."""
    return (car or {}).get("supportsParkingClimatizationRepeatedWeekdayTimers") is not False


def supports_one_off(car: dict[str, Any] | None) -> bool:
    """Timers that run once, on the next of their days (None = not stated, so allow)."""
    return (car or {}).get("supportsParkingClimatizationUnrepeatedWeekdayTimers") is not False


def check_allowed(car: dict[str, Any] | None, repeat: bool, weekdays: list[int]) -> None:
    """Raise TimerError for a timer this car can't hold."""
    if not weekdays:
        raise TimerError("A climate timer needs at least one day")
    if repeat and not supports_repeat(car):
        raise TimerError("This car doesn't allow repeating climate timers")
    if not repeat and not supports_one_off(car):
        raise TimerError("This car only allows repeating climate timers")


def weekday_numbers(names: list[str]) -> list[int]:
    """1..7 from day names (``monday``, ``mon``, ``MO``), for the set_climate_timer action."""
    days: set[int] = set()
    for name in names:
        key = str(name).strip().upper()[:2]
        if key not in _RRULE_CODES:
            raise TimerError(f"Unknown day: {name}")
        days.add(_RRULE_CODES.index(key) + 1)
    return sorted(days)


def slot_label(slot: int, maximum: int, prefix: str) -> str:
    """Name of a slot, without a number when the car has only one timer."""
    return prefix if maximum == 1 else f"{prefix} {slot + 1}"


_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def days_label(weekdays: list[int]) -> str:
    """Days the way the app lists them: "Every day", "Mon–Fri", "Sat–Sun", "Mon, Wed, Fri"."""
    days = sorted({d for d in weekdays if isinstance(d, int) and 1 <= d <= 7})
    if len(days) == 7:
        return "Every day"
    runs: list[list[int]] = []
    for day in days:
        if runs and runs[-1][-1] == day - 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    parts: list[str] = []
    for run in runs:
        if len(run) >= 3 or run == [6, 7]:
            parts.append(f"{_DAY_NAMES[run[0] - 1]}–{_DAY_NAMES[run[-1] - 1]}")
        else:
            parts.extend(_DAY_NAMES[day - 1] for day in run)
    return ", ".join(parts)


def timer_name(
    timer: dict[str, Any] | None, slot: int, maximum: int, prefix: str = "Climate", empty: str = "Climate timer"
) -> str:
    """Name a slot after its timer ("Climate 07:00 Mon–Fri", "Climate 16:00 Sun (once)"), or "Climate timer 3 (empty)"."""
    if timer is None:
        return f"{slot_label(slot, maximum, empty)} (empty)"
    name = f"{prefix} {timer['hour']:02d}:{timer['minute']:02d}"
    if days := days_label(timer["weekdays"]):
        name += f" {days}"
    return name if timer["repeat"] else f"{name} (once)"


def _weekday(value: Any) -> int | None:
    """1..7 from ``"SATURDAY"``, ``"WEEKDAY_SATURDAY"`` or a number."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 1 <= value <= 7 else None
    if isinstance(value, str):
        name = value.upper().removeprefix("WEEKDAY_")
        if name in WEEKDAYS:
            return WEEKDAYS.index(name) + 1
    return None


def parse_timer(raw: dict[str, Any], sync_status: str = "synced") -> dict[str, Any] | None:
    """One timer: timer_id, index, hour, minute, activated, repeat, weekdays (1..7), sync_status."""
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
        "sync_status": sync_status,
    }


def timers(reply: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Timers with pending changes applied, by index.

    A pending change replaces the timer and marks it ``pending`` until the car has it (the app shows a sync icon
    then); a pending delete removes it at once, as the app does.
    """
    reply = reply or {}
    deleted = {t["timer_id"] for t in map(parse_timer, reply.get("pendingDeleteParkingClimateTimers") or []) if t}
    merged: dict[str, dict[str, Any]] = {}
    for key, status in (("parkingClimateTimers", "synced"), ("pendingParkingClimateTimers", "pending")):
        for t in (parse_timer(raw, status) for raw in reply.get(key) or []):
            if t and t["timer_id"] not in deleted:
                merged[t["timer_id"]] = t
    return sorted(merged.values(), key=lambda t: (t["index"], t["timer_id"]))


def timer_in_slot(reply: dict[str, Any] | None, slot: int) -> dict[str, Any] | None:
    return next((t for t in timers(reply) if t["index"] == slot), None)


def attributes(timer: dict[str, Any]) -> dict[str, Any]:
    """Entity attributes."""
    return {
        "timer_id": timer["timer_id"],
        "index": timer["index"],
        "ready_at": f"{timer['hour']:02d}:{timer['minute']:02d}",
        "activated": timer["activated"],
        "repeat": timer["repeat"],
        "weekdays": [WEEKDAYS[d - 1].lower() for d in timer["weekdays"]],
        "sync_status": timer.get("sync_status", "synced"),
    }


def rrule(timer: dict[str, Any]) -> str | None:
    """A recurrence rule for Home Assistant's calendar editor, or None for a one-off timer."""
    if not timer["repeat"]:
        return None
    if not timer["weekdays"] or len(timer["weekdays"]) == 7:
        return "FREQ=DAILY"
    return "FREQ=WEEKLY;BYDAY=" + ",".join(_RRULE_CODES[d - 1] for d in timer["weekdays"])


def occurrences(
    timer: dict[str, Any] | None, start: datetime, end: datetime, tz: tzinfo, now: datetime
) -> list[datetime]:
    """When an activated timer has the car ready, within [start, end].

    A one-off timer runs once, on the next of its days from ``now``, whatever range is asked for.
    """
    if not timer or not timer["activated"]:
        return []
    at = dt_time(hour=timer["hour"], minute=timer["minute"], tzinfo=tz)
    days = {d - 1 for d in timer["weekdays"]}  # Python weekday numbers
    out: list[datetime] = []
    search_from = start if timer["repeat"] else now
    day: date = search_from.astimezone(tz).date()
    last = end.astimezone(tz).date()
    while day <= last:
        when = datetime.combine(day, at)
        if (not days or day.weekday() in days) and search_from <= when <= end:
            if when >= start:
                out.append(when)
            if not timer["repeat"]:
                break
        day += timedelta(days=1)
    return out


def one_offs(reply: dict[str, Any] | None) -> list[OneOff]:
    """The one-off timers that are switched on."""
    return [
        OneOff(t["timer_id"], t["hour"], t["minute"], frozenset(d - 1 for d in t["weekdays"]))
        for t in timers(reply) if t["activated"] and not t["repeat"]
    ]


def next_ready(
    reply: dict[str, Any] | None, now: datetime, tz: tzinfo, finished: frozenset[str] = frozenset()
) -> tuple[datetime, dict[str, Any]] | None:
    """The switched-on timer that next has the car ready, and when (looks 8 days ahead, enough for a week).

    ``finished`` are one-off timers that have run but still say they are on (see one_off_timers.py).
    """
    best: tuple[datetime, dict[str, Any]] | None = None
    for timer in timers(reply):
        if timer["timer_id"] in finished:
            continue
        found = occurrences(timer, now, now + timedelta(days=8), tz, now)
        if found and (best is None or found[0] < best[0]):
            best = (found[0], timer)
    return best


def from_event(start: Any, rrule_text: str | None) -> tuple[int, int, bool, list[int]]:
    """(hour, minute, repeat, weekdays) from a calendar event's start and recurrence rule."""
    if not isinstance(start, datetime):
        raise TimerError("A climate timer needs a start time, not an all-day event")
    if not rrule_text:
        return start.hour, start.minute, False, [start.weekday() + 1]
    if "UNTIL=" in rrule_text.upper():  # before parsing: dateutil refuses an end date that isn't in UTC
        raise TimerError("Climate timers can't have an end date or a number of repeats")
    rule = rrulestr(rrule_text, dtstart=start)
    if getattr(rule, "_interval", 1) != 1:
        raise TimerError("Only timers that repeat every day or every week are supported")
    if getattr(rule, "_count", None) not in (None, 0, 1):
        raise TimerError("Climate timers can't have an end date or a number of repeats")
    if getattr(rule, "_count", None) == 1:
        return start.hour, start.minute, False, [start.weekday() + 1]
    if rule._freq == DAILY:
        return start.hour, start.minute, True, list(range(1, 8))
    if rule._freq != WEEKLY:
        raise TimerError("Only timers that repeat every day or every week are supported")
    days = sorted({int(getattr(d, "weekday", d)) + 1 for d in (getattr(rule, "_byweekday", None) or [start.weekday()])})
    return start.hour, start.minute, True, days
