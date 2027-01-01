"""Volvo C3 integration setup."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_APP_INSTALLATION_ID,
    CONF_DPOP_PRIVATE_KEY_PEM,
    CONF_MODEL_NAME,
    CONF_MODEL_YEAR,
    CONF_REFRESH_TOKEN,
    CONF_ACTIVE_INTERVAL,
    CONF_IDLE_INTERVAL,
    CONF_CLIMATE_TIMERS,
    CONF_DRIVING_JOURNAL,
    CONF_LIVE_UPDATES,
    CONF_SETTINGS_INTERVAL,
    DEFAULT_SETTINGS_MINUTES,
    CONF_REGISTRATION_PLATE,
    CONF_VIN,
    DEFAULT_APP_INSTALLATION_ID,
    DOMAIN,
    POLL_ACTIVE,
    POLL_IDLE,
)
from .zone_only import CONF_ADDRESS_LOOKUP, CONF_ZONE_ONLY
from .coordinator import VolvoCoordinator
from . import car_actions, timer_actions
from .polltiers import migrated_interval_options
from .redact import vin_tail
from .volvo_api import VolvoClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.LOCK,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TIME,
    Platform.DEVICE_TRACKER,
    Platform.UPDATE,
]


def _migrate_parked_location_tracker(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The Location tracker became Parked location. Keep its history and settings, and move an unchanged entity ID."""
    registry = er.async_get(hass)
    prefix = f"{DOMAIN}_{entry.data.get(CONF_VIN)}_"
    entity_id = registry.async_get_entity_id("device_tracker", DOMAIN, f"{prefix}location")
    if entity_id is None:
        return
    changes: dict[str, str] = {"new_unique_id": f"{prefix}parked_location", "translation_key": "parked_location"}
    if entity_id.endswith("_location") and not entity_id.endswith("_parked_location"):
        new_entity_id = f"{entity_id.removesuffix('_location')}_parked_location"
        if registry.async_get(new_entity_id) is None:
            changes["new_entity_id"] = new_entity_id
    registry.async_update_entity(entity_id, **changes)


def _migrate_old_default_intervals(hass: HomeAssistant, entry: ConfigEntry) -> None:
    options = migrated_interval_options(dict(entry.options), POLL_IDLE, POLL_ACTIVE)
    if options is None:
        return
    if (options[CONF_IDLE_INTERVAL], options[CONF_ACTIVE_INTERVAL]) != (
        entry.options.get(CONF_IDLE_INTERVAL), entry.options.get(CONF_ACTIVE_INTERVAL)
    ):
        _LOGGER.info("Poll intervals moved from the old defaults (300/60 s) to the new ones (%s/%s s)", POLL_IDLE, POLL_ACTIVE)
    hass.config_entries.async_update_entry(entry, options=options)


def _migrate_climate_timers_option(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Climate timers became an option (off by default) in 0.5.16b6. Keep them on for anyone using a timer calendar."""
    if CONF_CLIMATE_TIMERS in entry.options:
        return
    prefix = f"{DOMAIN}_{entry.data.get(CONF_VIN)}_parking_climate_timer_"
    in_use = any(
        e.unique_id.startswith(prefix) and e.disabled_by is None
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    )
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_CLIMATE_TIMERS: in_use})
    if in_use:
        _LOGGER.info("Climate timers are now an option; left on because a timer calendar is in use")


def _enable_climate_timer_slots(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Empty timer slots used to be added disabled; they are now hidden instead, and shown when they hold a timer.

    Enables the slots the integration disabled (not ones the user disabled) and hides them until their timer is read.
    """
    if not entry.options.get(CONF_CLIMATE_TIMERS):
        return
    vin = entry.data.get(CONF_VIN)
    prefixes = (f"{DOMAIN}_{vin}_climate_timer_", f"{DOMAIN}_{vin}_parking_climate_timer_")
    registry = er.async_get(hass)
    for e in er.async_entries_for_config_entry(registry, entry.entry_id):
        if e.unique_id.startswith(prefixes) and e.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(e.entity_id, disabled_by=None, hidden_by=er.RegistryEntryHider.INTEGRATION)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry."""
    data = entry.data
    session = async_get_clientsession(hass)

    client = VolvoClient(
        session,
        vin=data[CONF_VIN],
        dpop_key_pem=data[CONF_DPOP_PRIVATE_KEY_PEM],
        refresh_token=data[CONF_REFRESH_TOKEN],
        app_installation_id=data.get(
            CONF_APP_INSTALLATION_ID, DEFAULT_APP_INSTALLATION_ID
        ),
    )

    # Persist rotated refresh tokens back into the config entry
    def _on_refresh_rotated(new_refresh: str) -> None:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_REFRESH_TOKEN: new_refresh},
        )

    client.set_token_updated_callback(_on_refresh_rotated)

    # One-off migration: entries created before model/registration info was
    # persisted (see config_flow.py's _finish_with_vin) won't have it yet.
    # Backfill it from list_cars() so the device page isn't stuck on the
    # generic "Volvo EV" fallback until the integration is removed and
    # re-added.
    if data.get(CONF_MODEL_NAME) is None:
        data = await _migrate_model_info(hass, entry, client, data)

    _migrate_old_default_intervals(hass, entry)
    _migrate_parked_location_tracker(hass, entry)
    _migrate_climate_timers_option(hass, entry)
    _enable_climate_timer_slots(hass, entry)

    car_info = await _fetch_car_info(client, data[CONF_VIN])

    coordinator = VolvoCoordinator(
        hass,
        client,
        model_name=data.get(CONF_MODEL_NAME),
        model_year=data.get(CONF_MODEL_YEAR),
        # An override typed in the options wins over the plate Volvo reports.
        registration_plate=entry.options.get(CONF_REGISTRATION_PLATE) or data.get(CONF_REGISTRATION_PLATE),
        car_info=car_info,
        idle_interval=entry.options.get(CONF_IDLE_INTERVAL, POLL_IDLE),
        active_interval=entry.options.get(CONF_ACTIVE_INTERVAL, POLL_ACTIVE),
        live_updates=entry.options.get(CONF_LIVE_UPDATES, True),
        driving_journal=entry.options.get(CONF_DRIVING_JOURNAL, False),
        climate_timers=entry.options.get(CONF_CLIMATE_TIMERS, False),
        settings_minutes=entry.options.get(CONF_SETTINGS_INTERVAL, DEFAULT_SETTINGS_MINUTES),
        zone_only=entry.options.get(CONF_ZONE_ONLY, False),
        address_lookup=entry.options.get(CONF_ADDRESS_LOOKUP, True),
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    timer_actions.async_register(hass)
    car_actions.async_register(hass)
    car_actions.async_register_send_destination(hass, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.async_start_streams()
    entry.async_on_unload(coordinator.async_stop_streams)
    # The listener also fires when a rotated refresh token is saved to entry.data, so only
    # reload when the options (plate override, poll intervals) actually changed.
    options_at_setup = dict(entry.options)

    async def _async_options_updated(hass: HomeAssistant, updated: ConfigEntry) -> None:
        if dict(updated.options) != options_at_setup:
            await hass.config_entries.async_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True



async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            timer_actions.async_unregister(hass)
            car_actions.async_unregister(hass)
    return unloaded


async def _fetch_car_info(client: VolvoClient, vin: str) -> dict | None:
    """The car's own record (powertrain, capabilities). Best effort: ``None`` on any failure."""
    try:
        cars = await client.list_cars()
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Could not read the car record", exc_info=True)
        return None
    return next((c for c in cars if isinstance(c, dict) and c.get("vin") == vin), None)


async def _migrate_model_info(
    hass: HomeAssistant,
    entry: ConfigEntry,
    client: VolvoClient,
    data: dict,
) -> dict:
    """Backfill model_name/model_year/registration_plate for entries set up
    before this data was persisted. Best-effort: any failure (offline,
    auth not ready yet, unexpected API shape) just leaves the entry as-is
    and setup continues using the generic device name/model fallback.
    """
    try:
        cars = await client.list_cars()
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Model info migration: list_cars() failed", exc_info=True)
        return data

    car = next((c for c in cars if c.get("vin") == data[CONF_VIN]), None)
    if car is None:
        _LOGGER.debug(
            "Model info migration: car %s not found in list_cars() response",
            vin_tail(data[CONF_VIN]),
        )
        return data

    new_data = {
        **entry.data,
        CONF_MODEL_NAME: car.get("modelName"),
        CONF_MODEL_YEAR: car.get("modelYear"),
        CONF_REGISTRATION_PLATE: car.get("registrationPlate"),
    }
    hass.config_entries.async_update_entry(entry, data=new_data)
    _LOGGER.info(
        "Backfilled model info for %s: %s %s",
        vin_tail(data[CONF_VIN]),
        car.get("modelName"),
        car.get("modelYear"),
    )
    return new_data
