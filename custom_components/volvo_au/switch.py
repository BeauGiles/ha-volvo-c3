"""Volvo C3 switch platform: charging, charge schedule, climate, air purification and the climate timers."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import chronos
from . import climate_timers as ct
from .calendar import async_delete_timer, async_write_timer, slot_empty
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import ClimateTimerSlotEntity, VolvoEntity, async_gate_unsupported
from .binary_sensor import _connected
from .button import raise_if_command_failed
from .online import ensure_car_online
from .powertrain import climate_action
from .schedule import current_schedule

_LOGGER = logging.getLogger(__name__)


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
            "switch",
            [
                VolvoChargingSwitch(coordinator),
                VolvoChargeScheduleSwitch(coordinator),
                VolvoClimatizationSwitch(coordinator),
                VolvoAirPurificationSwitch(coordinator),
            ],
        )
    )
    if coordinator.climate_timers:
        maximum = ct.max_timers(coordinator.car_info)
        async_add_entities(
            VolvoClimateTimerSwitch(coordinator, slot, maximum) for slot in range(ct.slot_count(coordinator.car_info))
        )
        platform = entity_platform.async_get_current_platform()
        platform.async_register_entity_service(
            "set_climate_timer",
            {
                vol.Required("ready_at"): cv.time,
                vol.Required("weekdays"): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("repeat", default=False): cv.boolean,
                vol.Optional("activated", default=True): cv.boolean,
            },
            "async_set_timer",
        )
        platform.async_register_entity_service("delete_climate_timer", {}, "async_delete_timer")


class VolvoChargingSwitch(VolvoEntity, SwitchEntity):
    """On while the car is charging. Turning it on or off sends Start or Stop charging."""

    _attr_translation_key = "charging"
    requires_charging = True
    requires_capability = "supportsChargingFunctions"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_charging"

    @property
    def is_on(self) -> bool | None:
        batt = ((self.coordinator.data or {}).get("battery") or {}).get("battery") or {}
        status = batt.get("chargingStatusV2") or batt.get("chargingStatus")
        if not isinstance(status, str) or status.endswith(("_UNSPECIFIED", "_UNKNOWN")):
            return None
        # chargingStatusV2 is CHARGING_STATUS_V2_CHARGING, the older field CHARGING_STATUS_CHARGING.
        return status.removeprefix("CHARGING_STATUS_").removeprefix("V2_") == "CHARGING"

    async def async_turn_on(self, **kwargs: Any) -> None:
        if _connected(self.coordinator.data or {}) is False:
            raise HomeAssistantError("The car is not plugged in, so it cannot start charging. Nothing was sent.")
        await self._send("charge_start", "Start charging")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send("charge_stop", "Stop charging")

    async def _send(self, method: str, what: str) -> None:
        ensure_car_online(self.coordinator)
        res = await getattr(self.coordinator.client, method)()
        if not isinstance(res, dict):
            res = {"ok": False, "error": f"unexpected reply {res!r}"}
        self.coordinator.note_command(method)
        raise_if_command_failed(res, what)
        await self.coordinator.async_request_refresh()


class VolvoChargeScheduleSwitch(VolvoEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "charging_schedule"
    requires_charging = True
    requires_capability = "supportsGlobalChargeTimer"
    requires_data = "global_charge_timer"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_charge_schedule_enabled"
        )

    @property
    def is_on(self) -> bool | None:
        sched = current_schedule(self.coordinator.data or {})
        return sched["enabled"] if sched else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        timer = ((self.coordinator.data or {}).get("global_charge_timer") or {}).get("globalChargeTimer") or {}
        return chronos.sync_attributes(timer.get("metadata")) or None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._apply(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._apply(enabled=False)

    async def _apply(self, *, enabled: bool) -> None:
        sched = current_schedule(self.coordinator.data or {}) or {
            "start_h": 0,
            "start_m": 0,
            "end_h": 0,
            "end_m": 0,
        }
        res = await self.coordinator.client.set_global_charge_timer(
            start_hour=sched["start_h"],
            start_minute=sched["start_m"],
            end_hour=sched["end_h"],
            end_minute=sched["end_m"],
            enabled=enabled,
        )
        if not res.get("ok"):
            _LOGGER.warning("SetGlobalChargeTimer failed: %s", res)
        self.coordinator.note_command("set_global_charge_timer")
        raise_if_command_failed(res, "Charging schedule")


class VolvoClimatizationSwitch(VolvoEntity, SwitchEntity):
    _attr_translation_key = "climatization"
    requires_capability = "supportsParkingClimatization"
    requires_data = "parking_climatization"
    _attr_icon = "mdi:air-conditioner"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_climatization"
        )

    @property
    def is_on(self) -> bool | None:
        pc = (
            (self.coordinator.data or {}).get("parking_climatization") or {}
        ).get("parkingClimatization") or {}
        status = pc.get("runningStatus")
        if not status:
            return None
        # RUNNING_STATUS_OFF / RUNNING_STATUS_ON (plus *_HEATING / *_VENTILATION variants)
        return status not in ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        pc = (
            (self.coordinator.data or {}).get("parking_climatization") or {}
        ).get("parkingClimatization") or {}
        if not pc:
            return None
        attrs = {
            "runtime_left_minutes": pc.get("runtimeLeftMinutes"),
            "ventilation": pc.get("ventilation"),
            "start_reason": pc.get("startReason"),
        }
        action = climate_action(pc)
        if action:
            attrs["action"] = action  # heating / cooling / ventilating / not_required
        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        ensure_car_online(self.coordinator)
        _LOGGER.debug("ClimatizationStart")
        res = await self.coordinator.client.climatization_start(
            self.coordinator.climate_temperature, dict(self.coordinator.climate_seats) or None
        )
        if not res.get("ok"):
            _LOGGER.warning("ClimatizationStart failed: %s", res)
        else:
            self.coordinator.note_climate_start()
        self.coordinator.note_command("climatization_start")
        raise_if_command_failed(res, "Start climate")

    async def async_turn_off(self, **kwargs: Any) -> None:
        ensure_car_online(self.coordinator)
        _LOGGER.debug("ClimatizationStop")
        before = self.coordinator.data
        res = await self.coordinator.client.climatization_stop()
        if not res.get("ok"):
            _LOGGER.warning("ClimatizationStop failed: %s", res)
        else:
            self.coordinator.note_climate_stop(before)
        self.coordinator.note_command("climatization_stop")
        raise_if_command_failed(res, "Stop climate")


class VolvoAirPurificationSwitch(VolvoEntity, SwitchEntity):
    _attr_translation_key = "air_purification"
    requires_capability = "supportsAirPurification"
    requires_data = "pre_cleaning"
    _attr_icon = "mdi:air-purifier"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_air_purification"
        )

    @property
    def is_on(self) -> bool | None:
        pc = (
            (self.coordinator.data or {}).get("pre_cleaning") or {}
        ).get("preCleaning") or {}
        status = pc.get("runningStatus")
        if not status:
            return None
        return status not in ("RUNNING_STATUS_OFF", "RUNNING_STATUS_UNSPECIFIED")

    async def async_turn_on(self, **kwargs: Any) -> None:
        ensure_car_online(self.coordinator)
        _LOGGER.debug("PreCleaning start")
        res = await self.coordinator.client.precleaning_start()
        if not res.get("ok"):
            _LOGGER.warning("PreCleaning start failed: %s", res)
        self.coordinator.note_command("precleaning_start")
        raise_if_command_failed(res, "Start air purification")

    async def async_turn_off(self, **kwargs: Any) -> None:
        ensure_car_online(self.coordinator)
        _LOGGER.debug("PreCleaning stop")
        res = await self.coordinator.client.precleaning_stop()
        if not res.get("ok"):
            _LOGGER.warning("PreCleaning stop failed: %s", res)
        self.coordinator.note_command("precleaning_stop")
        raise_if_command_failed(res, "Stop air purification")


class VolvoClimateTimerSwitch(ClimateTimerSlotEntity, VolvoEntity, SwitchEntity):
    """One climate timer slot: on while its timer is switched on, as in the app's timer list.

    Named after its timer ("Climate 07:00 Mon–Fri"), and hidden while the slot is empty. Unknown while empty (not
    unavailable: Home Assistant skips unavailable entities in actions, and set_climate_timer must reach an empty slot
    to fill it; the slot's calendar can too). Only with the Climate timers option on.
    """

    _attr_icon = "mdi:timer-cog-outline"
    # Under Configuration on the device page, not Controls: up to eight of them crowded the controls.
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VolvoCoordinator, slot: int, maximum: int) -> None:
        super().__init__(coordinator)
        self._slot = slot
        self._maximum = maximum
        self._slot_object_id = ct.slot_label(slot, maximum, "Climate timer")
        self._attr_translation_key = "climate_timer_single" if maximum == 1 else "climate_timer"
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_timer_{slot + 1}"

    @property
    def timer(self) -> dict[str, Any] | None:
        return ct.timer_in_slot((self.coordinator.data or {}).get("climate_timers"), self._slot)

    def _slot_name(self) -> str:
        return ct.timer_name(self.timer, self._slot, self._maximum)

    def _slot_empty(self) -> bool | None:
        return slot_empty(self.coordinator, self._slot)

    @property
    def is_on(self) -> bool | None:
        timer = self.timer
        return None if timer is None else timer["activated"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        timer = self.timer
        return {"slot": self._slot + 1, "empty": timer is None, **(ct.attributes(timer) if timer else {})}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_activated(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_activated(False)

    async def _set_activated(self, activated: bool) -> None:
        timer = self.timer
        if timer is None:
            raise HomeAssistantError("This climate timer slot is empty. Use the set_climate_timer action to add one.")
        await async_write_timer(
            self.coordinator, self._slot, timer_id=timer["timer_id"], hour=timer["hour"], minute=timer["minute"],
            activated=activated, repeat=timer["repeat"], weekdays=timer["weekdays"],
        )

    async def async_set_timer(self, ready_at: Any, weekdays: list[str], repeat: bool = False, activated: bool = True) -> None:
        """set_climate_timer: create or replace the timer in this slot."""
        try:
            days = ct.weekday_numbers(weekdays)
        except ct.TimerError as err:
            raise HomeAssistantError(str(err)) from err
        timer = self.timer
        await async_write_timer(
            self.coordinator, self._slot, timer_id=timer["timer_id"] if timer else "", hour=ready_at.hour,
            minute=ready_at.minute, activated=activated, repeat=repeat, weekdays=days,
        )

    async def async_delete_timer(self) -> None:
        """delete_climate_timer: remove the timer in this slot."""
        timer = self.timer
        if timer is None:
            raise HomeAssistantError("This climate timer slot is already empty")
        await async_delete_timer(self.coordinator, timer["timer_id"])
