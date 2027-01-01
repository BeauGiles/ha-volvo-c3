"""Volvo C3 number platform \u2014 charge current limit."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.number import (
    NumberEntity,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfElectricCurrent, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import chronos, climate, engine_start
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .location_entities import VolvoLocationEntity, async_add_per_location
from .button import raise_if_command_failed
from .entity import VolvoEntity, async_gate_unsupported
from .online import ensure_car_online
from .select import VolvoTimerSetting, async_write_timer_settings, current_timer_settings

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[VolvoEntity] = [
        VolvoChargeCurrentLimit(coordinator), VolvoTargetSoc(coordinator), VolvoEngineRunTime(coordinator),
    ]
    # Experimental: only for cars whose own record says they take a parking climate temperature (not the XC40/EX40).
    if climate.supported(coordinator.car_info, climate.TEMPERATURE_FLAG):
        entities.append(VolvoClimateTemperature(coordinator))
    if getattr(coordinator, "timer_settings", False):
        entities.append(VolvoTimerTemperature(coordinator))
    async_add_entities(async_gate_unsupported(hass, coordinator, "number", entities))
    async_add_per_location(
        hass, entry, coordinator, "number", async_add_entities,
        lambda location_id: [
            VolvoLocationMinimumSoc(coordinator, location_id), VolvoLocationAmpLimit(coordinator, location_id),
        ],
    )


class VolvoChargeCurrentLimit(VolvoEntity, NumberEntity):
    _attr_translation_key = "charge_current_limit"
    requires_charging = True
    requires_capability = "supportsChargeAmperageLimitSetting"
    requires_data = "amp_limit"
    _attr_icon = "mdi:current-ac"
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_native_min_value = 6
    _attr_native_max_value = 32
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{DOMAIN}_{coordinator.client.vin}_charge_current_limit"
        )
        # The car record's own range: 6–32 A on an Australian XC40, up to 48 A on North American cars.
        car = coordinator.car_info or {}
        low, high = car.get("chargeAmperageMinLimit"), car.get("chargeAmperageMaxLimit")
        if all(isinstance(v, int) and not isinstance(v, bool) for v in (low, high)) and 0 < low < high <= 80:
            self._attr_native_min_value = low
            self._attr_native_max_value = high

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.data or {}
        v = (
            ((snap.get("amp_limit") or {}).get("ampLimit") or {}).get("ampLimit")
        )
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        item = ((self.coordinator.data or {}).get("amp_limit") or {}).get("ampLimit")
        return chronos.updated_at_attributes(item) or None

    async def async_set_native_value(self, value: float) -> None:
        ensure_car_online(self.coordinator)
        amps = int(round(value))
        _LOGGER.debug("SetAmpLimit(%s A)", amps)
        res = await self.coordinator.client.set_amp_limit(amps)
        if not res.get("ok"):
            _LOGGER.warning("SetAmpLimit failed: %s", res)
        self.coordinator.note_command("set_amp_limit", res)
        raise_if_command_failed(res, "Set amp limit")
        # Before 17 Nov 2026 a refused value was only logged, so the slider just jumped back.
        raise_if_command_failed(res, f"Charge current {amps} A")


class VolvoTargetSoc(VolvoEntity, NumberEntity):
    """Target state-of-charge for charging, set as a custom (one-off) target."""

    _attr_translation_key = "target_soc"
    requires_charging = True
    requires_capability = "supportsTargetChargeLevelSetting"
    requires_data = "target_soc"
    _attr_icon = "mdi:battery-charging-high"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 20
    _attr_native_max_value = 100
    _attr_native_step = 10
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_target_soc"
        # The car record says the lowest target it accepts (50 % on an XC40); the car refuses anything lower.
        low = (coordinator.car_info or {}).get("targetChargeLevelPercentageMinLimit")
        if isinstance(low, int) and not isinstance(low, bool) and 0 < low < 100:
            self._attr_native_min_value = low

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.data or {}
        v = (
            ((snap.get("target_soc") or {}).get("targetSoc") or {}).get(
                "batteryChargeTargetLevel"
            )
        )
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return chronos.target_soc_attributes((self.coordinator.data or {}).get("target_soc")) or None

    async def async_set_native_value(self, value: float) -> None:
        ensure_car_online(self.coordinator)
        level = int(round(value))
        _LOGGER.debug("SetTargetSoc(%s%%)", level)
        res = await self.coordinator.client.set_target_soc(level)
        if not res.get("ok"):
            _LOGGER.warning("SetTargetSoc failed: %s", res)
        self.coordinator.note_command("set_target_soc", res)
        raise_if_command_failed(res, "Set target SoC")
        raise_if_command_failed(res, f"Charge limit {level} %")


class VolvoClimateTemperature(VolvoEntity, NumberEntity, RestoreEntity):
    """Temperature to use the next time climatization is started (EXPERIMENTAL, untested on a real car).

    While the climate runs it shows the temperature the car reports it is aiming for;
    the saved setting is kept in the ``saved_setting`` attribute and is what the next start sends.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "climate_temperature"
    _attr_icon = "mdi:thermometer-auto"
    _attr_native_unit_of_measurement = "\u00b0C"
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_temperature"
        low, high = climate.temperature_limits(coordinator.car_info)
        self._attr_native_min_value = low
        self._attr_native_max_value = high
        self._value = min(max(climate.DEFAULT_TEMPERATURE, low), high)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            # The state may be the car's running temperature; the saved setting is in its attribute.
            saved = last.attributes.get("saved_setting", last.state)
            try:
                self._value = min(max(float(saved), self._attr_native_min_value), self._attr_native_max_value)
            except (TypeError, ValueError):
                pass
        self.coordinator.climate_temperature = self._value

    @property
    def native_value(self) -> float:
        running = climate.running_temperature(self.coordinator.data)
        return running if running is not None else self._value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"saved_setting": self._value}

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self.coordinator.climate_temperature = self._value
        self.async_write_ha_state()


class VolvoTimerTemperature(VolvoTimerSetting, NumberEntity):
    """Cabin temperature the climate timers aim for (EXPERIMENTAL, see timer_settings.py)."""

    _attr_translation_key = "timer_target_temperature"
    _attr_icon = "mdi:thermometer-auto"
    _attr_native_unit_of_measurement = "\u00b0C"
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX
    _setting = "temperature"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_timer_target_temperature"
        self._attr_native_min_value, self._attr_native_max_value = climate.temperature_limits(coordinator.car_info)

    @property
    def native_value(self) -> float | None:
        # 0 with is_compartment_temperature_requested false means the car picks: show unknown.
        current = current_timer_settings(self.coordinator) or {}
        return current.get("temperature") if current.get("temperature_requested") else None

    async def async_set_native_value(self, value: float) -> None:
        await async_write_timer_settings(self.coordinator, "Climate timer temperature", temperature=float(value))


class VolvoEngineRunTime(VolvoEntity, NumberEntity, RestoreEntity):
    """How long Engine remote start runs the engine. Kept in Home Assistant and sent with each start."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "engine_remote_start_runtime"
    _attr_icon = "mdi:timer-cog-outline"
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 1
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    requires_combustion_engine = True
    requires_engine_remote_start = True

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_engine_remote_start_runtime"
        self._value, self._attr_native_max_value = engine_start.runtime_limits(coordinator.car_info)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            try:
                self._value = int(min(max(float(last.state), 1), self._attr_native_max_value))
            except (TypeError, ValueError):
                pass
        self.coordinator.client.engine_runtime_minutes = self._value

    @property
    def native_value(self) -> int:
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        self._value = int(value)
        self.coordinator.client.engine_runtime_minutes = self._value
        self.async_write_ha_state()


class VolvoLocationMinimumSoc(VolvoLocationEntity, NumberEntity):
    """The level charged to straight away at a saved location."""

    _attr_translation_key = "location_minimum_charge_level"
    _attr_icon = "mdi:battery-low"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    requires_capability = "supportsChargeLocationsMinChargeLevelSetting"
    _setting = "minimum_soc"

    @property
    def native_value(self) -> float | None:
        location = self.location
        # A reply leaves a zero out.
        return None if location is None else float(location.get("minimumSoc") or 0)

    async def async_set_native_value(self, value: float) -> None:
        await self._send(int(round(value)))


class VolvoLocationAmpLimit(VolvoLocationEntity, NumberEntity):
    """The charging current limit at a saved location; unknown when none is set."""

    _attr_translation_key = "location_amp_limit"
    _attr_icon = "mdi:current-ac"
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_native_min_value = 6
    _attr_native_max_value = 32
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    requires_capability = "supportsChargeLocationsChargeAmperageLimitSetting"
    _setting = "amp_limit"

    def __init__(self, coordinator: VolvoCoordinator, location_id: str) -> None:
        super().__init__(coordinator, location_id)
        car = coordinator.car_info or {}
        low, high = car.get("chargeAmperageMinLimit"), car.get("chargeAmperageMaxLimit")
        if all(isinstance(v, int) and not isinstance(v, bool) for v in (low, high)) and 0 < low < high <= 80:
            self._attr_native_min_value, self._attr_native_max_value = low, high

    @property
    def native_value(self) -> float | None:
        amps = (self.location or {}).get("ampLimit")
        return float(amps) if amps else None

    async def async_set_native_value(self, value: float) -> None:
        await self._send(int(round(value)))
