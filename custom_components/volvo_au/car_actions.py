"""The set_charge_timer, clear_charge_timer, start_climate and charge location actions (EXPERIMENTAL).

Ported from Polestar C3's actions of the same names. They send the same messages as the Charging schedule switch and
times, and the Climate switch: SetGlobalChargeTimer and ClimatizationStart. Like set_climate_timer they are
integration actions targeting the car, or any of its entities, so the car as a target sends one command, not one per
entity.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from . import climate, senpai
from .const import DOMAIN
from .powertrain import capability
from .schedule import async_change_schedule
from .timer_actions import _target_car

SET_CHARGE_TIMER = "set_charge_timer"
CLEAR_CHARGE_TIMER = "clear_charge_timer"
START_CLIMATE = "start_climate"
CREATE_CHARGE_LOCATION = "create_charge_location"
UPDATE_CHARGE_LOCATION = "update_charge_location"
DELETE_CHARGE_LOCATION = "delete_charge_location"
SEND_DESTINATION = "send_destination"
ACTIONS = (
    SET_CHARGE_TIMER, CLEAR_CHARGE_TIMER, START_CLIMATE,
    CREATE_CHARGE_LOCATION, UPDATE_CHARGE_LOCATION, DELETE_CHARGE_LOCATION,
)
# The order update_charge_location sends the settings in, as Polestar C3 does.
_LOCATION_SETTINGS = ("alias", "amp_limit", "minimum_soc", "optimised_charging")

_HEATING = ("off", "level1", "level2", "level3")


def _schemas() -> dict[str, vol.Schema]:
    target = {
        vol.Optional("entity_id"): cv.entity_ids,
        vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
    }
    return {
        SET_CHARGE_TIMER: vol.Schema(
            {
                **target,
                vol.Optional("start_time"): cv.time,
                vol.Optional("stop_time"): cv.time,
                vol.Optional("enabled"): cv.boolean,
            }
        ),
        CLEAR_CHARGE_TIMER: vol.Schema(target),
        START_CLIMATE: vol.Schema(
            {
                **target,
                vol.Optional("temperature"): vol.Coerce(float),
                **{vol.Optional(name): vol.In(_HEATING) for name in climate.SEATS},
            }
        ),
        CREATE_CHARGE_LOCATION: vol.Schema(
            {
                **target,
                vol.Required("alias"): vol.All(cv.string, vol.Length(min=1)),
                vol.Optional("amp_limit", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=80)),
                vol.Optional("minimum_soc", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                vol.Optional("optimised_charging", default=False): cv.boolean,
            }
        ),
        UPDATE_CHARGE_LOCATION: vol.Schema(
            {
                **target,
                vol.Required("location_id"): cv.string,
                vol.Optional("alias"): vol.All(cv.string, vol.Length(min=1)),
                vol.Optional("amp_limit"): vol.All(vol.Coerce(int), vol.Range(min=0, max=80)),
                vol.Optional("minimum_soc"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                vol.Optional("optimised_charging"): cv.boolean,
            }
        ),
        DELETE_CHARGE_LOCATION: vol.Schema({**target, vol.Required("location_id"): cv.string}),
    }


def async_register(hass: HomeAssistant) -> None:
    """Register the actions once, for every car."""
    if hass.services.has_service(DOMAIN, START_CLIMATE):
        return
    handlers = {
        SET_CHARGE_TIMER: async_set_charge_timer,
        CLEAR_CHARGE_TIMER: async_clear_charge_timer,
        START_CLIMATE: async_start_climate,
        CREATE_CHARGE_LOCATION: async_create_charge_location,
        UPDATE_CHARGE_LOCATION: async_update_charge_location,
        DELETE_CHARGE_LOCATION: async_delete_charge_location,
    }
    for name, schema in _schemas().items():

        async def handle(call: ServiceCall, fn: Any = handlers[name]) -> None:
            await fn(hass, dict(call.data))

        hass.services.async_register(DOMAIN, name, handle, schema=schema)


def async_register_send_destination(hass: HomeAssistant, coordinator: Any) -> None:
    """Register send_destination once a car that says it takes destinations is set up; else it isn't offered."""
    if capability(coordinator.car_info, senpai.FLAG) is not True or hass.services.has_service(DOMAIN, SEND_DESTINATION):
        return

    async def handle(call: ServiceCall) -> dict[str, Any]:
        return await async_send_destination(hass, dict(call.data))

    schema = vol.Schema(
        {
            vol.Optional("entity_id"): cv.entity_ids,
            vol.Optional("device_id"): vol.All(cv.ensure_list, [cv.string]),
            vol.Required("latitude"): vol.All(vol.Coerce(float), vol.Range(min=-90, max=90)),
            vol.Required("longitude"): vol.All(vol.Coerce(float), vol.Range(min=-180, max=180)),
            vol.Required("name"): vol.All(cv.string, vol.Length(min=1)),
        }
    )
    hass.services.async_register(
        DOMAIN, SEND_DESTINATION, handle, schema=schema, supports_response=SupportsResponse.OPTIONAL
    )


def async_unregister(hass: HomeAssistant) -> None:
    for name in (*ACTIONS, SEND_DESTINATION):
        if hass.services.has_service(DOMAIN, name):
            hass.services.async_remove(DOMAIN, name)


# ----- charging schedule -----


def _require_charge_timer(coordinator: Any) -> None:
    if not getattr(coordinator.client, "has_charging", True):
        raise ServiceValidationError("This car has no charging, so it has no charging schedule")
    if capability(coordinator.car_info, "supportsGlobalChargeTimer") is False:
        raise ServiceValidationError("This car says it has no charging schedule")


async def async_set_charge_timer(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Set the daily charging window: start, stop and on or off in one call, keeping whatever is not given."""
    coordinator = _target_car(hass, data)
    _require_charge_timer(coordinator)
    if all(data.get(field) is None for field in ("start_time", "stop_time", "enabled")):
        raise ServiceValidationError("Give at least one of start_time, stop_time or enabled")

    def change(current: dict[str, Any] | None) -> dict[str, Any]:
        if current is None and (data.get("start_time") is None or data.get("stop_time") is None):
            raise ServiceValidationError(
                "The charging schedule hasn't been read from the car yet: give both start_time and stop_time"
            )
        schedule = dict(current or {"enabled": True})
        if (start := data.get("start_time")) is not None:
            schedule["start_h"], schedule["start_m"] = start.hour, start.minute
        if (stop := data.get("stop_time")) is not None:
            schedule["end_h"], schedule["end_m"] = stop.hour, stop.minute
        if data.get("enabled") is not None:
            schedule["enabled"] = bool(data["enabled"])
        return schedule

    await async_change_schedule(coordinator, "Set charging schedule", change)


async def async_clear_charge_timer(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Switch the charging schedule off. The car keeps the times, as the app does."""
    coordinator = _target_car(hass, data)
    _require_charge_timer(coordinator)

    def change(current: dict[str, Any] | None) -> dict[str, Any]:
        if current is None:
            raise ServiceValidationError("The charging schedule hasn't been read from the car yet: try again shortly")
        return {**current, "enabled": False}

    await async_change_schedule(coordinator, "Clear charging schedule", change)


# ----- start climate -----


def climate_request(coordinator: Any, data: dict[str, Any]) -> tuple[float | None, dict[str, str]]:
    """The temperature and heating levels to send: what the action gives, else the car's saved climate settings.

    Settings the car's record says it doesn't support are refused, not quietly dropped.
    """
    car = coordinator.car_info
    temperature = data.get("temperature")
    if temperature is not None:
        if not climate.supported(car, climate.TEMPERATURE_FLAG):
            raise ServiceValidationError("This car doesn't take a temperature when the climate is started remotely")
        low, high = climate.temperature_limits(car)
        if not low <= temperature <= high:
            raise ServiceValidationError(f"Temperature must be between {low:g} and {high:g} °C")
    else:
        temperature = getattr(coordinator, "climate_temperature", None)
    seats = dict(getattr(coordinator, "climate_seats", None) or {})
    for name, (flag, levels_key, _field) in climate.SEATS.items():
        level = data.get(name)
        if level is None:
            continue
        label = name.replace("_", " ")
        if not climate.supported(car, flag):
            raise ServiceValidationError(f"This car doesn't take a {label} setting when the climate is started remotely")
        if level not in climate.seat_options(car, levels_key):
            raise ServiceValidationError(f"This car has no {level} for the {label}")
        seats[name] = level
    return temperature, seats


async def async_start_climate(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Start the parking climate, with a temperature and heating levels for cars that take them.

    Unlike the Climate switch it is sent while the climate already runs, so it can change the settings of a running
    climate (the car restarts its run time, as with the Polestar app).
    """
    from .button import raise_if_command_failed
    from .online import ensure_car_online

    coordinator = _target_car(hass, data)
    if capability(coordinator.car_info, "supportsParkingClimatization") is False:
        raise ServiceValidationError("This car says it has no remote climate")
    temperature, seats = climate_request(coordinator, data)
    ensure_car_online(coordinator)
    res = await coordinator.async_send_climate_start(temperature, seats or None)
    coordinator.note_command("climatization_start", res)
    raise_if_command_failed(res, "Start climate")


# ----- saved charge locations -----


def _require_charging(coordinator: Any) -> None:
    if not getattr(coordinator.client, "has_charging", True):
        raise ServiceValidationError("This car has no charging, so it has no charge locations")


def saved_locations(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The car's saved charge locations, including ones the car hasn't confirmed yet."""
    locations = (data or {}).get("charge_locations") or {}
    if not isinstance(locations, dict):
        return []
    return [
        loc for key in ("chargeLocations", "pendingChargeLocations") for loc in (locations.get(key) or [])
        if isinstance(loc, dict)
    ]


def _require_saved_locations(coordinator: Any) -> list[dict[str, Any]]:
    """The car's saved locations; refuse until it has one.

    The car record has no flag for charge locations (a car whose app offers none can still give a maximum of 20),
    so a car that has given at least one saved location is the only sign it really supports them. Save the first
    one in the app.
    """
    saved = saved_locations(coordinator.data or {})
    if not saved:
        raise ServiceValidationError(
            "This car has no saved charge locations. Save one in the Volvo Cars app first; until then the car "
            "may not support them."
        )
    return saved


def _known_location(coordinator: Any, location_id: str) -> dict[str, Any]:
    """The saved location with this id. Refuse an id the car doesn't have, so a typo can't change another one."""
    saved = _require_saved_locations(coordinator)
    match = next((loc for loc in saved if loc.get("locationId") == location_id), None)
    if match is None:
        names = ", ".join(f"{loc.get('locationAlias') or '?'} ({loc.get('locationId')})" for loc in saved)
        raise ServiceValidationError(f"This car has no saved charge location with id {location_id}. Saved: {names}.")
    return match


async def _send_location_change(coordinator: Any, method: str, label: str, *args: Any, **kwargs: Any) -> None:
    from .button import raise_if_command_failed

    res = await getattr(coordinator.client, method)(*args, **kwargs)
    coordinator.note_command(method, res)
    raise_if_command_failed(res, label)


async def async_create_charge_location(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Save the car's current position as a charge location with its own settings."""
    coordinator = _target_car(hass, data)
    _require_charging(coordinator)
    _require_saved_locations(coordinator)
    await _send_location_change(
        coordinator, "create_charge_location", "Create charge location", data["alias"],
        amp_limit=data.get("amp_limit", 0), minimum_soc=data.get("minimum_soc", 0),
        optimised_charging=bool(data.get("optimised_charging", False)),
    )
    await coordinator.async_request_refresh()


async def async_update_charge_location(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Change a saved charge location. Only the settings given are sent, one message each."""
    coordinator = _target_car(hass, data)
    _require_charging(coordinator)
    changes = [(name, data[name]) for name in _LOCATION_SETTINGS if data.get(name) is not None]
    if not changes:
        raise ServiceValidationError("Give at least one of alias, amp_limit, minimum_soc or optimised_charging")
    location_id = data["location_id"]
    _known_location(coordinator, location_id)
    for name, value in changes:
        await _send_location_change(
            coordinator, "update_charge_location", f"Update charge location ({name})", location_id, name, value,
            what=f"Update charge location ({name})",
        )
    await coordinator.async_request_refresh()


async def async_delete_charge_location(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Delete a saved charge location, only one the car has."""
    coordinator = _target_car(hass, data)
    _require_charging(coordinator)
    location_id = data["location_id"]
    _known_location(coordinator, location_id)
    await _send_location_change(coordinator, "delete_charge_location", "Delete charge location", location_id)
    await coordinator.async_request_refresh()


# ----- send to car -----


async def async_send_destination(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Send a place to the car's navigation (EXPERIMENTAL: no delivery seen yet). Returns Volvo's last status."""
    from .button import raise_if_command_failed
    from .online import ensure_car_online

    coordinator = _target_car(hass, data)
    if capability(coordinator.car_info, senpai.FLAG) is not True:
        raise ServiceValidationError("This car doesn't say it takes destinations from the app")
    ensure_car_online(coordinator)
    res = await coordinator.client.send_destination(data["latitude"], data["longitude"], data["name"])
    coordinator.note_command("send_destination", res)
    raise_if_command_failed(res, "Send destination")
    return {"status": res.get("status")}
