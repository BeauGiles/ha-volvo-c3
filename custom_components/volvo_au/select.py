"""Volvo C3 select platform: seat and steering wheel heating for the next climatization start (EXPERIMENTAL),
the climate timer settings (EXPERIMENTAL, see timer_settings.py), and the Target SoC mode (daily, long trip or custom)
on cars with target charge level presets.

Only cars whose own record says they support those settings get these (the XC40/EX40 do not), so this has not been
run against a real car.
"""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import climate, timer_settings
from .button import raise_if_command_failed
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity
from .online import ensure_car_online
from .sent_setting import sent_setting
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
    if getattr(coordinator, "timer_settings", False):
        timer_selects: list[SelectEntity] = [
            VolvoTimerHeating(coordinator, name, levels_key)
            for name, (flag, levels_key, _field) in climate.SEATS.items()
            if climate.supported(car, flag)
        ]
        timer_selects.append(VolvoTimerPreconditioning(coordinator))
        async_add_entities(timer_selects)


def current_timer_settings(coordinator: VolvoCoordinator) -> dict | None:
    return timer_settings.parse((coordinator.data or {}).get("climate_timer_settings"))


async def async_write_timer_settings(coordinator: VolvoCoordinator, what: str, **changes) -> None:
    """Change one climate timer setting, sending the others as the car has them (the message carries them all)."""
    sent = sent_setting(coordinator, "climate_timer_settings")
    async with sent.lock:
        reading = current_timer_settings(coordinator)
        current = sent.latest(reading)
        if current is None:
            raise HomeAssistantError("The climate timer settings haven't been read from the car yet: try again shortly")
        ensure_car_online(coordinator)
        settings = timer_settings.updated(current, **changes)
        res = await coordinator.client.set_climate_timer_settings(settings)
        if res.get("ok"):
            sent.sent(settings, reading)
    coordinator.note_command("set_climate_timer_settings", res)
    raise_if_command_failed(res, what)


class VolvoTimerSetting(VolvoEntity):
    """One of the settings every climate timer uses, read from and saved to the car."""

    _attr_entity_category = EntityCategory.CONFIG
    requires_data = "climate_timer_settings"
    _setting = ""

    @property
    def _value(self):
        current = current_timer_settings(self.coordinator)
        return None if current is None else current.get(self._setting)


# Translation keys, one per seat (climate.SEATS) and the steering wheel.
TIMER_HEATING_KEYS = {
    "front_left_seat": "timer_front_left_seat",
    "front_right_seat": "timer_front_right_seat",
    "rear_left_seat": "timer_rear_left_seat",
    "rear_right_seat": "timer_rear_right_seat",
    "steering_wheel": "timer_steering_wheel",
}


class VolvoTimerHeating(VolvoTimerSetting, SelectEntity):
    """Heating level for one seat or the steering wheel when a climate timer runs."""

    _attr_icon = "mdi:car-seat-heater"

    def __init__(self, coordinator: VolvoCoordinator, name: str, levels_key: str) -> None:
        super().__init__(coordinator)
        self._setting = name
        self._attr_translation_key = TIMER_HEATING_KEYS[name]
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_timer_{name}"
        self._attr_options = climate.seat_options(coordinator.car_info, levels_key)
        if name == "steering_wheel":
            self._attr_icon = "mdi:steering"

    @property
    def current_option(self) -> str | None:
        return self._value

    async def async_select_option(self, option: str) -> None:
        await async_write_timer_settings(self.coordinator, "Climate timer settings", **{self._setting: option})


class VolvoTimerPreconditioning(VolvoTimerSetting, SelectEntity):
    """Whether a climate timer also warms the battery: off, only when plugged in, or always."""

    _attr_translation_key = "timer_battery_preconditioning"
    _attr_icon = "mdi:battery-heart-variant"
    _attr_options = list(timer_settings.PRECONDITIONING)
    _setting = "battery_preconditioning"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_timer_battery_preconditioning"

    @property
    def current_option(self) -> str | None:
        return self._value

    async def async_select_option(self, option: str) -> None:
        await async_write_timer_settings(self.coordinator, "Climate timer settings", battery_preconditioning=option)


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


# ChargeTargetLevelSettingType: 1 DAILY, 2 LONG_TRIP, 3 CUSTOM.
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
    requires_charging = True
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
        # Send the current level with the new mode; the car applies its own preset.
        res = await self.coordinator.client.set_target_soc(level, TARGET_SOC_MODES[option])
        self.coordinator.note_command("set_target_soc", res)
        raise_if_command_failed(res, "Target SoC mode")
        await self.coordinator.async_request_refresh()
