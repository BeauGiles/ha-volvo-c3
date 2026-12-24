"""A climate stop sent before the car began a just-sent start is sent again if the car starts anyway."""

import asyncio
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


def _snap(status):
    return {"parking_climatization": {"parkingClimatization": {"runningStatus": status}}} if status else {}


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def test_starting_or_running(volvo):
    sor = volvo.climate.starting_or_running
    assert sor(_snap("RUNNING_STATUS_PENDING")) and sor(_snap("RUNNING_STATUS_ON"))
    assert not sor(_snap("RUNNING_STATUS_OFF")) and not sor(_snap("RUNNING_STATUS_UNSPECIFIED"))
    assert not sor(_snap(None)) and not sor(None)


def test_early_stop_resent_once_when_car_starts(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(107.0, _snap("RUNNING_STATUS_OFF"))
    assert not watch.should_resend(108.0, _snap("RUNNING_STATUS_OFF"))
    assert watch.should_resend(110.0, _snap("RUNNING_STATUS_PENDING"))
    assert not watch.should_resend(115.0, _snap("RUNNING_STATUS_ON"))  # only once


def test_stop_after_car_started_is_not_watched(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(110.0, _snap("RUNNING_STATUS_ON"))
    assert not watch.should_resend(112.0, _snap("RUNNING_STATUS_ON"))


def test_stop_long_after_start_is_not_watched(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(170.0, _snap("RUNNING_STATUS_OFF"))
    assert not watch.should_resend(175.0, _snap("RUNNING_STATUS_ON"))


def test_stop_without_start_is_not_watched(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.stopped(100.0, _snap("RUNNING_STATUS_OFF"))
    assert not watch.should_resend(101.0, _snap("RUNNING_STATUS_ON"))


def test_watch_ends_after_90_seconds(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(105.0, _snap("RUNNING_STATUS_OFF"))
    assert not watch.should_resend(196.0, _snap("RUNNING_STATUS_ON"))
    assert watch.stop_at is None


def test_new_start_cancels_watch(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(105.0, _snap("RUNNING_STATUS_OFF"))
    watch.started(110.0)
    assert not watch.should_resend(115.0, _snap("RUNNING_STATUS_PENDING"))


def test_coordinator_resends_stop(volvo, monkeypatch):
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    stops, commands, tasks = [], [], []

    async def stop(repeat_ok=False):
        stops.append(1)
        assert repeat_ok  # sent again right after the first stop: not skipped as a repeat
        return {"ok": True}

    coord.client = SimpleNamespace(vin="VIN", climatization_stop=stop)
    coord.hass = SimpleNamespace(async_create_background_task=lambda coro, name: tasks.append(coro))
    coord.note_command = commands.append
    coord._early_stop = volvo.climate.EarlyStopWatch()
    now = [100.0]
    monkeypatch.setattr(volvo.coordinator.time, "monotonic", lambda: now[0])

    coord.data = _snap("RUNNING_STATUS_OFF")
    coord.note_climate_start()
    tasks.pop().close()  # the check that the car begins: see test_climate_start_retry.py
    now[0] = 107.0
    coord.note_climate_stop(coord.data)
    now[0] = 110.0
    coord.data = _snap("RUNNING_STATUS_PENDING")
    assert coord._check_early_stop()
    asyncio.run(tasks.pop())
    assert stops == [1] and commands == ["climatization_stop"]
    assert not coord._check_early_stop()  # not again
