"""Parking climate settings (pure module, no Home Assistant imports)."""

import importlib.util
import struct
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "climate", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "climate.py"
)
climate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(climate)

VIN = "YV1ABC12345678901"
BASE = b"\x0a\x13\x0a\x11" + VIN.encode() + b"\x10\x01"


def test_plain_start_is_unchanged():
    assert climate.start_message(VIN) == BASE


def test_temperature_and_seats_appended_in_field_order():
    msg = climate.start_message(VIN, 22.5, {"steering_wheel": "level2", "front_left_seat": "level3", "front_right_seat": "off"})
    assert msg == BASE + b"\x1d" + struct.pack("<f", 22.5) + b"\x20\x01" + b"\x28\x04" + b"\x40\x03"


def test_unknown_names_and_levels_ignored():
    assert climate.start_message(VIN, None, {"nope": "level1", "rear_left_seat": "level9"}) == BASE


def test_supported_only_when_true():
    assert climate.supported({"x": True}, "x")
    assert not climate.supported({"x": False}, "x")
    assert not climate.supported({}, "x")
    assert not climate.supported(None, "x")


def test_options_and_limits():
    assert climate.seat_options({}, "k") == ["off", "level1", "level2", "level3"]
    assert climate.seat_options({"k": 2}, "k") == ["off", "level1", "level2"]
    assert climate.seat_options({"k": True}, "k") == ["off", "level1", "level2", "level3"]
    assert climate.temperature_limits({}) == (16.0, 28.0)
    car = {
        "parkingClimatizationCompartmentTemperatureMinLimit": 18,
        "parkingClimatizationCompartmentTemperatureMaxLimit": 26,
    }
    assert climate.temperature_limits(car) == (18.0, 26.0)


# --- Climate state, attributes and action (harmonised with Polestar C3) ---

import pytest  # noqa: E402

ON = "RUNNING_STATUS_ON"


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({"runningStatus": ON, "ventilation": "VENTILATION_COOLING"}, "cooling"),
        ({"runningStatus": ON, "ventilation": "VENTILATION_HEATING"}, "heating"),
        ({"runningStatus": ON, "ventilation": "VENTILATION_NEUTRAL"}, "ventilating"),
        ({"runningStatus": ON, "ventilation": "VENTILATION_UNSPECIFIED"}, None),
        ({"runningStatus": ON, "heatOrCoolAction": "HEAT_OR_COOL_ACTION_COOLING_FAST"}, "cooling"),
        ({"runningStatus": ON, "heatOrCoolAction": "HEAT_OR_COOL_ACTION_NOT_REQUIRED"}, "ventilating"),
        ({"runningStatus": "RUNNING_STATUS_ON_HEATING"}, "heating"),
        # Off: the car keeps its last ventilation, which is not what the climate is doing.
        ({"runningStatus": "RUNNING_STATUS_OFF", "ventilation": "VENTILATION_COOLING"}, None),
        ({"runningStatus": "RUNNING_STATUS_PENDING", "ventilation": "VENTILATION_COOLING"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_climate_action(record, expected):
    assert climate.climate_action(record) == expected


def test_running_status_request_type_and_action_sensor():
    assert climate.running_status(None) is None
    assert climate.running_status({"runningStatus": ON}) == "active"
    assert climate.running_status({"runningStatus": "RUNNING_STATUS_PENDING"}) == "start_attempt"
    assert climate.running_status({"runningStatus": "RUNNING_STATUS_OFF"}) == "idle"
    assert climate.running_status({"runningStatus": "RUNNING_STATUS_UNSPECIFIED"}) == "undefined"
    assert climate.start_reason({"runningStatus": ON, "startReason": "START_REASON_KEEP_CLIMATE"}) == "keep_climate"
    assert climate.start_reason({"runningStatus": "RUNNING_STATUS_OFF", "startReason": "START_REASON_TIMER"}) == "undefined"
    assert climate.action_state(None) is None
    assert climate.action_state({"runningStatus": "RUNNING_STATUS_OFF", "ventilation": "VENTILATION_COOLING"}) == "off"
    assert climate.action_state({"runningStatus": ON, "ventilation": "VENTILATION_HEATING"}) == "heating"


# The XC40's climate-on record (29 Nov 2026), with a warning added.
XC40_ON = {
    "runningStatus": ON,
    "runtimeLeftMinutes": 29,
    "errors": [],
    "warnings": ["WARNING_TYPE_RUN_TIME_NEARING_LIMIT"],
    "ventilation": "VENTILATION_COOLING",
    "requestedCompartmentTemperatureCelsius": 22.0,
    "startedAt": {"seconds": "1795906207", "nanos": 913370000},
    "startReason": "START_REASON_REMOTE",
    "endingAt": {"seconds": "1795908000", "nanos": 681124000},
    "mainClimateRunningStatus": "MAIN_CLIMATE_RUNNING_STATUS_UNSPECIFIED",
}


def test_switch_attributes_while_running():
    assert climate.attributes(XC40_ON) == {
        "runtime_left_minutes": 29,
        "start_reason": "now_from_remote",
        "action": "cooling",
        "target_temperature": 22.0,
        "started_at": "2026-11-28T22:50:07+00:00",
        "ends_at": "2026-11-28T23:20:00+00:00",
        "warnings": ["run_time_nearing_limit"],
    }


def test_switch_attributes_while_off_keep_only_errors():
    off = {**XC40_ON, "runningStatus": "RUNNING_STATUS_OFF", "runtimeLeftMinutes": 0, "warnings": [],
           "errors": ["ERROR_TYPE_BATTERY_LOW", "ERROR_TYPE_UNSPECIFIED", 8, 42]}
    assert climate.attributes(off) == {
        "runtime_left_minutes": 0,
        "errors": ["battery_low", "reached_max_runtime", "error_type_42"],
    }
    assert climate.attributes(None) is None
    assert climate.attributes({}) is None
