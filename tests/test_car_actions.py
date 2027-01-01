"""set_charge_timer, clear_charge_timer and start_climate: ported from Polestar C3's actions of the same names."""

from __future__ import annotations

import asyncio
from datetime import time
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo, with_climate_start

XC40 = {
    "supportsGlobalChargeTimer": True,
    "supportsParkingClimatization": True,
    "supportsParkingClimatizationCompartmentTemperatureSettings": False,
    "supportsParkingClimatizationFrontSeatsSettings": False,
    "supportsParkingClimatizationRearSeatsSettings": False,
    "supportsParkingClimatizationSteeringWheelSettings": False,
}
# A car that takes every setting (none seen yet): two seat levels in front, three at the back.
FULL = {
    **XC40,
    "supportsParkingClimatizationCompartmentTemperatureSettings": True,
    "parkingClimatizationCompartmentTemperatureMinLimit": 16,
    "parkingClimatizationCompartmentTemperatureMaxLimit": 28,
    "supportsParkingClimatizationFrontSeatsSettings": True,
    "parkingClimatizationFrontSeatsSettingLevels": 2,
    "supportsParkingClimatizationRearSeatsSettings": True,
    "supportsParkingClimatizationSteeringWheelSettings": True,
}
SCHEDULE = {"globalChargeTimer": {"start": {"hour": 22}, "stop": {"hour": 6, "minute": 30}, "activated": True}}


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _car(volvo, monkeypatch, car_info=XC40, data=None):
    sent = []

    async def set_global_charge_timer(**kwargs):
        sent.append(("set_global_charge_timer", kwargs))
        return {"ok": True}

    async def climatization_start(temperature=None, seats=None):
        sent.append(("climatization_start", temperature, seats))
        return {"ok": True}

    car = SimpleNamespace(
        client=SimpleNamespace(
            vin="VIN1", has_charging=True, set_global_charge_timer=set_global_charge_timer,
            climatization_start=climatization_start,
        ),
        car_info=car_info, data={} if data is None else data, climate_temperature=None, climate_seats={},
        notes=[], started=[],
    )
    with_climate_start(volvo, car)
    car.note_command = lambda method, res: car.notes.append(method)
    car.note_climate_start = lambda temperature, seats: car.started.append((temperature, seats))
    devices = {"dev1": SimpleNamespace(identifiers={("volvo_au", "VIN1")})}
    monkeypatch.setattr(volvo.timer_actions.dr, "async_get", lambda hass: SimpleNamespace(async_get=devices.get),
                        raising=False)
    hass = SimpleNamespace(data={"volvo_au": {"entry": car}})
    return volvo.car_actions, hass, car, sent


def _run(coro):
    return asyncio.run(coro)


# ---- charging schedule ----


def test_set_charge_timer_changes_only_what_is_given(volvo, monkeypatch):
    ca, hass, car, sent = _car(volvo, monkeypatch, data={"global_charge_timer": SCHEDULE})
    _run(ca.async_set_charge_timer(hass, {"device_id": ["dev1"], "start_time": time(23, 15)}))
    assert sent == [("set_global_charge_timer", {"start_hour": 23, "start_minute": 15, "end_hour": 6,
                                                 "end_minute": 30, "enabled": True})]
    assert car.notes == ["set_global_charge_timer"]


def test_set_charge_timer_sets_everything_in_one_call(volvo, monkeypatch):
    ca, hass, _car_, sent = _car(volvo, monkeypatch, data={"global_charge_timer": SCHEDULE})
    _run(ca.async_set_charge_timer(hass, {"device_id": "dev1", "start_time": time(1, 0), "stop_time": time(5, 45),
                                          "enabled": False}))
    assert sent[0][1] == {"start_hour": 1, "start_minute": 0, "end_hour": 5, "end_minute": 45, "enabled": False}


def test_set_charge_timer_needs_something_to_set(volvo, monkeypatch):
    ca, hass, _c, sent = _car(volvo, monkeypatch, data={"global_charge_timer": SCHEDULE})
    with pytest.raises(Exception, match="at least one of"):
        _run(ca.async_set_charge_timer(hass, {"device_id": "dev1"}))
    assert not sent


def test_set_charge_timer_needs_both_times_before_the_schedule_is_read(volvo, monkeypatch):
    ca, hass, _c, sent = _car(volvo, monkeypatch)
    with pytest.raises(Exception, match="give both start_time and stop_time"):
        _run(ca.async_set_charge_timer(hass, {"device_id": "dev1", "enabled": True}))
    _run(ca.async_set_charge_timer(hass, {"device_id": "dev1", "start_time": time(0, 0), "stop_time": time(6, 0)}))
    assert sent[0][1] == {"start_hour": 0, "start_minute": 0, "end_hour": 6, "end_minute": 0, "enabled": True}


@pytest.mark.parametrize(
    ("car_info", "has_charging"),
    [({**XC40, "supportsGlobalChargeTimer": False}, True), (XC40, False)],
)
def test_set_charge_timer_refuses_a_car_without_a_schedule(volvo, monkeypatch, car_info, has_charging):
    ca, hass, car, sent = _car(volvo, monkeypatch, car_info=car_info, data={"global_charge_timer": SCHEDULE})
    car.client.has_charging = has_charging
    with pytest.raises(Exception, match="no charging"):
        _run(ca.async_set_charge_timer(hass, {"device_id": "dev1", "enabled": True}))
    assert not sent


def test_clear_charge_timer_switches_the_schedule_off_and_keeps_the_times(volvo, monkeypatch):
    ca, hass, _c, sent = _car(volvo, monkeypatch, data={"global_charge_timer": SCHEDULE})
    _run(ca.async_clear_charge_timer(hass, {"device_id": "dev1"}))
    assert sent == [("set_global_charge_timer", {"start_hour": 22, "start_minute": 0, "end_hour": 6,
                                                 "end_minute": 30, "enabled": False})]


def test_a_failed_schedule_command_is_reported(volvo, monkeypatch):
    ca, hass, car, _sent = _car(volvo, monkeypatch, data={"global_charge_timer": SCHEDULE})

    async def refused(**kwargs):
        return {"ok": False, "error": "the car is offline"}

    car.client.set_global_charge_timer = refused
    with pytest.raises(Exception, match="the car is offline"):
        _run(ca.async_clear_charge_timer(hass, {"device_id": "dev1"}))


# ---- start climate ----


def test_start_climate_on_the_xc40_sends_a_plain_start(volvo, monkeypatch):
    ca, hass, car, sent = _car(volvo, monkeypatch)
    _run(ca.async_start_climate(hass, {"device_id": "dev1"}))
    assert sent == [("climatization_start", None, None)]
    assert car.notes == ["climatization_start"] and car.started == [(None, None)]


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [("temperature", 21.0, "temperature"), ("front_left_seat", "level1", "front left seat"),
     ("steering_wheel", "off", "steering wheel")],
)
def test_start_climate_refuses_settings_the_car_does_not_take(volvo, monkeypatch, field, value, match):
    ca, hass, _c, sent = _car(volvo, monkeypatch)
    with pytest.raises(Exception, match=f"doesn't take a {match}"):
        _run(ca.async_start_climate(hass, {"device_id": "dev1", field: value}))
    assert not sent


def test_start_climate_sends_given_settings_over_the_saved_ones(volvo, monkeypatch):
    ca, hass, car, sent = _car(volvo, monkeypatch, car_info=FULL)
    car.climate_temperature = 20.0
    car.climate_seats = {"front_left_seat": "off", "steering_wheel": "level1"}
    _run(ca.async_start_climate(hass, {"device_id": "dev1", "temperature": 23.5, "front_left_seat": "level2",
                                       "rear_right_seat": "level3"}))
    assert sent == [("climatization_start", 23.5, {"front_left_seat": "level2", "steering_wheel": "level1",
                                                    "rear_right_seat": "level3"})]


def test_start_climate_uses_the_saved_settings_when_none_are_given(volvo, monkeypatch):
    ca, hass, car, sent = _car(volvo, monkeypatch, car_info=FULL)
    car.climate_temperature = 20.0
    car.climate_seats = {"front_left_seat": "level1"}
    _run(ca.async_start_climate(hass, {"device_id": "dev1"}))
    assert sent == [("climatization_start", 20.0, {"front_left_seat": "level1"})]


@pytest.mark.parametrize(
    ("data", "match"),
    [({"temperature": 30.0}, "between 16 and 28"), ({"front_right_seat": "level3"}, "no level3 for the front right")],
)
def test_start_climate_refuses_values_outside_the_cars_range(volvo, monkeypatch, data, match):
    ca, hass, _c, sent = _car(volvo, monkeypatch, car_info=FULL)
    with pytest.raises(Exception, match=match):
        _run(ca.async_start_climate(hass, {"device_id": "dev1", **data}))
    assert not sent


def test_start_climate_refuses_a_car_without_remote_climate(volvo, monkeypatch):
    ca, hass, _c, sent = _car(volvo, monkeypatch, car_info={**XC40, "supportsParkingClimatization": False})
    with pytest.raises(Exception, match="no remote climate"):
        _run(ca.async_start_climate(hass, {"device_id": "dev1"}))
    assert not sent


def test_the_actions_are_described_and_named():
    import json
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "volvo_au"
    blocks = re.split(r"^(?=[a-z_]+:$)", (root / "services.yaml").read_text(), flags=re.M)
    services = {
        b.split(":", 1)[0]: re.findall(r"^    ([a-z_]+):$", b.partition("  fields:\n")[2], flags=re.M)
        for b in blocks if b.strip()
    }
    strings = json.loads((root / "strings.json").read_text())["services"]
    for name in ("set_charge_timer", "clear_charge_timer", "start_climate", "send_destination"):
        assert strings[name]["name"]
        assert services[name] == list((strings[name].get("fields") or {})), name


# ---- saved charge locations ----

LOCATIONS = {"charge_locations": {"chargeLocations": [{"locationId": "home", "locationAlias": "Home"}]}}


def _location_car(volvo, monkeypatch, data=LOCATIONS):
    ca, hass, car, sent = _car(volvo, monkeypatch, data=data)

    def recorder(name):
        async def call(*args, **kwargs):
            sent.append((name, args, kwargs))
            return {"ok": True}
        return call

    for name in ("create_charge_location", "update_charge_location", "delete_charge_location"):
        setattr(car.client, name, recorder(name))
    car.refreshed = []

    async def refresh():
        car.refreshed.append(True)

    car.async_request_refresh = refresh
    return ca, hass, car, sent


def test_create_charge_location_sends_the_settings(volvo, monkeypatch):
    ca, hass, car, sent = _location_car(volvo, monkeypatch)
    _run(ca.async_create_charge_location(hass, {"device_id": "dev1", "alias": "Work", "amp_limit": 16,
                                                "minimum_soc": 20, "optimised_charging": True}))
    assert sent == [("create_charge_location", ("Work",),
                     {"amp_limit": 16, "minimum_soc": 20, "optimised_charging": True})]
    assert car.notes == ["create_charge_location"] and car.refreshed


def test_update_charge_location_sends_only_what_is_given(volvo, monkeypatch):
    ca, hass, _c, sent = _location_car(volvo, monkeypatch)
    _run(ca.async_update_charge_location(hass, {"device_id": "dev1", "location_id": "home", "alias": "House",
                                                "minimum_soc": 0}))
    assert [(s[1][1], s[1][2]) for s in sent] == [("alias", "House"), ("minimum_soc", 0)]


def test_update_charge_location_needs_something_to_change(volvo, monkeypatch):
    ca, hass, _c, sent = _location_car(volvo, monkeypatch)
    with pytest.raises(Exception, match="at least one of"):
        _run(ca.async_update_charge_location(hass, {"device_id": "dev1", "location_id": "home"}))
    assert not sent


@pytest.mark.parametrize("action", ["async_update_charge_location", "async_delete_charge_location"])
def test_an_unknown_location_id_is_refused_before_sending(volvo, monkeypatch, action):
    ca, hass, _c, sent = _location_car(volvo, monkeypatch)
    with pytest.raises(Exception, match=r"no saved charge location with id hom\. Saved: Home \(home\)"):
        _run(getattr(ca, action)(hass, {"device_id": "dev1", "location_id": "hom", "alias": "x"}))
    assert not sent


def test_delete_charge_location(volvo, monkeypatch):
    ca, hass, car, sent = _location_car(volvo, monkeypatch)
    _run(ca.async_delete_charge_location(hass, {"device_id": "dev1", "location_id": "home"}))
    assert sent == [("delete_charge_location", ("home",), {})] and car.refreshed


def test_charge_location_change_refusals():
    # volvo_api needs network libraries the tests do not load, so run just the reply decoder from its source
    from pathlib import Path

    from .ha_stubs import load_volvo  # noqa: F401  (keeps the import style of this module)

    source = (Path(__file__).parent.parent / "custom_components/volvo_au/volvo_api.py").read_text()
    start = source.index("CHARGE_NOW_REASONS")
    end = source.index("# ----", start)
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_cmds", Path(__file__).parent.parent / "custom_components/volvo_au/commands.py")
    namespace = {"Any": object}
    try:
        cmds = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cmds)
        namespace["_proto_fields"] = cmds.proto_fields
    except Exception:  # noqa: BLE001
        pytest.skip("commands.py needs Home Assistant")
    exec(source[start:end], namespace)
    is_command, refusal = namespace["_is_chronos_command"], namespace["chronos_refusal"]
    assert is_command("/chronos.services.v1.ChargeLocationService/DeleteLocation")
    assert not is_command("/chronos.services.v1.ChargeLocationService/GetChargeLocations")
    path = "/chronos.services.v1.ChargeLocationService/UpdateAlias"
    assert refusal(path, [b"\x08\x04"]) == "Volvo could not find that charge location"
    assert refusal(path, [b"\x08\x01"]) is None


@pytest.mark.parametrize(
    ("action", "extra"),
    [("async_create_charge_location", {"alias": "Home"}), ("async_update_charge_location", {"location_id": "home",
     "alias": "x"}), ("async_delete_charge_location", {"location_id": "home"})],
)
def test_charge_location_actions_wait_for_a_saved_location(volvo, monkeypatch, action, extra):
    ca, hass, _c, sent = _location_car(volvo, monkeypatch, data={})
    with pytest.raises(Exception, match="no saved charge locations. Save one in the Volvo Cars app first"):
        _run(getattr(ca, action)(hass, {"device_id": "dev1", **extra}))
    assert not sent


# ---- send to car ----

PLACE = {"device_id": ["dev1"], "latitude": -33.8568, "longitude": 151.2153, "name": "Opera House"}


def _destination_car(volvo, monkeypatch, flag=True, result=None):
    ca, hass, car, sent = _car(volvo, monkeypatch, car_info={**XC40, "supportsSendNavigationDestination": flag})

    async def send_destination(latitude, longitude, name):
        sent.append(("send_destination", latitude, longitude, name))
        return result or {"ok": True, "status": "success"}

    car.client.send_destination = send_destination
    return ca, hass, car, sent


def test_send_destination_returns_the_status(volvo, monkeypatch):
    ca, hass, car, sent = _destination_car(volvo, monkeypatch)
    assert _run(ca.async_send_destination(hass, PLACE)) == {"status": "success"}
    assert sent == [("send_destination", -33.8568, 151.2153, "Opera House")]
    assert car.notes == ["send_destination"]


def test_send_destination_raises_when_the_car_refuses(volvo, monkeypatch):
    ca, hass, car, sent = _destination_car(
        volvo, monkeypatch, result={"ok": False, "status": "unknown_error", "error": "unknown error"}
    )
    with pytest.raises(Exception, match="unknown error"):
        _run(ca.async_send_destination(hass, PLACE))


@pytest.mark.parametrize("flag", [False, None])
def test_send_destination_needs_the_flag(volvo, monkeypatch, flag):
    ca, hass, car, sent = _destination_car(volvo, monkeypatch, flag=flag)
    with pytest.raises(Exception, match="takes destinations"):
        _run(ca.async_send_destination(hass, PLACE))
    assert not sent


@pytest.mark.parametrize(("flag", "offered"), [(True, ["send_destination"]), (False, []), (None, [])])
def test_send_destination_is_offered_only_with_the_flag(volvo, monkeypatch, flag, offered):
    ca, hass, car, sent = _destination_car(volvo, monkeypatch, flag=flag)
    registered = []
    hass.services = SimpleNamespace(
        has_service=lambda domain, name: name in registered,
        async_register=lambda domain, name, handler, **kwargs: registered.append(name),
    )
    monkeypatch.setattr(ca, "vol", SimpleNamespace(
        Schema=lambda *a, **k: None, Optional=str, Required=str, All=lambda *a: None, Coerce=lambda *a: None,
        Range=lambda **k: None, Length=lambda **k: None,
    ))
    monkeypatch.setattr(ca, "cv", SimpleNamespace(entity_ids=None, ensure_list=None, string=None))
    ca.async_register_send_destination(hass, car)
    ca.async_register_send_destination(hass, car)
    assert registered == offered
