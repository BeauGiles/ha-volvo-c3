"""Volvo C3 sensor platform."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    MATCH_ALL,
    PERCENTAGE,
    UnitOfVolume,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfLength,
    UnitOfPower,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
)
import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.util import dt as dt_util

from . import air_quality as aq
from . import chronos, climate, engine_start, images, ota
from . import climate_timers as ct
from . import preconditioning
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity, async_gate_unsupported, async_remove_registered_entities
from . import journal
from .zone_only import AWAY
from .online import car_status, status_detail, status_text
from .commands import LAST_COMMAND_RESULTS
from .volvo_api import VolvoApiError
from .powertrain import capability, flatten_attributes, build_week, drivetrain_type, engine_type, structure_week, tyre_pressure_kpa
from .powertrain import battery_capacity_kwh as car_battery_capacity_kwh
from .powertrain import fuel_tank_litres, is_charging


def _path(snap: dict[str, Any], *keys: str) -> Any:
    cur: Any = snap
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


_LOGGER = logging.getLogger(__name__)

# The states of the three enum sensors. The stored state is the lowercase key; strings.json turns it into text
# such as "Smart charging paused" for display.
CHARGING_STATUS_OPTIONS = (
    "charging", "idle", "scheduled", "discharging", "error", "smart_charging", "done", "smart_charging_paused",
    # Only in chargingStatusV2, which the sensor reads first.
    "charge_level_is_good_to_go", "charging_is_en_route", "charging_towards_min_soc",
    "scheduled_charging_cannot_complete", "scheduled_charging_will_complete",
    "discharging_v2h", "discharging_v2l", "smart_charging_will_not_finish",
)
CHARGER_CONNECTION_OPTIONS = ("connected", "disconnected", "fault")
CHARGING_TYPE_OPTIONS = ("none", "ac", "dc", "wireless")
COLD_BATTERY_STATUS_OPTIONS = ("normal", "cold_predicted", "cold_and_low_soc_predicted", "cold", "cold_and_low_soc")
UNAVAILABLE_REASON_OPTIONS = (
    "none", "no_internet", "power_saving_mode", "car_in_use", "ota_installation_in_progress",
    "stolen_vehicle_tracking_in_progress", "service_mode_active",
)
CHARGER_POWER_STATUS_OPTIONS = ("no_power", "initializing", "available_but_inactive", "providing_power", "fault")
USAGE_MODE_OPTIONS = ("abandoned", "inactive", "convenience", "active", "driving", "engine_on", "engine_off")
_reported_unknown: set[str] = set()


def _discharge_value(snap: dict[str, Any], field: str) -> float | None:
    """A value from the battery's discharge info. Proto3 JSON leaves a zero out, so a field missing from a
    discharge info that is there reads 0."""
    info = _path(snap, "battery", "battery", "dischargeInfo")
    if not isinstance(info, dict):
        return None
    try:
        return round(float(info.get(field) or 0), 2)
    except (TypeError, ValueError):
        return None


def _enum_state(raw: Any, options: tuple[str, ...], *prefixes: str) -> str | None:
    """Turn a backend enum such as ``CHARGING_STATUS_V2_IDLE`` into its option key (``idle``).

    Home Assistant rejects an enum sensor state that is not one of its options, so a value we do not know
    (or ``UNSPECIFIED``) gives no state, and is logged once so it can be added.
    ``prefixes`` are tried in order; the first that matches is stripped (V1/V2 naming drift).
    """
    if not isinstance(raw, str) or not raw:
        return None
    key = raw
    for prefix in prefixes:
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    key = key.strip().lower()
    if key in options:
        return key
    if key not in ("unspecified", "unknown") and raw not in _reported_unknown:
        _reported_unknown.add(raw)
        _LOGGER.warning("Volvo reported the state %s, which this integration does not know; showing no state", raw)
    return None


def charge_minutes(snap: dict[str, Any], field: str) -> int | None:
    """A charge-time estimate from the battery reply, or 0 when the reply arrived without it.

    Volvo sends the reply as JSON, which leaves out fields whose value is 0 (not charging), so a missing
    estimate in a reply that has data means 0 minutes.
    """
    record = _path(snap, "battery", "battery")
    if not isinstance(record, dict) or not record:
        return None
    value = record.get(field)
    return 0 if value is None else value


def charger_power_status_raw(snap: dict[str, Any]) -> Any:
    """Volvo's charger power status, with its own names for two states read as the ones the sensor uses:
    ``NO_POWER_AVAILABLE`` is ``no_power`` and ``POWER_AVAILABLE_BUT_NOT_ACTIVATED`` is ``available_but_inactive``
    (an XC40 just plugged in, 22 Dec 2026)."""
    raw = _path(snap, "battery", "battery", "chargerPowerStatus")
    if isinstance(raw, str) and raw.endswith("NO_POWER_AVAILABLE"):
        return raw[: -len("_AVAILABLE")]
    if raw == "CHARGER_POWER_STATUS_POWER_AVAILABLE_BUT_NOT_ACTIVATED":
        return "CHARGER_POWER_STATUS_AVAILABLE_BUT_INACTIVE"
    return raw


def unavailable_reason(snap: dict[str, Any]) -> str | None:
    """Why the car cannot be reached, or ``none`` while it is available."""
    avail = _path(snap, "availability", "availability")
    if not isinstance(avail, dict) or not avail:
        return None
    if avail.get("availabilityStatus") == "AVAILABILITY_STATUS_AVAILABLE":
        return "none"
    return _enum_state(avail.get("unavailableReason"), UNAVAILABLE_REASON_OPTIONS, "UNAVAILABLE_REASON_")


def _climate(snap: dict[str, Any]) -> dict[str, Any] | None:
    """The car's parkingClimatization record, or None when Volvo has not sent one."""
    pc = _path(snap, "parking_climatization", "parkingClimatization")
    return pc if isinstance(pc, dict) and pc else None


# WeatherProtos.WeatherCondition in the Volvo app (the app's names).
WEATHER_CONDITIONS = {1: "Cloudy", 2: "Partly cloudy", 3: "Sunny", 4: "Rainy", 5: "Snowy"}


# The same codes as enum sensor states (0 not sent, 6 unknown: no state).
WEATHER_CONDITION_OPTIONS = {1: "cloudy", 2: "partly_cloudy", 3: "sunny", 4: "rainy", 5: "snowy"}


def weather_condition(code: Any) -> str | None:
    """The weather service's condition at the car (cloudy, partly cloudy, sunny, rainy, snowy), or None."""
    if isinstance(code, bool) or not isinstance(code, int):
        return None
    return WEATHER_CONDITION_OPTIONS.get(code)


def weather_condition_attributes(code: Any) -> dict[str, Any]:
    """The weather service's condition at the car, as its code and its name. Nothing when it sends none."""
    if isinstance(code, bool) or not isinstance(code, int) or code <= 0:
        return {}
    return {"condition_code": code, "condition": WEATHER_CONDITIONS.get(code)}


def climate_running_status(snap: dict[str, Any]) -> str | None:
    """``active``, ``start_attempt`` (Volvo's PENDING), ``idle`` (off) or ``undefined`` (the car didn't say)."""
    return climate.running_status(_climate(snap))


def climate_request_type(snap: dict[str, Any]) -> str | None:
    """What started the climate (car, app, timer, keep climate); ``undefined`` while it is not running."""
    return climate.start_reason(_climate(snap))


def climate_action(snap: dict[str, Any]) -> str | None:
    """Off, or heating, cooling or ventilating while the climate runs."""
    return climate.action_state(_climate(snap))


def climate_minutes_left(snap: dict[str, Any]) -> int | None:
    """Minutes of climate left while it runs, 0 when it is off."""
    status = climate_running_status(snap)
    if status is None:
        return None
    if status not in ("active", "start_attempt"):
        return 0
    left = (_climate(snap) or {}).get("runtimeLeftMinutes")
    return int(left) if isinstance(left, (int, float)) or (isinstance(left, str) and left.isdigit()) else None


def _round1(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return round(float(v), 1)
    return None


def _epoch_to_dt(seconds: Any) -> datetime | None:
    if seconds in (None, 0, "0"):
        return None
    try:
        return datetime.fromtimestamp(int(seconds), tz=UTC)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, kw_only=True)
class VolvoSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]
    # Attributes from the polled data and the car record: (data, car_info) -> attributes.
    attrs_fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None
    requires_combustion_engine: bool = False
    requires_engine_remote_start: bool = False
    requires_capability: str | None = None
    requires_data: str | None = None
    requires_charging: bool = False


def _charging_inlet(snap: dict[str, Any]) -> dict[str, Any]:
    """{inlet_type, supports_ac_charging, supports_dc_charging} from the gRPC car record, or {} (see chronos)."""
    inlet = (snap.get("software_installed") or {}).get("charging_inlet")
    return inlet if isinstance(inlet, dict) else {}


def _avg_consumption_bug(snap: dict[str, Any]) -> bool:
    """True when the car record flags this car's average electric consumption as wrong (see chronos)."""
    return (snap.get("software_installed") or {}).get("avg_consumption_bug") is True


def _tyre(wheel: str, label: str) -> VolvoSensorDescription:
    return VolvoSensorDescription(
        key=f"tyre_{wheel}_pressure",
        requires_capability="reportsAbsoluteTyrePressure",
        translation_key=f"tyre_{wheel}_pressure",
        icon="mdi:tire",
        native_unit_of_measurement=UnitOfPressure.KPA,
        suggested_unit_of_measurement=UnitOfPressure.PSI,
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda s: tyre_pressure_kpa((s.get("health") or {}).get("health"), wheel),
    )


SENSORS: tuple[VolvoSensorDescription, ...] = (
    # Battery
    VolvoSensorDescription(
        key="battery_soc",
        requires_charging=True,
        translation_key="battery_soc",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "battery", "battery", "batteryChargeLevelPercentage"),
    ),
    VolvoSensorDescription(
        key="range_km",
        requires_charging=True,
        requires_capability="reportsElectricRange",
        translation_key="range_km",
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "battery", "battery", "estimatedDistanceToEmptyKm"),
    ),
    VolvoSensorDescription(
        key="time_to_full",
        requires_charging=True,
        translation_key="time_to_full",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: charge_minutes(s, "estimatedChargingTimeToFullMinutes"),
    ),
    # Battery fields 9 and 19, as in the Volvo app.
    VolvoSensorDescription(
        key="time_to_target",
        requires_charging=True,
        translation_key="time_to_target",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        # 0 means no trip needs a charge (seen on every charge so far), so it shows as unknown.
        value_fn=lambda s: charge_minutes(s, "estimatedChargingTimeMinutesToTargetDistance") or None,
    ),
    VolvoSensorDescription(
        key="time_to_min_soc",
        requires_charging=True,
        translation_key="time_to_min_soc",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        # 0 means nothing is charging towards a minimum SoC, so it shows as unknown.
        value_fn=lambda s: charge_minutes(s, "estimatedChargingTimeMinutesToMinimumSoc") or None,
    ),
    VolvoSensorDescription(
        key="charging_status",
        requires_charging=True,
        translation_key="charging_status",
        icon="mdi:power-plug-battery",
        device_class=SensorDeviceClass.ENUM,
        options=list(CHARGING_STATUS_OPTIONS),
        value_fn=lambda s: _enum_state(
            _path(s, "battery", "battery", "chargingStatusV2")
            or _path(s, "battery", "battery", "chargingStatus"),
            CHARGING_STATUS_OPTIONS,
            "CHARGING_STATUS_V2_",
            "CHARGING_STATUS_",
        ),
    ),
    VolvoSensorDescription(
        key="charger_connection",
        requires_charging=True,
        translation_key="charger_connection",
        icon="mdi:ev-plug-type2",
        device_class=SensorDeviceClass.ENUM,
        options=list(CHARGER_CONNECTION_OPTIONS),
        value_fn=lambda s: _enum_state(
            _path(s, "battery", "battery", "chargerConnectionStatus"),
            CHARGER_CONNECTION_OPTIONS,
            "CHARGER_CONNECTION_STATUS_",
        ),
    ),
    # Battery fields 17 and 26. Hidden when the car's battery reply never has them.
    VolvoSensorDescription(
        key="cold_battery_status",
        requires_charging=True,
        translation_key="cold_battery_status",
        icon="mdi:snowflake-thermometer",
        device_class=SensorDeviceClass.ENUM,
        options=list(COLD_BATTERY_STATUS_OPTIONS),
        requires_data="battery.coldBatteryStatus",
        value_fn=lambda s: _enum_state(
            _path(s, "battery", "battery", "coldBatteryStatus"), COLD_BATTERY_STATUS_OPTIONS, "COLD_BATTERY_STATUS_"
        ),
    ),
    # Manual preconditioning (EXPERIMENTAL): only for a car whose record says it has it.
    VolvoSensorDescription(
        key="manual_preconditioning_status",
        requires_charging=True,
        translation_key="manual_preconditioning_status",
        icon="mdi:heat-wave",
        device_class=SensorDeviceClass.ENUM,
        options=list(preconditioning.STATUS.values()),
        value_fn=lambda s: _path(s, "manual_preconditioning", "status"),
    ),
    # Battery field 27, discharge info: what a cold battery can give now (energy available, the gain once it has
    # warmed up, the power limit). Hidden when the car's battery reply never has it; thanks to Hisingen
    # (NicolasKheirallah/Hisingen) for the units.
    VolvoSensorDescription(
        key="discharge_energy_available",
        requires_charging=True,
        translation_key="discharge_energy_available",
        icon="mdi:battery-snowflake",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        requires_data="battery.dischargeInfo",
        value_fn=lambda s: _discharge_value(s, "energyAvailable"),
    ),
    VolvoSensorDescription(
        key="discharge_energy_increase",
        requires_charging=True,
        translation_key="discharge_energy_increase",
        icon="mdi:battery-plus-variant",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        requires_data="battery.dischargeInfo",
        value_fn=lambda s: _discharge_value(s, "energyAvailableIncrease"),
    ),
    VolvoSensorDescription(
        key="discharge_power_limit",
        requires_charging=True,
        translation_key="discharge_power_limit",
        icon="mdi:speedometer-slow",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        requires_data="battery.dischargeInfo",
        value_fn=lambda s: _discharge_value(s, "powerLimit"),
    ),
    VolvoSensorDescription(
        key="charging_type",
        requires_charging=True,
        translation_key="charging_type",
        icon="mdi:ev-station",
        device_class=SensorDeviceClass.ENUM,
        options=list(CHARGING_TYPE_OPTIONS),
        requires_data="battery.chargingType",
        value_fn=lambda s: _enum_state(_path(s, "battery", "battery", "chargingType"), CHARGING_TYPE_OPTIONS, "CHARGING_TYPE_"),
    ),
    VolvoSensorDescription(
        key="charger_power_status",
        requires_charging=True,
        translation_key="charger_power_status",
        icon="mdi:power-plug-outline",
        device_class=SensorDeviceClass.ENUM,
        options=list(CHARGER_POWER_STATUS_OPTIONS),
        requires_data="battery.chargerPowerStatus",
        value_fn=lambda s: _enum_state(
            charger_power_status_raw(s), CHARGER_POWER_STATUS_OPTIONS, "CHARGER_POWER_STATUS_"
        ),
    ),
    VolvoSensorDescription(
        key="charging_power",
        requires_charging=True,
        translation_key="charging_power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "battery", "battery", "chargingPowerWatts"),
    ),
    VolvoSensorDescription(
        key="charging_current",
        requires_charging=True,
        translation_key="charging_current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "battery", "battery", "chargingCurrentAmps"),
    ),
    VolvoSensorDescription(
        key="charging_voltage",
        requires_charging=True,
        translation_key="charging_voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "battery", "battery", "chargingVoltageVolts"),
    ),
    VolvoSensorDescription(
        key="avg_consumption",
        requires_charging=True,
        requires_capability="reportsAvgElectricConsumption",
        translation_key="avg_consumption",
        icon="mdi:lightning-bolt",
        native_unit_of_measurement="kWh/100km",
        state_class=SensorStateClass.MEASUREMENT,
        # Unknown while Volvo flags this car's average as wrong (iOS app 7.7.0 shows it as unavailable then).
        value_fn=lambda s: None
        if _avg_consumption_bug(s)
        else _path(s, "battery", "battery", "averageEnergyConsumptionKwhPer100Km"),
        attrs_fn=lambda s, car: {"volvo_reports_wrong_value": True} if _avg_consumption_bug(s) else {},
    ),
    # Engine remote start (cars with an engine that report supportsEngineRemoteStart)
    VolvoSensorDescription(
        key="engine_remote_start_status",
        translation_key="engine_remote_start_status",
        icon="mdi:engine",
        requires_combustion_engine=True,
        requires_engine_remote_start=True,
        device_class=SensorDeviceClass.ENUM,
        options=list(engine_start.STATUS_OPTIONS),
        value_fn=engine_start.status,
        attrs_fn=lambda s, car: engine_start.attributes(s),
    ),
    VolvoSensorDescription(
        key="engine_remote_start_error",
        translation_key="engine_remote_start_error",
        icon="mdi:engine-off-outline",
        requires_combustion_engine=True,
        requires_engine_remote_start=True,
        device_class=SensorDeviceClass.ENUM,
        options=list(engine_start.ERROR_OPTIONS),
        value_fn=engine_start.error,
    ),
    # Fuel (petrol, diesel and plug-in hybrid cars; never created on an electric car)
    VolvoSensorDescription(
        key="fuel_amount",
        translation_key="fuel_amount",
        icon="mdi:gas-station",
        requires_combustion_engine=True,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=1,
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "fuel", "fuel", "fuelAmountLiters"),
    ),
    VolvoSensorDescription(
        key="fuel_range",
        translation_key="fuel_range",
        icon="mdi:gas-station-outline",
        requires_combustion_engine=True,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "fuel", "fuel", "distanceToEmptyKm"),
    ),
    VolvoSensorDescription(
        key="avg_fuel_consumption",
        translation_key="avg_fuel_consumption",
        icon="mdi:fuel",
        requires_combustion_engine=True,
        native_unit_of_measurement="L/100km",
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        # Field 3: the manual trip, like Average consumption (trip) on the battery side.
        value_fn=lambda s: _path(s, "fuel", "fuel", "averageFuelConsumptionLitersPer100Km"),
    ),
    VolvoSensorDescription(
        key="avg_fuel_consumption_auto",
        translation_key="avg_fuel_consumption_auto",
        icon="mdi:fuel",
        requires_combustion_engine=True,
        native_unit_of_measurement="L/100km",
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        # Field 6: the automatic trip (resets after the car has been parked for a while).
        value_fn=lambda s: _path(s, "fuel", "fuel", "averageFuelConsumptionLitersPer100KmAutomatic"),
    ),
    # Odometer
    VolvoSensorDescription(
        key="odometer_km",
        translation_key="odometer_km",
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: (
            (_path(s, "odometer", "odometer", "odometerMeters") or 0) / 1000.0
        ) or None,
    ),
    VolvoSensorDescription(
        key="trip_manual_km",
        translation_key="trip_manual_km",
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "odometer", "odometer", "tripMeterManualKm"),
    ),
    VolvoSensorDescription(
        key="trip_auto_km",
        translation_key="trip_auto_km",
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "odometer", "odometer", "tripMeterAutomaticKm"),
    ),
    VolvoSensorDescription(
        key="avg_speed",
        requires_capability="reportsAvgSpeed",
        translation_key="avg_speed",
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "odometer", "odometer", "averageSpeedKmPerHour"),
    ),
    VolvoSensorDescription(
        key="avg_speed_auto",
        requires_capability="reportsAvgSpeed",
        requires_data="odometer.averageSpeedKmPerHourAutomatic",
        translation_key="avg_speed_auto",
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "odometer", "odometer", "averageSpeedKmPerHourAutomatic"),
    ),
    # Usage / availability
    VolvoSensorDescription(
        key="unavailable_reason",
        translation_key="unavailable_reason",
        icon="mdi:cloud-alert",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=list(UNAVAILABLE_REASON_OPTIONS),
        value_fn=unavailable_reason,
    ),
    VolvoSensorDescription(
        key="usage_mode",
        translation_key="usage_mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=list(USAGE_MODE_OPTIONS),
        value_fn=lambda s: _enum_state(
            _path(s, "availability", "availability", "usageMode"),
            USAGE_MODE_OPTIONS,
            "USAGE_MODE_",
        ),
    ),
    # Outside temperature reported by Volvo's weather service
    VolvoSensorDescription(
        key="exterior_temperature",
        translation_key="exterior_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _round1(_path(s, "weather", "temperature_c")),
        attrs_fn=lambda s, car: weather_condition_attributes(_path(s, "weather", "condition_code")),
    ),
    VolvoSensorDescription(
        key="weather_condition",
        translation_key="weather_condition",
        device_class=SensorDeviceClass.ENUM,
        options=list(WEATHER_CONDITION_OPTIONS.values()),
        value_fn=lambda s: weather_condition(_path(s, "weather", "condition_code")),
        # Outside air quality and pollen (read hourly) ride along here rather than as a dozen sensors.
        attrs_fn=lambda s, car: aq.attributes(s.get("air_quality")),
    ),
    # Service / health
    VolvoSensorDescription(
        key="distance_to_service",
        translation_key="distance_to_service",
        icon="mdi:wrench-clock",
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "health", "health", "distanceToServiceKm"),
    ),
    VolvoSensorDescription(
        key="low_voltage_battery_level",
        translation_key="low_voltage_battery_level",
        requires_data="health.lowVoltageBatteryLevel",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: _path(s, "health", "health", "lowVoltageBatteryLevel"),
    ),
    VolvoSensorDescription(
        key="days_to_service",
        translation_key="days_to_service",
        icon="mdi:wrench-clock",
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "health", "health", "daysToService"),
    ),
    VolvoSensorDescription(
        key="engine_hours_to_service",
        translation_key="engine_hours_to_service",
        icon="mdi:engine",
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_combustion_engine=True,
        native_unit_of_measurement=UnitOfTime.HOURS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: _path(s, "health", "health", "engineHoursToService"),
    ),
    # Air purification
    VolvoSensorDescription(
        key="air_quality_index",
        requires_data="pre_cleaning",
        requires_capability="supportsAirPurificationInternalMeasurement",
        translation_key="air_quality_index",
        device_class=SensorDeviceClass.PM25,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="µg/m³",
        value_fn=lambda s: _path(s, "pre_cleaning", "preCleaning", "measuredParticulateMatter25"),
    ),
    # Climate (parkingClimatization).
    VolvoSensorDescription(
        key="climate_running_status",
        requires_data="parking_climatization",
        requires_capability="supportsParkingClimatization",
        translation_key="climate_running_status",
        icon="mdi:air-conditioner",
        device_class=SensorDeviceClass.ENUM,
        options=list(climate.RUNNING_STATUS_OPTIONS),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=climate_running_status,
    ),
    VolvoSensorDescription(
        key="climate_request_type",
        requires_data="parking_climatization",
        requires_capability="supportsParkingClimatization",
        translation_key="climate_request_type",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=list(climate.REQUEST_TYPE_OPTIONS),
        value_fn=climate_request_type,
    ),
    VolvoSensorDescription(
        # A sensor as well as the Climate switch's action attribute, so History shows it.
        key="climate_action",
        requires_data="parking_climatization",
        requires_capability="supportsParkingClimatization",
        translation_key="climate_action",
        device_class=SensorDeviceClass.ENUM,
        options=list(climate.ACTION_OPTIONS),
        value_fn=climate_action,
    ),
    VolvoSensorDescription(
        key="climate_time_remaining",
        requires_data="parking_climatization",
        requires_capability="supportsParkingClimatization",
        translation_key="climate_time_remaining",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        device_class=SensorDeviceClass.DURATION,
        value_fn=climate_minutes_left,
        attrs_fn=lambda s, car: (
            {"max_runtime_minutes": car["parkingClimatizationMaxRuntime"]}
            if isinstance(car.get("parkingClimatizationMaxRuntime"), int) and car["parkingClimatizationMaxRuntime"] > 0
            else {}
        ),
    ),
    VolvoSensorDescription(
        key="air_purification_last_cycle",
        requires_data="pre_cleaning",
        requires_capability="supportsAirPurification",
        translation_key="air_purification_last_cycle",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda s: _epoch_to_dt(
            _path(s, "pre_cleaning", "preCleaning", "lastCycleCompleted", "seconds")
        ),
        attrs_fn=lambda s, car: chronos.air_purification_attributes(_path(s, "pre_cleaning", "preCleaning")),
    ),
    VolvoSensorDescription(
        # The car record's car_software_updated_at (field 92): unknown on a car that has had no OTA install yet.
        key="software_installed",
        translation_key="software_installed",
        icon="mdi:update",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda s: _epoch_to_dt((s.get("software_installed") or {}).get("installed_at")),
    ),
    VolvoSensorDescription(
        key="cabin_air_filter",
        requires_data="pre_cleaning.airFilterHealthStatus",
        translation_key="cabin_air_filter",
        icon="mdi:air-filter",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=list(chronos.AIR_FILTER_OPTIONS),
        value_fn=lambda s: chronos.air_filter_health(_path(s, "pre_cleaning", "preCleaning")),
    ),
    _tyre("front_left", "front-left"),
    _tyre("front_right", "front-right"),
    _tyre("rear_left", "rear-left"),
    _tyre("rear_right", "rear-right"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    # Replaced by the Charge current limit and Target SoC numbers (19 Nov 2026); Last seen changed every few
    # seconds and filled the activity log (Connection keeps offline_since).
    async_remove_registered_entities(
        hass, "sensor", [f"{DOMAIN}_{coordinator.client.vin}_{key}" for key in ("amp_limit", "target_soc", "last_seen")]
    )
    # Manual preconditioning only when the car says it has it, not merely when its record doesn't say.
    has_preconditioning = capability(coordinator.car_info, preconditioning.FLAG) is True
    async_add_entities(async_gate_unsupported(hass, coordinator, "sensor", [
        _sensor_for(coordinator, d) for d in SENSORS
        if d.key != "manual_preconditioning_status" or has_preconditioning
    ]))
    if car_battery_capacity_kwh(coordinator.car_info):
        async_add_entities([VolvoBatteryCapacity(coordinator)])
    if fuel_tank_litres(coordinator.car_info):
        async_add_entities([VolvoFuelLevel(coordinator)])
    if coordinator.climate_timers:
        async_add_entities([VolvoNextClimateTimer(coordinator)])
    if coordinator.driving_journal:
        async_add_entities([VolvoLastTrip(coordinator), VolvoTripsThisMonth(coordinator), VolvoDistanceThisMonth(coordinator)])
        platform = entity_platform.async_get_current_platform()
        platform.async_register_entity_service(
            "get_trips",
            {
                vol.Optional("start"): cv.datetime,
                vol.Optional("stop"): cv.datetime,
                vol.Optional("quantity", default=10): vol.All(vol.Coerce(int), vol.Range(min=1, max=200)),
                vol.Optional("include_coordinates", default=False): cv.boolean,
            },
            "async_get_trips",
            supports_response=SupportsResponse.ONLY,
        )
        platform.async_register_entity_service(
            "get_trips_summary",
            {vol.Optional("start"): cv.datetime, vol.Optional("stop"): cv.datetime},
            "async_get_trips_summary",
            supports_response=SupportsResponse.ONLY,
        )
    async_add_entities([VolvoLocationAddress(coordinator), VolvoSoftwareVersion(coordinator), VolvoVin(coordinator), VolvoVehicleInfo(coordinator), VolvoConnection(coordinator), VolvoChargingError(coordinator), VolvoLastCommand(coordinator), VolvoLastUpdate(coordinator), VolvoCarImages(coordinator)])
    _remove_air_quality_sensors(hass, entry, coordinator.client.vin)
    _enable_vehicle_info(hass, coordinator.client.vin)



def _enable_vehicle_info(hass: HomeAssistant, vin: str) -> None:
    """Vehicle info was off by default before 0.6.4: turn it on where the integration had turned it off.

    One the user turned off themselves (disabled_by USER) stays off.
    """
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_{vin}_vehicle_info")
    entry = registry.async_get(entity_id) if entity_id else None
    if entry is not None and entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
        registry.async_update_entity(entity_id, disabled_by=None)


def _remove_air_quality_sensors(hass: HomeAssistant, entry: ConfigEntry, vin: str) -> None:
    """0.5.16b9 had a sensor per pollutant and pollen type; they are attributes of Weather condition now."""
    registry = er.async_get(hass)
    prefix = f"{DOMAIN}_{vin}_"
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            reg.domain == "sensor"
            and reg.unique_id.startswith(prefix)
            and aq.removed_unique_id_suffix(reg.unique_id.removeprefix(prefix))
        ):
            registry.async_remove(reg.entity_id)


class VolvoSensor(VolvoEntity, SensorEntity):
    entity_description: VolvoSensorDescription

    def __init__(
        self,
        coordinator: VolvoCoordinator,
        description: VolvoSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.requires_combustion_engine = description.requires_combustion_engine
        self.requires_engine_remote_start = description.requires_engine_remote_start
        self.requires_capability = description.requires_capability
        self.requires_data = description.requires_data
        self.requires_charging = description.requires_charging
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_{description.key}"

    @property
    def native_value(self) -> Any:
        try:
            return self.entity_description.value_fn(self.coordinator.data or {})
        except Exception:  # noqa: BLE001
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        fn = self.entity_description.attrs_fn
        if fn is None:
            return None
        try:
            return fn(self.coordinator.data or {}, self.coordinator.car_info or {}) or None
        except Exception:  # noqa: BLE001
            return None


# The car sometimes reports "idle" for a few seconds in the middle of a charge, then "charging" again. Hold
# "charging" this long before showing such a drop, so dashboards don't flicker and automations listening for
# "charging stopped" don't fire. Unplugging, "done" and every other change still show at once.
CHARGING_BLIP_HOLD_SECONDS = 15


def hold_charging(shown: Any, raw: Any, snapshot: dict[str, Any]) -> bool:
    """Whether a change from what the sensor shows to the car's latest status waits out the hold."""
    unplugged = (
        _path(snapshot, "battery", "battery", "chargerConnectionStatus") == "CHARGER_CONNECTION_STATUS_DISCONNECTED"
    )
    return shown == "charging" and raw == "idle" and not unplugged


def _sensor_for(coordinator: VolvoCoordinator, description: VolvoSensorDescription) -> VolvoSensor:
    if description.key == "charging_status":
        return VolvoChargingStatusSensor(coordinator, description)
    if description.key in CHARGING_READINGS:
        return VolvoChargingReadingSensor(coordinator, description)
    return VolvoSensor(coordinator, description)


CHARGING_READINGS = ("charging_power", "charging_current", "charging_voltage")

# Some cars never send a reading (an S60 plug-in hybrid sends none of the three). The sensor is hidden once the car
# has been charging this long, over any number of charges, without sending it.
UNSENT_READING_HIDE_SECONDS = 600
# The most one update can add to that, so a long silence between two updates doesn't count as a long charge.
UNSENT_READING_MAX_STEP_SECONDS = 120


def drawing_power(snapshot: dict[str, Any] | None) -> bool:
    """Charging, and the charger isn't saying it supplies no power."""
    status = _path(snapshot or {}, "battery", "battery", "chargerPowerStatus")
    return is_charging(snapshot) is True and status in (
        None,
        "CHARGER_POWER_STATUS_UNSPECIFIED",
        "CHARGER_POWER_STATUS_PROVIDING_POWER",
    )


class VolvoChargingReadingSensor(VolvoSensor, RestoreEntity):
    """Charging power, current or voltage. Volvo leaves these out when there is nothing to report.

    That is 0 while the car isn't charging, and also when charging pauses or stops: the car can keep saying
    "charging" for a minute or two with no power, and unknown there would put gaps in the history. Only a car that
    is charging and has never sent the reading shows as unknown. That it has sent one is kept across restarts.

    A car that never sends it gets the sensor hidden (see UNSENT_READING_HIDE_SECONDS), and shown again if a reading
    does arrive. It is hidden only once, so a sensor the user unhides stays that way.
    """

    _reported = False
    _unsent_seconds = 0.0  # charged for this long without sending it
    _unsent_since: float | None = None  # monotonic time of the last update that found it charging without it
    _hidden_once = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_extra_data()
        if last is not None:
            saved = last.as_dict()
            self._reported = self._reported or saved.get("reported") is True
            self._hidden_once = saved.get("hidden_once") is True
            seconds = saved.get("unsent_seconds")
            self._unsent_seconds = float(seconds) if isinstance(seconds, (int, float)) else 0.0
        self._watch_for_reading()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        return RestoredExtraData(
            {"reported": self._reported, "unsent_seconds": self._unsent_seconds, "hidden_once": self._hidden_once}
        )

    def _handle_coordinator_update(self) -> None:
        self._watch_for_reading()
        super()._handle_coordinator_update()

    def _watch_for_reading(self) -> None:
        now = time.monotonic()
        if super().native_value is not None:
            self._reported = True
            self._unsent_since = None
            self._set_hidden(False)
            return
        if self._reported:
            return
        if self._unsent_since is not None:
            self._unsent_seconds += min(now - self._unsent_since, UNSENT_READING_MAX_STEP_SECONDS)
        counting = self.coordinator.last_update_success and drawing_power(self.coordinator.data)
        self._unsent_since = now if counting else None
        if self._unsent_seconds >= UNSENT_READING_HIDE_SECONDS and not self._hidden_once:
            self._set_hidden(True)

    def _set_hidden(self, hidden: bool) -> None:
        """Hide or show the sensor, leaving alone one the user has hidden themselves."""
        entry = self.registry_entry
        if entry is None or entry.hidden_by not in (None, er.RegistryEntryHider.INTEGRATION):
            return
        wanted = er.RegistryEntryHider.INTEGRATION if hidden else None
        if entry.hidden_by != wanted:
            er.async_get(self.hass).async_update_entity(entry.entity_id, hidden_by=wanted)  # type: ignore[attr-defined]
        if hidden:
            self._hidden_once = True

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key != "charging_current":
            return super().extra_state_attributes
        return {"phases": getattr(self.coordinator, "charging_phases", None)}  # the current is per phase

    @property
    def native_value(self) -> Any:
        value = super().native_value
        if value is not None:
            self._reported = True
            return value
        return 0 if self._reported or is_charging(self.coordinator.data) is False else None


class VolvoChargingStatusSensor(VolvoSensor):
    """Charging status that rides out the car's brief mid-charge "idle" reports (see CHARGING_BLIP_HOLD_SECONDS)."""

    def __init__(self, coordinator: VolvoCoordinator, description: VolvoSensorDescription) -> None:
        super().__init__(coordinator, description)
        self._shown: Any = None
        self._cancel_hold: Callable[[], None] | None = None

    def _latest(self) -> Any:
        return super().native_value

    @property
    def native_value(self) -> Any:
        return self._shown

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._shown = self._latest()
        self.async_on_remove(self._stop_hold)

    def _stop_hold(self) -> None:
        if self._cancel_hold is not None:
            self._cancel_hold()
            self._cancel_hold = None

    def _handle_coordinator_update(self) -> None:
        raw = self._latest()
        if hold_charging(self._shown, raw, self.coordinator.data or {}):
            if self._cancel_hold is None:
                self._cancel_hold = async_call_later(self.hass, CHARGING_BLIP_HOLD_SECONDS, self._hold_over)
            return
        self._stop_hold()
        self._shown = raw
        super()._handle_coordinator_update()

    @callback
    def _hold_over(self, _now: Any) -> None:
        self._cancel_hold = None
        self._shown = self._latest()
        self.async_write_ha_state()


class VolvoLocationAddress(VolvoEntity, SensorEntity):
    """Reverse-geocoded street address of the last parked location (OSM Nominatim)."""

    _attr_translation_key = "location_address"
    _attr_icon = "mdi:map-marker"
    _MIN_SECONDS_BETWEEN_LOOKUPS = 60  # failed lookups included, so an outage isn't met with a request every update

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_location_address"
        self._last_coords: tuple[float, float] | None = None
        self._last_lookup: float | None = None
        self._cached: str | None = None
        self._cached_attrs: dict[str, Any] = {}

    @property
    def native_value(self) -> str | None:
        return self._cached

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        loc = (self.coordinator.data or {}).get("location") or {}
        # Volvo marks the parked position stale while the car is driven, when it hasn't "stood there" since.
        if not loc.get("timestamp") or loc.get("stale"):
            return self._cached_attrs
        since = datetime.fromtimestamp(loc["timestamp"], tz=UTC).isoformat()
        return {**self._cached_attrs, "parked_since": since}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._maybe_geocode()

    def _handle_coordinator_update(self) -> None:
        self.hass.async_create_task(self._maybe_geocode())
        super()._handle_coordinator_update()

    async def _maybe_geocode(self) -> None:
        loc = (self.coordinator.data or {}).get("location") or {}
        lat = loc.get("latitude")
        lon = loc.get("longitude")
        if lat is None or lon is None:
            return
        # Zones are matched here, so with no lookup the zone or Away is all there is to say.
        if getattr(self.coordinator, "zone_only", False) or not getattr(self.coordinator, "address_lookup", True):
            zone = self._matching_zone(lat, lon)
            self._cached, self._cached_attrs = zone or AWAY, {"zone": zone} if zone else {}
            self.async_write_ha_state()
            return

        # Round to ~10m to avoid duplicate lookups for tiny GPS jitter.
        key = (round(lat, 4), round(lon, 4))
        if key == self._last_coords and self._cached is not None:
            return

        # Snap to any HA zone the coords fall inside (Home, work, etc.)
        # This avoids OSM giving us weird answers when the car is parked on top
        # of a road/tunnel polygon that's geographically near a building.
        zone_match = self._matching_zone(lat, lon)
        if zone_match is not None:
            self._last_coords = key
            self._cached = zone_match
            self._cached_attrs = {
                "zone": zone_match,
                "latitude": lat,
                "longitude": lon,
            }
            self.async_write_ha_state()
            return

        now = time.monotonic()
        if self._last_lookup is not None and now - self._last_lookup < self._MIN_SECONDS_BETWEEN_LOOKUPS:
            return
        self._last_lookup = now

        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        session = async_get_clientsession(self.hass)
        params = {
            "format": "jsonv2",
            "lat": f"{lat:.6f}",
            "lon": f"{lon:.6f}",
            "zoom": "18",
            "addressdetails": "1",
        }
        try:
            async with session.get(
                "https://nominatim.openstreetmap.org/reverse",
                params=params,
                headers={"User-Agent": "volvo_au-ha-integration/1.0"},
                timeout=15,
            ) as resp:
                if resp.status != 200:
                    return
                data = await resp.json()
        except Exception:  # noqa: BLE001
            return
        self._last_coords = key
        addr = data.get("address", {})
        # Build a friendlier display than Nominatim's raw display_name.
        # Nominatim writes "Name, 25, Martin Place, ..." — humans expect "25 Martin Place".
        house_number = addr.get("house_number")
        road = addr.get("road") or addr.get("pedestrian") or addr.get("footway")
        suburb = (
            addr.get("suburb")
            or addr.get("neighbourhood")
            or addr.get("city_district")
        )
        city = addr.get("city") or addr.get("town") or addr.get("village")
        postcode = addr.get("postcode")

        parts: list[str] = []
        if road:
            parts.append(f"{house_number} {road}" if house_number else road)
        elif addr.get("shop") or addr.get("amenity") or addr.get("building"):
            parts.append(addr.get("shop") or addr.get("amenity") or addr.get("building"))
        if suburb:
            parts.append(suburb)
        if city and city != suburb:
            parts.append(city)
        if postcode:
            parts.append(postcode)
        pretty = ", ".join(p for p in parts if p)
        self._cached = pretty or data.get("display_name")
        self._cached_attrs = {
            "house_number": house_number,
            "road": road,
            "suburb": suburb,
            "city": city,
            "postcode": postcode,
            "country": addr.get("country"),
            "display_name": data.get("display_name"),
            "latitude": lat,
            "longitude": lon,
        }
        self.async_write_ha_state()

    def _matching_zone(self, lat: float, lon: float) -> str | None:
        """Return friendly name of the HA zone the coords fall inside.

        Prefers zone.home over other zones; otherwise picks the smallest match.
        """
        from math import asin, cos, radians, sin, sqrt

        def _inside(zlat: float, zlon: float, radius: float) -> bool:
            r = 6371000.0  # m
            dlat = radians(zlat - lat)
            dlon = radians(zlon - lon)
            a = (
                sin(dlat / 2) ** 2
                + cos(radians(lat)) * cos(radians(zlat)) * sin(dlon / 2) ** 2
            )
            return 2 * r * asin(sqrt(a)) <= float(radius)

        # 1. Always prefer Home if we're inside it.
        home = self.hass.states.get("zone.home")
        if home is not None:
            zlat = home.attributes.get("latitude")
            zlon = home.attributes.get("longitude")
            radius = home.attributes.get("radius")
            if zlat is not None and zlon is not None and radius is not None:
                if _inside(zlat, zlon, radius):
                    return home.attributes.get("friendly_name") or "Home"

        # 2. Otherwise pick the smallest non-Home zone match.
        best: tuple[float, str] | None = None
        for state in self.hass.states.async_all("zone"):
            if state.entity_id == "zone.home":
                continue
            if state.attributes.get("passive"):
                continue
            zlat = state.attributes.get("latitude")
            zlon = state.attributes.get("longitude")
            radius = state.attributes.get("radius")
            if zlat is None or zlon is None or radius is None:
                continue
            if not _inside(zlat, zlon, radius):
                continue
            name = (
                state.attributes.get("friendly_name")
                or state.name
                or state.entity_id.split(".", 1)[-1].replace("_", " ").title()
            )
            if best is None or float(radius) < best[0]:
                best = (float(radius), name)
        return best[1] if best else None


class VolvoVin(VolvoEntity, SensorEntity):
    """The VIN, with the registration plate (if known) as an attribute."""

    _attr_translation_key = "vin"
    _attr_icon = "mdi:card-account-details-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_vin"

    @property
    def native_value(self) -> str:
        return self._vin

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        attrs = {
            "registration_plate": c.registration_plate,
            "model": c.model_name,
            "model_year": c.model_year,
            "structure_week": structure_week(c.car_info),
            "build_week": build_week(c.car_info),
            "powertrain": engine_type(c.car_info),
            "drivetrain": drivetrain_type(c.car_info),
            # The type code from the car record: 536 = XC40 / EX40, 534 = Polestar 2.
            "vehicle_type_code": (c.car_info or {}).get("modelCode"),
        }
        return {k: v for k, v in attrs.items() if v}


class VolvoBatteryCapacity(VolvoEntity, SensorEntity):
    """Battery capacity as the car reports it (from /car-information/car)."""

    _attr_translation_key = "battery_capacity"
    _attr_device_class = SensorDeviceClass.ENERGY_STORAGE
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_battery_capacity"

    @property
    def native_value(self) -> float | None:
        return car_battery_capacity_kwh(self.coordinator.car_info)


def fuel_level_percent(snap: dict[str, Any], tank_litres: float | None) -> float | None:
    """Fuel amount as a percentage of the tank size from the car record (the car only reports litres)."""
    litres = _path(snap, "fuel", "fuel", "fuelAmountLiters")
    if not tank_litres or not isinstance(litres, (int, float)) or isinstance(litres, bool):
        return None
    return round(min(100.0, max(0.0, litres / tank_litres * 100.0)))


class VolvoFuelLevel(VolvoEntity, SensorEntity):
    """Fuel level %, only for cars whose record gives a tank size (``fuelTankVolume``)."""

    _attr_translation_key = "fuel_level"
    _attr_icon = "mdi:gas-station"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_fuel_level"

    @property
    def native_value(self) -> float | None:
        return fuel_level_percent(self.coordinator.data or {}, fuel_tank_litres(self.coordinator.car_info))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"tank_size_l": fuel_tank_litres(self.coordinator.car_info)}


class VolvoVehicleInfo(VolvoEntity, SensorEntity):
    """The car's raw record from /car-information/car, as attributes. On by default since 0.6.4.

    For checking what a car reports (powertrain, capabilities, what a performance upgrade changes)
    without signing in again outside Home Assistant. The VIN is left out.
    """

    _attr_translation_key = "vehicle_info"
    _attr_icon = "mdi:text-box-search-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({MATCH_ALL})  # one attribute per field: keep them out of the database

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_vehicle_info"

    @property
    def native_value(self) -> str:
        return "ok" if self.coordinator.car_info else "unavailable"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        car = {k: v for k, v in (self.coordinator.car_info or {}).items() if k != "vin"}
        sharing = (self.coordinator.data or {}).get("data_sharing")
        sharing = sharing if isinstance(sharing, dict) and "_error" not in sharing else {}
        return {
            "powertrain": engine_type(self.coordinator.car_info),
            "drivetrain": drivetrain_type(self.coordinator.car_info),
            "battery_capacity_kwh": car_battery_capacity_kwh(self.coordinator.car_info),
            # The "share remote function data" consent. Remote commands can fail while it's off.
            "data_sharing_enabled": sharing.get("enabled"),
            "data_sharing_car_in_sync": sharing.get("car_in_sync"),
            "data_sharing_read_only": sharing.get("read_only"),
            # From the gRPC car record (iOS app 7.7.0 fields): inlet type and AC/DC support.
            **{f"charging_{k}": v for k, v in _charging_inlet(self.coordinator.data or {}).items()},
            **flatten_attributes(car),
        }


class VolvoChargingError(VolvoEntity, SensorEntity):
    """When the car last couldn't apply a charging or climate timer change, from the chronos error stream.

    The stream is silent while all is well, so this stays unknown until the first error after startup.
    """

    _attr_translation_key = "charging_error"
    requires_charging = True
    _attr_icon = "mdi:ev-plug-type2"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_charging_error"

    def _frame(self) -> dict[str, Any] | None:
        frame = (self.coordinator.data or {}).get("charging_error")
        return frame if isinstance(frame, dict) else None

    @property
    def native_value(self) -> datetime | None:
        return chronos.error_time(self._frame())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return chronos.error_attributes(self._frame())


class VolvoNextClimateTimer(VolvoEntity, SensorEntity):
    """When a switched-on climate timer next has the car ready, as the app's climate tile shows. Unknown when none is.

    Worked out at each update (every poll), so it moves on to the following timer within a poll of one passing.
    Only with the Climate timers option on.
    """

    _attr_translation_key = "next_climate_timer"
    _attr_icon = "mdi:timer-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_next_climate_timer"

    def _next(self) -> tuple[datetime, dict[str, Any]] | None:
        reply = (self.coordinator.data or {}).get("climate_timers")
        return ct.next_ready(
            reply, dt_util.now(), dt_util.DEFAULT_TIME_ZONE, self.coordinator.finished_climate_timers()
        )

    @property
    def native_value(self) -> datetime | None:
        found = self._next()
        return found[0] if found else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        found = self._next()
        return {"slot": found[1]["index"] + 1, **ct.attributes(found[1])} if found else {}


class VolvoLastUpdate(VolvoEntity, SensorEntity):
    """When a poll last got an answer. Moves on every successful poll, even when nothing changed."""

    _attr_translation_key = "last_successful_update"
    # Off by default: a change on every poll fills the logbook.
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:cloud-check-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_last_successful_update"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_poll_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        """Stays readable while polls fail: that is when its age matters."""
        return self.coordinator.last_successful_update is not None

    @property
    def native_value(self):
        return self.coordinator.last_successful_update


class VolvoLastCommand(VolvoEntity, SensorEntity):
    """How Volvo answered the last command sent from Home Assistant (not the Volvo Cars app).

    Volvo answers within about a second and only says it took the command, so this is mostly sent or failed (with
    the reason); success and delivered show only if Volvo ever says so. Unknown until the first command.
    """

    _attr_translation_key = "last_command"
    _attr_icon = "mdi:remote"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(LAST_COMMAND_RESULTS)
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_last_command"

    @property
    def native_value(self) -> str | None:
        last = self.coordinator.client.last_command
        return last["result"] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = self.coordinator.client.last_command
        if not last:
            return {}
        return {"command": last["command"], "message": last["message"] or None, "at": last["at"].isoformat()}


class VolvoSoftwareVersion(VolvoEntity, SensorEntity):
    """The installed software version (the car record's, as the app's Garage screen shows).

    The attributes describe what OTA discovery offers. Its version is the *offered* update, so it is the state only
    once that install is reported done (upstream #43).
    """

    _attr_translation_key = "software_version"
    _attr_icon = "mdi:update"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_software_version"

    def _info(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("software_info") or {}

    @property
    def native_value(self) -> str | None:
        record = ((self.coordinator.data or {}).get("software_installed") or {}).get("version")
        return ota.installed_version(self._info(), self.coordinator.car_info, None, record)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self._info()
        attrs: dict[str, Any] = {}
        for key in ("title", "ref_code", "ref_label", "status", "update_id"):
            val = info.get(key)
            if val is not None:
                attrs[key] = val
        ts = info.get("timestamp")
        if isinstance(ts, int) and ts > 0:
            dt = _epoch_to_dt(ts)
            if dt is not None:
                attrs["timestamp"] = dt.isoformat()
        notes = info.get("release_notes")
        if notes:
            attrs["release_notes"] = notes
        return attrs


class VolvoCarImages(VolvoEntity, SensorEntity):
    """The car's own pictures (as built: paint, wheels, trim), one attribute per picture, read once a day.

    The state is the number of pictures. Attribute names are the picture names in snake_case
    (``exterior_studio_side_left``, ``top_view_component_lfdo``, ...); a top-view layer with several frames is a list.
    ``exterior_back``, ``exterior_front``, ``exterior_side_left`` and ``exterior_side_right`` repeat the studio
    pictures under the names Lovelace car cards look for. The links load in the browser straight from Volvo.
    """

    _attr_translation_key = "car_images"
    _attr_icon = "mdi:image-multiple"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({MATCH_ALL})  # about 60 links: keep them out of the database

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_car_images"

    def _parsed(self) -> dict[str, Any] | None:
        value = (self.coordinator.data or {}).get("car_images")
        return value if isinstance(value, dict) and "images" in value else None

    @property
    def native_value(self) -> int | None:
        parsed = self._parsed()
        return len(parsed["images"]) if parsed else None

    @property
    def entity_picture(self) -> str | None:
        return images.picture(self._parsed())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return images.attributes(self._parsed())


class VolvoConnection(VolvoEntity, SensorEntity):
    """The car connection in a few words, e.g. \"Offline: no internet\"; the explanation is the ``detail`` attribute.

    The reason is in the state (short) so a voice assistant can say it; the long sentence is an attribute.
    """

    _attr_translation_key = "connection"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:car-connected"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_connection"

    @property
    def native_value(self) -> str:
        return status_text(car_status(self.coordinator.data))[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = car_status(self.coordinator.data)
        attrs: dict[str, Any] = {"detail": status_detail(st)}
        if st.online is False and st.last_seen is not None:
            attrs["offline_since"] = st.last_seen.isoformat()
        return attrs


class VolvoLastTrip(VolvoEntity, SensorEntity):
    """The newest trip in the Volvo driving journal. The state is when it ended; the rest are attributes."""

    _attr_translation_key = "last_trip"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:map-marker-path"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_last_trip"

    def _trip(self) -> dict[str, Any] | None:
        trip = (self.coordinator.data or {}).get("last_trip")
        return trip if isinstance(trip, dict) and "_error" not in trip else None

    @property
    def native_value(self) -> datetime | None:
        end = (self._trip() or {}).get("end_time")
        return datetime.fromisoformat(end) if end else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        trip = self._trip()
        if not trip:
            return None
        attrs = {k: v for k, v in trip.items() if k not in ("start_place", "end_place", "end_time") and v is not None}
        if not getattr(self.coordinator, "zone_only", False):
            attrs["start_place"] = journal.place_text(trip.get("start_place"))
            attrs["end_place"] = journal.place_text(trip.get("end_place"))
        return {k: v for k, v in attrs.items() if v is not None}

    async def async_get_trips(
        self, start: datetime | None = None, stop: datetime | None = None, quantity: int = 10,
        include_coordinates: bool = False,
    ) -> ServiceResponse:
        zone_only = getattr(self.coordinator, "zone_only", False)
        try:
            trips = await self.coordinator.client.get_trips(
                quantity=quantity, start=start, stop=stop, with_coordinates=include_coordinates and not zone_only
            )
        except VolvoApiError as err:
            raise HomeAssistantError(f"Volvo did not return trips: {err}") from err
        if zone_only:
            trips = [{k: v for k, v in trip.items() if k not in ("start_place", "end_place")} for trip in trips]
        return {"trips": trips}

    async def async_get_trips_summary(self, start: datetime | None = None, stop: datetime | None = None) -> ServiceResponse:
        stop = stop or datetime.now(UTC)
        start = start or stop - timedelta(days=30)
        try:
            return await self.coordinator.client.get_trips_summary(start, stop)
        except VolvoApiError as err:
            raise HomeAssistantError(f"Volvo did not return the trip summary: {err}") from err


class _VolvoMonthTotal(VolvoEntity, SensorEntity):
    """A total over the current calendar month from the driving journal; HA's statistics restart it each month."""

    _attr_state_class = SensorStateClass.TOTAL
    _field = ""
    _key = ""

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_{self._key}"

    def _month(self) -> dict[str, Any] | None:
        month = (self.coordinator.data or {}).get("trips_month")
        return month if isinstance(month, dict) and "_error" not in month else None

    @property
    def native_value(self) -> float | int | None:
        month = self._month()
        return month.get(self._field) if month else None

    @property
    def last_reset(self) -> datetime | None:
        month = self._month()
        return datetime.fromisoformat(month["month_start"]) if month else None


class VolvoTripsThisMonth(_VolvoMonthTotal):
    _attr_translation_key = "trips_this_month"
    _attr_icon = "mdi:car-clock"
    _field = "trip_count"
    _key = "trips_this_month"


class VolvoDistanceThisMonth(_VolvoMonthTotal):
    _attr_translation_key = "distance_this_month"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_suggested_display_precision = 0
    _field = "distance_km"
    _key = "distance_this_month"

