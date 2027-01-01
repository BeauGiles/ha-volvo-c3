"""Volvo C3 switch platform: charging, charge schedule, climate, air purification and the climate timers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

from . import chronos
from . import climate_timers as ct
from . import preconditioning
from . import single_timer
from .calendar import async_delete_timer, async_write_timer, slot_empty
from .commands import skip_in_state, skipped, undone_by
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import ClimateTimerSlotEntity, VolvoEntity, async_gate_unsupported
from .location_entities import VolvoLocationEntity, async_add_per_location
from .binary_sensor import _connected
from .button import raise_if_command_failed
from .online import ensure_car_online
from .powertrain import capability, is_charging
from . import climate
from .schedule import async_change_schedule, changed, charge_timer, current_schedule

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
    # Only when the car says it has it: none of the cars this was built on does.
    if capability(coordinator.car_info, preconditioning.FLAG) is True:
        async_add_entities(
            async_gate_unsupported(hass, coordinator, "switch", [VolvoManualPreconditioning(coordinator)])
        )
    async_add_per_location(
        hass, entry, coordinator, "switch", async_add_entities,
        lambda location_id: _location_switches(coordinator, location_id),
    )
    if coordinator.climate_timers:
        maximum = ct.max_timers(coordinator.car_info)
        async_add_entities(
            VolvoClimateTimerSwitch(coordinator, slot, maximum) for slot in range(ct.slot_count(coordinator.car_info))
        )
        if maximum == 1 and ct.supports_repeat(coordinator.car_info):
            async_add_entities(
                [VolvoClimateTimerRepeat(coordinator), *(VolvoClimateTimerDay(coordinator, day) for day in range(1, 8))]
            )
        platform = entity_platform.async_get_current_platform()
        # set_climate_timer and change_climate_timer are integration actions (timer_actions.py).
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
        return is_charging(self.coordinator.data)

    async def async_turn_on(self, **kwargs: Any) -> None:
        if _connected(self.coordinator.data or {}) is False:
            raise HomeAssistantError("The car is not plugged in, so it cannot start charging. Nothing was sent.")
        if self.is_on is True and not undone_by(self.coordinator.client, "charge_start", "charge_stop"):
            skip_in_state("Start charging", "charging")
            return
        await self._send("charge_start", "Start charging")

    async def async_turn_off(self, **kwargs: Any) -> None:
        if _connected(self.coordinator.data or {}) is False:
            skip_in_state("Stop charging", "unplugged")
            return
        await self._send("charge_stop", "Stop charging")

    async def _send(self, method: str, what: str) -> None:
        ensure_car_online(self.coordinator)
        res = await getattr(self.coordinator.client, method)()
        if not isinstance(res, dict):
            res = {"ok": False, "error": f"unexpected reply {res!r}"}
        self.coordinator.note_command(method, res)
        raise_if_command_failed(res, what)
        if not skipped(res):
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
        timer = charge_timer(self.coordinator.data or {}) or {}
        return chronos.sync_attributes(timer.get("metadata")) or None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._apply(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._apply(enabled=False)

    async def _apply(self, *, enabled: bool) -> None:
        await async_change_schedule(self.coordinator, "Charging schedule", lambda now: changed(now, enabled=enabled))


class VolvoClimatizationSwitch(VolvoEntity, SwitchEntity):
    _attr_translation_key = "climatization"
    requires_capability = "supportsParkingClimatization"
    requires_data = "parking_climatization"
    _attr_icon = "mdi:air-conditioner"

    # The car can take a minute to report a start or stop, so what was asked for is shown until it does.
    _HOLD_SECONDS = 130.0
    _held: bool | None = None
    _distrust_match = False  # changed mind: a matching reading may be from before the earlier command
    _cancel_hold: Callable[[], None] | None = None

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_climatization"
        )

    def _hold(self, value: bool) -> None:
        if getattr(self, "hass", None) is None:  # not added to Home Assistant: nothing to show it on
            return
        distrust = self._held is not None and (self._distrust_match or value != self._held)
        self._release()
        self._held, self._distrust_match = value, distrust
        self._cancel_hold = async_call_later(self.hass, self._HOLD_SECONDS, self._hold_over)
        self.async_write_ha_state()

    def _release(self) -> None:
        if self._cancel_hold is not None:
            self._cancel_hold()
        self._cancel_hold, self._held, self._distrust_match = None, None, False

    @callback
    def _hold_over(self, _now: Any) -> None:
        self._cancel_hold = None
        self._release()
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        self._release()
        await super().async_will_remove_from_hass()

    @property
    def is_on(self) -> bool | None:
        real = self._reported()
        if self._held is None:
            return real
        if real != self._held:
            self._distrust_match = False
            return self._held
        if not self._distrust_match:
            self._release()
        return real

    def _reported(self) -> bool | None:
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
        return climate.attributes(climate.record(self.coordinator.data))

    async def async_turn_on(self, **kwargs: Any) -> None:
        if climate.starting_or_running(self.coordinator.data) and not undone_by(
            self.coordinator.client, "climatization_start", "climatization_stop"
        ):
            self._release()  # an earlier choice no longer says anything
            skip_in_state("Start climate", "running the climate")
            return
        ensure_car_online(self.coordinator)
        _LOGGER.debug("ClimatizationStart")
        settings = (self.coordinator.climate_temperature, dict(self.coordinator.climate_seats) or None)
        self._hold(True)
        try:
            res = await self.coordinator.async_send_climate_start(*settings)
            if not res.get("ok"):
                _LOGGER.warning("ClimatizationStart failed: %s", res)
            self.coordinator.note_command("climatization_start", res)
            raise_if_command_failed(res, "Start climate")
        except Exception:
            self._release()
            self.async_write_ha_state()
            raise

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.note_climate_stop_wanted()
        if self.coordinator.climate_known_off():
            self._release()
            skip_in_state("Stop climate", "off")
            return
        ensure_car_online(self.coordinator)
        _LOGGER.debug("ClimatizationStop")
        self._hold(False)
        try:
            res = await self.coordinator.async_send_climate_stop()
            if not res.get("ok"):
                _LOGGER.warning("ClimatizationStop failed: %s", res)
            self.coordinator.note_command("climatization_stop", res)
            raise_if_command_failed(res, "Stop climate")
        except Exception:
            self._release()
            self.async_write_ha_state()
            raise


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
        self.coordinator.note_command("precleaning_start", res)
        raise_if_command_failed(res, "Start air purification")

    async def async_turn_off(self, **kwargs: Any) -> None:
        ensure_car_online(self.coordinator)
        _LOGGER.debug("PreCleaning stop")
        res = await self.coordinator.client.precleaning_stop()
        if not res.get("ok"):
            _LOGGER.warning("PreCleaning stop failed: %s", res)
        self.coordinator.note_command("precleaning_stop", res)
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
            raise HomeAssistantError("This climate timer slot is empty. Use the set_climate_timer action to add a timer.")
        await async_write_timer(
            self.coordinator, self._slot, timer_id=timer["timer_id"], hour=timer["hour"], minute=timer["minute"],
            activated=activated, repeat=timer["repeat"], weekdays=timer["weekdays"],
        )

    async def async_delete_timer(self) -> None:
        """delete_climate_timer: remove the timer in this slot."""
        timer = self.timer
        if timer is None:
            raise HomeAssistantError("This climate timer slot is already empty")
        await async_delete_timer(self.coordinator, timer["timer_id"])


class VolvoClimateTimerRepeat(VolvoEntity, SwitchEntity):
    """The app's "Repeat weekly" on a car with one climate timer."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:repeat"
    _attr_translation_key = "climate_timer_repeat"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_timer_repeat"

    @property
    def is_on(self) -> bool | None:
        timer = single_timer.current(self.coordinator)
        return None if timer is None else timer["repeat"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await single_timer.async_edit(self.coordinator, repeat=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await single_timer.async_edit(self.coordinator, repeat=False)


class VolvoClimateTimerDay(VolvoEntity, SwitchEntity):
    """One of the app's day buttons; unavailable unless the timer repeats weekly."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:calendar-today"

    def __init__(self, coordinator: VolvoCoordinator, day: int) -> None:
        super().__init__(coordinator)
        self._day = day  # 1 Monday .. 7 Sunday
        name = ct.WEEKDAYS[day - 1].lower()
        self._attr_translation_key = f"climate_timer_{name}"
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_timer_{name}"

    @property
    def available(self) -> bool:
        timer = single_timer.current(self.coordinator)
        return super().available and timer is not None and timer["repeat"]

    @property
    def is_on(self) -> bool | None:
        timer = single_timer.current(self.coordinator)
        return None if timer is None else self._day in timer["weekdays"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await single_timer.async_edit(self.coordinator, day=self._day, selected=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await single_timer.async_edit(self.coordinator, day=self._day, selected=False)


def _location_switches(coordinator: VolvoCoordinator, location_id: str) -> list[VolvoEntity]:
    switches: list[VolvoEntity] = [VolvoLocationOptimisedCharging(coordinator, location_id)]
    # Only for a car that says it can feed power back.
    if any(
        capability(coordinator.car_info, flag) is True
        for flag in ("supportsAcBidirectionalCharging", "supportsDcBidirectionalCharging")
    ):
        switches.append(VolvoLocationBidirectionalCharging(coordinator, location_id))
    return switches


class VolvoLocationOptimisedCharging(VolvoLocationEntity, SwitchEntity):
    _attr_translation_key = "location_optimised_charging"
    _attr_icon = "mdi:leaf"
    _setting = "optimised_charging"

    @property
    def is_on(self) -> bool | None:
        location = self.location
        # A reply leaves a false out.
        return None if location is None else bool(location.get("isOptimisedChargingEnabled"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send(False)


class VolvoLocationBidirectionalCharging(VolvoLocationEntity, SwitchEntity):
    """The app's "Power home/grid with excess energy" at a saved location."""

    _attr_translation_key = "location_bidirectional_charging"
    _attr_icon = "mdi:transmission-tower-export"
    _setting = "bidirectional_charging"

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        location = self.location
        if location is None:
            return None
        state = str(location.get("bidirectionalChargingState") or "")
        if state.endswith("NOT_APPLICABLE"):
            return None
        if state:
            return state.endswith("ENABLED")
        return bool(location.get("isBidirectionalChargingEnabled"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._send(2)  # BidirectionalChargingState ENABLED

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send(1)  # DISABLED


class VolvoManualPreconditioning(VolvoEntity, SwitchEntity):
    """Warm or cool the battery for fast charging: one fixed-length session (EXPERIMENTAL, untested on a car)."""

    _attr_translation_key = "manual_preconditioning"
    _attr_icon = "mdi:heat-wave"
    requires_charging = True

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_manual_preconditioning"

    @property
    def _state(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("manual_preconditioning") or {}

    @property
    def is_on(self) -> bool | None:
        status = self._state.get("status")
        return None if status is None else status == "on"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return {k: v for k, v in self._state.items() if k != "status" and v} or None

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._state.get("status") == "unavailable":
            reason = str(self._state.get("unavailable_reason") or "no reason given").replace("_", " ")
            raise HomeAssistantError(f"Battery preconditioning is unavailable ({reason}). Nothing was sent.")
        await self._send("manual_preconditioning_start", "Start battery preconditioning")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send("manual_preconditioning_stop", "Stop battery preconditioning")

    async def _send(self, method: str, what: str) -> None:
        ensure_car_online(self.coordinator)
        res = await getattr(self.coordinator.client, method)()
        self.coordinator.note_command(method, res)
        raise_if_command_failed(res, what)
