"""OTA update state and scheduler replies (the module has no Home Assistant imports)."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "volvo_ota", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "ota.py"
)
ota = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ota)


def _len(field: int, payload: bytes) -> bytes:
    return bytes([(field << 3) | 2, len(payload)]) + payload


def _var(field: int, value: int) -> bytes:
    out = bytearray([field << 3])
    while True:
        b = value & 0x7F
        value >>= 7
        out.append(b | (0x80 if value else 0))
        if not value:
            return bytes(out)


def test_scheduler_reply_is_decoded():
    scheduler = _var(1, 2) + _var(2, 3600) + _len(3, _var(1, 1_764_201_600)) + _len(4, b"abc-123") + _var(5, 1)
    assert ota.parse_scheduler_reply(_len(1, scheduler)) == {
        "status": "scheduled",
        "relative_time": 3600,
        "scheduled_time": "2025-11-27T00:00:00+00:00",
        "software_id": "abc-123",
        "set_by": "app",
    }
    assert ota.parse_scheduler_reply(b"") is None


def test_installed_version_follows_state():
    car = {"consumerSoftwareVersion": "5.2.16"}
    # Nothing pending: the advertised version is the installed one.
    assert ota.installed_version({"version": "5.2.16", "status": 9}, car, None) == "5.2.16"
    assert ota.installed_version({"version": "5.2.16"}, car, None) == "5.2.16"
    # An update is waiting: keep the last known installed version, else the car record's.
    assert ota.installed_version({"version": "5.3.0", "status": 1}, car, "5.2.15") == "5.2.15"
    assert ota.installed_version({"version": "5.3.0", "status": 1}, car, None) == "5.2.16"
    assert ota.installed_version({}, None, None) is None


def test_states():
    assert ota.state_name({"status": 12}) == "installation_scheduled"
    assert ota.state_name({"status": 99}) == "unknown"
    assert ota.state_name({}) is None
    assert ota.is_in_progress({"status": 6}) and not ota.is_in_progress({"status": 1})
    # Home Assistant refuses Install while in progress, and a downloaded or scheduled update can be installed.
    assert not ota.is_in_progress({"status": 3}) and not ota.is_in_progress({"status": 12})


def test_release_notes_markup_becomes_markdown():
    # The XC40's 5.2.16 notes (28 Nov 2026 dump).
    raw = "<textblock>This update includes minor refinements and stability improvements.</textblock><linefeed/>"
    assert ota.release_notes(raw) == "This update includes minor refinements and stability improvements."
    longer = (
        "<textblock>New in this update:</textblock><linefeed/><bullet/>Faster charging &amp; more"
        "<linefeed/><bullet/>Fixes<linefeed/><textblock>Thanks</textblock>"
    )
    assert ota.release_notes(longer) == "New in this update:\n\n- Faster charging & more\n\n- Fixes\nThanks"
    assert ota.release_notes("") is None
    assert ota.release_notes(None) is None
    assert ota.release_notes("<linefeed/>") is None


def test_nothing_scheduled_reads_as_minus_two():
    # As an XC40 sends it when idle (28 Nov 2026): relative_time -2 as a 10-byte varint.
    scheduler = _var(2, (1 << 64) - 2)
    assert ota.parse_scheduler_reply(_len(1, scheduler))["relative_time"] == -2


def _api_function(name: str):
    """A module-level parser from volvo_api.py, run from source (the module itself needs aiohttp)."""
    import ast
    import struct
    from typing import Any

    source = (Path(__file__).parents[1] / "custom_components" / "volvo_au" / "volvo_api.py").read_text()
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    scope = {"struct": struct, "Any": Any}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "volvo_api.py", "exec"), scope)
    return scope[name]


def test_software_info_reads_install_time_and_scheduling_rules():
    parse = _api_function("_parse_software_info_frame")
    duration = lambda seconds: _var(1, seconds)  # noqa: E731
    update = (_var(4, 9) + _len(5, duration(5400)) + _len(6, b"5.2.16")
              + _len(9, _len(1, duration(600)) + _len(2, duration(7 * 86400)) + _len(3, duration(1800))))
    info = parse(_len(1, update))
    assert info["estimated_install_seconds"] == 5400
    assert ota.install_time_attributes(info) == {
        "estimated_install_minutes": 90,
        "earliest_schedule_minutes_ahead": 10,
        "latest_schedule_minutes_ahead": 10080,
        "reschedule_limit_minutes": 30,
    }
    # Nothing sent: no attributes.
    assert ota.install_time_attributes(parse(_len(1, _var(4, 9) + _len(6, b"5.2.16")))) == {}


def test_weather_report_reads_the_condition():
    import struct

    parse = _api_function("_parse_weather_report_frame")
    report = _var(1, 1795854661528) + bytes([(2 << 3) | 1]) + struct.pack("<d", 22.6) + _var(3, 4)
    assert parse(_len(1, report)) == {"timestamp_ms": 1795854661528, "temperature_c": 22.6, "condition_code": 4}


def test_the_car_record_version_wins_over_an_offered_update():
    # Upstream #43: a car on 4.2.11 with 4.3.0 offered showed 4.3.0.
    offered = {"version": "4.3.0", "status": 1}
    assert ota.installed_version(offered, {"consumerSoftwareVersion": "4.2.11"}, None, "4.2.11") == "4.2.11"
    # Installed without OTA ever reporting it done: the re-read record still moves the version on.
    assert ota.installed_version({}, {"consumerSoftwareVersion": "5.1.9"}, "5.1.9", "5.2.16") == "5.2.16"
    # No record version: the old order.
    assert ota.installed_version(offered, {"consumerSoftwareVersion": "4.2.11"}, None, None) == "4.2.11"
