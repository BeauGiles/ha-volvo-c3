"""Volvo C3 time platform: charge schedule times, and the departure time on a car with one climate timer."""

from __future__ import annotations

from datetime import time as dtime

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import climate_timers as ct
from . import single_timer
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity, async_gate_unsupported
from .schedule import async_change_schedule, changed, current_schedule


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        async_gate_unsupported(
            hass,
            coordinator,
            "time",
            [VolvoScheduleTime(coordinator, kind="start"), VolvoScheduleTime(coordinator, kind="stop")],
        )
    )

    if coordinator.climate_timers and ct.max_timers(coordinator.car_info) == 1:
        async_add_entities([VolvoClimateTimerDeparture(coordinator)])


class VolvoScheduleTime(VolvoEntity, TimeEntity):
    _attr_entity_category = EntityCategory.CONFIG
    # The same feature as the Charging Schedule switch.
    requires_capability = "supportsGlobalChargeTimer"
    requires_charging = True
    requires_data = "global_charge_timer"

    def __init__(self, coordinator: VolvoCoordinator, *, kind: str) -> None:
        super().__init__(coordinator)
        self._kind = kind  # "start" or "stop"
        self._attr_icon = "mdi:clock-start" if kind == "start" else "mdi:clock-end"
        self._attr_translation_key = f"charge_schedule_{kind}"
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_charge_schedule_{kind}"
        )

    @property
    def native_value(self) -> dtime | None:
        sched = current_schedule(self.coordinator.data or {})
        if not sched:
            return None
        if self._kind == "start":
            return dtime(sched["start_h"], sched["start_m"])
        return dtime(sched["end_h"], sched["end_m"])

    async def async_set_value(self, value: dtime) -> None:
        fields = ("start_h", "start_m") if self._kind == "start" else ("end_h", "end_m")
        times = dict(zip(fields, (value.hour, value.minute)))
        await async_change_schedule(self.coordinator, "Charging schedule", lambda now: changed(now, **times))


class VolvoClimateTimerDeparture(VolvoEntity, TimeEntity):
    """The departure time of a car with one climate timer; setting it adds the timer if there is none."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:car-clock"
    _attr_translation_key = "climate_timer_departure"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_timer_departure"

    @property
    def native_value(self) -> dtime | None:
        timer = single_timer.current(self.coordinator)
        return None if timer is None else dtime(timer["hour"], timer["minute"])

    async def async_set_value(self, value: dtime) -> None:
        await single_timer.async_edit(self.coordinator, departure=value)
