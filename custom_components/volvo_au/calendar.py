"""Volvo C3 calendar platform: parking climate timers, one calendar per timer slot.

Only with the Climate timers option on. Each calendar shows when its timer next has the car ready. Creating, moving
or deleting the event creates, changes or deletes the timer in the car. A timer switched off has no event; its
details are on the calendar's attributes, its switch turns it back on, and creating an event in its slot replaces it
(chronos ParkingClimateTimerService). The calendars live under Configuration, are named after their timer and are
hidden while their slot is empty.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.calendar import (
    EVENT_RRULE,
    EVENT_START,
    CalendarEntity,
    CalendarEntityFeature,
    CalendarEvent,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import climate_timers as ct
from .button import raise_if_command_failed
from .commands import skipped
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import ClimateTimerSlotEntity, VolvoEntity
from .online import ensure_car_online

PARALLEL_UPDATES = 1


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    if not coordinator.climate_timers:
        return
    maximum = ct.max_timers(coordinator.car_info)
    async_add_entities(
        VolvoParkingClimateTimerCalendar(coordinator, slot, maximum) for slot in range(ct.slot_count(coordinator.car_info))
    )


def slot_empty(coordinator: VolvoCoordinator, slot: int) -> bool | None:
    """Whether a slot is empty; None while the timers haven't been read."""
    reply = (coordinator.data or {}).get("climate_timers")
    if reply is None:
        return None
    return ct.timer_in_slot(reply, slot) is None


async def async_write_timer(
    coordinator: VolvoCoordinator, slot: int, *, timer_id: str, hour: int, minute: int, activated: bool, repeat: bool,
    weekdays: list[int], what: str = "Set climate timer",
) -> None:
    """Create (no timer_id) or change the timer in a slot, after checking the car can hold it."""
    try:
        ct.check_allowed(coordinator.car_info, repeat, weekdays)
    except ct.TimerError as err:
        raise HomeAssistantError(str(err)) from err
    ensure_car_online(coordinator)
    res = await coordinator.client.set_climate_timer(
        timer_id=timer_id, index=slot, hour=hour, minute=minute, activated=activated, repeat=repeat, weekdays=weekdays,
        what=what,
    )
    await _async_done(coordinator, res, what, timer_id if activated else "")


async def async_delete_timer(coordinator: VolvoCoordinator, timer_id: str) -> None:
    ensure_car_online(coordinator)
    res = await coordinator.client.delete_climate_timer(timer_id)
    await _async_done(coordinator, res, "Delete climate timer")


async def _async_done(coordinator: VolvoCoordinator, res: Any, what: str, set_again: str = "") -> None:
    if not isinstance(res, dict):
        res = {"ok": False, "error": f"unexpected reply {res!r}"}
    coordinator.note_command("set_climate_timer", res)
    raise_if_command_failed(res, what)
    if set_again:
        coordinator.one_off_timers.forget(set_again)
    if not skipped(res):
        await coordinator.async_request_refresh()


class VolvoParkingClimateTimerCalendar(ClimateTimerSlotEntity, VolvoEntity, CalendarEntity):
    """One parking climate timer slot (slot n holds the car's timer with index n), named after its timer."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:calendar-clock"
    _attr_supported_features = (
        CalendarEntityFeature.CREATE_EVENT | CalendarEntityFeature.UPDATE_EVENT | CalendarEntityFeature.DELETE_EVENT
    )

    def __init__(self, coordinator: VolvoCoordinator, slot: int, maximum: int) -> None:
        super().__init__(coordinator)
        self._slot = slot
        self._maximum = maximum
        self._slot_object_id = ct.slot_label(slot, maximum, "Parking climate timer")
        self._attr_translation_key = "parking_climate_timer_single" if maximum == 1 else "parking_climate_timer"
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_parking_climate_timer_{slot + 1}"

    @property
    def timer(self) -> dict[str, Any] | None:
        return ct.timer_in_slot((self.coordinator.data or {}).get("climate_timers"), self._slot)

    def _slot_name(self) -> str:
        return ct.timer_name(self.timer, self._slot, self._maximum, "Climate calendar", "Climate calendar")

    def _slot_empty(self) -> bool | None:
        return slot_empty(self.coordinator, self._slot)

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        events = self._events(now, now + timedelta(days=14))
        return events[0] if events else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        timer = self.timer
        return {"slot": self._slot + 1, **(ct.attributes(timer) if timer else {})}

    async def async_get_events(self, hass: HomeAssistant, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        return self._events(start_date, end_date)

    def _events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        timer = self.timer
        if timer is not None and timer["timer_id"] in self.coordinator.finished_climate_timers():
            return []  # it has run; the car hasn't switched it off yet
        summary = ct.timer_name(timer, self._slot, self._maximum)
        return [
            CalendarEvent(
                summary=summary, start=when, end=when + timedelta(minutes=1), uid=timer["timer_id"], rrule=ct.rrule(timer)
            )
            for when in ct.occurrences(timer, start, end, dt_util.DEFAULT_TIME_ZONE, dt_util.now())
        ]

    async def async_create_event(self, **kwargs: Any) -> None:
        timer = self.timer
        if timer is not None and timer["activated"]:
            raise HomeAssistantError("This climate timer slot is already in use. Edit or delete its event instead.")
        # A timer that is switched off has no event to edit, so a new event replaces it (and switches it on).
        await self._write(kwargs, timer_id=timer["timer_id"] if timer else "")

    async def async_update_event(
        self, uid: str, event: dict[str, Any], recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        if recurrence_id or recurrence_range:
            raise HomeAssistantError("Changing one occurrence of a repeating climate timer isn't supported")
        timer = self.timer
        if timer is None or timer["timer_id"] != uid:
            raise HomeAssistantError("Climate timer not found")
        await self._write(event, timer_id=uid)

    async def async_delete_event(
        self, uid: str, recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        if recurrence_id or recurrence_range:
            raise HomeAssistantError("Deleting one occurrence of a repeating climate timer isn't supported")
        timer = self.timer
        if timer is None or timer["timer_id"] != uid:
            raise HomeAssistantError("Climate timer not found")
        await async_delete_timer(self.coordinator, uid)

    async def _write(self, event: dict[str, Any], *, timer_id: str) -> None:
        start = event.get(EVENT_START)
        if isinstance(start, datetime):
            start = start.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE) if start.tzinfo is None else dt_util.as_local(start)
        try:
            hour, minute, repeat, weekdays = ct.from_event(start, event.get(EVENT_RRULE))
        except ct.TimerError as err:
            raise HomeAssistantError(str(err)) from err
        await async_write_timer(
            self.coordinator, self._slot, timer_id=timer_id, hour=hour, minute=minute, activated=True, repeat=repeat,
            weekdays=weekdays,
        )
