"""The set_climate_timer and change_climate_timer actions.

set_climate_timer always adds a new timer, in the car's first empty slot: the target (the car, or any of its
entities) only says which car. change_climate_timer changes the timer of one Climate timer switch or timer calendar
in place, only the fields given. delete_climate_timer stays an entity action on the switches.

They are integration actions, not entity actions: an entity action runs once per entity in its target, so the
car as a target would have added a timer per switch.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from . import climate_timers as ct
from .calendar import async_write_timer
from .const import DOMAIN

SET_CLIMATE_TIMER = "set_climate_timer"
CHANGE_CLIMATE_TIMER = "change_climate_timer"

def _schemas() -> tuple[vol.Schema, vol.Schema]:
    """(set, change) schemas, built when the actions are registered."""
    days = vol.All(cv.ensure_list, [cv.string])
    set_schema = vol.Schema(
        {
            vol.Optional("entity_id"): cv.entity_ids,
            vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
            vol.Required("ready_at"): cv.time,
            vol.Required("weekdays"): days,
            vol.Optional("repeat", default=False): cv.boolean,
            vol.Optional("activated", default=True): cv.boolean,
        }
    )
    change_schema = vol.Schema(
        {
            vol.Required("entity_id"): cv.entity_ids,
            vol.Optional("ready_at"): cv.time,
            vol.Optional("weekdays"): days,
            vol.Optional("repeat"): cv.boolean,
            vol.Optional("activated"): cv.boolean,
        }
    )
    return set_schema, change_schema


def async_register(hass: HomeAssistant) -> None:
    """Register both actions once, for every car."""
    if hass.services.has_service(DOMAIN, SET_CLIMATE_TIMER):
        return

    async def handle_set(call: ServiceCall) -> None:
        await async_set_climate_timer(hass, dict(call.data))

    async def handle_change(call: ServiceCall) -> None:
        await async_change_climate_timer(hass, dict(call.data))

    set_schema, change_schema = _schemas()
    hass.services.async_register(DOMAIN, SET_CLIMATE_TIMER, handle_set, schema=set_schema)
    hass.services.async_register(DOMAIN, CHANGE_CLIMATE_TIMER, handle_change, schema=change_schema)


def async_unregister(hass: HomeAssistant) -> None:
    for name in (SET_CLIMATE_TIMER, CHANGE_CLIMATE_TIMER):
        if hass.services.has_service(DOMAIN, name):
            hass.services.async_remove(DOMAIN, name)


def _one(value: Any, what: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    values = list(value)
    if len(values) != 1:
        raise ServiceValidationError(f"Target exactly one {what}")
    return values[0]


def _coordinators(hass: HomeAssistant) -> list[Any]:
    return [c for c in (hass.data.get(DOMAIN) or {}).values() if hasattr(c, "client")]


def _car_for_vin(hass: HomeAssistant, vin: str) -> Any:
    for coordinator in _coordinators(hass):
        if coordinator.client.vin == vin:
            return coordinator
    return None


def _entity_car_and_suffix(hass: HomeAssistant, entity_id: str) -> tuple[Any, str]:
    """The car an entity belongs to and the rest of its unique ID (``climate_timer_2``, say)."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        raise ServiceValidationError(f"Unknown entity: {entity_id}")
    for coordinator in _coordinators(hass):
        prefix = f"{DOMAIN}_{coordinator.client.vin}_"
        if entry.unique_id.startswith(prefix):
            return coordinator, entry.unique_id.removeprefix(prefix)
    raise ServiceValidationError(f"{entity_id} isn't a Volvo C3 entity")


def _target_car(hass: HomeAssistant, data: dict[str, Any]) -> Any:
    entity_id = _one(data.get("entity_id"), "car or entity")
    device_id = _one(data.get("device_id"), "car")
    if entity_id and device_id:
        raise ServiceValidationError("Target either the car or one of its entities, not both")
    if entity_id:
        return _entity_car_and_suffix(hass, entity_id)[0]
    if device_id:
        device = dr.async_get(hass).async_get(device_id)
        for domain, vin in getattr(device, "identifiers", None) or ():
            if domain == DOMAIN and (coordinator := _car_for_vin(hass, vin)) is not None:
                return coordinator
        raise ServiceValidationError(f"Device {device_id} isn't a Volvo C3 car")
    raise ServiceValidationError("Target the car, or one of its entities")


def _require_timers(coordinator: Any) -> None:
    if not coordinator.climate_timers:
        raise ServiceValidationError("Turn on the Climate timers option (Configure) to set climate timers")


def _days(names: list[str]) -> list[int]:
    try:
        return ct.weekday_numbers(names)
    except ct.TimerError as err:
        raise ServiceValidationError(str(err)) from err


def first_free_slot(coordinator: Any) -> int | None:
    """The first empty slot (0-based), where the car puts a new timer; None when all are in use."""
    reply = (coordinator.data or {}).get("climate_timers")
    for slot in range(ct.slot_count(coordinator.car_info)):
        if ct.timer_in_slot(reply, slot) is None:
            return slot
    return None


async def async_set_climate_timer(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Add a new timer in the car's first empty slot."""
    coordinator = _target_car(hass, data)
    _require_timers(coordinator)
    weekdays = _days(data["weekdays"])
    slot = first_free_slot(coordinator)
    if slot is None:
        raise ServiceValidationError(
            f"All {ct.slot_count(coordinator.car_info)} climate timer slots are in use: delete one first "
            "(delete_climate_timer, or delete it in its calendar)"
        )
    ready_at = data["ready_at"]
    await async_write_timer(
        coordinator, slot, timer_id="", hour=ready_at.hour, minute=ready_at.minute,
        activated=data.get("activated", True), repeat=data.get("repeat", False), weekdays=weekdays,
    )


async def async_change_climate_timer(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Change the timer of one Climate timer switch or timer calendar in place, only the fields given."""
    entity_id = _one(data.get("entity_id"), "Climate timer switch or timer calendar")
    coordinator, suffix = _entity_car_and_suffix(hass, entity_id)
    if not suffix.startswith(("climate_timer_", "parking_climate_timer_")):
        raise ServiceValidationError("Target a Climate timer switch or timer calendar")
    _require_timers(coordinator)
    slot = int(suffix.rsplit("_", 1)[1]) - 1
    timer = ct.timer_in_slot((coordinator.data or {}).get("climate_timers"), slot)
    if timer is None:
        raise ServiceValidationError(f"Climate timer slot {slot + 1} is empty: add a timer with set_climate_timer")
    if all(data.get(field) is None for field in ("ready_at", "weekdays", "repeat", "activated")):
        raise ServiceValidationError("Give at least one of ready_at, weekdays, repeat or activated to change")
    ready_at = data.get("ready_at")
    await async_write_timer(
        coordinator, slot, timer_id=timer["timer_id"],
        hour=timer["hour"] if ready_at is None else ready_at.hour,
        minute=timer["minute"] if ready_at is None else ready_at.minute,
        activated=timer["activated"] if data.get("activated") is None else data["activated"],
        repeat=timer["repeat"] if data.get("repeat") is None else data["repeat"],
        weekdays=timer["weekdays"] if data.get("weekdays") is None else _days(data["weekdays"]),
        what="Change climate timer",
    )
