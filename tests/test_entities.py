"""Entity tables and gating, run against stubbed Home Assistant (see ha_stubs.py)."""

import asyncio
import types
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from .ha_stubs import EntityCategory, RegistryEntryDisabler, load_volvo

XC40 = {
    "supportsParkingClimatization": True,
    "supportsAirPurification": True,
    "reportsTyrePressure": False,
    "supportsParkingClimatizationFrontSeatsSettings": False,
}


class FakeRegistry:
    def __init__(self, entries=None):
        self.entries = entries or {}
        self.updates = []

    def async_get_entity_id(self, domain, platform, unique_id):
        for entity_id, entry in self.entries.items():
            if entity_id.startswith(f"{domain}.") and entry.unique_id == unique_id:
                return entity_id
        return None

    def async_get(self, entity_id):
        return self.entries.get(entity_id)

    def async_remove(self, entity_id):
        self.removed = getattr(self, "removed", []) + [entity_id]
        del self.entries[entity_id]

    def async_update_entity(self, entity_id, *, disabled_by=None, **changes):
        if not changes:
            self.updates.append((entity_id, disabled_by))
            self.entries[entity_id].disabled_by = disabled_by
            return
        self.updates.append((entity_id, changes))
        for key, value in changes.items():
            setattr(self.entries[entity_id], key, value)


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch, FakeRegistry())


def _entity(volvo, unique_id, **flags):
    cls = type("E", (volvo.entity.VolvoEntity,), flags)
    entity = cls.__new__(cls)
    entity.unique_id = unique_id
    return entity


# ---- gating -------------------------------------------------------------------------------------------------


def test_gate_hides_unsupported_and_leaves_unflagged_alone(monkeypatch):
    registry = FakeRegistry({"sensor.tyre": SimpleNamespace(unique_id="t", disabled_by=None)})
    volvo = load_volvo(monkeypatch, registry)
    coordinator = SimpleNamespace(car_info=XC40)
    tyre = _entity(volvo, "t", requires_capability="reportsTyrePressure")
    plain = _entity(volvo, "p")
    climate = _entity(volvo, "c", requires_capability="supportsParkingClimatization")

    kept = volvo.entity.async_gate_unsupported(None, coordinator, "sensor", [tyre, plain, climate])

    assert kept == [plain, climate]
    assert registry.updates == [("sensor.tyre", RegistryEntryDisabler.INTEGRATION)]


def test_gate_brings_back_what_it_disabled_but_not_what_the_user_disabled(monkeypatch):
    registry = FakeRegistry(
        {
            "sensor.a": SimpleNamespace(unique_id="a", disabled_by=RegistryEntryDisabler.INTEGRATION),
            "sensor.b": SimpleNamespace(unique_id="b", disabled_by=RegistryEntryDisabler.USER),
        }
    )
    volvo = load_volvo(monkeypatch, registry)
    coordinator = SimpleNamespace(car_info={"supportsAirPurification": True})
    a = _entity(volvo, "a", requires_capability="supportsAirPurification")
    b = _entity(volvo, "b", requires_capability="supportsAirPurification")

    kept = volvo.entity.async_gate_unsupported(None, coordinator, "sensor", [a, b])

    assert kept == [a, b]
    assert registry.updates == [("sensor.a", None)]


@pytest.mark.parametrize("car", [None, {}])
def test_gate_keeps_everything_when_the_record_could_not_be_read(monkeypatch, car):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    entity = _entity(volvo, "x", requires_capability="reportsTyrePressure")

    assert volvo.entity.async_gate_unsupported(None, SimpleNamespace(car_info=car), "sensor", [entity]) == [entity]


# ---- tables ---------------------------------------------------------------------------------------------------


def test_every_description_has_a_translation_key_and_unique_key(volvo):
    for table in (volvo.sensor.SENSORS, volvo.binary_sensor.DESCRIPTIONS):
        keys = [d.key for d in table]
        assert len(keys) == len(set(keys))
        assert all(d.translation_key for d in table), [d.key for d in table if not d.translation_key]


def test_entity_categories_follow_the_polestar_integration(volvo):
    sensors = {d.key: d.entity_category for d in volvo.sensor.SENSORS}
    assert sensors["usage_mode"] is EntityCategory.DIAGNOSTIC
    assert sensors["engine_hours_to_service"] is EntityCategory.DIAGNOSTIC
    assert sensors["air_purification_last_cycle"] is EntityCategory.DIAGNOSTIC
    assert sensors["battery_soc"] is None and sensors["range_km"] is None
    for cls in (
        volvo.time.VolvoScheduleTime,
        volvo.switch.VolvoChargeScheduleSwitch,
        volvo.number.VolvoClimateTemperature,
        volvo.select.VolvoClimateHeating,
    ):
        assert cls._attr_entity_category is EntityCategory.CONFIG, cls
    for cls in (volvo.sensor.VolvoConnection, volvo.sensor.VolvoVin):
        assert cls._attr_entity_category is EntityCategory.DIAGNOSTIC, cls
    # Controls stay primary so they show in the Controls card.
    assert getattr(volvo.switch.VolvoClimatizationSwitch, "_attr_entity_category", None) is None
    assert getattr(volvo.number.VolvoTargetSoc, "_attr_entity_category", None) is None


@pytest.mark.parametrize(
    ("car_info", "expected"),
    [
        ({"targetChargeLevelPercentageMinLimit": 50}, 50),  # XC40, 28 Nov 2026 car record
        ({"targetChargeLevelPercentageMinLimit": None}, 20),
        ({}, 20),
        (None, 20),
    ],
)
def test_target_soc_slider_starts_at_the_cars_lowest_level(volvo, car_info, expected):
    coordinator = SimpleNamespace(car_info=car_info, client=SimpleNamespace(vin="VIN"))
    assert volvo.number.VolvoTargetSoc(coordinator)._attr_native_min_value == expected


@pytest.mark.parametrize(
    ("car_info", "expected"),
    [
        ({"chargeAmperageMinLimit": 6, "chargeAmperageMaxLimit": 32}, (6, 32)),  # XC40, Australia
        ({"chargeAmperageMinLimit": 6, "chargeAmperageMaxLimit": 48}, (6, 48)),  # North American car
        ({"chargeAmperageMinLimit": None, "chargeAmperageMaxLimit": None}, (6, 32)),
        ({"chargeAmperageMinLimit": 32, "chargeAmperageMaxLimit": 6}, (6, 32)),
        (None, (6, 32)),
    ],
)
def test_charge_current_range_follows_the_car_record(volvo, car_info, expected):
    coordinator = SimpleNamespace(car_info=car_info, client=SimpleNamespace(vin="VIN"))
    number = volvo.number.VolvoChargeCurrentLimit(coordinator)
    assert (number._attr_native_min_value, number._attr_native_max_value) == expected


def test_every_gating_flag_in_the_tables_is_a_known_capability_name(volvo):
    flags = {d.requires_capability for d in volvo.sensor.SENSORS if d.requires_capability}
    flags |= {d.requires_capability for d in volvo.binary_sensor.DESCRIPTIONS if d.requires_capability}
    assert flags, "expected some gated sensors"
    assert all(f.startswith(("supports", "reports")) for f in flags), flags


# ---- values ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        ({}, None),
        ({"exterior": {"exterior": {}}}, None),
        ({"exterior": {"exterior": {"centralLock": "LOCKED"}}}, False),
        # As an XC40 sends it (28 Nov 2026), and the key earlier versions read.
        ({"exterior": {"exterior": {"alarm": "ALARM_STATUS_IDLE"}}}, False),
        ({"exterior": {"exterior": {"alarm": "ALARM_STATUS_TRIGGERED"}}}, True),
        ({"exterior": {"exterior": {"alarmStatus": "ALARM_STATUS_TRIGGERED"}}}, True),
    ],
)
def test_alarm_is_ok_unless_the_car_says_triggered(volvo, snapshot, expected):
    assert volvo.binary_sensor._alarm(snapshot) is expected
    by_key = {d.key: d for d in volvo.binary_sensor.DESCRIPTIONS}
    assert by_key["alarm_triggered"].value_fn(snapshot) is expected


def test_air_purification_and_climate_attributes(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    # As an XC40 sends it (28 Nov 2026).
    snap = {"pre_cleaning": {"preCleaning": {
        "lastCycleCompleted": {"seconds": "1795830518", "nanos": 0},
        "measurementDate": {"seconds": "1795851438", "nanos": 468423000},
        "startedAt": {"seconds": "1790558019", "nanos": 479431000},
        "lastCycleValid": True, "measuredAirQualityIndex": 0, "measuredParticulateMatter25": 0,
        "airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_UNSPECIFIED"}}}
    attrs = by_key["air_purification_last_cycle"].attrs_fn(snap, {})
    assert attrs == {"started_at": "2026-09-28T01:13:39+00:00", "measured_at": "2026-11-28T07:37:18+00:00",
                     "last_cycle_valid": True}
    snap["pre_cleaning"]["preCleaning"].update(measuredAirQualityIndex=2, measuredParticulateMatter25=7)
    attrs = by_key["air_purification_last_cycle"].attrs_fn(snap, {})
    assert attrs["air_quality_index"] == 2 and attrs["pm2_5"] == 7
    assert by_key["air_purification_last_cycle"].attrs_fn({}, {}) == {}

    climate = by_key["climate_time_remaining"].attrs_fn
    assert climate({}, {"parkingClimatizationMaxRuntime": 30}) == {"max_runtime_minutes": 30}
    assert climate({}, {}) == {}


@pytest.mark.parametrize(
    ("value", "expected"),
    [("DOOR_OPEN", True), ("DOOR_CLOSED", False), ("DOOR_UNSPECIFIED", None), ("DOOR_AJAR", True), ("DOOR_SOMETHING", None), (None, None)],
)
def test_open_status(volvo, value, expected):
    snap = {"exterior": {"exterior": {} if value is None else {"frontLeftDoor": value}}}
    assert volvo.binary_sensor._open(snap, "frontLeftDoor") is expected


# ---- coordinator ----------------------------------------------------------------------------------------------


def test_climate_choices_start_empty(volvo):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    # __init__ needs a running Home Assistant; the defaults live there, so just check the class is importable
    assert hasattr(volvo.coordinator, "VolvoCoordinator") and coordinator is not None


@pytest.mark.parametrize(
    ("health", "expected"),
    [
        (None, None),  # no health reply: unknown
        ({}, False),  # proto3 JSON leaves a false bool out
        ({"batteryThermalEventTriggered": True}, True),
        ({"batteryThermalEventTriggered": False}, False),
    ],
)
def test_battery_thermal_event(volvo, health, expected):
    snap = {} if health is None else {"health": {"health": health}}
    assert volvo.binary_sensor._battery_thermal_event(snap) is expected


def _coordinator_with(volvo, data, streamed):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = data
    coordinator._streamed = set(streamed)
    return coordinator


def test_poll_keeps_a_streamed_section_it_failed_to_read(volvo):
    # Port of ericyew 0da9bc1 (Polestar): a full poll must not wipe a value
    # that only a live stream delivers.
    old = {"odometer": {"odometer": {"odometerMeters": "1000"}}, "battery": {"battery": {"chargeLevel": 50}}}
    coordinator = _coordinator_with(volvo, old, {"odometer", "battery"})
    snap = {"odometer": {"_error": "VolvoApiError: boom"}, "battery": {}, "health": {"health": {}}}

    kept = coordinator._keep_streamed(snap)

    assert kept["odometer"] == old["odometer"]
    assert kept["battery"] == old["battery"]
    assert kept["health"] == {"health": {}}


def test_poll_replaces_streamed_sections_it_did_read_and_ignores_unstreamed(volvo):
    old = {"odometer": {"odometer": {"odometerMeters": "1000"}}, "weather": {"w": 1}}
    coordinator = _coordinator_with(volvo, old, {"odometer"})
    snap = {"odometer": {"odometer": {"odometerMeters": "1010"}}, "weather": {}}

    kept = coordinator._keep_streamed(snap)

    assert kept["odometer"]["odometer"]["odometerMeters"] == "1010"
    assert kept["weather"] == {}  # not streamed: the poll's answer stands


# ---- first poll with no data -------------------------------------------------------------------------------------


def test_battery_fields_the_car_never_sends_are_hidden(volvo):
    without = volvo.powertrain.sections_without_data({"battery": {"battery": {"batteryChargeLevelPercentage": 80}}})
    assert {"battery.chargingType", "battery.chargerPowerStatus"} <= without
    with_type = {"battery": {"battery": {"batteryChargeLevelPercentage": 80, "chargingType": "CHARGING_TYPE_NONE"}}}
    assert "battery.chargingType" not in volvo.powertrain.sections_without_data(with_type)
    # A missing or failed battery read hides nothing.
    assert not any(n.startswith("battery.") for n in volvo.powertrain.sections_without_data({}))
    assert not any(n.startswith("battery.") for n in volvo.powertrain.sections_without_data({"battery": {"_error": "x"}}))


def test_sections_without_data(volvo):
    full = {
        "pre_cleaning": {"preCleaning": {"runningStatus": "RUNNING_STATUS_OFF",
                                         "airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_GOOD"}},
        "global_charge_timer": {"x": {"enabled": False}},  # False is a real value
        "amp_limit": {"ampLimit": {"ampLimit": 32}},
        "target_soc": {"targetSoc": {"batteryChargeTargetLevel": 90}},
        "parking_climatization": {"parkingClimatization": {"runningStatus": "RUNNING_STATUS_OFF"}},
        "charge_locations": {"chargeLocations": [{"locationId": "home"}], "pendingChargeLocations": []},
    }
    assert volvo.powertrain.sections_without_data(full) == frozenset()
    # The XC40 with no saved charge location (29 Nov 2026): the reader keeps only the empty lists.
    no_locations = {**full, "charge_locations": {"chargeLocations": [], "pendingChargeLocations": []}}
    assert volvo.powertrain.sections_without_data(no_locations) == {"charge_locations"}
    empty = {**full, "pre_cleaning": {}, "target_soc": {"targetSoc": {}}, "amp_limit": None}
    assert volvo.powertrain.sections_without_data(empty) == {"pre_cleaning", "target_soc", "amp_limit"}


def test_cabin_air_filter_entities_are_hidden_while_the_car_does_not_rate_it(volvo):
    # An XC40 sends AIR_FILTER_HEALTH_STATUS_UNSPECIFIED (28 Nov 2026).
    xc40 = {"pre_cleaning": {"preCleaning": {"runningStatus": "RUNNING_STATUS_OFF",
                                             "airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_UNSPECIFIED"}}}
    assert "pre_cleaning.airFilterHealthStatus" in volvo.powertrain.sections_without_data(xc40)
    sensor = next(d for d in volvo.sensor.SENSORS if d.key == "cabin_air_filter")
    binary = next(d for d in volvo.binary_sensor.DESCRIPTIONS if d.key == "cabin_air_filter_replace")
    assert sensor.requires_data == binary.requires_data == "pre_cleaning.airFilterHealthStatus"
    rated = {"pre_cleaning": {"preCleaning": {"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_POOR"}}}
    assert sensor.value_fn(rated) == "poor" and binary.value_fn(rated) is True


def test_average_consumption_is_unknown_while_volvo_flags_it(volvo):
    desc = next(d for d in volvo.sensor.SENSORS if d.key == "avg_consumption")
    snap = {"battery": {"battery": {"averageEnergyConsumptionKwhPer100Km": 21.5}}}
    assert desc.value_fn(snap) == 21.5 and desc.attrs_fn(snap, {}) == {}
    snap["software_installed"] = {"avg_consumption_bug": False}
    assert desc.value_fn(snap) == 21.5
    snap["software_installed"] = {"avg_consumption_bug": True}
    assert desc.value_fn(snap) is None
    assert desc.attrs_fn(snap, {}) == {"volvo_reports_wrong_value": True}


def test_software_installed_sensor(volvo):
    desc = next(d for d in volvo.sensor.SENSORS if d.key == "software_installed")
    # XC40, 28 Nov 2026: 47 s after its 5.2.16 install finished.
    stamp = desc.value_fn({"software_installed": {"installed_at": 1791102281}})
    assert stamp is not None and stamp.isoformat() == "2026-10-04T08:24:41+00:00"
    assert desc.value_fn({"software_installed": {"installed_at": None}}) is None
    assert desc.value_fn({}) is None


def test_vehicle_info_is_on_by_default_and_turned_on_where_the_integration_had_it_off(monkeypatch):
    registry = FakeRegistry({
        "sensor.xc40_vehicle_info": SimpleNamespace(unique_id="volvo_au_MYVIN_vehicle_info",
                                                   disabled_by=RegistryEntryDisabler.INTEGRATION),
        "sensor.other_vehicle_info": SimpleNamespace(unique_id="volvo_au_OTHERVIN_vehicle_info",
                                                    disabled_by=RegistryEntryDisabler.USER),
    })
    volvo = load_volvo(monkeypatch, registry)
    assert getattr(volvo.sensor.VolvoVehicleInfo, "_attr_entity_registry_enabled_default", True) is True
    volvo.sensor._enable_vehicle_info(None, "MYVIN")
    volvo.sensor._enable_vehicle_info(None, "OTHERVIN")  # turned off by the user: left alone
    volvo.sensor._enable_vehicle_info(None, "NOVIN")  # not registered yet: nothing to do
    assert registry.updates == [("sensor.xc40_vehicle_info", None)]


def test_vehicle_info_shows_the_charging_inlet(volvo):
    inlet = {"inlet_type": "ccs_type_2", "supports_ac_charging": True, "supports_dc_charging": True}
    assert volvo.sensor._charging_inlet({"software_installed": {"charging_inlet": inlet}}) == inlet
    assert volvo.sensor._charging_inlet({"software_installed": {"_error": "x"}}) == {}
    assert volvo.sensor._charging_inlet({}) == {}


def test_a_failed_read_is_not_treated_as_no_data(volvo):
    snapshot = {"pre_cleaning": {"_error": "TimeoutError: slow"}}
    assert "pre_cleaning" not in volvo.powertrain.sections_without_data(snapshot)


def test_gate_hides_entities_whose_section_was_empty(monkeypatch):
    registry = FakeRegistry({"sensor.q": SimpleNamespace(unique_id="q", disabled_by=None)})
    volvo = load_volvo(monkeypatch, registry)
    coordinator = SimpleNamespace(car_info=XC40, no_data_sections=frozenset({"pre_cleaning"}))
    quality = _entity(volvo, "q", requires_data="pre_cleaning")
    soc = _entity(volvo, "s", requires_data="target_soc")

    kept = volvo.entity.async_gate_unsupported(None, coordinator, "sensor", [quality, soc])

    assert kept == [soc]
    assert registry.updates == [("sensor.q", RegistryEntryDisabler.INTEGRATION)]


def test_schedule_times_follow_the_schedule_switch(volvo):
    assert volvo.time.VolvoScheduleTime.requires_capability == volvo.switch.VolvoChargeScheduleSwitch.requires_capability
    assert volvo.time.VolvoScheduleTime.requires_data == volvo.switch.VolvoChargeScheduleSwitch.requires_data


# ---- removed duplicates ---------------------------------------------------------------------------------------


def test_duplicates_are_gone_and_their_registry_entries_cleaned(monkeypatch):
    registry = FakeRegistry({"sensor.old": SimpleNamespace(unique_id="u", disabled_by=None)})
    volvo = load_volvo(monkeypatch, registry)

    assert "amp_limit" not in {d.key for d in volvo.sensor.SENSORS}
    assert {spec[0] for spec in volvo.button.COMMAND_BUTTONS}.isdisjoint({"charge_start", "charge_stop"})
    # Target SoC is the number only; the read-only sensor duplicated it.
    assert "target_soc" not in {d.key for d in volvo.sensor.SENSORS}

    volvo.entity.async_remove_registered_entities(None, "sensor", ["u", "missing"])
    assert registry.removed == ["sensor.old"]


# ---- charging ---------------------------------------------------------------------------------------------------


def test_start_charging_is_refused_when_not_plugged_in(volvo):
    switch = volvo.switch.VolvoChargingSwitch.__new__(volvo.switch.VolvoChargingSwitch)
    switch.coordinator = SimpleNamespace(
        data={"battery": {"battery": {"chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_DISCONNECTED"}}}
    )
    with pytest.raises(Exception, match="not plugged in"):
        asyncio.run(switch.async_turn_on())


# ---- enum sensor states ---------------------------------------------------------------------------------------


def test_enum_states_are_lowercase_keys_with_translations(monkeypatch):
    import json
    from pathlib import Path

    volvo = load_volvo(monkeypatch, FakeRegistry())
    sensor = volvo.sensor
    snap = {"battery": {"battery": {"chargingStatusV2": "CHARGING_STATUS_V2_SMART_CHARGING_PAUSED",
                                    "chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}},
            "availability": {"availability": {"usageMode": "USAGE_MODE_ENGINE_OFF"}}}
    by_key = {d.key: d for d in sensor.SENSORS}

    assert by_key["charging_status"].value_fn(snap) == "smart_charging_paused"
    assert by_key["charger_connection"].value_fn(snap) == "connected"
    assert by_key["usage_mode"].value_fn(snap) == "engine_off"
    # Unspecified and unknown values give no state rather than an invalid one.
    assert by_key["charging_status"].value_fn({"battery": {"battery": {"chargingStatusV2": "CHARGING_STATUS_V2_UNSPECIFIED"}}}) is None
    assert by_key["charging_status"].value_fn({"battery": {"battery": {"chargingStatusV2": "CHARGING_STATUS_V2_NEW_THING"}}}) is None
    # States only the V2 field has, such as a schedule that won't finish in time.
    v2_only = {"battery": {"battery": {"chargingStatusV2": "CHARGING_STATUS_V2_SCHEDULED_CHARGING_CANNOT_COMPLETE",
                                       "chargingStatus": "CHARGING_STATUS_SCHEDULED"}}}
    assert by_key["charging_status"].value_fn(v2_only) == "scheduled_charging_cannot_complete"
    assert by_key["charging_status"].value_fn({"battery": {"battery": {"chargingStatusV2": "CHARGING_STATUS_V2_DISCHARGING_V2L"}}}) == "discharging_v2l"
    # A car that sends only the older field still works.
    assert by_key["charging_status"].value_fn({"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_DONE"}}}) == "done"

    root = Path(__file__).parents[1] / "custom_components" / "volvo_au"
    for path in ("strings.json", "translations/en.json"):
        translated = json.loads((root / path).read_text())["entity"]["sensor"]
        for key in ("charging_status", "charger_connection", "usage_mode"):
            assert set(translated[key]["state"]) == set(by_key[key].options), f"{path}: {key}"

# ---- connection sensor ------------------------------------------------------------------------------------------


def test_connection_state_is_short_and_has_no_clock_time(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    online = volvo.online

    def status(is_online, reason=None):
        raw = {"unavailableReason": reason} if reason else {}
        return online.CarStatus(online=is_online, last_seen=None, source="test", raw=raw)

    assert online.status_text(status(True)) == "Online"
    assert online.status_text(status(None)) == "Unknown"
    assert online.status_text(status(False, "UNAVAILABLE_REASON_CAR_IN_USE")) == "In use"
    assert online.status_text(status(False, "UNAVAILABLE_REASON_CAR_IN_REMOTE_USE")) == "In use from the app"
    assert online.status_text(status(False, "UNAVAILABLE_REASON_NO_INTERNET")) == "Offline: no internet"
    assert online.status_text(status(False)) == "Offline: no connection"
    assert online.status_detail(status(False, "UNAVAILABLE_REASON_CAR_IN_USE")).startswith("The car is in use. Commands cannot reach")


def test_tyre_warning_combines_wheels_and_lists_pressures(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    health = {
        "frontLeftTyrePressureWarning": "TYRE_PRESSURE_WARNING_NO_WARNING",
        "frontRightTyrePressureWarning": "TYRE_PRESSURE_WARNING_VERY_LOW_PRESSURE",
        "frontLeftTyrePressureKpa": 250,
    }
    snap = {"health": {"health": health}}
    assert volvo.binary_sensor._any_tyre_warning(snap) is True
    attrs = volvo.binary_sensor._tyre_attributes(snap)
    assert attrs["front_left_warning"] == "ok"
    assert attrs["front_right_warning"] == "very_low"
    assert attrs["front_left_pressure_kpa"] == 250
    assert "rear_left_warning" not in attrs


def test_tyre_warning_unknown_without_data(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    assert volvo.binary_sensor._any_tyre_warning({"health": {"health": {}}}) is None
    assert volvo.binary_sensor._any_tyre_warning({}) is None


def test_tyre_attributes_need_reported_pressures(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    snap = {"health": {"health": {"frontLeftTyrePressureWarning": "TYRE_PRESSURE_WARNING_LOW_PRESSURE"}}}
    assert volvo.binary_sensor._tyre_attributes(snap) == {}


def test_service_attributes_grade_the_warning(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    grade = volvo.powertrain.service_attributes
    assert grade("SERVICE_WARNING_NO_WARNING") == {}
    assert grade(None) == {}
    assert grade("SERVICE_WARNING_REGULAR_MAINTENANCE_ALMOST_TIME") == {
        "service_urgency": "almost_due",
        "service_reason": "regular",
    }
    assert grade("SERVICE_WARNING_DISTANCE_DRIVEN_OVERDUE") == {
        "service_urgency": "overdue",
        "service_reason": "distance",
    }


def test_command_refusal_is_read_from_the_reply(monkeypatch):
    # volvo_api needs network libraries the tests do not load, so run just the reply decoder from its source
    from pathlib import Path

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    start = source.index("COMMAND_STATUS_REASONS")
    end = source.index("# ----", start)
    namespace = {"Any": object, "_proto_fields": _commands().proto_fields}
    exec(source[start:end], namespace)
    refusal = namespace["command_refusal"]
    # field 3 (status) = 9 and field 4 (message) = "x", on its own and wrapped in field 1
    inner = b"\x18\x09\x22\x01x"
    assert "privacy mode" in refusal([inner])
    assert refusal([b"\x0a" + bytes([len(inner)]) + inner]).endswith("(x)")
    assert refusal([b"\x18\x06"]) is None  # success
    assert refusal([b"\x18\x02"]) is None  # seen on commands that worked
    assert refusal([]) is None


def test_chronos_charging_refusal_is_read_from_the_reply():
    # Same approach as above: run just the reply decoders from volvo_api's source.
    from pathlib import Path

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    start = source.index("COMMAND_STATUS_REASONS")
    end = source.index("# ----", start)
    namespace = {"Any": object, "_proto_fields": _commands().proto_fields}
    exec(source[start:end], namespace)
    refusal = namespace["chronos_refusal"]
    start_now = "/chronos.services.v1.ChargeNowService/StartOverrideChargeTimer"
    amp = "/chronos.services.v1.AmpLimitService/SetAmpLimit"
    soc = "/chronos.services.v1.TargetSocService/SetTargetSoc"
    # Charge now: field 1 = chronos ResponseStatus, only SUCCESS (1) is fine
    assert refusal(start_now, [b"\x08\x01"]) is None
    assert "rejected" in refusal(start_now, [b"\x08\x02"])
    assert "internal error" in refusal(start_now, [b"\x08\x03"])
    assert "could not find" in refusal(start_now, [b"\x08\x04"])
    # No status, an unlisted one, or a field 1 that is not a number: let through as before
    assert refusal(start_now, [b""]) is None
    assert refusal(start_now, []) is None
    assert refusal(start_now, [b"\x08\x63"]) is None
    assert refusal(start_now, [b"\x0a\x02id"]) is None
    # Set verbs: {1 = id, 2 = vin, 3 = delivery status}
    ack = b"\x0a\x02id\x12\x03VIN"
    for path in (amp, soc):
        for ok in (1, 2, 3, 4, 8):
            assert refusal(path, [ack + bytes([0x18, ok])]) is None
        assert "offline" in refusal(path, [ack + bytes([0x18, 5])])
        assert "error" in refusal(path, [ack + bytes([0x18, 6])])
        assert "error" in refusal(path, [ack + bytes([0x18, 7])])
        assert refusal(path, [ack]) is None
    # The charging schedule's reply has no VIN, so its status is field 2
    schedule = "/chronos.services.v2.GlobalChargeTimerService/SetGlobalChargeTimer"
    assert refusal(schedule, [b"\x0a\x02id\x10\x01"]) is None
    assert "offline" in refusal(schedule, [b"\x0a\x02id\x10\x05"])
    # Other paths are not checked here
    assert refusal("/chronos.services.v1.AmpLimitService/GetAmpLimit", [ack + b"\x18\x07"]) is None
    assert refusal("/invocation.InvocationService/Lock", [b"\x08\x02"]) is None


def test_charge_time_and_climate_sensors_match_polestar(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    battery = {"battery": {"battery": {"estimatedChargingTimeMinutesToTargetDistance": 42,
                                       "estimatedChargingTimeMinutesToMinimumSoc": 7}}}
    assert by_key["time_to_target"].value_fn(battery) == 42
    assert by_key["time_to_min_soc"].value_fn(battery) == 7
    assert by_key["time_to_target"].entity_category is EntityCategory.DIAGNOSTIC

    unplugged = {"battery": {"battery": {"batteryChargeLevelPercentage": 80}}}
    assert by_key["time_to_target"].value_fn(unplugged) is None  # 0: no trip needs a charge
    zero = {"battery": {"battery": {"estimatedChargingTimeMinutesToTargetDistance": 0}}}
    assert by_key["time_to_target"].value_fn(zero) is None
    assert by_key["time_to_min_soc"].value_fn(unplugged) is None
    assert by_key["time_to_full"].value_fn(unplugged) == 0  # JSON leaves out zeros; Polestar shows 0 min too
    for key in ("time_to_full", "time_to_target", "time_to_min_soc"):
        assert by_key[key].value_fn({"battery": {}}) is None  # no reply at all stays unknown

    plugged = {"battery": {"battery": {"chargingType": "CHARGING_TYPE_AC",
                                       "chargerPowerStatus": "CHARGER_POWER_STATUS_PROVIDING_POWER"}}}
    assert by_key["charging_type"].value_fn(plugged) == "ac"
    assert by_key["charger_power_status"].value_fn(plugged) == "providing_power"
    assert by_key["charging_type"].requires_data == "battery.chargingType"
    # As a real XC40 sends them when unplugged (diagnostics, 27 November).
    unplugged_xc40 = {"battery": {"battery": {"chargingType": "CHARGING_TYPE_NONE",
                                              "chargerPowerStatus": "CHARGER_POWER_STATUS_NO_POWER_AVAILABLE"}}}
    assert by_key["charging_type"].value_fn(unplugged_xc40) == "none"
    assert by_key["charger_power_status"].value_fn(unplugged_xc40) == "no_power"
    # Just plugged in, before the charge starts (an XC40's log, 22 December).
    just_plugged_in = {"battery": {"battery": {
        "chargerPowerStatus": "CHARGER_POWER_STATUS_POWER_AVAILABLE_BUT_NOT_ACTIVATED"}}}
    assert by_key["charger_power_status"].value_fn(just_plugged_in) == "available_but_inactive"

    def climate(**pc):
        return {"parking_climatization": {"parkingClimatization": pc}}

    running = climate(runningStatus="RUNNING_STATUS_ON", runtimeLeftMinutes=27, startReason="START_REASON_REMOTE")
    assert by_key["climate_running_status"].value_fn(running) == "active"
    assert by_key["climate_request_type"].value_fn(running) == "now_from_remote"
    assert by_key["climate_time_remaining"].value_fn(running) == 27
    # The XC40 sends the requested temperature while climate runs (22 in its climate-on dump, 29 Nov 2026);
    # the Climate target temperature number shows it then.
    assert volvo.climate.running_temperature(
        climate(runningStatus="RUNNING_STATUS_ON", requestedCompartmentTemperatureCelsius=22)) == 22.0
    assert volvo.climate.running_temperature(running) is None
    assert volvo.climate.running_temperature(None) is None

    pending = climate(runningStatus="RUNNING_STATUS_PENDING", startReason="START_REASON_TIMER")
    assert by_key["climate_running_status"].value_fn(pending) == "start_attempt"
    assert by_key["climate_request_type"].value_fn(pending) == "timer"

    # Off: "Not running", nothing left, and a stale start reason is not shown.
    off = climate(runningStatus="RUNNING_STATUS_OFF", runtimeLeftMinutes=0, startReason="START_REASON_REMOTE")
    assert by_key["climate_running_status"].value_fn(off) == "idle"
    assert by_key["climate_request_type"].value_fn(off) == "undefined"
    assert by_key["climate_time_remaining"].value_fn(off) == 0
    # A stale requested temperature after the climate stops is not shown.
    assert volvo.climate.running_temperature(
        climate(runningStatus="RUNNING_STATUS_OFF", requestedCompartmentTemperatureCelsius=22)) is None

    # No record at all: no state.
    assert by_key["climate_running_status"].value_fn({}) is None
    assert by_key["climate_time_remaining"].value_fn({}) is None
    for key in ("climate_running_status", "climate_request_type"):
        assert set(by_key[key].options) >= {"undefined"}
    assert by_key["climate_action"].value_fn(off) == "off"
    assert by_key["climate_action"].value_fn(climate(runningStatus="RUNNING_STATUS_ON", ventilation="VENTILATION_NEUTRAL")) == "ventilating"
    assert by_key["climate_action"].value_fn({}) is None


# The XC40's own replies, from its diagnostics on 27 November 2026.
XC40_BATTERY = {"batteryChargeLevelPercentage": 85.0, "chargingType": "CHARGING_TYPE_NONE",
                "chargerPowerStatus": "CHARGER_POWER_STATUS_NO_POWER_AVAILABLE",
                "coldBatteryStatus": "COLD_BATTERY_STATUS_UNSPECIFIED"}
XC40_ODOMETER = {"odometerMeters": 57120700, "averageSpeedKmPerHour": 48, "averageSpeedKmPerHourAutomatic": 35}


def test_cold_battery_is_hidden_on_a_car_that_says_unspecified(volvo):
    # The XC40 sends UNSPECIFIED, as the Polestar 2 does; a car that supports it says NORMAL.
    hidden = volvo.powertrain.sections_without_data({"battery": {"battery": XC40_BATTERY},
                                                     "odometer": {"odometer": XC40_ODOMETER}})
    assert "battery.coldBatteryStatus" in hidden
    assert "battery.chargingType" not in hidden and "battery.chargerPowerStatus" not in hidden
    assert "odometer.averageSpeedKmPerHourAutomatic" not in hidden
    normal = {"battery": {"battery": {**XC40_BATTERY, "coldBatteryStatus": "COLD_BATTERY_STATUS_NORMAL"}}}
    assert "battery.coldBatteryStatus" not in volvo.powertrain.sections_without_data(normal)
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    assert by_key["cold_battery_status"].value_fn(normal) == "normal"
    assert by_key["cold_battery_status"].requires_data == "battery.coldBatteryStatus"


def test_average_speed_auto(volvo):
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    assert by_key["avg_speed_auto"].value_fn({"odometer": {"odometer": XC40_ODOMETER}}) == 35
    no_auto = {"odometer": {"odometer": {"odometerMeters": 1, "averageSpeedKmPerHour": 48}}}
    assert "odometer.averageSpeedKmPerHourAutomatic" in volvo.powertrain.sections_without_data(no_auto)


@pytest.mark.parametrize(
    ("availability", "expected"),
    [
        ({"availabilityStatus": "AVAILABILITY_STATUS_AVAILABLE", "unavailableReason": "UNAVAILABLE_REASON_UNSPECIFIED"}, "none"),
        ({"availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE", "unavailableReason": "UNAVAILABLE_REASON_POWER_SAVING_MODE"}, "power_saving_mode"),
        ({"availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE", "unavailableReason": "UNAVAILABLE_REASON_NO_INTERNET"}, "no_internet"),
        ({}, None),
    ],
)
def test_unavailable_reason(volvo, availability, expected):
    assert volvo.sensor.unavailable_reason({"availability": {"availability": availability}}) == expected


def test_any_door_open_and_climate_active(volvo):
    closed = {d: "OPEN_STATUS_CLOSED" for d in ("frontLeftDoor", "frontRightDoor", "rearLeftDoor", "rearRightDoor")}
    snap = {"exterior": {"exterior": {**closed, "tailgate": "OPEN_STATUS_OPEN"}}}
    assert volvo.binary_sensor.any_door_open(snap) is False  # the boot is not a door
    snap["exterior"]["exterior"]["rearLeftDoor"] = "OPEN_STATUS_OPEN"
    assert volvo.binary_sensor.any_door_open(snap) is True
    assert volvo.binary_sensor.any_door_open({}) is None

    def pc(status):
        return {"parking_climatization": {"parkingClimatization": {"runningStatus": status}}}

    assert volvo.binary_sensor.climate_active(pc("RUNNING_STATUS_ON")) is True
    assert volvo.binary_sensor.climate_active(pc("RUNNING_STATUS_OFF")) is False
    assert volvo.binary_sensor.climate_active({}) is None
    by_key = {d.key: d for d in volvo.binary_sensor.DESCRIPTIONS}
    assert by_key["climate_active"].requires_data == "parking_climatization"


def _tailgate(volvo, exterior):
    coordinator = SimpleNamespace(
        car_info={}, client=SimpleNamespace(vin="VIN"), data={"exterior": {"exterior": exterior}}
    )
    return volvo.lock.VolvoTailgateLock(coordinator), coordinator


def test_tailgate_lock_reads_the_cars_own_signal(volvo):
    # The XC40 sends tailgateLock next to centralLock (28 Nov 2026 dumps).
    lock, _ = _tailgate(volvo, {"centralLock": "LOCK_STATUS_LOCKED", "tailgateLock": "LOCK_STATUS_UNLOCKED"})
    assert lock.is_locked is False
    lock, _ = _tailgate(volvo, {"centralLock": "LOCK_STATUS_UNLOCKED", "tailgateLock": "LOCK_STATUS_LOCKED"})
    assert lock.is_locked is True


def test_tailgate_lock_falls_back_to_the_central_lock_without_the_signal(volvo):
    lock, _ = _tailgate(volvo, {"centralLock": "LOCK_STATUS_LOCKED"})
    assert lock.is_locked is True
    lock, _ = _tailgate(volvo, {"centralLock": "LOCK_STATUS_UNLOCKED", "tailgateLock": "LOCK_STATUS_UNSPECIFIED"})
    assert lock.is_locked is False


def test_tailgate_unlock_holds_until_the_car_sends_a_newer_reading(volvo):
    lock, coordinator = _tailgate(
        volvo, {"timestamp": {"seconds": "100"}, "centralLock": "LOCK_STATUS_LOCKED", "tailgateLock": "LOCK_STATUS_LOCKED"}
    )
    lock._latched_unlocked = True  # what async_unlock sets
    lock._unlocked_at_reading = {"seconds": "100"}
    assert lock.is_locked is False  # the old reading still says locked: keep showing the unlock

    coordinator.data = {"exterior": {"exterior": {
        "timestamp": {"seconds": "160"}, "centralLock": "LOCK_STATUS_LOCKED", "tailgateLock": "LOCK_STATUS_LOCKED"}}}
    lock._handle_coordinator_update = lambda: None  # base class needs Home Assistant; test the clearing below
    assert lock.is_locked is True  # a newer reading wins


def test_parked_location_reads_the_stale_flag():
    # StreamLastParkedLocations: {1 vin, 2 location {1 lon, 2 lat, 3 time}, 3 stale}. Stale was true while an
    # XC40 was being driven (28 Nov 2026). Run just the decoder from volvo_api's source, like the test above.
    import struct
    from pathlib import Path

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    start = source.index("def _parse_parked_location_frame")
    end = source.index("\ndef ", start + 10)
    namespace = {"Any": object, "struct": struct}
    exec(source[start:end], namespace)
    parse = namespace["_parse_parked_location_frame"]

    position = b"\x09" + struct.pack("<d", 151.2) + b"\x11" + struct.pack("<d", -33.8) + b"\x1a\x02\x08\x05"
    frame = b"\x0a\x03VIN" + b"\x12" + bytes([len(position)]) + position
    assert parse(frame + b"\x18\x01") == {"longitude": 151.2, "latitude": -33.8, "timestamp": 5, "stale": True}
    assert parse(frame)["stale"] is False


def test_command_refusal_says_in_use_plainly(volvo):
    from types import SimpleNamespace

    def refusal(reason):
        snap = {"availability": {"availability": {"availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE",
                                                  "unavailableReason": reason}}}
        with pytest.raises(Exception) as err:
            volvo.online.ensure_car_online(SimpleNamespace(data=snap))
        return str(err.value)

    # As shown on 28 Nov 2026 while the XC40 was being driven.
    in_use = refusal("UNAVAILABLE_REASON_CAR_IN_USE")
    assert in_use.startswith("The car is in use") and "offline" not in in_use and "Nothing was sent" in in_use
    assert "has been offline" in refusal("UNAVAILABLE_REASON_NO_INTERNET")


def test_charging_switch_reads_v2_status(volvo):
    """The XC40 sends CHARGING_STATUS_V2_CHARGING, which the switch used to read as off (Nov 2026)."""
    switch = volvo.switch.VolvoChargingSwitch.__new__(volvo.switch.VolvoChargingSwitch)

    def state(**batt):
        switch.coordinator = SimpleNamespace(data={"battery": {"battery": batt}})
        return switch.is_on

    assert state(chargingStatusV2="CHARGING_STATUS_V2_CHARGING", chargingStatus="CHARGING_STATUS_CHARGING") is True
    assert state(chargingStatus="CHARGING_STATUS_CHARGING") is True
    assert state(chargingStatusV2="CHARGING_STATUS_V2_IDLE") is False
    assert state(chargingStatusV2="CHARGING_STATUS_V2_DONE") is False
    assert state(chargingStatusV2="CHARGING_STATUS_V2_UNSPECIFIED") is None
    assert state(chargingStatus="CHARGING_STATUS_SMART_CHARGING") is True
    assert state(chargingStatus="CHARGING_STATUS_SMART_CHARGING_PAUSED") is False
    assert state(chargingStatusV2="CHARGING_STATUS_V2_CHARGING_TOWARDS_MIN_SOC") is True
    # The older status decides when both are sent.
    assert state(chargingStatusV2="CHARGING_STATUS_V2_CHARGING_IS_EN_ROUTE", chargingStatus="CHARGING_STATUS_CHARGING") is True


def test_smart_charging_counts_as_charging_for_the_poll_interval(volvo):
    def reason(status):
        return volvo.polltiers.active_reason({"battery": {"battery": {"chargingStatus": status}}})

    assert reason("CHARGING_STATUS_SMART_CHARGING") == reason("CHARGING_STATUS_CHARGING") == "charging"
    assert reason("CHARGING_STATUS_SMART_CHARGING_PAUSED") is None


def test_the_device_page_shows_the_installed_version_not_the_offered_one(volvo, monkeypatch):
    monkeypatch.setattr(volvo.entity, "DeviceInfo", dict)

    def shown(data, car_info=None):
        coordinator = SimpleNamespace(data=data, car_info=car_info, client=SimpleNamespace(vin="VIN1"),
                                      model_name="XC40", model_year="2023")
        return volvo.entity.VolvoEntity.device_info.fget(SimpleNamespace(coordinator=coordinator, _vin="VIN1"))["sw_version"]

    offered = {"version": "5.3.0", "status": 1}
    assert shown({"software_info": offered, "software_installed": {"version": "5.2.16"}}) == "5.2.16"
    assert shown({"software_info": offered}, {"consumerSoftwareVersion": "5.2.16"}) == "5.2.16"
    assert shown({"software_info": offered}) is None
    assert shown({"software_info": {"version": "5.2.16", "status": 9}}) == "5.2.16"
    assert shown({"software_info": {"_error": "x"}, "software_installed": {"_error": "x"}}) is None
    assert shown(None) is None


def test_sunroof_buttons_send_sunroof_control(volvo):
    """Open/Close sunroof buttons, gated on supportsRemoteSunroofControl (XC40 has one, Nov 2026)."""
    specs = {spec[0]: spec for spec in volvo.button.COMMAND_BUTTONS}
    assert specs["sunroof_open"][4:] == ("sunroof_control", {"open": True})
    assert specs["sunroof_close"][4:] == ("sunroof_control", {"open": False})
    assert volvo.button.BUTTON_CAPABILITIES["sunroof_open"] == "supportsRemoteSunroofControl"
    assert volvo.button.BUTTON_CAPABILITIES["sunroof_close"] == "supportsRemoteSunroofControl"

    # volvo_api needs network libraries the tests do not load, so check the request in its source.
    from pathlib import Path

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    method = source.split("async def sunroof_control", 1)[1].split("async def ", 1)[0]
    assert "/invocation.InvocationService/SunroofControl" in method
    assert 'b"\\x10\\x01" if open else b"\\x10\\x02"' in method


# ---- fuel (petrol, diesel and plug-in hybrid cars) ---------------------------------------------------------------

XC90_T8 = {"engineType": "PETROL_HYBRID", "modelName": "XC90", "fuelTankVolume": 71}
# Field names as in the app's vehiclestates.fuel.Fuel; values like an XC90 T8 (seiken27/ha-volvo-au#9).
FUEL_SNAP = {"fuel": {"fuel": {"fuelAmountLiters": 35.5, "distanceToEmptyKm": 410,
                                "averageFuelConsumptionLitersPer100Km": 6.4,
                                "averageFuelConsumptionLitersPer100KmAutomatic": 2.1}}}


def test_fuel_sensors_read_the_fuel_reply_and_need_an_engine(volvo):
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    fuel = {"fuel_amount": 35.5, "fuel_range": 410, "avg_fuel_consumption": 6.4, "avg_fuel_consumption_auto": 2.1}
    for key, expected in fuel.items():
        assert by_key[key].requires_combustion_engine, key
        assert by_key[key].value_fn(FUEL_SNAP) == expected
        assert by_key[key].value_fn({"fuel": None}) is None

    assert volvo.sensor.fuel_level_percent(FUEL_SNAP, 71.0) == 50
    assert volvo.sensor.fuel_level_percent(FUEL_SNAP, None) is None  # no tank size: no guess
    assert volvo.sensor.fuel_level_percent({}, 71.0) is None
    assert volvo.powertrain.fuel_tank_litres(XC90_T8) == 71.0
    assert volvo.powertrain.fuel_tank_litres({"engineType": "ELECTRIC", "fuelTankVolume": None}) is None


def test_tank_lid_is_named_for_the_car(volvo):
    desc = next(d for d in volvo.binary_sensor.DESCRIPTIONS if d.key == "charge_port")

    def name(car):
        coordinator = SimpleNamespace(car_info=car, client=SimpleNamespace(vin="V"), data={})
        entity = volvo.binary_sensor.VolvoBinarySensor.__new__(volvo.binary_sensor.VolvoBinarySensor)
        volvo.binary_sensor.VolvoBinarySensor.__init__(entity, coordinator, desc)
        return getattr(entity, "_attr_translation_key", None) or desc.translation_key

    assert name(XC90_T8) == "fuel_filler_flap"
    assert name({"engineType": "ELECTRIC", "modelName": "EX30"}) == "charge_port"
    assert name(None) == "charge_port"


def test_fuel_is_only_read_on_cars_with_an_engine():
    from pathlib import Path

    root = Path(__file__).parent.parent / "custom_components/volvo_au"
    api = (root / "volvo_api.py").read_text()
    get_fuel = api.split("async def get_fuel", 1)[1].split("async def ", 1)[0]
    assert "if not self.has_fuel:" in get_fuel
    assert "/services.vehiclestates.fuel.FuelService/GetFuel" in get_fuel
    assert '"fuel": self.get_fuel,' in api
    assert "client.has_fuel = has_combustion_engine(car_info) is not False" in (root / "coordinator.py").read_text()



# ---- parking climate timers, Target SoC mode, charge locations ----------------------------------------------------

# The XC40's GetTimers reply, 29 Nov 2026 (ids shortened).
XC40_TIMERS = {
    "parkingClimateTimers": [
        {"timerId": "c04b", "index": 1, "readyAt": {"hour": 13, "minute": 0, "timeZone": {"offsetMinutes": 660}},
         "activated": False, "repeat": False, "weekdays": ["SATURDAY"]},
        {"timerId": "4566", "index": 0, "readyAt": {"hour": 8, "minute": 40, "timeZone": {"offsetMinutes": 660}},
         "activated": False, "repeat": False, "weekdays": ["SATURDAY"]},
    ],
    "pendingParkingClimateTimers": [],
    "pendingDeleteParkingClimateTimers": [],
}


def test_climate_timers_are_read_by_slot_with_pending_changes(volvo):
    ct = volvo.climate_timers
    assert [t["timer_id"] for t in ct.timers(XC40_TIMERS)] == ["4566", "c04b"]
    slot0 = ct.timer_in_slot(XC40_TIMERS, 0)
    assert ct.attributes(slot0) == {"timer_id": "4566", "index": 0, "ready_at": "08:40", "activated": False,
                                    "repeat": False, "weekdays": ["saturday"], "sync_status": "synced"}
    changed = {**XC40_TIMERS, "pendingParkingClimateTimers": [{**XC40_TIMERS["parkingClimateTimers"][1],
                                                                "readyAt": {"hour": 7, "minute": 5}}],
               "pendingDeleteParkingClimateTimers": [{"timerId": "c04b"}]}
    assert [(t["timer_id"], t["hour"], t["minute"], t["sync_status"]) for t in ct.timers(changed)] == [
        ("4566", 7, 5, "pending")
    ]
    assert ct.timer_in_slot(changed, 1) is None
    assert ct.timers(None) == []


def test_climate_timer_slots_follow_the_car(volvo):
    ct = volvo.climate_timers
    assert ct.max_timers({"parkingClimatizationMaxNumberOfTimers": 8, "supportsParkingClimatizationWeekdayTimers": True}) == 8
    assert ct.slot_count({"parkingClimatizationMaxNumberOfTimers": 8}) == 8
    assert ct.slot_count({"parkingClimatizationMaxNumberOfTimers": 12}) == 8
    assert ct.slot_count({"parkingClimatizationMaxNumberOfTimers": 1}) == 1
    assert ct.slot_count({"supportsParkingClimatizationWeekdayTimers": False, "parkingClimatizationMaxNumberOfTimers": 8}) == 0
    assert ct.slot_count(None) == 3
    assert ct.slot_label(0, 1, "Climate timer") == "Climate timer"
    assert ct.slot_label(1, 8, "Climate timer") == "Climate timer 2"


def test_climate_timer_events_and_recurrence(volvo):
    from datetime import datetime, timedelta, timezone

    ct = volvo.climate_timers
    tz = timezone(timedelta(hours=11))
    weekly = {"timer_id": "a", "index": 0, "hour": 6, "minute": 30, "activated": True, "repeat": True,
              "weekdays": [1, 3]}
    start = datetime(2026, 11, 30, 0, 0, tzinfo=tz)  # a Monday
    got = ct.occurrences(weekly, start, start + timedelta(days=7), tz, start)
    assert [d.strftime("%a %H:%M") for d in got] == ["Mon 06:30", "Wed 06:30"]
    assert ct.rrule(weekly) == "FREQ=WEEKLY;BYDAY=MO,WE"
    assert ct.rrule({**weekly, "weekdays": list(range(1, 8))}) == "FREQ=DAILY"
    once = {**weekly, "repeat": False, "weekdays": [6]}
    assert [d.strftime("%a") for d in ct.occurrences(once, start, start + timedelta(days=14), tz, start)] == ["Sat"]
    # It runs once, on the next Saturday from now: not in every week shown.
    weeks = [start + timedelta(weeks=w) for w in range(-2, 3)]
    assert [len(ct.occurrences(once, w, w + timedelta(weeks=1), tz, start)) for w in weeks] == [0, 0, 1, 0, 0]
    assert [len(ct.occurrences(weekly, w, w + timedelta(weeks=1), tz, start)) for w in weeks] == [2] * 5
    assert ct.rrule(once) is None
    assert ct.occurrences({**weekly, "activated": False}, start, start + timedelta(days=7), tz, start) == []

    event_start = datetime(2026, 12, 2, 7, 15, tzinfo=tz)  # a Wednesday
    assert ct.from_event(event_start, None) == (7, 15, False, [3])
    assert ct.from_event(event_start, "FREQ=DAILY") == (7, 15, True, [1, 2, 3, 4, 5, 6, 7])
    assert ct.from_event(event_start, "FREQ=WEEKLY;BYDAY=MO,FR") == (7, 15, True, [1, 5])
    with pytest.raises(ct.TimerError):
        ct.from_event(event_start, "FREQ=WEEKLY;INTERVAL=2")
    with pytest.raises(ct.TimerError):
        ct.from_event(event_start.date(), None)


def test_climate_timer_capabilities_and_days(volvo):
    ct = volvo.climate_timers
    xc40 = {"supportsParkingClimatizationRepeatedWeekdayTimers": True,
            "supportsParkingClimatizationUnrepeatedWeekdayTimers": True}
    ct.check_allowed(xc40, True, [4, 5])
    ct.check_allowed(xc40, False, [4, 5])  # once, on the next Thursday or Friday, as the app allows
    ct.check_allowed(None, False, [1])  # not stated: allowed
    with pytest.raises(ct.TimerError):
        ct.check_allowed({**xc40, "supportsParkingClimatizationRepeatedWeekdayTimers": False}, True, [1])
    with pytest.raises(ct.TimerError):
        ct.check_allowed({**xc40, "supportsParkingClimatizationUnrepeatedWeekdayTimers": False}, False, [1])
    with pytest.raises(ct.TimerError):
        ct.check_allowed(xc40, True, [])
    assert ct.weekday_numbers(["friday", "Mon", "TH", "monday"]) == [1, 4, 5]
    with pytest.raises(ct.TimerError):
        ct.weekday_numbers(["funday"])


def test_next_climate_timer_is_the_earliest_switched_on_one(volvo):
    from datetime import datetime, timedelta, timezone

    ct = volvo.climate_timers
    tz = timezone(timedelta(hours=11))
    reply = {"parkingClimateTimers": [
        {"timerId": "a", "index": 0, "readyAt": {"hour": 22}, "activated": True, "repeat": True,
         "weekdays": ["THURSDAY", "FRIDAY"]},
        {"timerId": "b", "index": 1, "readyAt": {"hour": 5, "minute": 25}, "activated": False, "repeat": False,
         "weekdays": ["THURSDAY"]},
        {"timerId": "c", "index": 2, "readyAt": {"hour": 7}, "activated": True, "repeat": False,
         "weekdays": ["FRIDAY"]},
    ]}
    thursday_noon = datetime(2026, 12, 3, 12, 0, tzinfo=tz)
    when, timer = ct.next_ready(reply, thursday_noon, tz)
    assert (when.strftime("%a %H:%M"), timer["timer_id"]) == ("Thu 22:00", "a")
    when, timer = ct.next_ready(reply, thursday_noon.replace(hour=23), tz)
    assert (when.strftime("%a %H:%M"), timer["timer_id"]) == ("Fri 07:00", "c")
    assert ct.next_ready({"parkingClimateTimers": []}, thursday_noon, tz) is None


def test_climate_timers_are_an_option_that_is_off_by_default():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "volvo_au"
    flow = (root / "config_flow.py").read_text()
    assert "vol.Optional(CONF_CLIMATE_TIMERS, default=opts.get(CONF_CLIMATE_TIMERS, False)): bool" in flow
    assert "entry.options.get(CONF_CLIMATE_TIMERS, False)" in (root / "__init__.py").read_text()
    # Every timer entity and action needs the option.
    for platform in ("calendar", "switch", "sensor"):
        assert "coordinator.climate_timers" in (root / f"{platform}.py").read_text(), platform
    assert "client.supports_climate_timers = self.climate_timers" in (root / "coordinator.py").read_text()


def test_climate_timer_switch_flips_only_activated(volvo, monkeypatch):
    import asyncio

    sent = []

    async def write(coordinator, slot, **kwargs):
        sent.append((slot, kwargs))

    monkeypatch.setattr(volvo.switch, "async_write_timer", write)
    coordinator = SimpleNamespace(data={"climate_timers": XC40_TIMERS}, client=SimpleNamespace(vin="VIN"),
                                  car_info=None)
    switch = volvo.switch.VolvoClimateTimerSwitch.__new__(volvo.switch.VolvoClimateTimerSwitch)
    switch.coordinator, switch._slot = coordinator, 0
    assert switch.is_on is False
    asyncio.run(switch.async_turn_on())
    assert sent == [(0, {"timer_id": "4566", "hour": 8, "minute": 40, "activated": True, "repeat": False,
                         "weekdays": [6]})]
    empty = volvo.switch.VolvoClimateTimerSwitch.__new__(volvo.switch.VolvoClimateTimerSwitch)
    empty.coordinator, empty._slot = coordinator, 5
    assert empty.is_on is None and empty.extra_state_attributes == {"slot": 6, "empty": True}
    with pytest.raises(Exception, match="empty"):
        asyncio.run(empty.async_turn_on())


def test_climate_timer_names_follow_the_timer(volvo):
    ct = volvo.climate_timers
    assert ct.days_label([1, 2, 3, 4, 5]) == "Mon–Fri"
    assert ct.days_label([6, 7]) == "Sat–Sun"
    assert ct.days_label([1, 3, 5]) == "Mon, Wed, Fri"
    assert ct.days_label([1, 2]) == "Mon, Tue"
    assert ct.days_label([1, 2, 3, 5, 6, 7]) == "Mon–Wed, Fri–Sun"
    assert ct.days_label(list(range(1, 8))) == "Every day"
    weekdays = {"hour": 7, "minute": 0, "weekdays": [1, 2, 3, 4, 5], "repeat": True}
    assert ct.timer_name(weekdays, 0, 8) == "Climate 07:00 Mon–Fri"
    assert ct.timer_name({**weekdays, "hour": 16, "minute": 5, "weekdays": [7], "repeat": False}, 0, 8) == (
        "Climate 16:05 Sun (once)"
    )
    assert ct.timer_name(None, 2, 8) == "Climate timer 3 (empty)"
    assert ct.timer_name(None, 0, 1) == "Climate timer (empty)"
    assert ct.timer_name(weekdays, 0, 8, "Climate calendar", "Climate calendar") == "Climate calendar 07:00 Mon–Fri"
    assert ct.timer_name(None, 2, 8, "Climate calendar", "Climate calendar") == "Climate calendar 3 (empty)"


def test_climate_timer_slots_are_named_after_their_timer_but_keep_their_entity_id(volvo, monkeypatch):
    monkeypatch.setattr(volvo.calendar, "dt_util", SimpleNamespace(
        DEFAULT_TIME_ZONE=timezone.utc, now=lambda: datetime(2026, 11, 27, tzinfo=timezone.utc)
    ))
    monkeypatch.setattr(volvo.calendar, "CalendarEvent", lambda **kwargs: SimpleNamespace(**kwargs))
    coordinator = SimpleNamespace(
        data={"climate_timers": XC40_TIMERS}, client=SimpleNamespace(vin="VIN"), car_info=None,
        finished_climate_timers=frozenset,
    )
    switch = volvo.switch.VolvoClimateTimerSwitch(coordinator, 1, 8)
    assert switch.name == "Climate 13:00 Sat (once)"
    assert switch.suggested_object_id == "Climate timer 2"
    assert switch._attr_unique_id == "volvo_au_VIN_climate_timer_2"
    assert volvo.switch.VolvoClimateTimerSwitch(coordinator, 4, 8).name == "Climate timer 5 (empty)"
    calendar = volvo.calendar.VolvoParkingClimateTimerCalendar(coordinator, 0, 8)
    assert calendar.name == "Climate calendar 08:40 Sat (once)"
    assert calendar.suggested_object_id == "Parking climate timer 1"
    on = {**XC40_TIMERS, "parkingClimateTimers": [{**XC40_TIMERS["parkingClimateTimers"][1], "activated": True}]}
    coordinator.data = {"climate_timers": on}
    events = calendar._events(datetime(2026, 11, 27, tzinfo=timezone.utc), datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert [e.summary for e in events] == ["Climate 08:40 Sat (once)"]


def test_an_empty_climate_timer_slot_is_hidden_until_it_holds_a_timer(volvo, monkeypatch):
    registry = FakeRegistry({
        "switch.xc40_climate_timer_1": SimpleNamespace(entity_id="switch.xc40_climate_timer_1", hidden_by=None),
        "switch.xc40_climate_timer_6": SimpleNamespace(entity_id="switch.xc40_climate_timer_6", hidden_by=None),
        "switch.xc40_climate_timer_7": SimpleNamespace(entity_id="switch.xc40_climate_timer_7", hidden_by="user"),
    })
    monkeypatch.setattr(volvo.entity.er, "async_get", lambda hass: registry)
    hider = volvo.entity.er.RegistryEntryHider
    coordinator = SimpleNamespace(data={"climate_timers": XC40_TIMERS}, client=SimpleNamespace(vin="VIN"), car_info=None)

    def slot(n):
        entity = volvo.switch.VolvoClimateTimerSwitch(coordinator, n - 1, 8)
        entity.hass, entity.registry_entry = None, registry.entries[f"switch.xc40_climate_timer_{n}"]
        return entity

    for n in (1, 6, 7):
        slot(n)._sync_slot_hidden()
    assert registry.updates == [("switch.xc40_climate_timer_6", {"hidden_by": hider.INTEGRATION})]

    # A timer added in slot 6 shows it again; the user's own hiding of slot 7 is left alone.
    coordinator.data = {"climate_timers": {**XC40_TIMERS, "parkingClimateTimers": [
        *XC40_TIMERS["parkingClimateTimers"],
        {"timerId": "f00d", "index": 5, "readyAt": {"hour": 6, "minute": 30}, "activated": True, "repeat": True,
         "weekdays": ["MONDAY"]},
        {"timerId": "beef", "index": 6, "readyAt": {"hour": 6, "minute": 30}, "activated": True, "repeat": True,
         "weekdays": ["MONDAY"]},
    ]}}
    slot(6)._sync_slot_hidden()
    slot(7)._sync_slot_hidden()
    assert registry.updates[1:] == [("switch.xc40_climate_timer_6", {"hidden_by": None})]

    # Nothing changes before the timers have been read.
    coordinator.data = {}
    slot(1)._sync_slot_hidden()
    assert len(registry.updates) == 2


def _commands():
    """commands.py on its own (pure Python)."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "volvo_commands", Path(__file__).parent.parent / "custom_components/volvo_au/commands.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _client_methods(names, local_now):
    """A stand-in client built from volvo_api's own method source (it needs network libraries the tests skip)."""
    import inspect
    import textwrap
    import uuid
    from pathlib import Path

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    lines = source.splitlines()
    body = ""
    for name in names:
        first = next(i for i, line in enumerate(lines)
                     if line.startswith((f"    def {name}(", f"    async def {name}(")))
        last = first + 1
        if lines[first - 1].strip().startswith("@"):
            first -= 1
        while last < len(lines) and not (
            lines[last].startswith(("    def ", "    async def ", "    @")) or lines[last].startswith("    # -----")
        ):
            last += 1
        body += "\n".join(lines[first:last]) + "\n"
    # The command recorder (commands._command) needs the real client; here the plain method is enough.
    namespace = {"uuid": uuid, "Any": object, "struct": __import__("struct"), "_command": lambda *a, **k: (lambda fn: fn)}
    exec("class Client:\n" + body, namespace)
    client = namespace["Client"]()
    client.vin = "YV1TEST0000000000"
    client.local_now = local_now
    return client


def test_chronos_requests_send_the_real_time_zone():
    from datetime import datetime, timedelta, timezone

    names = ["_pb_len_delim", "_pb_varint", "_grpc_frame", "_tz_offset_minutes", "_tz_pb", "_chronos_request_pb"]
    summer = _client_methods(names, lambda: datetime(2026, 12, 1, tzinfo=timezone(timedelta(minutes=660))))
    assert summer._tz_pb() == b"\x08\x94\x05"  # 660
    winter = _client_methods(names, lambda: datetime(2026, 6, 1, tzinfo=timezone(timedelta(minutes=600))))
    assert winter._tz_pb() == b"\x08\xd8\x04"  # 600
    west = _client_methods(names, lambda: datetime(2026, 6, 1, tzinfo=timezone(timedelta(minutes=-300))))
    assert west._tz_pb() == b"\x08" + bytes.fromhex("d4fdffffffffffffff01")  # int32 -300
    request = summer._chronos_request_pb()
    assert b"YV1TEST0000000000" in request and b"mapp" in request and request.endswith(b"\x22\x03\x08\x94\x05")


def test_set_climate_timer_sends_the_timer_message():
    import asyncio
    from datetime import datetime, timedelta, timezone

    names = ["_pb_len_delim", "_pb_varint", "_grpc_frame", "_tz_offset_minutes", "_tz_pb", "_chronos_request_pb",
             "set_climate_timer", "delete_climate_timer"]
    client = _client_methods(names, lambda: datetime(2026, 12, 1, tzinfo=timezone(timedelta(minutes=660))))
    sent = []

    async def post(path, body):
        sent.append((path, body))
        return {"ok": True}

    client._grpc_post = post
    client._tiers = SimpleNamespace(invalidate=lambda *names: None)
    asyncio.run(client.set_climate_timer(timer_id="4566", index=0, hour=6, minute=30, activated=True, repeat=True,
                                         weekdays=[1, 3]))
    path, body = sent[-1]
    assert path == "/chronos.services.v1.ParkingClimateTimerService/SetTimers"
    timer = (b"\x0a\x044566" + b"\x10\x00" + b"\x1a\x04\x08\x06\x10\x1e" + b"\x20\x01" + b"\x28\x01"
             + b"\x32\x02\x01\x03")
    assert body.endswith(b"\x12" + bytes([len(timer)]) + timer)
    # Switching off sends activated = 0 (and repeat = 0, midnight) rather than leaving them out: the server keeps
    # the old value of a missing field, so the timer stayed on.
    asyncio.run(client.set_climate_timer(timer_id="4566", index=0, hour=0, minute=0, activated=False, repeat=False,
                                         weekdays=[7]))
    off = b"\x0a\x044566" + b"\x10\x00" + b"\x1a\x04\x08\x00\x10\x00" + b"\x20\x00" + b"\x28\x00" + b"\x32\x01\x07"
    assert sent[-1][1].endswith(b"\x12" + bytes([len(off)]) + off)
    asyncio.run(client.set_climate_timer(timer_id="", index=2, hour=0, minute=0, activated=True, repeat=False,
                                         weekdays=[6]))
    new = b"\x10\x02" + b"\x1a\x04\x08\x00\x10\x00" + b"\x20\x01" + b"\x28\x00" + b"\x32\x01\x06"  # no id: new
    assert sent[-1][1].endswith(b"\x12" + bytes([len(new)]) + new)
    asyncio.run(client.delete_climate_timer("c04b"))
    assert sent[-1][0].endswith("/DeleteTimer") and sent[-1][1].endswith(b"\x12\x04c04b")


def test_target_soc_mode_reads_the_car_and_needs_presets(volvo):
    sel = volvo.select
    assert sel.target_soc_mode({"target_soc": {"targetSoc": {"chargeTargetLevelSettingType": "CUSTOM"}}}) == "custom"
    assert sel.target_soc_mode({"target_soc": {"targetSoc": {"chargeTargetLevelSettingType": "DAILY"}}}) == "daily"
    assert sel.target_soc_mode({"target_soc": {"targetSoc": {"chargeTargetLevelSettingType": 2}}}) == "long_trip"
    assert sel.target_soc_mode({}) is None
    assert sel.TARGET_SOC_MODES == {"daily": 1, "long_trip": 2, "custom": 3}
    from pathlib import Path
    source = (Path(__file__).parent.parent / "custom_components/volvo_au/select.py").read_text()
    assert 'capability(car, "supportsTargetChargeLevelPresets") is True' in source  # XC40 and P2 leave it out


def test_at_charge_location(volvo):
    chronos = volvo.chronos
    locations = {"chargeLocations": [{"locationId": "home", "locationAlias": "Home"}], "pendingChargeLocations": []}
    there = {"status": "SUCCESS", "locationId": "home", "arrivedAtTimestamp": "1795906087000"}
    assert chronos.at_charge_location(there) is True
    assert chronos.at_charge_location({"status": "SUCCESS", "locationId": "", "arrivedAtTimestamp": "0"}) is False
    assert chronos.at_charge_location(None) is None
    assert chronos.at_charge_location({"_error": "TimeoutError"}) is None
    attrs = chronos.at_charge_location_attributes(there, locations)
    saved = [{"location_id": "home", "name": "Home"}]
    assert attrs == {"saved_locations": 1, "locations": saved, "location_id": "home", "location": "Home",
                     "arrived_at": "2026-11-28T22:48:07+00:00"}
    assert chronos.at_charge_location_attributes({"locationId": ""}, locations) == {"saved_locations": 1,
                                                                                         "locations": saved}
    desc = next(d for d in volvo.binary_sensor.DESCRIPTIONS if d.key == "at_charge_location")
    assert desc.requires_data == "charge_locations"


# ---- engine remote start (cars with an engine) ---------------------------------------------------------------------

def test_engine_remote_start_status_and_refusal(volvo):
    es = volvo.engine_start
    # The XC40's reply, 29 Nov 2026.
    off = {"engine_remote_start": {"engineRemoteStart": {"timestamp": {"seconds": "1795898978", "nanos": 488190000},
                                                        "runningStatus": "RUNNING_STATUS_OFF",
                                                        "error": "ERROR_TYPE_UNSPECIFIED"}}}
    assert es.status(off) == "off" and es.error(off) == "none"
    assert es.attributes(off) == {"updated_at": "2026-11-28T20:49:38+00:00"}
    refused = {"engine_remote_start": {"engineRemoteStart": {"runningStatus": "RUNNING_STATUS_OFF",
                                                            "error": "ERROR_TYPE_KEY_IN_CAR"}}}
    assert es.error(refused) == "key_in_car"
    odd = {"engine_remote_start": {"engineRemoteStart": {"runningStatus": "RUNNING_STATUS_NEW", "error": "ERROR_TYPE_NEW"}}}
    assert es.status(odd) is None and es.error(odd) == "other"
    assert es.status({}) is None and es.error({}) is None
    running = {"engine_remote_start": {"engineRemoteStart": {"runningStatus": "RUNNING_STATUS_RUNNING",
                                                            "startedAt": {"seconds": "1795900000"},
                                                            "endingAt": {"seconds": "1795900480"}}}}
    assert es.status(running) == "running"
    assert es.attributes(running) == {"started_at": "2026-11-28T21:06:40+00:00", "ending_at": "2026-11-28T21:14:40+00:00"}
    assert set(es.STATUS_OPTIONS) == {"off", "starting", "running", "stopping"}


def test_engine_run_time_comes_from_the_car_record(volvo):
    es = volvo.engine_start
    assert es.runtime_limits({"engineRemoteStartDefaultRuntimeMinutes": 8, "engineRemoteStartMaxRuntimeMinutes": 15}) == (8, 15)
    assert es.runtime_limits({"engineRemoteStartDefaultRuntimeMinutes": 20, "engineRemoteStartMaxRuntimeMinutes": 15}) == (15, 15)
    assert es.runtime_limits(None) == (15, 15)


def test_engine_entities_are_hidden_on_an_electric_car(volvo):
    sensors = [d for d in volvo.sensor.SENSORS if d.key.startswith("engine_remote_start")]
    assert {d.key for d in sensors} == {"engine_remote_start_status", "engine_remote_start_error"}
    assert all(d.requires_combustion_engine and d.requires_engine_remote_start for d in sensors)
    stop = next(spec for spec in volvo.button.COMMAND_BUTTONS if spec[0] == "engine_remote_stop")
    assert stop[4] == "engine_remote_stop"
    assert volvo.number.VolvoEngineRunTime.requires_combustion_engine
    assert volvo.number.VolvoEngineRunTime.requires_engine_remote_start


def test_the_charging_binary_sensor_drives_the_battery_icon_and_agrees_with_the_switch(volvo):
    desc = next(d for d in volvo.binary_sensor.DESCRIPTIONS if d.key == "charging")
    assert desc.device_class == volvo.binary_sensor.BinarySensorDeviceClass.BATTERY_CHARGING
    switch = volvo.switch.VolvoChargingSwitch.__new__(volvo.switch.VolvoChargingSwitch)
    for battery, expected in (
        ({"chargingStatusV2": "CHARGING_STATUS_V2_CHARGING"}, True), ({"chargingStatus": "CHARGING_STATUS_CHARGING"}, True),
        ({"chargingStatusV2": "CHARGING_STATUS_V2_IDLE"}, False), ({"chargingStatusV2": "CHARGING_STATUS_V2_DISCHARGING"}, False),
        ({"chargingStatus": "CHARGING_STATUS_UNSPECIFIED"}, None), ({}, None),
    ):
        snap = {"battery": {"battery": battery}}
        switch.coordinator = type("C", (), {"data": snap})()
        assert desc.value_fn(snap) is expected and switch.is_on is expected


@pytest.mark.parametrize(
    ("sensor", "field"),
    [
        ("charging_power", "chargingPowerWatts"),
        ("charging_current", "chargingCurrentAmps"),
        ("charging_voltage", "chargingVoltageVolts"),
    ],
)
def test_a_missing_charging_reading_is_unknown_only_until_the_car_reports_one(volvo, sensor, field):
    description = next(d for d in volvo.sensor.SENSORS if d.key == sensor)
    coordinator = SimpleNamespace(data={}, client=SimpleNamespace(vin="VIN"), car_info={})
    entity = volvo.sensor._sensor_for(coordinator, description)
    entity.coordinator = coordinator
    charging = {"chargingStatusV2": "CHARGING_STATUS_V2_CHARGING"}
    idle = {"chargingStatusV2": "CHARGING_STATUS_V2_IDLE"}

    def shown(battery):
        coordinator.data = {"battery": {"battery": battery}}
        return entity.native_value

    assert shown({}) is None
    assert shown(idle) == 0
    assert shown(charging) is None  # a car that never sends it
    assert shown({**charging, field: 10}) == 10
    assert shown(charging) == 0  # charging paused: no gap in the history
    assert shown(idle) == 0


@pytest.mark.parametrize(("stored", "expected"), [({"reported": True}, 0), ({"reported": False}, None), (None, None)])
def test_a_restart_while_charging_is_paused_remembers_the_car_reports_readings(volvo, monkeypatch, stored, expected):
    class Stored:
        def __init__(self, data):
            self.data = data

        def as_dict(self):
            return self.data

    async def added(self):
        pass

    async def last_extra_data():
        return None if stored is None else Stored(stored)

    monkeypatch.setattr(volvo.sensor, "RestoredExtraData", Stored)
    monkeypatch.setattr(volvo.sensor.VolvoSensor, "async_added_to_hass", added, raising=False)
    description = next(d for d in volvo.sensor.SENSORS if d.key == "charging_power")
    battery = {"chargingStatusV2": "CHARGING_STATUS_V2_CHARGING"}
    coordinator = SimpleNamespace(data={"battery": {"battery": battery}}, client=SimpleNamespace(vin="VIN"), car_info={},
                                  last_update_success=True)
    entity = volvo.sensor._sensor_for(coordinator, description)
    entity.async_get_last_extra_data = last_extra_data
    entity.registry_entry = None
    asyncio.run(entity.async_added_to_hass())
    assert entity.native_value == expected
    battery["chargingPowerWatts"] = 2320
    assert entity.native_value == 2320
    assert entity.extra_restore_state_data.as_dict() == {"reported": True, "unsent_seconds": 0.0, "hidden_once": False}


def test_charging_entities_are_marked_for_cars_without_a_plug(volvo):
    charging = {d.key for d in volvo.sensor.SENSORS if d.requires_charging}
    assert {"battery_soc", "range_km", "charging_status", "charging_power", "avg_consumption"} <= charging
    assert not {"fuel_range", "odometer_km", "exterior_temperature"} & charging
    binary = {d.key for d in volvo.binary_sensor.DESCRIPTIONS if d.requires_charging}
    assert binary == {"plugged_in", "charging", "at_charge_location", "charge_now"}  # the charge port stays (the fuel flap)
    for cls in (volvo.switch.VolvoChargingSwitch, volvo.switch.VolvoChargeScheduleSwitch, volvo.number.VolvoTargetSoc,
                volvo.number.VolvoChargeCurrentLimit, volvo.select.VolvoTargetSocMode, volvo.time.VolvoScheduleTime,
                volvo.sensor.VolvoChargingError):
        assert cls.requires_charging, cls
    assert not volvo.switch.VolvoClimatizationSwitch.requires_charging
    petrol = {"engineType": "PETROL", "batteryCapacity": 0}
    entity = SimpleNamespace(requires_combustion_engine=False, requires_engine_remote_start=False, requires_capability=None,
                             requires_data=None, requires_charge_port_status=False, requires_charging=True)
    assert volvo.entity._is_unsupported(entity, petrol)
    assert not volvo.entity._is_unsupported(entity, {"engineType": "PETROL_HYBRID"})  # capacity not given: kept
    assert volvo.entity._is_unsupported(entity, {"engineType": "PETROL_HYBRID"}, frozenset({"no_charging"}))


def _first_poll(volvo, monkeypatch, car_info, battery):
    import asyncio

    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    coordinator.car_info, coordinator.data, coordinator._first_poll_done = car_info, None, False
    coordinator._streamed, coordinator._last_software_state, coordinator._live_updates = set(), None, False
    coordinator.no_data_sections = frozenset()
    coordinator.client.has_charging = True

    async def snapshot(only=None, skip=frozenset()):
        return {"battery": battery, "odometer": {"odometer": {"odometerMeters": 1000}}}

    async def no_car_record(force=False):
        return None

    coordinator.client.snapshot = snapshot
    coordinator._maybe_reload_car_info = no_car_record
    asyncio.run(coordinator._async_update_data())
    return coordinator


def test_an_engine_cars_empty_first_battery_read_means_no_plug(volvo, monkeypatch):
    hybrid = {"engineType": "PETROL_HYBRID"}  # a mild or plug-in hybrid: the record can't tell
    coordinator = _first_poll(volvo, monkeypatch, hybrid, {"battery": {}})
    assert "no_charging" in coordinator.no_data_sections and coordinator.client.has_charging is False
    coordinator = _first_poll(volvo, monkeypatch, hybrid, {"battery": {"batteryChargeLevelPercentage": 60}})
    assert "no_charging" not in coordinator.no_data_sections and coordinator.client.has_charging is True
    coordinator = _first_poll(volvo, monkeypatch, hybrid, {"_error": "VolvoApiError: 500"})
    assert coordinator.client.has_charging is True  # a failed read proves nothing
    coordinator = _first_poll(volvo, monkeypatch, {"engineType": "ELECTRIC"}, {"battery": {}})
    assert coordinator.client.has_charging is True  # never on an electric car


def test_a_car_without_a_plug_stays_so_when_its_record_is_read_again(volvo, monkeypatch):
    hybrid = {"engineType": "PETROL_HYBRID"}
    coordinator = _first_poll(volvo, monkeypatch, hybrid, {"battery": {}})
    coordinator._journal_wanted = coordinator._climate_timers_wanted = False
    coordinator._apply_car_info(hybrid)
    assert coordinator.client.has_charging is False
    coordinator = _first_poll(volvo, monkeypatch, hybrid, {"battery": {"batteryChargeLevelPercentage": 60}})
    coordinator._journal_wanted = coordinator._climate_timers_wanted = False
    coordinator._apply_car_info(hybrid)
    assert coordinator.client.has_charging is True


def test_a_car_without_a_plug_skips_the_battery_stream_and_charging_reads(volvo):
    import asyncio

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.client = SimpleNamespace(has_charging=True)
    assert "battery" in coordinator._wanted_streams()
    coordinator.client.has_charging = False
    assert "battery" not in coordinator._wanted_streams()
    assert {"odometer", "exterior", "availability"} <= set(coordinator._wanted_streams())

    names = ["snapshot"]
    client = _client_methods(names, lambda: None)
    client.snapshot.__func__.__globals__.update(
        asyncio=asyncio, CHARGING_SECTIONS=volvo.powertrain.CHARGING_SECTIONS,
        time=__import__("time"), UNSUPPORTED_REPROBE_SECONDS=24 * 60 * 60, _is_unimplemented=lambda e: False,
        VolvoRateLimitedError=type("RateLimited", (Exception,), {}), VolvoAuthError=type("Auth", (Exception,), {}),
    )
    read = []
    for name in ("battery", "odometer", "fuel", "exterior", "health", "availability", "parking_climatization",
                 "pre_cleaning", "last_parked_location", "target_soc", "amp_limit", "global_charge_timer", "climate_timer_settings",
                 "climate_timers", "engine_remote_start", "charge_locations", "at_charge_location", "charge_now_state",
                 "data_sharing", "software_installed", "software_info", "ota_schedule", "weather_report", "air_quality", "last_trip",
                 "trips_month", "car_images", "manual_preconditioning"):
        async def reader(name=name):
            read.append(name)
            return {"x": 1}
        setattr(client, f"get_{name}", reader)
    client.rate_limit = volvo.polltiers.RateLimit(lambda: 0.0)
    client._tiers = SimpleNamespace(
        is_slow=lambda n: False, cached=lambda n: (False, None), has=lambda n: False, poll_started=lambda: None
    )
    client.has_charging = False
    asyncio.run(client.snapshot())
    assert "odometer" in read and "fuel" in read
    assert not {"battery", "target_soc", "amp_limit", "global_charge_timer", "charge_locations",
                "at_charge_location", "charge_now_state", "manual_preconditioning"} & set(read)


def test_engine_start_and_stop_requests():
    import asyncio
    from datetime import datetime, timezone

    names = ["_pb_len_delim", "_pb_varint", "_grpc_frame", "engine_remote_start", "engine_remote_stop"]
    client = _client_methods(names, lambda: datetime.now(timezone.utc))
    sent = []

    async def post(path, body):
        sent.append((path, body))
        return {"ok": True}

    client._grpc_post = post
    client._tiers = SimpleNamespace(invalidate=lambda *names: None)
    request = b"\x0a\x13\x0a\x11YV1TEST0000000000"
    client.engine_runtime_minutes = None
    asyncio.run(client.engine_remote_start())
    assert sent[-1] == ("/invocation.InvocationService/EngineStart", client._grpc_frame(request + b"\x10\x01"))
    client.engine_runtime_minutes = 12
    asyncio.run(client.engine_remote_start())
    assert sent[-1][1] == client._grpc_frame(request + b"\x10\x01\x18\x0c")
    asyncio.run(client.engine_remote_stop())
    assert sent[-1][1] == client._grpc_frame(request)  # start = false is the proto3 default, so it is not sent


def test_outdoor_temperature_shows_the_weather_condition(volvo):
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    attrs = by_key["exterior_temperature"].attrs_fn
    assert attrs({"weather": {"temperature_c": 22.6, "condition_code": 2}}, {}) == {
        "condition_code": 2, "condition": "Partly cloudy"}
    assert attrs({"weather": {"temperature_c": 22.6, "condition_code": 4}}, {})["condition"] == "Rainy"
    # Not sent, unspecified, or a code the app doesn't name.
    assert attrs({"weather": {"temperature_c": 22.6}}, {}) == {}
    assert attrs({"weather": {"condition_code": 0}}, {}) == {}
    assert attrs({"weather": {"condition_code": 9}}, {}) == {"condition_code": 9, "condition": None}


def _command_coordinator(volvo, monkeypatch, replies):
    import asyncio
    import types

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}}, "battery": {"b": 1}}
    coordinator._stream_tasks, coordinator.stream_policies = {}, {}
    coordinator._adapt_interval = lambda data: False
    coordinator.async_update_listeners = lambda: None
    calls = []

    async def snapshot(only=None):
        calls.append(only)
        return replies.pop(0) if replies else {}

    coordinator.client = types.SimpleNamespace(snapshot=snapshot)
    delays = []

    async def no_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(volvo.coordinator.asyncio, "sleep", no_sleep)
    return coordinator, calls, delays, asyncio


def test_a_command_reads_only_what_it_changes_and_stops_when_it_changes(volvo, monkeypatch):
    unchanged = {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}}}
    locked = {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}}}
    coordinator, calls, delays, asyncio = _command_coordinator(volvo, monkeypatch, [unchanged, locked])
    asyncio.run(coordinator._command_refresh(volvo.polltiers.COMMAND_SECTIONS["lock"]))
    assert calls == [("exterior",), ("exterior",)]  # two reads, then it saw the change and stopped
    assert delays == [3, 5, 10]
    assert coordinator.data["exterior"] == locked["exterior"] and coordinator.data["battery"] == {"b": 1}


def test_a_command_with_nothing_to_read_back_reads_nothing(volvo, monkeypatch):
    coordinator, calls, delays, asyncio = _command_coordinator(volvo, monkeypatch, [])
    started = []
    coordinator.hass = type("H", (), {"async_create_background_task": lambda self, coro, name: started.append(coro)})()
    coordinator.client.vin = "VIN"
    coordinator.note_command("honk")
    assert started == []


def _interval_coordinator(volvo, monkeypatch, idle=300, active=60):
    import types

    polltiers = volvo.polltiers
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator._idle_interval, coordinator._active_interval = idle, active
    coordinator._post_trip_until, coordinator._prev_in_use, coordinator._unreachable_since = 0.0, None, None
    coordinator.update_interval = None
    coordinator.hass = None
    clock = [10_000.0]
    monkeypatch.setattr(volvo.coordinator.time, "time", lambda: clock[0])
    coordinator.client = types.SimpleNamespace(
        _tiers=polltiers.SlowTiers(), rate_limit=polltiers.RateLimit(lambda: clock[0]), expect_new_trip=lambda: None
    )
    return coordinator, clock


def _unavailable(reason, mode="USAGE_MODE_ABANDONED"):
    return {"availability": {"availability": {
        "availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE", "unavailableReason": reason, "usageMode": mode,
    }}}


def test_an_unreachable_car_is_polled_less_after_an_hour(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    snap = _unavailable("UNAVAILABLE_REASON_POWER_SAVING_MODE")
    coordinator._adapt_interval(snap)
    assert coordinator.update_interval.total_seconds() == 300
    clock[0] += 3600
    coordinator._adapt_interval(snap)
    assert coordinator.update_interval.total_seconds() == 900  # 3 x idle
    coordinator._adapt_interval({})
    assert coordinator.update_interval.total_seconds() == 300  # reachable again


def test_an_awake_car_switches_the_slow_readers_to_their_in_use_cadence(volvo, monkeypatch):
    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    coordinator._adapt_interval({"availability": {"availability": {"usageMode": "USAGE_MODE_INACTIVE"}}})
    assert coordinator.client._tiers.in_use is False
    assert coordinator.update_interval.total_seconds() == 300  # charging/parked INACTIVE is not active
    coordinator._adapt_interval({"availability": {"availability": {"usageMode": "USAGE_MODE_CONVENIENCE"}}})
    assert coordinator.client._tiers.in_use is True
    assert coordinator.update_interval.total_seconds() == 60


def test_too_many_requests_keeps_the_data_and_waits(volvo, monkeypatch):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator.data = {"battery": {"b": 1}}
    coordinator.client.rate_limit.hit()

    async def snapshot(only=None):
        raise volvo.coordinator.VolvoRateLimitedError("too many requests")

    coordinator.client.snapshot = snapshot
    assert asyncio.run(coordinator._async_update_data()) == {"battery": {"b": 1}}
    assert coordinator.update_interval.total_seconds() == 300


def test_refresh_button_reads_everything_and_the_car_record(volvo):
    import asyncio
    import types

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    seen = []
    coordinator._journal_wanted = False
    coordinator._climate_timers_wanted = False
    coordinator._car_info_read_at = 0.0

    async def list_cars():
        seen.append("car record")
        return [{"vin": "VIN", "fuelType": "PETROL"}]

    async def refresh():
        seen.append("poll")

    coordinator.client = types.SimpleNamespace(
        vin="VIN", list_cars=list_cars, force_full_read=lambda: seen.append("expire caches")
    )
    coordinator.async_request_refresh = refresh
    asyncio.run(coordinator.async_full_refresh())
    assert seen == ["expire caches", "car record", "poll"]
    assert coordinator.car_info == {"vin": "VIN", "fuelType": "PETROL"}


def _proven(volvo, last_update):
    import types

    policy = volvo.livestream.StreamPolicy()
    policy.proven, policy.pushed, policy.connected, policy.last_update = True, True, True, last_update
    return types.SimpleNamespace(done=lambda: False), policy


def test_proven_streams_replace_the_poll_read_and_charging_alone_stays_idle(volvo, monkeypatch):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    task, policy = _proven(volvo, clock[0])
    coordinator._stream_tasks, coordinator.stream_policies = {"battery": task}, {"battery": policy}
    coordinator._streamed, coordinator._first_poll_done, coordinator._last_software_state = set(), True, None
    coordinator._live_updates = False
    charging = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING", "level": 50}}}
    coordinator.data = charging
    asked = []

    async def snapshot(only=None, skip=frozenset()):
        asked.append(set(skip))
        return {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}}}

    async def no_car_record(force=False):
        return None

    coordinator.client.snapshot = snapshot
    coordinator._maybe_reload_car_info = no_car_record
    snap = asyncio.run(coordinator._async_update_data())
    assert asked == [{"battery"}]  # the stream delivers it
    assert snap["battery"] == charging["battery"]  # kept from the stream
    assert coordinator.update_interval.total_seconds() == 300  # charging alone: the stream pushes the level
    clock[0] += 1801
    assert coordinator._streamed_sections_to_skip() == set()  # the 30 minute safety net
    coordinator.stream_policies = {}
    coordinator._adapt_interval(charging)
    assert coordinator.update_interval.total_seconds() == 60  # no proven stream: charging polls fast


def test_a_quiet_open_stream_does_not_replace_the_poll(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    task, policy = _proven(volvo, clock[0])
    policy.pushed = False  # open for 15 minutes but Volvo never pushed
    policy.last_update = clock[0] - 900
    coordinator._stream_tasks, coordinator.stream_policies = {"battery": task}, {"battery": policy}
    coordinator.data = {"battery": {}}
    assert coordinator._streamed_sections_to_skip() == set()
    coordinator._adapt_interval({"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}})
    assert coordinator.update_interval.total_seconds() == 60


def test_a_stream_that_just_delivered_replaces_the_poll_read_without_pushing(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    task, policy = _proven(volvo, clock[0] - 420)  # a parked reconnect 7 minutes ago sent the current state
    policy.proven = policy.pushed = False
    coordinator._stream_tasks, coordinator.stream_policies = {"battery": task}, {"battery": policy}
    coordinator.data = {"battery": {}}
    assert coordinator._streamed_sections_to_skip() == {"battery"}
    clock[0] += 181  # 10 minutes without a line: poll it
    assert coordinator._streamed_sections_to_skip() == set()
    task.done = lambda: True
    policy.last_update = clock[0]
    assert coordinator._streamed_sections_to_skip() == set()  # a stopped stream never stands in for the poll


def _pause_coordinator(volvo, monkeypatch, data):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator.data = data
    coordinator._last_command_at = 0.0
    coordinator._stream_wake = asyncio.Event()
    waits = []

    async def fake_wait_for(awaitable, timeout):
        awaitable.close()
        waits.append(("parked", timeout))
        raise TimeoutError

    async def fake_sleep(seconds):
        waits.append(("sleep", seconds))

    monkeypatch.setattr(volvo.coordinator.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(volvo.coordinator.asyncio, "sleep", fake_sleep)
    return coordinator, clock, waits


def test_a_parked_car_waits_5_minutes_before_reconnecting_a_closed_stream(volvo, monkeypatch):
    import asyncio

    parked = {"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, parked)
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]


def test_the_doors_and_locks_lookout_keeps_reconnecting_every_30_seconds_while_parked(volvo, monkeypatch):
    import asyncio

    parked = {"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, parked)
    asyncio.run(coordinator._reconnect_pause("exterior", 30.0))
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))  # usage mode: the normal parked wait
    assert waits == [("sleep", 30.0), ("parked", 300.0)]


def test_the_battery_stream_waits_only_30_seconds_while_parked(volvo, monkeypatch):
    import asyncio

    parked = {"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, parked)
    asyncio.run(coordinator._reconnect_pause("battery", 30.0))  # plugging in shows only here
    asyncio.run(coordinator._reconnect_pause("battery", 120.0, healthy=False))  # after an error: the backoff
    assert waits == [("parked", 30.0), ("parked", 120.0)]
    assert coordinator.stream_pacing()["reconnects"] == {"parked wait (30 s)": 2}


def test_the_climate_stream_waits_only_a_minute_while_parked(volvo, monkeypatch):
    import asyncio

    parked = {"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, parked)
    asyncio.run(coordinator._reconnect_pause("parking_climatization", 30.0))  # climate started from the phone
    asyncio.run(coordinator._reconnect_pause("pre_cleaning", 30.0))
    assert waits == [("parked", 60.0), ("parked", 900.0)]
    assert coordinator.stream_pacing()["reconnects"] == {"parked wait (1 min)": 1, "parked wait (15 min)": 1}


def test_a_command_ends_the_parked_battery_wait(volvo, monkeypatch):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator.data, coordinator._last_command_at = {}, 0.0

    async def run():
        coordinator._stream_wake = asyncio.Event()
        waiting = asyncio.create_task(coordinator._reconnect_pause("battery", 30.0))
        await asyncio.sleep(0)
        coordinator._wake_streams("command")
        await asyncio.wait_for(waiting, 1)

    asyncio.run(run())
    assert coordinator.stream_pacing()["reconnects"] == {"parked wait cut short: command": 1}


def test_a_door_or_lock_change_on_the_lookout_keeps_every_stream_live(volvo, monkeypatch):
    import asyncio

    locked = {"exterior": {"centralLock": "LOCK_STATUS_LOCKED", "timestamp": {"seconds": "1"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, {"exterior": locked})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    # The same state again after a reconnect (only the timestamp moved) is not activity.
    coordinator._apply_stream_frame("exterior", {"exterior": {**locked["exterior"], "timestamp": {"seconds": "2"}}})
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]
    coordinator._apply_stream_frame("exterior", {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}})
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]  # live now: reconnected at once, no further wait


def test_a_parked_car_swapping_inactive_and_abandoned_is_not_activity(volvo, monkeypatch):
    import asyncio

    def mode(m):
        return {"availability": {"usageMode": f"USAGE_MODE_{m}", "timestamp": {"seconds": "1"}}}

    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, {"availability": mode("ABANDONED")})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    coordinator._apply_stream_frame("availability", mode("INACTIVE"))
    coordinator._apply_stream_frame("availability", mode("ABANDONED"))
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]  # still parked: the 5-minute wait
    coordinator._apply_stream_frame("availability", mode("CONVENIENCE"))
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]  # someone got in: reconnected at once


def test_an_active_car_or_a_recent_command_reconnects_at_once(volvo, monkeypatch):
    import asyncio

    charging = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, charging)
    asyncio.run(coordinator._reconnect_pause("battery", 30.0))  # a normal close: at once
    coordinator.data = {}
    coordinator._last_command_at = clock[0] - 60  # a command a minute ago
    asyncio.run(coordinator._reconnect_pause("battery", 30.0, healthy=False))  # after an error: the backoff
    assert waits == [("sleep", 30.0)]


def test_charging_alone_keeps_only_the_battery_and_climate_streams_live(volvo, monkeypatch):
    import asyncio

    charging = {
        "battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}},
        "availability": {"availability": {"usageMode": "USAGE_MODE_INACTIVE"}},
    }
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, charging)
    for name in ("battery", "parking_climatization"):
        asyncio.run(coordinator._reconnect_pause(name, 30.0))
    assert waits == []  # at once
    for name in ("exterior", "availability", "odometer", "pre_cleaning"):
        asyncio.run(coordinator._reconnect_pause(name, 30.0))
    assert waits == [("sleep", 30.0), ("parked", 300.0), ("parked", 900.0), ("parked", 900.0)]
    assert coordinator.stream_pacing()["lively_now"] == "charging"
    # Anything else happening while it charges still keeps every stream live.
    waits.clear()
    coordinator.data = {**charging, "parking_climatization": {"parkingClimatization": {"runningStatus": "RUNNING_STATUS_ON"}}}
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == []
    assert coordinator.stream_pacing()["lively_now"] == "climate running"


def test_battery_updates_while_charging_do_not_wake_the_parked_streams(volvo, monkeypatch):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator.data, coordinator._stream_wake = {}, asyncio.Event()
    coordinator._streams_waiting = 1
    wake = coordinator._stream_wake
    charging = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}
    coordinator._adapt_interval(charging)
    assert wake.is_set()  # plugging in wakes them once
    wake.clear()
    coordinator._adapt_interval(charging)
    assert not wake.is_set()
    coordinator._adapt_interval({**charging, "availability": {"availability": {"usageMode": "USAGE_MODE_CONVENIENCE"}}})
    assert wake.is_set()  # someone got in
    assert coordinator.stream_pacing()["wakes"] == {"plugged in": 1, "usage mode convenience": 1}


def test_after_a_trip_the_parked_location_is_re_read_twice_and_locking_does_not_end_the_window(volvo, monkeypatch):
    import asyncio

    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    started, reads, sleeps = [], [], []
    coordinator.hass = type("H", (), {"async_create_background_task": lambda self, coro, name: started.append(coro)})()
    coordinator.client.vin = "VIN"
    tiers = coordinator.client._tiers
    tiers.put("location", {"spot": "old"})

    async def refresh(*sections):
        reads.append(sections)

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    coordinator.async_refresh_sections = refresh
    monkeypatch.setattr(volvo.coordinator.asyncio, "sleep", fake_sleep)
    driving = {"availability": {"availability": {"usageMode": "USAGE_MODE_DRIVING"}}}
    parked_locked = {
        "availability": {"availability": {"usageMode": "USAGE_MODE_INACTIVE"}},
        "exterior": {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}},
    }
    coordinator._adapt_interval(driving)
    coordinator._adapt_interval(parked_locked)
    assert not tiers.has("location")  # the spot read during the drive is dropped
    assert coordinator._post_trip_until == clock[0] + 300  # locked, but the window stays
    assert coordinator.update_interval.total_seconds() == 60  # still the active interval
    assert len(started) == 1
    asyncio.run(started[0])
    assert sleeps == [60, 120] and reads == [("location",), ("location",)]  # 1 and 3 minutes after parking


def test_the_settings_check_interval_applies_while_parked_and_unplugged(volvo):
    tiers = volvo.polltiers.SlowTiers()
    tiers.settings_seconds = 600.0
    assert tiers.ttl("target_soc") == 600.0
    tiers.plugged_in = True
    assert tiers.ttl("target_soc") == 300.0
    tiers.plugged_in, tiers.in_use = False, True
    assert tiers.ttl("climate_timers") == 300.0
    assert tiers.ttl("weather") == 300.0  # other readers keep their own schedule


def test_charging_errors_are_listened_for_only_after_plugging_in_or_a_command(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator._last_command_at = 0.0
    assert coordinator._errors_matter() is False  # parked, unplugged, no command
    plugged = {"battery": {"battery": {"chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}}}
    for snap, waited, listening in (
        (plugged, 0, True), (plugged, 200, True), (plugged, 100, False), ({}, 60, False), (plugged, 60, True),
        (plugged, 300, False),
    ):
        clock[0] += waited
        coordinator._adapt_interval(snap)
        assert coordinator._errors_matter() is listening
    coordinator._last_command_at = clock[0] - 200
    assert coordinator._errors_matter() is True  # within 5 minutes of a command
    clock[0] += 120
    assert coordinator._errors_matter() is False


def test_plugging_in_wakes_the_error_stream(volvo, monkeypatch):
    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    woken = []
    coordinator._wake_streams = lambda reason="": woken.append(1)
    plugged = {"battery": {"battery": {"chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}}}
    coordinator._adapt_interval(plugged)
    coordinator._adapt_interval(plugged)
    assert woken == [1]  # once, when the charger was connected


def test_odometer_climate_and_air_purification_wait_while_driving_and_resume_when_the_trip_ends(volvo, monkeypatch):
    import asyncio

    driving = {"availability": {"availability": {"usageMode": "USAGE_MODE_DRIVING"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, driving)
    held = []

    async def hold():
        held.append(1)

    coordinator._wait_until_trip_ends = hold
    for name in ("odometer", "parking_climatization", "pre_cleaning"):
        asyncio.run(coordinator._reconnect_pause(name, 30.0))
    asyncio.run(coordinator._reconnect_pause("battery", 30.0))  # battery keeps reconnecting at once
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert held == [1, 1, 1] and waits == []
    coordinator.data = {"availability": {"availability": {"usageMode": "USAGE_MODE_INACTIVE"}}}
    assert coordinator._driving() is False


def test_diagnostics_say_why_the_charging_error_stream_is_open(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator._last_command_at = 0.0
    assert coordinator.charging_error_listener() == {"listening": False, "reason": "waiting: no plug-in or command in the last 5 min"}
    coordinator._plugged_in_at = clock[0] - 60
    coordinator._errors_connected = True
    assert coordinator.charging_error_listener() == {"listening": True, "reason": "just plugged in"}


def test_diagnostics_say_why_streams_reconnect_when_they_do(volvo, monkeypatch):
    import asyncio

    locked = {"exterior": {"centralLock": "LOCK_STATUS_LOCKED", "timestamp": {"seconds": "1"}}}
    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, {"exterior": locked})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    coordinator.data = {"exterior": locked}
    assert coordinator.stream_pacing()["lively_now"] is None
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    coordinator._streams_waiting = 1  # another stream is still waiting
    coordinator._apply_stream_frame("exterior", {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}})
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    pacing = coordinator.stream_pacing()
    cause = "exterior.centralLock: LOCK_STATUS_LOCKED -> LOCK_STATUS_UNLOCKED"
    assert pacing["lively_now"] == f"lookout change in the last 3 min ({cause})"
    assert pacing["reconnects"] == {
        "at once: " + pacing["lively_now"]: 1, "parked wait (5 min)": 1,
    }
    assert pacing["wakes"] == {f"lookout: {cause}": 1}
    assert pacing["last_wake"]["reason"] == f"lookout: {cause}"


def test_the_active_reason_names_what_is_happening(volvo):
    from_polltiers = volvo.polltiers if hasattr(volvo, "polltiers") else None
    reason = (from_polltiers or volvo.coordinator).active_reason
    assert reason({"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}) is None
    assert reason({"availability": {"availability": {"usageMode": "USAGE_MODE_CONVENIENCE"}}}) == "usage mode convenience"
    assert reason({"exterior": {"exterior": {"tailgate": "OPEN_STATUS_OPEN"}}}) is None
    assert reason({"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}) == "charging"


def test_a_new_message_id_on_the_same_reading_is_not_activity(volvo, monkeypatch):
    import asyncio

    def reading(msg_id, lock="LOCK_STATUS_LOCKED"):
        return {"id": msg_id, "vin": "V", "exterior": {"centralLock": lock, "timestamp": {"seconds": msg_id}}}

    coordinator, clock, waits = _pause_coordinator(volvo, monkeypatch, {"exterior": reading("1")})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    coordinator._apply_stream_frame("exterior", reading("2"))  # a reconnect: Volvo gives every message a new id
    asyncio.run(coordinator._reconnect_pause("availability", 30.0))
    assert waits == [("parked", 300.0)]
    assert coordinator.stream_pacing()["wakes"] == {}
    coordinator._apply_stream_frame("exterior", reading("3", "LOCK_STATUS_UNLOCKED"))
    assert coordinator.stream_pacing()["lively_now"].startswith("lookout change")


def test_car_images_sensor_shows_every_picture(volvo):
    url = "https://cas.volvocars.com/image/dynamic/x/default.png?angle={}"
    parsed = {"images": {"exterior_studio_rear": url.format(3), "exterior_studio_side_left": url.format(5)},
              "refresh_at": 1796039939, "paint_colour": "#677F9C"}
    sensor = volvo.sensor.VolvoCarImages.__new__(volvo.sensor.VolvoCarImages)
    sensor.coordinator = SimpleNamespace(data={"car_images": parsed})
    assert sensor.native_value == 2
    assert sensor.extra_state_attributes["exterior_back"] == url.format(3)
    assert sensor.entity_picture == url.format(5)
    sensor.coordinator = SimpleNamespace(data={"car_images": None})
    assert sensor.native_value is None and sensor.extra_state_attributes == {} and sensor.entity_picture is None


def test_discharge_info_sensors(volvo):
    # Battery field 27, as Volvo's JSON names it. The XC40 doesn't send it, so the sensors are hidden there.
    hidden = volvo.powertrain.sections_without_data({"battery": {"battery": XC40_BATTERY}})
    assert "battery.dischargeInfo" in hidden
    info = {"energyAvailable": 52.5, "energyAvailableIncrease": 6.25, "powerLimit": 120.0}
    snap = {"battery": {"battery": {**XC40_BATTERY, "dischargeInfo": info}}}
    assert "battery.dischargeInfo" not in volvo.powertrain.sections_without_data(snap)
    by_key = {d.key: d for d in volvo.sensor.SENSORS}
    keys = ("discharge_energy_available", "discharge_energy_increase", "discharge_power_limit")
    assert [by_key[k].value_fn(snap) for k in keys] == [52.5, 6.25, 120.0]
    assert all(by_key[k].requires_data == "battery.dischargeInfo" for k in keys)
    # Proto3 JSON leaves a zero out: no gain once warm reads 0, and no discharge info at all reads unknown.
    no_gain = {"battery": {"battery": {"dischargeInfo": {"energyAvailable": 60.0, "powerLimit": 150.0}}}}
    assert by_key["discharge_energy_increase"].value_fn(no_gain) == 0.0
    assert by_key["discharge_energy_available"].value_fn({"battery": {"battery": XC40_BATTERY}}) is None


def test_event_history_records_usage_mode_changes_and_interval(volvo):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)

    def avail(mode):
        return {"availability": {"availability": {"usageMode": f"USAGE_MODE_{mode}",
                                                  "availabilityStatus": "AVAILABILITY_STATUS_AVAILABLE"}}}

    coordinator._event("x")  # creates the history lazily on a bare coordinator
    for snap in (avail("ABANDONED"), avail("DRIVING"), avail("DRIVING")):
        usage = coordinator._describe_availability(snap.get("availability"))
        if usage != coordinator.__dict__.get("_last_usage"):
            coordinator._event("usage mode changed: %s -> %s", coordinator.__dict__.get("_last_usage") or "none", usage)
            coordinator._last_usage = usage
    lines = [line.split(" ", 1)[1] for line in coordinator.events.lines()]
    assert lines[-1] == "usage mode changed: usage mode ABANDONED, AVAILABLE -> usage mode DRIVING, AVAILABLE"
    assert sum(line.startswith("usage mode changed") for line in lines) == 2


def test_event_history_keeps_a_day_and_5000_lines(volvo):
    assert volvo.coordinator.EventHistory().__class__.__module__.endswith("events")
    import importlib
    events = importlib.import_module(volvo.coordinator.EventHistory.__module__)
    assert events.MAX_EVENTS == 5000 and events.MAX_AGE_SECONDS == 86400


def test_first_line_of_a_connection_is_not_recorded_as_a_push(volvo):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = {"battery": {"battery": {"chargeLevel": 50, "updatedAt": "1"}}}
    coordinator._streamed = set()
    coordinator.client = type("C", (), {"_tiers": None})()
    coordinator._adapt_interval = lambda data: False
    coordinator.async_update_listeners = lambda: None
    coordinator._apply_stream_frame("battery", {"battery": {"chargeLevel": 50, "updatedAt": "2"}}, line=1)
    coordinator._apply_stream_frame("battery", {"battery": {"chargeLevel": 51, "updatedAt": "3"}}, line=2)
    lines = [line.split(" ", 1)[1] for line in coordinator.events.lines()]
    assert lines == ["battery stream: pushed a change"]


def test_diagnostics_list_commands_the_car_record_turns_off(volvo):
    import importlib

    diagnostics = importlib.import_module(f"{volvo.coordinator.__package__}.diagnostics")
    client = type("C", (), {"supports_engine_remote_start": False, "supports_timer_settings": False,
                            "supports_journal": False, "supports_climate_timers": True})()
    # The journal is off by option here, not because of the car: not listed.
    coordinator = type("Co", (), {"client": client, "_journal_wanted": False, "_climate_timers_wanted": True})()
    assert diagnostics._unsupported_commands(coordinator) == ["climate_timer_settings", "engine_remote_start"]


def test_a_short_trip_waits_for_the_odometer(volvo, monkeypatch):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    woken = []
    coordinator._wake_streams = lambda reason="": woken.append(reason)

    def step(mode, metres):
        coordinator._adapt_interval({
            "availability": {"availability": {"usageMode": f"USAGE_MODE_{mode}"}},
            "odometer": {"odometer": {"odometerMeters": metres}},
        })

    step("INACTIVE", 1000)
    step("DRIVING", 1000)
    clock[0] += 25
    step("INACTIVE", 1000)
    assert coordinator._post_trip_until == 0.0 and woken[-1] == "short trip ended"
    step("INACTIVE", 1100)  # it did move
    assert coordinator._post_trip_until == clock[0] + 300 and woken[-1] == "trip just ended"


def test_charging_mode_changes_are_recorded(volvo, monkeypatch):
    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    for mode in ("CHARGING_MODE_UNSPECIFIED", "CHARGING_MODE_FAST", "CHARGING_MODE_FAST"):
        coordinator._adapt_interval({"battery": {"battery": {"chargingMode": mode}}})
    lines = [line.split(" ", 1)[1] for line in coordinator.events.lines()]
    assert [line for line in lines if line.startswith("unmapped")] == [
        "unmapped field battery.chargingMode: CHARGING_MODE_UNSPECIFIED -> CHARGING_MODE_FAST"
    ]


def test_wakes_count_only_what_cuts_a_wait_short(volvo):
    import asyncio

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = None

    async def scenario():
        coordinator._stream_wake = asyncio.Event()
        coordinator._wake_streams("nobody waiting")
        assert coordinator._stream_wake.is_set()  # still set, for whoever checks next
        coordinator._stream_wake.clear()
        waiting = [asyncio.create_task(coordinator._wait_for_wake(coordinator._stream_wake, 5)) for _ in range(2)]
        await asyncio.sleep(0)
        coordinator._wake_streams("plugged in")
        coordinator._wake_streams("command")  # already awake
        await asyncio.gather(*waiting)
        assert coordinator._streams_waiting == 0
        coordinator._stream_wake.clear()
        try:
            await coordinator._wait_for_wake(coordinator._stream_wake, 0.001)
        except TimeoutError:
            pass
        assert coordinator._streams_waiting == 0  # a wait that ran out is over too

    asyncio.run(scenario())
    assert coordinator.stream_pacing()["wakes"] == {"plugged in": 1}


def test_routine_lines_stay_out_of_the_event_history(volvo):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator._event("%s stream: routine", "battery", keep=False)
    coordinator._event("%s stream: unusual", "battery")
    assert [line.split(" ", 1)[1] for line in coordinator.events.lines()] == ["battery stream: unusual"]


def test_a_door_or_lock_change_keeps_the_streams_live_for_3_minutes(volvo, monkeypatch):
    locked = {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}}
    coordinator, clock, _ = _pause_coordinator(volvo, monkeypatch, {"exterior": locked})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    coordinator._apply_stream_frame("exterior", {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}})
    clock[0] += 179
    assert coordinator._streams_lively("availability") is True
    clock[0] += 2
    assert coordinator._streams_lively("availability") is False


def test_the_charging_error_listener_waits_quietly_while_the_streams_wake_stays_set(volvo):
    # 22 December: the streams' wake stays set until one of them reconnects, and the listener spun on it, keeping a
    # processor core busy after every trip.
    import asyncio

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = None
    checks = []
    matters = [False]

    def errors_matter():
        checks.append(1)
        return matters[0]

    coordinator._errors_matter = errors_matter

    async def scenario():
        coordinator._stream_wake = asyncio.Event()
        coordinator._wake_streams("before it listens")
        listener = asyncio.create_task(coordinator._wait_until_errors_matter())
        await asyncio.sleep(0)
        coordinator._wake_streams("trip just ended")
        await asyncio.sleep(0.05)
        assert coordinator._stream_wake.is_set()
        assert len(checks) <= 3
        assert not listener.done()
        matters[0] = True
        coordinator._wake_streams("plugged in")
        await asyncio.wait_for(listener, 1)  # still wakes at once

    asyncio.run(scenario())


def test_readings_while_driving_are_not_counted_as_wakes(volvo):
    import asyncio

    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data = None
    driving = [True]
    coordinator._driving = lambda: driving[0]

    async def scenario():
        coordinator._stream_wake = asyncio.Event()
        held = asyncio.create_task(coordinator._wait_until_trip_ends())
        for _ in range(3):
            await asyncio.sleep(0.01)
            coordinator._wake_streams("a reading while driving")
        assert not held.done()
        driving[0] = False
        await asyncio.sleep(0.01)
        coordinator._wake_streams("trip just ended")
        await asyncio.wait_for(held, 1)  # the trip ending still releases it at once

    asyncio.run(scenario())
    assert coordinator.stream_pacing()["wakes"] == {}


def test_every_door_and_lock_change_in_one_reading_is_recorded(volvo, monkeypatch):
    before = {"exterior": {"centralLock": "LOCK_STATUS_LOCKED", "frontRightDoor": "OPEN_STATUS_CLOSED"}}
    coordinator, _, _ = _pause_coordinator(volvo, monkeypatch, {"exterior": before})
    coordinator._streamed, coordinator.async_update_listeners = set(), lambda: None
    coordinator._schedule_refresh = lambda: None
    coordinator._apply_stream_frame(
        "exterior", {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED", "frontRightDoor": "OPEN_STATUS_OPEN"}}
    )
    lines = [line.split(" ", 1)[1] for line in coordinator.events.lines()]
    assert [line for line in lines if line.startswith("lookout change")] == [
        "lookout change: exterior.centralLock: LOCK_STATUS_LOCKED -> LOCK_STATUS_UNLOCKED",
        "lookout change: exterior.frontRightDoor: OPEN_STATUS_CLOSED -> OPEN_STATUS_OPEN",
    ]


def test_a_reading_that_differs_always_names_a_change(volvo):
    changes = volvo.coordinator._lookout_changes
    assert changes({"hood": None}, {}) == ["value: {'hood': None} -> {}"]  # never empty when they differ
    assert changes({"hood": "OPEN_STATUS_CLOSED"}, {"hood": "OPEN_STATUS_CLOSED"}) == []


def _charging(amps=6, status="CHARGING_STATUS_CHARGING"):
    battery = {"chargingStatus": status}
    if amps:
        battery["chargingCurrentAmps"] = amps  # JSON leaves out zeros
    return {"battery": {"battery": battery}}


def _phases_coordinator(volvo, monkeypatch, replies):
    coordinator, clock = _interval_coordinator(volvo, monkeypatch)
    coordinator.data, reads, sleeps = {}, [], []
    coordinator.async_update_listeners = lambda: None
    coordinator.client.vin = "VIN"

    async def read():
        reply = replies[len(reads)]
        reads.append(reply)
        if isinstance(reply, Exception):
            raise reply
        return reply() if callable(reply) else reply

    async def sleep(seconds):
        sleeps.append(seconds)

    def run(coro, name):
        import asyncio

        asyncio.run(coro)

    coordinator.client.get_battery_field_32 = read
    coordinator.hass = type("H", (), {"async_create_background_task": lambda self, coro, name: run(coro, name)})()
    monkeypatch.setattr(volvo.coordinator.asyncio, "sleep", sleep)
    return coordinator, reads, sleeps


def test_phases_named_in_the_battery_reply_need_no_request(volvo, monkeypatch):
    coordinator, reads, _ = _phases_coordinator(volvo, monkeypatch, [3])

    def named(name, **kwargs):
        snap = _charging(**kwargs)
        snap["battery"]["battery"]["chargingPhases"] = name
        return snap

    coordinator._watch_charging_phases(named("CHARGING_PHASES_ONE_PHASE_AC", amps=0))
    assert coordinator.charging_phases == 1
    coordinator._watch_charging_phases(_charging())  # a later reply that leaves the name out
    assert coordinator.charging_phases == 1 and reads == []
    coordinator._watch_charging_phases(named("CHARGING_PHASES_ONE_PHASE_AC", status="CHARGING_STATUS_DONE"))
    assert coordinator.charging_phases is None
    coordinator._watch_charging_phases(named("CHARGING_PHASES_UNSPECIFIED"))  # an unknown name: ask instead
    assert reads == [3] and coordinator.charging_phases == 3


def test_phases_are_read_once_each_time_the_car_starts_drawing_current(volvo, monkeypatch):
    coordinator, reads, _ = _phases_coordinator(volvo, monkeypatch, [3, 1])
    coordinator._watch_charging_phases(_charging(amps=0))  # charging, but no current yet
    assert reads == []
    coordinator._watch_charging_phases(_charging())
    coordinator._watch_charging_phases(_charging(amps=16))
    assert reads == [3] and coordinator.charging_phases == 3
    coordinator._watch_charging_phases(_charging(amps=0))  # the charger pauses to change phases
    assert coordinator.charging_phases is None
    coordinator._watch_charging_phases(_charging(amps=19))
    assert reads == [3, 1] and coordinator.charging_phases == 1
    coordinator._watch_charging_phases(_charging(status="CHARGING_STATUS_IDLE"))
    assert coordinator.charging_phases is None


def test_only_1_and_3_are_shown_as_phases(volvo, monkeypatch):
    for value in (4, 0, None):
        coordinator, reads, _ = _phases_coordinator(volvo, monkeypatch, [value])
        coordinator._watch_charging_phases(_charging())
        coordinator._watch_charging_phases(_charging())
        assert len(reads) == 1 and coordinator.charging_phases is None  # an answer, so it isn't asked again


def test_a_failed_phases_read_is_tried_again_a_few_times(volvo, monkeypatch):
    coordinator, reads, sleeps = _phases_coordinator(volvo, monkeypatch, [RuntimeError("boom"), 3])
    coordinator._watch_charging_phases(_charging())
    assert coordinator.charging_phases == 3 and sleeps == [60.0]
    coordinator, reads, sleeps = _phases_coordinator(volvo, monkeypatch, [RuntimeError("boom")] * 5)
    coordinator._watch_charging_phases(_charging())
    assert len(reads) == 3 and coordinator.charging_phases is None


def test_a_phases_reply_after_the_charge_stopped_is_dropped(volvo, monkeypatch):
    def stops_meanwhile():
        coordinator._watch_charging_phases(_charging(amps=0))
        return 3

    coordinator, _, _ = _phases_coordinator(volvo, monkeypatch, [stops_meanwhile])
    coordinator._watch_charging_phases(_charging())
    assert coordinator.charging_phases is None


def test_charging_current_has_the_phases_and_the_other_readings_do_not(volvo):
    from types import SimpleNamespace

    def sensor(key):
        entity = volvo.sensor.VolvoChargingReadingSensor.__new__(volvo.sensor.VolvoChargingReadingSensor)
        entity.entity_description = next(d for d in volvo.sensor.SENSORS if d.key == key)
        entity.coordinator = SimpleNamespace(data={}, car_info={}, charging_phases=3)
        return entity

    assert sensor("charging_current").extra_state_attributes == {"phases": 3}
    assert sensor("charging_power").extra_state_attributes is None


def test_the_charging_error_listener_is_counted_like_a_stream(volvo, monkeypatch):
    import asyncio
    import importlib
    import types

    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    coordinator.data, coordinator._live_updates, coordinator.stream_policies = None, True, {}
    coordinator.errors_policy = volvo.coordinator.StreamPolicy()
    applied = []
    coordinator._apply_stream_frame = lambda name, frame: applied.append((name, frame))
    coordinator._errors_matter = lambda: True
    mono = [0.0]
    monkeypatch.setattr(volvo.coordinator.time, "monotonic", lambda: mono[0])
    connections = []

    async def stream_errors():
        connections.append(1)
        if len(connections) == 3:
            await asyncio.Event().wait()  # stays open
        mono[0] += 120  # silent until the gateway closes it
        if len(connections) == 2:
            yield {"error": "TIMER"}

    coordinator.client.stream_errors = stream_errors

    async def scenario():
        listener = asyncio.create_task(coordinator._run_error_stream())
        for _ in range(10):
            await asyncio.sleep(0)
        listing = diagnostics._stream_diagnostics(coordinator)["charging_error"]
        listener.cancel()
        await asyncio.gather(listener, return_exceptions=True)
        return listing

    diagnostics = importlib.import_module(f"{volvo.coordinator.__package__}.diagnostics")
    listing = asyncio.run(scenario())
    assert (listing["connections"], listing["lines_received"], listing["last_connection_s"]) == (3, 1, 120)
    assert listing["connected"] is True and listing["proven"] is True and listing["snapshot_only"] is False
    assert listing["last_line_at"] is not None
    assert applied == [("charging_error", {"error": "TIMER"})]
    assert coordinator.errors_policy.connected is False  # after it was cancelled
    assert coordinator.stream_policies == {}  # polls and restarts must not see it
    coordinator._live_updates = False
    assert diagnostics._stream_diagnostics(coordinator) == {}
    assert diagnostics._last_command(types.SimpleNamespace(last_command=None)) is None


def test_diagnostics_show_the_last_command(volvo):
    import importlib
    import json
    import types
    from datetime import UTC, datetime

    diagnostics = importlib.import_module(f"{volvo.coordinator.__package__}.diagnostics")
    last = {"command": "Lock", "result": "sent", "message": "", "at": datetime(2026, 12, 23, tzinfo=UTC)}
    shown = diagnostics._last_command(types.SimpleNamespace(last_command=last))
    assert shown == {"command": "Lock", "result": "sent", "message": "", "at": "2026-12-23T00:00:00+00:00"}
    json.dumps(shown)


def test_poll_interval_changes_say_active_or_idle(volvo, monkeypatch):
    coordinator, _ = _interval_coordinator(volvo, monkeypatch)
    coordinator.stream_policies, coordinator._stream_tasks = {}, {}
    charging = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}
    coordinator._adapt_interval(charging)
    coordinator._adapt_interval({})
    lines = [line.split(" ", 1)[1] for line in coordinator.events.lines() if "poll interval" in line]
    assert lines == ["poll interval now 60 s (active)", "poll interval now 300 s (idle)"]


def _unsent_sensor(volvo, monkeypatch, data, hidden_by=None):
    from types import SimpleNamespace

    entry = SimpleNamespace(entity_id="sensor.power", hidden_by=hidden_by)
    registry = SimpleNamespace(async_update_entity=lambda entity_id, **kw: entry.__dict__.update(kw))
    monkeypatch.setattr(volvo.sensor.er, "async_get", lambda hass: registry)
    mono = [0.0]
    monkeypatch.setattr(volvo.sensor.time, "monotonic", lambda: mono[0])
    entity = volvo.sensor.VolvoChargingReadingSensor.__new__(volvo.sensor.VolvoChargingReadingSensor)
    entity.entity_description = next(d for d in volvo.sensor.SENSORS if d.key == "charging_power")
    entity.coordinator = SimpleNamespace(data=data, last_update_success=True)
    entity.hass, entity.registry_entry = None, entry

    def run(seconds, step=60):
        for _ in range(seconds // step):
            mono[0] += step
            entity._watch_for_reading()

    entity._watch_for_reading()
    return entity, entry, run


def _battery(**fields):
    return {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING", **fields}}}


def test_a_reading_the_car_never_sends_is_hidden_after_ten_minutes_of_charging(volvo, monkeypatch):
    hider = volvo.sensor.er.RegistryEntryHider.INTEGRATION
    entity, entry, run = _unsent_sensor(volvo, monkeypatch, _battery())
    run(540)
    assert entry.hidden_by is None
    run(60)
    assert entry.hidden_by == hider
    entry.hidden_by = None  # the user unhides it
    run(600)
    assert entry.hidden_by is None


def test_a_reading_that_arrives_shows_the_sensor_again(volvo, monkeypatch):
    entity, entry, run = _unsent_sensor(volvo, monkeypatch, _battery())
    run(600)
    entity.coordinator.data = _battery(chargingPowerWatts=1400)
    run(60)
    assert entry.hidden_by is None and entity._reported
    entity.coordinator.data = _battery()
    run(1200)
    assert entry.hidden_by is None


def test_only_time_drawing_power_counts_towards_hiding(volvo, monkeypatch):
    for data in (
        _battery(chargerPowerStatus="CHARGER_POWER_STATUS_NO_POWER_AVAILABLE"),
        {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_IDLE"}}},
        {},
    ):
        _, entry, run = _unsent_sensor(volvo, monkeypatch, data)
        run(1800)
        assert entry.hidden_by is None
    entity, entry, run = _unsent_sensor(volvo, monkeypatch, _battery())
    run(3600, step=3600)  # one long silence is not an hour of charging
    assert entry.hidden_by is None
    entity.coordinator.last_update_success = False
    run(1800)
    assert entry.hidden_by is None


def test_a_sensor_the_user_hid_is_left_alone(volvo, monkeypatch):
    user = "user"
    entity, entry, run = _unsent_sensor(volvo, monkeypatch, _battery(), hidden_by=user)
    run(600)
    entity.coordinator.data = _battery(chargingPowerWatts=1400)
    run(60)
    assert entry.hidden_by == user
