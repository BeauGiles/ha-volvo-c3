"""Volvo C3 select platform: seat and steering wheel heating for the next climatization start (EXPERIMENTAL),
and the Target SoC mode (daily, long trip or custom) on cars with target charge level presets.

Only cars whose own record says they support those settings get these (the XC40/EX40 do not), so this has not been
run against a real car.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import climate
from .button import raise_if_command_failed
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity
from .online import ensure_car_online
from .powertrain import capability


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    car = coordinator.car_info
    async_add_entities(
        VolvoClimateHeating(coordinator, name, levels_key)
        for name, (flag, levels_key, _field) in climate.SEATS.items()
        if climate.supported(car, flag)
    )
    # Only cars that say they have presets (field 3 of the car record's target charge level settings). The XC40 and
    # Polestar 2 leave it out, and their apps show no presets.
    if capability(car, "supportsTargetChargeLevelPresets") is True:
        async_add_entities([VolvoTargetSocMode(coordinator)])


class VolvoClimateHeating(VolvoEntity, SelectEntity, RestoreEntity):
    """Heating level for one seat or the steering wheel, used the next time climatization is started."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:car-seat-heater"

    def __init__(self, coordinator: VolvoCoordinator, name: str, levels_key: str) -> None:
        super().__init__(coordinator)
        self._name = name
        self._attr_translation_key = name
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_climate_{name}"
        self._attr_options = climate.seat_options(coordinator.car_info, levels_key)
        self._attr_current_option = "off"
        if name == "steering_wheel":
            self._attr_icon = "mdi:steering"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in self._attr_options:
            self._attr_current_option = last.state
        self.coordinator.climate_seats[self._name] = self._attr_current_option

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.coordinator.climate_seats[self._name] = option
        self.async_write_ha_state()


# ChargeTargetLevelSettingType: 1 DAILY, 2 LONG_TRIP, 3 CUSTOM (same values as the Polestar integration's select).
TARGET_SOC_MODES = {"daily": 1, "long_trip": 2, "custom": 3}


def target_soc_mode(snap: dict) -> str | None:
    """The car's Target SoC mode from the TargetSoc reply (``CHARGE_TARGET_LEVEL_SETTING_TYPE_DAILY`` ...)."""
    raw = (((snap or {}).get("target_soc") or {}).get("targetSoc") or {}).get("chargeTargetLevelSettingType")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return next((k for k, v in TARGET_SOC_MODES.items() if v == raw), None)
    if not isinstance(raw, str):
        return None
    name = raw.upper().removeprefix("CHARGE_TARGET_LEVEL_SETTING_TYPE_").lower()
    return name if name in TARGET_SOC_MODES else None


class VolvoTargetSocMode(VolvoEntity, SelectEntity):
    """Daily, long trip or custom target, for cars with target charge level presets (untested: no such car yet)."""

    _attr_translation_key = "target_soc_setting_type"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:battery-heart-variant"
    _attr_options = list(TARGET_SOC_MODES)

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_target_soc_setting_type"

    @property
    def current_option(self) -> str | None:
        return target_soc_mode(self.coordinator.data or {})

    async def async_select_option(self, option: str) -> None:
        ensure_car_online(self.coordinator)
        target = ((self.coordinator.data or {}).get("target_soc") or {}).get("targetSoc") or {}
        level = target.get("batteryChargeTargetLevel")
        if not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= 100:
            level = 100
        # Like the Polestar integration: send the current level with the new mode; the car applies its own preset.
        res = await self.coordinator.client.set_target_soc(level, TARGET_SOC_MODES[option])
        self.coordinator.note_command("set_target_soc")
        raise_if_command_failed(res, "Target SoC mode")
        await self.coordinator.async_request_refresh()
