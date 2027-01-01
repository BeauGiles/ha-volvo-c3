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


def test_early_stop_resent_when_car_starts_and_again_when_it_runs(volvo):
    """25 Dec 2026: a Polestar 2 ignored a stop 2 s after a start and the one sent again at "start attempt"."""
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(107.0, _snap("RUNNING_STATUS_OFF"))
    assert not watch.should_resend(108.0, _snap("RUNNING_STATUS_OFF"))
    assert watch.should_resend(110.0, _snap("RUNNING_STATUS_PENDING"))
    assert not watch.should_resend(112.0, _snap("RUNNING_STATUS_PENDING"))  # once while it starts
    assert watch.should_resend(115.0, _snap("RUNNING_STATUS_ON"))
    assert not watch.should_resend(116.0, _snap("RUNNING_STATUS_ON"))  # and once when it runs


def test_stop_while_starting_is_resent_when_it_runs(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.stopped(100.0, _snap("RUNNING_STATUS_PENDING"))
    assert not watch.should_resend(101.0, _snap("RUNNING_STATUS_PENDING"))
    assert watch.should_resend(105.0, _snap("RUNNING_STATUS_ON"))


def test_stop_that_worked_leaves_a_later_start_alone(volvo):
    watch = volvo.climate.EarlyStopWatch()
    watch.started(100.0)
    watch.stopped(102.0, _snap("RUNNING_STATUS_OFF"))
    readings = ("OFF", "PENDING", "OFF", "PENDING", "ON")  # the second start is from the app
    assert [watch.should_resend(105.0, _snap(f"RUNNING_STATUS_{r}")) for r in readings] == [
        False, True, False, False, False]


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
    assert not coord._check_early_stop()  # not again while it starts
    coord.data = _snap("RUNNING_STATUS_ON")
    assert coord._check_early_stop()  # the car ignored that one too
    asyncio.run(tasks.pop())
    assert stops == [1, 1]
    assert not coord._check_early_stop()


def test_climate_that_runs_while_the_stop_is_sent_is_stopped_again(volvo):
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    tasks = []
    coord.client = SimpleNamespace(vin="VIN")
    coord.hass = SimpleNamespace(async_create_background_task=lambda coro, name: tasks.append(coro))
    coord._early_stop = volvo.climate.EarlyStopWatch()
    coord._early_stop.started(volvo.coordinator.time.monotonic())
    coord.data = _snap("RUNNING_STATUS_ON")
    coord.note_climate_stop(_snap("RUNNING_STATUS_OFF"))
    assert len(tasks) == 1
    tasks.pop().close()


@pytest.mark.parametrize("stop_answers_first", [True, False])
def test_stop_while_the_start_is_still_being_sent(volvo, stop_answers_first):
    """1 Jan: an XC40's switch turned on, then off 2 s later, sent no stop as the start had not been answered."""
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    tasks, notes = [], []

    async def run():
        answer = asyncio.Event()

        async def start(temperature=None, seats=None, repeat_ok=False):
            await answer.wait()
            return {"ok": True}

        coord.client = SimpleNamespace(vin="VIN", climatization_start=start)
        coord.hass = SimpleNamespace(async_create_background_task=lambda coro, name: tasks.append((name, coro)))
        coord._early_stop = volvo.climate.EarlyStopWatch()
        coord.data = _snap("RUNNING_STATUS_OFF")
        coord.note_command = notes.append
        starting = asyncio.create_task(coord.async_send_climate_start(None, None))
        await asyncio.sleep(0)
        coord.note_climate_stop_wanted()
        assert not coord.climate_known_off()  # so the switch sends the stop
        if stop_answers_first:
            coord.note_climate_stop(coord.data)
        answer.set()
        await starting
        if not stop_answers_first:
            coord.note_climate_stop(coord.data)

    asyncio.run(run())
    assert tasks == []  # nothing waits to send the start again
    coord.data = _snap("RUNNING_STATUS_PENDING")
    assert coord._check_early_stop()  # the car starts anyway: stop it
    tasks.pop()[1].close()


def test_a_slow_stop_does_not_undo_a_newer_start(volvo, monkeypatch):
    """On, off, on again before the off is answered: the last one asked for stands."""
    for name in ("ensure_car_online",):
        monkeypatch.setattr(volvo.switch, name, lambda *args: None)
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    tasks = []

    async def run():
        answer = asyncio.Event()

        async def start(temperature=None, seats=None, repeat_ok=False):
            return {"ok": True}

        async def stop(repeat_ok=False):
            await answer.wait()
            return {"ok": True}

        coord.client = SimpleNamespace(vin="VIN", climatization_start=start, climatization_stop=stop)
        coord.hass = SimpleNamespace(async_create_background_task=lambda coro, name: tasks.append(coro))
        coord._early_stop = volvo.climate.EarlyStopWatch()
        coord.data = _snap("RUNNING_STATUS_OFF")
        coord.note_command = lambda *args: None
        coord.climate_temperature, coord.climate_seats = None, {}
        entity = volvo.switch.VolvoClimatizationSwitch.__new__(volvo.switch.VolvoClimatizationSwitch)
        entity.coordinator = coord
        await entity.async_turn_on()
        stopping = asyncio.create_task(entity.async_turn_off())
        await asyncio.sleep(0)
        await entity.async_turn_on()
        answer.set()
        await stopping

    asyncio.run(run())
    coord.data = _snap("RUNNING_STATUS_PENDING")
    assert not coord._check_early_stop()  # the newer start is left alone
    for task in tasks:
        task.close()
