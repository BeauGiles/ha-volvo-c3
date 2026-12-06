"""When a climate a timer started ends, the timers are read again so a one-off timer shows off without waiting."""

from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _snap(status, reason="START_REASON_TIMER", repeat=False):
    timer = {"timerId": "t1", "index": 0, "readyAt": {"hour": 12, "minute": 30}, "activated": True, "repeat": repeat}
    return {
        "parking_climatization": {"parkingClimatization": {"runningStatus": status, "startReason": reason}},
        "climate_timers": {"parkingClimateTimers": [timer]},
    }


def _coord(volvo):
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    tasks, invalidated = [], []
    coord.client = SimpleNamespace(vin="VIN", _tiers=SimpleNamespace(invalidate=lambda *names: invalidated.extend(names)))
    coord.hass = SimpleNamespace(async_create_background_task=lambda coro, name: tasks.append(coro))
    coord.climate_timers = True
    return coord, tasks, invalidated


def _run(coord, *snaps):
    results = []
    for snap in snaps:
        coord.data = snap
        results.append(coord._check_timer_climate_end())
    return results


def test_timer_climate_ending_rereads_one_off_timers(volvo):
    coord, tasks, invalidated = _coord(volvo)
    assert _run(coord, _snap("RUNNING_STATUS_ON"), _snap("RUNNING_STATUS_OFF")) == [False, True]
    assert invalidated == ["climate_timers"] and len(tasks) == 1
    tasks.pop().close()
    assert _run(coord, _snap("RUNNING_STATUS_OFF")) == [False]  # once


def test_no_reread_otherwise(volvo):
    coord, tasks, _ = _coord(volvo)
    assert _run(coord, _snap("RUNNING_STATUS_ON", "START_REASON_REMOTE"), _snap("RUNNING_STATUS_OFF")) == [False, False]
    assert _run(coord, _snap("RUNNING_STATUS_ON", repeat=True), _snap("RUNNING_STATUS_OFF", repeat=True)) == [False, False]
    coord.climate_timers = False
    assert _run(coord, _snap("RUNNING_STATUS_ON"), _snap("RUNNING_STATUS_OFF")) == [False, False]
    assert tasks == []
