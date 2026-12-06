"""set_climate_timer always adds a new timer, in the car's first empty slot; change_climate_timer edits one in place."""

from __future__ import annotations

import asyncio
from datetime import time
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo
from .test_entities import XC40_TIMERS


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _setup(volvo, monkeypatch, timers=XC40_TIMERS, max_timers=8):
    ta = volvo.timer_actions
    written = []

    async def write(coordinator, slot, **kwargs):
        written.append((slot, kwargs))

    monkeypatch.setattr(ta, "async_write_timer", write)
    car = SimpleNamespace(
        client=SimpleNamespace(vin="VIN1"), climate_timers=True, data={"climate_timers": timers},
        car_info={"parkingClimatizationMaxNumberOfTimers": max_timers},
    )
    entities = {
        "switch.xc40_climate_timer_1": SimpleNamespace(unique_id="volvo_au_VIN1_climate_timer_1"),
        "switch.xc40_climate_timer_3": SimpleNamespace(unique_id="volvo_au_VIN1_climate_timer_3"),
        "calendar.xc40_timer_2": SimpleNamespace(unique_id="volvo_au_VIN1_parking_climate_timer_2"),
        "sensor.xc40_battery": SimpleNamespace(unique_id="volvo_au_VIN1_battery"),
    }
    monkeypatch.setattr(ta.er, "async_get", lambda hass: SimpleNamespace(async_get=entities.get), raising=False)
    devices = {"dev1": SimpleNamespace(identifiers={("volvo_au", "VIN1")})}
    monkeypatch.setattr(ta.dr, "async_get", lambda hass: SimpleNamespace(async_get=devices.get), raising=False)
    hass = SimpleNamespace(data={"volvo_au": {"entry": car}})
    return ta, hass, car, written


def _add(**target):
    return {"ready_at": time(7, 30), "weekdays": ["monday", "friday"], "repeat": True, "activated": True, **target}


@pytest.mark.parametrize(
    "target",
    [{"device_id": ["dev1"]}, {"entity_id": ["switch.xc40_climate_timer_1"]}, {"entity_id": "sensor.xc40_battery"}],
)
def test_any_target_on_the_car_adds_a_new_timer_in_the_first_empty_slot(volvo, monkeypatch, target):
    ta, hass, _, written = _setup(volvo, monkeypatch)
    asyncio.run(ta.async_set_climate_timer(hass, _add(**target)))
    assert written == [(2, {"timer_id": "", "hour": 7, "minute": 30, "activated": True, "repeat": True,
                            "weekdays": [1, 5]})]  # slots 1 and 2 hold timers: the new one goes in slot 3


def test_all_slots_in_use_says_so(volvo, monkeypatch):
    ta, hass, _, written = _setup(volvo, monkeypatch, max_timers=2)
    with pytest.raises(Exception, match="All 2 climate timer slots are in use"):
        asyncio.run(ta.async_set_climate_timer(hass, _add(device_id="dev1")))
    assert not written


@pytest.mark.parametrize("entity", ["switch.xc40_climate_timer_1", "calendar.xc40_timer_2"])
def test_change_edits_only_the_given_fields_in_place(volvo, monkeypatch, entity):
    ta, hass, _, written = _setup(volvo, monkeypatch)
    asyncio.run(ta.async_change_climate_timer(hass, {"entity_id": [entity], "ready_at": time(9, 5)}))
    slot = 0 if entity.startswith("switch") else 1
    timer_id = "4566" if slot == 0 else "c04b"
    assert written == [(slot, {"timer_id": timer_id, "hour": 9, "minute": 5, "activated": False, "repeat": False,
                               "weekdays": [6], "what": "Change climate timer"})]


def test_change_refuses_an_empty_slot_nothing_to_change_and_other_entities(volvo, monkeypatch):
    ta, hass, _, written = _setup(volvo, monkeypatch)
    with pytest.raises(Exception, match="slot 3 is empty"):
        asyncio.run(ta.async_change_climate_timer(hass, {"entity_id": "switch.xc40_climate_timer_3", "repeat": True}))
    with pytest.raises(Exception, match="at least one"):
        asyncio.run(ta.async_change_climate_timer(hass, {"entity_id": "switch.xc40_climate_timer_1"}))
    with pytest.raises(Exception, match="Climate timer switch or timer calendar"):
        asyncio.run(ta.async_change_climate_timer(hass, {"entity_id": "sensor.xc40_battery", "repeat": True}))
    assert not written


def test_the_option_must_be_on(volvo, monkeypatch):
    ta, hass, car, _ = _setup(volvo, monkeypatch)
    car.climate_timers = False
    with pytest.raises(Exception, match="Climate timers option"):
        asyncio.run(ta.async_set_climate_timer(hass, _add(device_id="dev1")))
