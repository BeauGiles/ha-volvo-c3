"""Charge now, chronos errors and raw protobuf helpers (pure module, no Home Assistant needed)."""

import importlib.util
import struct
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("chronos", ROOT / "chronos.py")
chronos = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(chronos)


def _varint(n):
    out = bytearray()
    while True:
        out.append(n & 0x7F | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def _f(num, value):
    if isinstance(value, int):
        return _varint(num << 3) + _varint(value)
    value = value.encode() if isinstance(value, str) else value
    return _varint(num << 3 | 2) + _varint(len(value)) + value


XC40_CHARGE_NOW = {  # 28 Nov 2026, parked and unplugged
    "status": "SUCCESS",
    "enabledOverrideChargeTimerAction": "ACTION_NOT_APPLICABLE",
    "overrideChargeTimerState": "STATE_OVERRIDE_NOT_ACTIVE",
}


def test_charge_now_as_the_xc40_sends_it():
    assert chronos.charge_now_active(XC40_CHARGE_NOW) is False
    assert chronos.charge_now_attributes(XC40_CHARGE_NOW) == {
        "state": "override_not_active",
        "app_offers": "not_applicable",
    }


def test_charge_now_active_and_unknown():
    assert chronos.charge_now_active({"overrideChargeTimerState": "STATE_OVERRIDE_ACTIVE"}) is True
    assert chronos.charge_now_active({"overrideChargeTimerState": "STATE_OVERRIDE_ACTIVE_PENDING"}) is True
    assert chronos.charge_now_active({"_error": "VolvoApiError: x"}) is None
    assert chronos.charge_now_active(None) is None


def test_an_error_names_the_setting_and_the_reason():
    frame = {
        "id": "x",
        "chargeNowError": {"error": "ERROR_CAR", "chargeNowAction": "CHARGE_NOW_ACTION_START_OVERRIDE_CHARGE_TIMER"},
        "errorTime": {"seconds": "1795851836", "nanos": 5},
    }
    assert chronos.error_attributes(frame) == {
        "setting": "charge_now",
        "error": "car",
        "action": "start_override_charge_timer",
    }
    assert chronos.error_time(frame) == datetime.fromtimestamp(1795851836, tz=UTC)


def test_an_error_the_gateway_sent_with_default_values():
    # The gateway leaves out ERROR_UNSPECIFIED and empty actions.
    assert chronos.error_attributes({"targetSocError": {}}) == {"setting": "target_soc", "error": "unspecified"}
    assert chronos.error_attributes({}) == {}
    assert chronos.error_time({"errorTime": "2026-11-28T07:43:56Z"}) == datetime(2026, 11, 28, 7, 43, 56, tzinfo=UTC)
    assert chronos.error_time({}) is None


def _my_cars(vin, *car_fields):
    return _f(1, _f(1, _f(1, vin) + b"".join(car_fields)))


def test_install_time_is_read_from_the_grpc_car_record():
    # XC40, 28 Nov 2026: field 92 = {1: 1791102281}, 47 s after its 5.2.16 install finished.
    reply = _my_cars("OTHERVIN", _f(92, _f(1, 5))) + _my_cars("MYVIN", _f(5, "536"), _f(92, _f(1, 1791102281)))
    assert chronos.installed_at_from_my_cars(reply, "MYVIN") == 1791102281


def test_no_install_time_before_a_first_ota():
    assert chronos.installed_at_from_my_cars(_my_cars("MYVIN", _f(5, "534")), "MYVIN") is None
    assert chronos.installed_at_from_my_cars(None, "MYVIN") is None
    assert chronos.installed_at_from_my_cars(b"\xff", "MYVIN") is None


def test_data_sharing_as_the_xc40_sends_it():
    assert chronos.data_sharing_from_reply(_f(1, 1) + _f(2, 1) + _f(3, 1)) == {
        "enabled": True, "car_in_sync": True, "read_only": True,
    }
    assert chronos.data_sharing_from_reply(b"") == {"enabled": False, "car_in_sync": False, "read_only": False}
    assert chronos.data_sharing_from_reply(None) is None


def test_raw_replies_are_described_by_field_number():
    assert chronos.describe(_f(1, _f(10, "536") + _f(2, 1))) == {"unknown_1": {"unknown_10": "536", "unknown_2": 1}}
    assert chronos.describe(b"\xff\xfe") == "hex:fffe"


def test_sync_and_updated_at_attributes():
    # As an XC40 sends them (28 Nov 2026).
    metadata = {"id": "x", "updatedAt": "1791043227747", "source": "car",
                "syncStatus": {"status": "SYNCED", "message": ""}, "sourceTimestamp": "0"}
    assert chronos.sync_attributes(metadata) == {
        "updated_at": "2026-10-03T16:00:27.747000+00:00", "changed_by": "car", "sync_status": "synced"}
    pending = {"syncStatus": {"status": "RETRYING_CAR_OFFLINE", "message": "car offline"}}
    assert chronos.sync_attributes(pending) == {"sync_status": "retrying_car_offline", "sync_message": "car offline"}
    assert chronos.sync_attributes(None) == {} and chronos.sync_attributes({}) == {}

    target_soc = {"batteryChargeTargetLevel": 100, "updatedAt": "1795436583461", "source": "mapp"}
    assert chronos.updated_at_attributes(target_soc) == {
        "updated_at": "2026-11-23T12:23:03.461000+00:00", "changed_by": "mapp"}
    assert chronos.updated_at_attributes({"updatedAt": "0"}) == {}


def test_installed_version_is_read_from_the_grpc_car_record():
    # Field 9, consumer_software_version: 5.2.16 on the XC40 (29 Nov 2026).
    reply = _my_cars("OTHERVIN", _f(9, "1.0")) + _my_cars("MYVIN", _f(5, "536"), _f(9, "5.2.16"))
    assert chronos.installed_version_from_my_cars(reply, "MYVIN") == "5.2.16"
    assert chronos.installed_version_from_my_cars(_my_cars("MYVIN", _f(5, "536")), "MYVIN") is None
    assert chronos.installed_version_from_my_cars(None, "MYVIN") is None


def test_charging_inlet_is_read_from_the_grpc_car_record():
    # XC40, 29 Nov 2026: charging (field 35) sends 43 = 3, 44 = 1, 45 = 1: CCS Type 2, AC and DC.
    charging = _f(35, _f(1, 1) + _f(43, 3) + _f(44, 1) + _f(45, 1))
    reply = _my_cars("OTHERVIN", _f(35, _f(43, 6))) + _my_cars("MYVIN", _f(5, "536"), charging)
    assert chronos.charging_inlet_from_my_cars(reply, "MYVIN") == {
        "inlet_type": "ccs_type_2", "supports_ac_charging": True, "supports_dc_charging": True,
    }
    # Proto3 leaves out false: an AC-only car sends no field 45.
    ac_only = _my_cars("MYVIN", _f(35, _f(43, 8) + _f(44, 1)))
    assert chronos.charging_inlet_from_my_cars(ac_only, "MYVIN")["supports_dc_charging"] is False
    assert chronos.charging_inlet_from_my_cars(_my_cars("MYVIN", _f(35, _f(43, 42))), "MYVIN")["inlet_type"] == "unknown_42"


def test_no_charging_inlet_from_an_older_server_or_a_bad_reply():
    assert chronos.charging_inlet_from_my_cars(_my_cars("MYVIN", _f(35, _f(1, 1))), "MYVIN") == {}
    assert chronos.charging_inlet_from_my_cars(_my_cars("MYVIN", _f(5, "536")), "MYVIN") == {}
    assert chronos.charging_inlet_from_my_cars(None, "MYVIN") == {}
    assert chronos.charging_inlet_from_my_cars(b"\xff", "MYVIN") == {}


def test_average_consumption_bug_flag():
    # Restricted (field 74) holds the per-software quirks; 12 = has_reports_avg_electric_consumption_bug.
    flagged = _my_cars("MYVIN", _f(74, _f(6, "5.2.16") + _f(12, 1)))
    assert chronos.avg_consumption_bug_from_my_cars(flagged, "MYVIN") is True
    # The XC40 on 29 Nov 2026: restricted with only the software version.
    assert chronos.avg_consumption_bug_from_my_cars(_my_cars("MYVIN", _f(74, _f(6, "5.2.16"))), "MYVIN") is False
    assert chronos.avg_consumption_bug_from_my_cars(_my_cars("MYVIN", _f(9, "5.2.16")), "MYVIN") is None
    assert chronos.avg_consumption_bug_from_my_cars(None, "MYVIN") is None


def test_cabin_air_filter_rating():
    assert chronos.air_filter_health({"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_MODERATE"}) == "moderate"
    assert chronos.air_filter_needs_replacing({"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_POOR"}) is True
    assert chronos.air_filter_needs_replacing({"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_GOOD"}) is False
    # What an XC40 sends (28 Nov 2026), and values the app doesn't show.
    assert chronos.air_filter_health({"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_UNSPECIFIED"}) is None
    assert chronos.air_filter_health({"airFilterHealthStatus": "AIR_FILTER_HEALTH_STATUS_SOMETHING_NEW"}) is None
    assert chronos.air_filter_needs_replacing(None) is None


def test_battery_field_32_is_read_from_the_raw_reply():
    # GetBatteryResponse: 1 id, 2 vin, 3 battery. Field 7 is the charging status.
    battery = _f(7, 1) + _f(32, 3)
    assert chronos.battery_field_32_from_reply(_f(1, "id") + _f(2, "MYVIN") + _f(3, battery)) == 3
    assert chronos.battery_field_32_from_reply(_f(1, "id") + _f(3, _f(7, 1))) is None  # not sent
    assert chronos.battery_field_32_from_reply(_f(32, 3)) is None  # not in the battery
    assert chronos.battery_field_32_from_reply(None) is None


def test_target_soc_shows_a_target_the_car_has_not_confirmed():
    reply = {
        "targetSoc": {"batteryChargeTargetLevel": 90, "source": "mapp"},
        "pendingTargetSoc": {"batteryChargeTargetLevel": 80, "source": "mapp"},
    }
    assert chronos.target_soc_attributes(reply) == {"changed_by": "mapp", "pending_target": 80}
    assert chronos.target_soc_attributes({"targetSoc": reply["targetSoc"]}) == {"changed_by": "mapp"}
    for pending in ({}, None, "80", {"batteryChargeTargetLevel": "x"}):
        assert "pending_target" not in chronos.target_soc_attributes({**reply, "pendingTargetSoc": pending})
    assert chronos.target_soc_attributes(None) == {}


def test_12v_level_is_health_field_49():
    def reply(level):
        health = _f(3, 500) + _varint(49 << 3 | 5) + struct.pack("<f", level)
        return _f(1, "id") + _f(2, "vin") + _f(3, health)

    assert chronos.health_12v_level_from_reply(reply(87.0)) == 87.0
    assert chronos.health_12v_level_from_reply(reply(130.0)) is None
    assert chronos.health_12v_level_from_reply(_f(3, _f(3, 500))) is None
    assert chronos.health_12v_level_from_reply(None) is None
