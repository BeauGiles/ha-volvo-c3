"""One-timer controls, per-location entities and manual preconditioning (see also test_car_actions.py)."""

from __future__ import annotations

import asyncio
from datetime import datetime, time
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


@pytest.fixture
def volvo(monkeypatch):
    ns = load_volvo(monkeypatch)
    return ns


# Saturday 2 January 2027, 10:00
NOW = datetime(2027, 1, 2, 10, 0)


def _edit(volvo, timer, **changes):
    return volvo.single_timer.edited(timer, NOW, **changes)


def test_departure_time_adds_a_one_off_timer_for_the_next_such_time(volvo):
    later = _edit(volvo, None, departure=time(11, 0))
    assert (later["weekdays"], later["repeat"], later["activated"], later["timer_id"]) == ([6], False, True, "")
    assert _edit(volvo, None, departure=time(9, 0))["weekdays"] == [7]


def test_days_need_repeat_weekly_and_at_least_one_day(volvo):
    error = volvo.climate_timers.TimerError
    one_off = _edit(volvo, None, departure=time(11, 0))
    with pytest.raises(error):
        _edit(volvo, one_off, day=1)
    repeating = _edit(volvo, one_off, repeat=True)
    assert _edit(volvo, repeating, day=1)["weekdays"] == [1, 6]
    with pytest.raises(error):
        _edit(volvo, repeating, day=6, selected=False)
    with pytest.raises(error):
        _edit(volvo, None, repeat=True)


def test_locations_by_id_takes_the_pending_change_and_drops_deletions(volvo):
    data = {"charge_locations": {
        "chargeLocations": [{"locationId": "a", "minimumSoc": 20}, {"locationId": "b"}],
        "pendingChargeLocations": [{"locationId": "a", "minimumSoc": 40}],
        "pendingDeleteChargeLocations": [{"locationId": "b"}],
    }}
    assert volvo.location_entities.locations_by_id(data) == {"a": {"locationId": "a", "minimumSoc": 40}}


def _field(number, value):
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _varint(value):
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def test_preconditioning_reply(volvo):
    pre = volvo.preconditioning
    state = _field(1, 3) + _field(3, _field(1, 1798848000))
    reply = _field(1, b"id") + _field(3, _field(29, state))
    assert pre.from_reply(reply) == {
        "status": "on", "unavailable_reason": None, "ending_at": "2027-01-02T00:00:00+00:00", "started_at": None,
    }
    assert pre.from_reply(_field(3, _field(2, 1))) == {}
    assert pre.from_reply(_field(1, b"id")) is None


def test_quick_changes_build_on_each_other(volvo, monkeypatch):
    """A second change before the first is read back keeps the first, and doesn't add a second timer."""
    written = []
    reply: dict = {}

    async def write(coordinator, slot, **timer):
        written.append(timer)

    async def refresh(*sections):
        reply["parkingClimateTimers"] = [{
            "timerId": "t1", "index": 0, "readyAt": {"hour": 11}, "activated": True, "weekdays": ["SATURDAY"],
        }]

    monkeypatch.setattr(volvo.single_timer, "async_write_timer", write)
    monkeypatch.setattr(volvo.single_timer, "dt_util", SimpleNamespace(now=lambda: NOW))
    car = SimpleNamespace(data={"climate_timers": reply}, car_info={}, async_refresh_sections=refresh)

    async def both():
        await volvo.single_timer.async_edit(car, departure=time(11, 0))
        await volvo.single_timer.async_edit(car, repeat=True)

    asyncio.run(both())
    assert [(w["timer_id"], w["repeat"]) for w in written] == [("", False), ("t1", True)]


def test_location_entities_appear_as_locations_are_saved(volvo):
    added, listeners = [], []
    coordinator = SimpleNamespace(data={}, car_info={}, client=SimpleNamespace(vin="VIN"))
    coordinator.async_add_listener = lambda update: listeners.append(update) or (lambda: None)
    entry = SimpleNamespace(async_on_unload=lambda remove: None)
    volvo.location_entities.async_add_per_location(
        None, entry, coordinator, "switch", added.extend,
        lambda location_id: [SimpleNamespace(location_id=location_id, **{
            name: False for name in ("requires_combustion_engine", "requires_engine_remote_start",
                                     "requires_capability", "requires_data", "requires_charge_port_status",
                                     "requires_charging")
        })],
    )
    assert added == []
    coordinator.data = {"charge_locations": {"chargeLocations": [{"locationId": "home"}]}}
    listeners[0]()
    listeners[0]()
    assert [entity.location_id for entity in added] == ["home"]
