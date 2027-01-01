"""Climate timer settings (issue #156): parsed from GetTimerSettings, sent whole with SetTimerSettings."""

from __future__ import annotations

import asyncio
import struct
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo

# How the JSON gateway is expected to send it (names from the Polestar app's proto; no Volvo reply seen yet).
REPLY = {
    "timerSettings": {
        "seatHeatingIntensity": {"frontRowLeftSeat": "I_LEVEL2", "frontRowRightSeat": "I_OFF"},
        "steeringWheelHeatingIntensity": "I_LEVEL1",
        "requestedCompartmentTemperatureCelsius": 21.5,
        "isCompartmentTemperatureRequested": True,
        "batteryPreconditioning": "BP_WHEN_PLUGGED",
    },
}
TIMER_CAR = {
    "parkingClimatizationMaxNumberOfTimers": 8,
    "supportsParkingClimatizationTimerSettings": True,
    "supportsParkingClimatizationFrontSeatsSettings": True,
    "supportsParkingClimatizationRearSeatsSettings": False,
    "supportsParkingClimatizationSteeringWheelSettings": True,
}


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _fields(data: bytes) -> list[tuple[int, int, object]]:
    out, i = [], 0
    while i < len(data):
        key, i = _varint(data, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(data, i)
        elif wire == 5:
            value, i = struct.unpack("<f", data[i:i + 4])[0], i + 4
        else:
            length, i = _varint(data, i)
            value, i = data[i:i + length], i + length
        out.append((field, wire, value))
    return out


def _varint(data: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        b = data[i]
        i += 1
        value |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return value, i


def test_parse_reads_names_and_leaves_undefined_settings_unknown(volvo):
    ts = volvo.load("timer_settings")
    assert ts.parse(REPLY) == {
        "front_left_seat": "level2", "front_right_seat": "off", "rear_left_seat": None, "rear_right_seat": None,
        "steering_wheel": "level1", "temperature": 21.5, "temperature_requested": True,
        "battery_preconditioning": "when_plugged",
    }


def test_parse_takes_numbers_and_prefers_a_pending_change(volvo):
    ts = volvo.load("timer_settings")
    reply = {**REPLY, "pendingTimerSettings": {"steeringWheelHeatingIntensity": 4, "batteryPreconditioning": 3}}
    parsed = ts.parse(reply)
    assert parsed["steering_wheel"] == "level3" and parsed["battery_preconditioning"] == "on"
    assert parsed["front_left_seat"] is None and parsed["temperature_requested"] is False


@pytest.mark.parametrize("reply", [None, {}, {"timerSettings": None}, {"status": "OK"}])
def test_parse_without_settings_is_none(volvo, reply):
    assert volvo.load("timer_settings").parse(reply) is None


def test_encode_sends_every_field(volvo):
    ts = volvo.load("timer_settings")
    msg = ts.encode(ts.parse(REPLY))
    fields = _fields(msg)
    assert [f for f, _w, _v in fields] == [1, 2, 3, 4, 5]
    assert _fields(fields[0][2]) == [(1, 0, 3), (2, 0, 1), (3, 0, 0), (4, 0, 0)]  # LEVEL2, OFF, undefined
    assert fields[1][2] == 2 and fields[2][2] == 21.5 and fields[3][2] == 1 and fields[4][2] == 2


def test_setting_a_temperature_also_asks_for_it(volvo):
    ts = volvo.load("timer_settings")
    current = {**ts.parse(REPLY), "temperature_requested": False}
    changed = ts.updated(current, temperature=19.0)
    assert changed["temperature"] == 19.0 and changed["temperature_requested"] is True
    assert ts.updated(current, steering_wheel="off")["temperature_requested"] is False


def _coordinator(car_info=TIMER_CAR, timer_settings=True, data=None):
    sent = []

    async def set_climate_timer_settings(settings):
        sent.append(settings)
        return {"ok": True}

    coordinator = SimpleNamespace(
        client=SimpleNamespace(vin="VIN1", set_climate_timer_settings=set_climate_timer_settings),
        car_info=car_info, timer_settings=timer_settings,
        data={"climate_timer_settings": REPLY} if data is None else data, notes=[],
    )
    coordinator.note_command = lambda method, res: coordinator.notes.append(method)
    coordinator.async_add_listener = lambda update: lambda: None
    return coordinator, sent


def _entities(volvo, platform, coordinator):
    added = []
    hass = SimpleNamespace(data={"volvo_au": {"entry": coordinator}})
    entry = SimpleNamespace(entry_id="entry", async_on_unload=lambda remove: None)
    asyncio.run(getattr(volvo, platform).async_setup_entry(hass, entry, lambda ents: added.extend(ents)))
    return added


def test_only_cars_with_timer_settings_get_the_controls(volvo, monkeypatch):
    monkeypatch.setattr(volvo.number, "async_gate_unsupported", lambda hass, c, p, ents: ents)
    coordinator, _ = _coordinator()
    selects = [e for e in _entities(volvo, "select", coordinator) if e._attr_unique_id.startswith("volvo_au_VIN1_timer_")]
    assert sorted(e._attr_unique_id.removeprefix("volvo_au_VIN1_") for e in selects) == [
        "timer_battery_preconditioning", "timer_front_left_seat", "timer_front_right_seat", "timer_steering_wheel",
    ]
    assert any(e._attr_unique_id.endswith("_timer_target_temperature") for e in _entities(volvo, "number", coordinator))

    xc40, _ = _coordinator(car_info={**TIMER_CAR, "supportsParkingClimatizationTimerSettings": False},
                           timer_settings=False)
    assert not [e for e in _entities(volvo, "select", xc40) if "_timer_" in e._attr_unique_id]
    assert not [e for e in _entities(volvo, "number", xc40) if "_timer_" in e._attr_unique_id]


def test_a_select_shows_the_car_value_and_sends_the_rest_unchanged(volvo, monkeypatch):
    monkeypatch.setattr(volvo.select, "ensure_car_online", lambda c: None)
    coordinator, sent = _coordinator()
    seat = volvo.select.VolvoTimerHeating(coordinator, "front_left_seat", "parkingClimatizationFrontSeatsSettingLevels")
    assert seat.current_option == "level2"
    asyncio.run(seat.async_select_option("level3"))
    assert sent[0]["front_left_seat"] == "level3"
    assert sent[0]["steering_wheel"] == "level1" and sent[0]["temperature"] == 21.5
    assert coordinator.notes == ["set_climate_timer_settings"]
    assert volvo.select.VolvoTimerPreconditioning(coordinator).current_option == "when_plugged"


def test_the_temperature_is_unknown_until_one_is_asked_for(volvo, monkeypatch):
    monkeypatch.setattr(volvo.select, "ensure_car_online", lambda c: None)
    coordinator, sent = _coordinator()
    number = volvo.number.VolvoTimerTemperature(coordinator)
    assert number.native_value == 21.5
    coordinator.data = {"climate_timer_settings": {"timerSettings": {"requestedCompartmentTemperatureCelsius": 0}}}
    assert number.native_value is None
    asyncio.run(number.async_set_native_value(20))
    assert sent[0]["temperature"] == 20.0 and sent[0]["temperature_requested"] is True


def test_quick_changes_build_on_each_other(volvo, monkeypatch):
    monkeypatch.setattr(volvo.select, "ensure_car_online", lambda c: None)
    coordinator, sent = _coordinator()
    seat = volvo.select.VolvoTimerHeating(coordinator, "front_left_seat", "x")
    asyncio.run(volvo.number.VolvoTimerTemperature(coordinator).async_set_native_value(20))
    asyncio.run(seat.async_select_option("off"))  # the reading still has 21.5
    assert sent[-1]["temperature"] == 20.0 and sent[-1]["front_left_seat"] == "off"


def test_nothing_is_sent_before_the_settings_are_read(volvo, monkeypatch):
    monkeypatch.setattr(volvo.select, "ensure_car_online", lambda c: None)
    coordinator, sent = _coordinator(data={})
    seat = volvo.select.VolvoTimerHeating(coordinator, "front_left_seat", "x")
    with pytest.raises(Exception, match="haven't been read"):
        asyncio.run(seat.async_select_option("off"))
    assert not sent


def test_timer_settings_follow_the_car_flag_and_the_timers_option(volvo):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.client = SimpleNamespace()
    coordinator._journal_wanted = False
    for wanted, flag, expected in [(True, True, True), (True, False, False), (False, True, False), (True, None, False)]:
        coordinator._climate_timers_wanted = wanted
        car = {**TIMER_CAR, "supportsParkingClimatizationTimerSettings": flag}
        coordinator._apply_car_info(car)
        assert coordinator.timer_settings is expected and coordinator.client.supports_timer_settings is expected
