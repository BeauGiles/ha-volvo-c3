"""When a climate a timer started ends, the timers are read again so a one-off timer shows off without waiting."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


READY = datetime(2026, 12, 25, 8, 30, tzinfo=timezone(timedelta(hours=11)))  # a Friday


def _timer(on=True, stamp="1", timer_id="t1", hour=8, minute=30, repeat=False, day="FRIDAY"):
    return {"timerId": timer_id, "index": 0, "readyAt": {"hour": hour, "minute": minute}, "activated": on,
            "repeat": repeat, "weekdays": [day], "metadata": {"updatedAt": stamp}}


def _clock(volvo, monkeypatch):
    clock = SimpleNamespace(now=READY - timedelta(minutes=10))
    monkeypatch.setattr(volvo.coordinator.dt_util, "now", lambda *a: clock.now, raising=False)
    monkeypatch.setattr(volvo.coordinator.dt_util, "DEFAULT_TIME_ZONE", READY.tzinfo, raising=False)
    return clock


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _snap(status, reason="START_REASON_TIMER", repeat=False):
    timer = _timer(repeat=repeat)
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
    coord.one_off_timers = volvo.coordinator.OneOffTimers()
    return coord, tasks, invalidated


def _run(coord, *snaps):
    results = []
    for snap in snaps:
        coord.data = snap
        results.append(coord._check_timer_climate_end())
    return results


def test_timer_climate_ending_rereads_one_off_timers(volvo, monkeypatch):
    _clock(volvo, monkeypatch)
    coord, tasks, invalidated = _coord(volvo)
    assert _run(coord, _snap("RUNNING_STATUS_ON"), _snap("RUNNING_STATUS_OFF")) == [False, True]
    assert invalidated == ["climate_timers"] and len(tasks) == 1
    tasks.pop().close()
    assert _run(coord, _snap("RUNNING_STATUS_OFF")) == [False]  # once


def test_no_reread_otherwise(volvo, monkeypatch):
    _clock(volvo, monkeypatch)
    coord, tasks, _ = _coord(volvo)
    assert _run(coord, _snap("RUNNING_STATUS_ON", "START_REASON_REMOTE"), _snap("RUNNING_STATUS_OFF")) == [False, False]
    assert _run(coord, _snap("RUNNING_STATUS_ON", repeat=True), _snap("RUNNING_STATUS_OFF", repeat=True)) == [False, False]
    coord.climate_timers = False
    assert _run(coord, _snap("RUNNING_STATUS_ON"), _snap("RUNNING_STATUS_OFF")) == [False, False]
    assert tasks == []


# --- 25 December 2026, XC40: a poll landed in the second the climate ended ------------------------------------------

def _climate(status):
    return {"parkingClimatization": {"runningStatus": status, "startReason": "START_REASON_TIMER"}}


def _run_ends(volvo, monkeypatch, before, poll, reads, *, ended=READY + timedelta(seconds=8)):
    """A timer's climate ends at ``ended``, then a poll brings ``poll``. Returns how many reads followed."""
    coord, tasks, _ = _coord(volvo)
    module = volvo.coordinator
    monkeypatch.setattr(module, "POST_COMMAND_DELAYS", (0,) * 6)
    monkeypatch.setattr(module.VolvoCoordinator, "_event", lambda *a, **k: None)
    monkeypatch.setattr(module.VolvoCoordinator, "_adapt_interval", lambda *a: False)
    clock = _clock(volvo, monkeypatch)
    monkeypatch.setattr(module.VolvoCoordinator.__mro__[1], "async_update_listeners", lambda self: None, raising=False)
    queue, count = list(reads), []

    async def snapshot(only=None, skip=()):
        count.append(only)
        return {"climate_timers": {"parkingClimateTimers": queue.pop(0) if len(queue) > 1 else queue[0]}}

    coord.client.snapshot = snapshot
    coord._streamed = set()
    coord.data = {"parking_climatization": _climate("RUNNING_STATUS_ON"),
                  "climate_timers": {"parkingClimateTimers": before}}
    coord.async_update_listeners()
    clock.now = ended

    async def run():
        coord.data = {**coord.data, "parking_climatization": _climate("RUNNING_STATUS_OFF")}
        coord.async_update_listeners()
        follow_up = [asyncio.ensure_future(task) for task in tasks]
        await asyncio.sleep(0)  # the follow-up is waiting for its first read when the poll arrives
        coord.data = {**coord.data, "climate_timers": {"parkingClimateTimers": poll}}
        coord.async_update_listeners()
        await asyncio.gather(*follow_up)

    asyncio.run(run())
    return len(count), coord


def test_a_poll_that_still_shows_the_timer_on_does_not_end_the_reads(volvo, monkeypatch):
    on, stamped, off = [_timer()], [_timer(stamp="2")], [_timer(on=False, stamp="3")]
    reads, coord = _run_ends(volvo, monkeypatch, on, stamped, [stamped, off])
    assert reads == 2
    assert coord.data["climate_timers"]["parkingClimateTimers"] == off


def test_reads_stop_when_the_poll_shows_the_timer_off(volvo, monkeypatch):
    off = [_timer(on=False, stamp="2")]
    reads, _ = _run_ends(volvo, monkeypatch, [_timer()], off, [off])
    assert reads == 0


def test_reads_give_up_when_the_timer_stays_on(volvo, monkeypatch):
    on = [_timer()]
    reads, _ = _run_ends(volvo, monkeypatch, on, on, [on])
    assert reads == 6


def test_another_one_off_timer_does_not_keep_the_reads_going(volvo, monkeypatch):
    tomorrow = _timer(timer_id="t2", day="SATURDAY")
    off = [_timer(on=False), tomorrow]
    reads, _ = _run_ends(volvo, monkeypatch, [_timer(), tomorrow], [_timer(), tomorrow], [off])
    assert reads == 1


def test_a_weekly_timer_running_does_not_read_for_tomorrows_one_off(volvo, monkeypatch):
    timers = [_timer(repeat=True), _timer(timer_id="t2", day="SATURDAY")]
    reads, _ = _run_ends(volvo, monkeypatch, timers, timers, [timers])
    assert reads == 0


def test_a_climate_that_ends_just_before_the_ready_time_counts(volvo, monkeypatch):
    reads, _ = _run_ends(
        volvo, monkeypatch, [_timer()], [_timer()], [[_timer(on=False)]], ended=READY - timedelta(seconds=46)
    )
    assert reads == 1


def test_a_finished_timer_is_not_taken_for_next_weeks(volvo, monkeypatch):
    clock = _clock(volvo, monkeypatch)
    coord, _, _ = _coord(volvo)
    coord.data = {"climate_timers": {"parkingClimateTimers": [_timer()]}}

    def shown():
        found = volvo.climate_timers.next_ready(
            coord.data["climate_timers"], clock.now, READY.tzinfo, coord.finished_climate_timers()
        )
        return found and found[0]

    assert shown() == READY
    clock.now = READY + timedelta(seconds=8)
    assert shown() is None
    coord.one_off_timers.forget("t1")  # set again from Home Assistant
    assert shown() == READY + timedelta(days=7)
