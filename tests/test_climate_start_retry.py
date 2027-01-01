"""A climate start the car took but never began is sent once more, then shown as failed."""

import asyncio
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo, with_climate_start


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def _climate(status, **more):
    return {"parking_climatization": {"parkingClimatization": {"runningStatus": f"RUNNING_STATUS_{status}", **more}}}


class Run:
    """A coordinator whose waits run at once; each of ``waits`` is called in place of one wait."""

    def __init__(self, volvo, monkeypatch, waits=(None, None), reading=None, usage="USAGE_MODE_ABANDONED"):
        self.sent, self.failures, self.slept, self.tasks, self.commands = [], [], [], [], []
        self.reading = reading or _climate("OFF")
        self.answer = {"ok": True}
        steps = list(waits)
        car = self.car = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
        car.data = {**_climate("OFF"), "availability": {"availability": {"usageMode": usage}}}
        car._early_stop = volvo.climate.EarlyStopWatch()
        car.hass = SimpleNamespace(async_create_background_task=lambda coro, name: self.tasks.append(coro))
        car.note_command = lambda method, res=None: self.commands.append(method)
        car._adapt_interval = lambda data: False
        car.async_update_listeners = lambda: None

        async def start(temperature, seats, repeat_ok=False):
            assert repeat_ok
            self.sent.append((temperature, seats))
            return self.answer

        async def snapshot(only):
            assert only == ("parking_climatization",)
            if isinstance(self.reading, Exception):
                raise self.reading
            return self.reading

        car.client = SimpleNamespace(
            vin="VIN", climatization_start=start, snapshot=snapshot, last_command={"command": "Start climate"},
            record_command_failure=lambda what, reason: self.failures.append((what, reason)),
        )

        async def sleep(seconds):
            self.slept.append(seconds)
            step = steps.pop(0)
            if step is not None:
                done = step(self)
                if done is not None:
                    await done

        monkeypatch.setattr(volvo.coordinator.ClimateStartWatch.follow.__globals__["asyncio"], "sleep", sleep)

    def follow(self, *settings):
        self.car.note_climate_start(*settings)
        asyncio.run(self.tasks.pop(0))


def _reads(status, **more):
    return lambda run: setattr(run, "reading", _climate(status, **more))


def test_a_dropped_start_is_sent_again_with_the_same_settings(volvo, monkeypatch):
    run = Run(volvo, monkeypatch, waits=(None, _reads("ON")))
    run.follow(23.0, {"front_left_seat": "level1"})
    assert run.sent == [(23.0, {"front_left_seat": "level1"})]
    assert run.commands == ["climatization_start"] and run.failures == []
    assert run.slept == [20.0, 100.0]


def test_a_start_the_car_begins_is_not_sent_again(volvo, monkeypatch):
    for status in ("PENDING", "ON"):
        run = Run(volvo, monkeypatch, waits=(_reads(status),))
        run.follow()
        assert run.sent == [] and run.failures == []


def test_a_climate_that_began_and_ended_is_not_started_again(volvo, monkeypatch):
    def began_and_ended(run):
        del run.car.async_update_listeners  # the real one
        monkeypatch.setattr(volvo.coordinator.DataUpdateCoordinator, "async_update_listeners", lambda self: None, raising=False)
        for status in ("PENDING", "OFF"):
            run.car.data = {**run.car.data, **_climate(status)}
            run.car.async_update_listeners()

    run = Run(volvo, monkeypatch, waits=(began_and_ended,))
    run.follow()
    assert run.sent == [] and run.failures == []


def test_a_second_dropped_start_is_shown_as_failed_with_the_cars_errors(volvo, monkeypatch):
    run = Run(volvo, monkeypatch, waits=(None, _reads("OFF", errors=["ERROR_TYPE_BATTERY_LOW"])))
    run.follow()
    assert len(run.sent) == 1
    assert run.failures == [
        ("Start climate", "the climate never started, even after a second try (the car reports: battery low)")
    ]


def test_a_later_command_keeps_its_place_as_the_last_one(volvo, monkeypatch):
    def another(run):
        run.car.client.last_command = {"command": "Lock"}

    run = Run(volvo, monkeypatch, waits=(None, another))
    run.follow()
    assert len(run.sent) == 1 and run.failures == []


def test_a_stop_or_unload_cancels_the_second_start(volvo, monkeypatch):
    def stop(run):
        run.car.note_climate_stop_wanted()

    def unload(run):
        run.car._stream_tasks = {}
        return run.car.async_stop_streams()

    for waits, sent in (((stop,), 0), ((None, stop), 1), ((unload,), 0)):
        run = Run(volvo, monkeypatch, waits=waits)
        run.follow()
        assert len(run.sent) == sent and run.failures == []


def test_a_newer_start_replaces_the_one_followed(volvo, monkeypatch):
    run = Run(volvo, monkeypatch, waits=(lambda run: run.car.note_climate_start(25.0, None),))
    run.follow(20.0, None)
    assert run.sent == []
    run.tasks.pop().close()


def test_nothing_is_sent_again_without_a_fresh_reading_or_while_the_car_is_used(volvo, monkeypatch):
    for options in (
        {"reading": RuntimeError("no answer")},
        {"reading": {"parking_climatization": {"_error": "timeout"}}},
        {"reading": _climate("UNSPECIFIED")},
        {"usage": "USAGE_MODE_DRIVING"},
    ):
        run = Run(volvo, monkeypatch, **options)
        run.follow()
        assert run.sent == [] and run.failures == [], options


def test_new_settings_for_a_running_climate_are_not_followed(volvo, monkeypatch):
    run = Run(volvo, monkeypatch)
    run.car.data = _climate("ON")
    run.car.note_climate_start(22.0, None)
    assert run.tasks == []


def test_a_second_start_that_is_refused_ends_there(volvo, monkeypatch):
    run = Run(volvo, monkeypatch)
    run.answer = {"ok": False, "error": "refused"}
    run.follow()
    assert run.slept == [20.0] and run.failures == []  # the client has recorded the refusal itself


def test_a_car_gone_offline_is_shown_as_the_reason(volvo, monkeypatch):
    def offline(run):
        run.car.data = {**run.car.data, "availability": {"availability": {
            "availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE",
            "unavailableReason": "UNAVAILABLE_REASON_NO_INTERNET"}}}

    run = Run(volvo, monkeypatch, waits=(offline,))
    run.follow()
    assert run.sent == [] and "offline" in run.failures[0][1]


def test_the_switch_passes_on_its_settings_and_cancels_on_stop(volvo):
    noted = []

    async def start(temperature, seats):
        return {"ok": True}

    car = SimpleNamespace(
        data=_climate("OFF"), climate_temperature=21.5, climate_seats={"steering_wheel": "level2"},
        client=SimpleNamespace(climatization_start=start), climate_known_off=lambda: True,
        note_climate_start=lambda *settings: noted.append(settings), note_command=lambda *a: None,
        note_climate_stop_wanted=lambda: noted.append("stop"),
    )
    entity = volvo.switch.VolvoClimatizationSwitch.__new__(volvo.switch.VolvoClimatizationSwitch)
    entity.coordinator = with_climate_start(volvo, car)
    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())
    assert noted == [(21.5, {"steering_wheel": "level2"}), "stop"]


def _restarted_before_the_stop_is_reported(volvo, monkeypatch, then):
    run = Run(volvo, monkeypatch, waits=(then, _reads("ON")))
    run.car.data = {**run.car.data, **_climate("ON")}
    guard = volvo.coordinator.command_guard(run.car.client)
    for key in ("climatization_stop", "climatization_start"):
        guard.start(key)
        guard.finish(key, True)
    run.follow(22.0, None)
    return run


def test_a_start_before_the_car_reports_a_stop_is_followed(volvo, monkeypatch):
    """25 Dec 2026: a Polestar 2 dropped a start sent 2 s after a stop, while its last reading still said running."""
    run = _restarted_before_the_stop_is_reported(volvo, monkeypatch, _reads("OFF"))
    assert run.sent == [(22.0, None)] and run.failures == []


def test_a_restart_the_car_begins_is_not_sent_again(volvo, monkeypatch):
    run = _restarted_before_the_stop_is_reported(volvo, monkeypatch, _reads("ON"))
    assert run.sent == [] and run.failures == []


def _switch(volvo, monkeypatch):
    timers = []

    async def send(*args):
        return {"ok": True}

    monkeypatch.setattr(volvo.switch, "ensure_car_online", lambda *args: None)
    monkeypatch.setattr(volvo.switch, "async_call_later",
                        lambda hass, delay, action: timers.append((delay, action)) or (lambda: None))
    car = SimpleNamespace(
        data=_climate("OFF"), climate_temperature=None, climate_seats={}, client=SimpleNamespace(),
        async_send_climate_start=send, async_send_climate_stop=send, climate_known_off=lambda: False,
        note_command=lambda *a: None, note_climate_stop_wanted=lambda: None,
    )
    entity = volvo.switch.VolvoClimatizationSwitch.__new__(volvo.switch.VolvoClimatizationSwitch)
    entity.coordinator, entity.hass, entity.async_write_ha_state = car, object(), lambda: None
    return entity, car, timers


def test_the_switch_holds_what_was_asked_until_the_car_reports_it(volvo, monkeypatch):
    entity, car, timers = _switch(volvo, monkeypatch)
    asyncio.run(entity.async_turn_on())
    assert entity.is_on is True  # the car still says off
    car.data = _climate("ON")
    assert entity.is_on is True
    car.data = _climate("OFF")
    assert entity.is_on is False  # confirmed, so the car is followed again


def test_the_switch_ignores_an_old_reading_after_a_change_of_mind(volvo, monkeypatch):
    entity, car, timers = _switch(volvo, monkeypatch)
    car.data = _climate("ON")
    monkeypatch.setattr(volvo.switch, "undone_by", lambda *args: True)  # the stop was only just sent
    asyncio.run(entity.async_turn_off())
    asyncio.run(entity.async_turn_on())
    for reading in ("ON", "OFF", "ON"):
        car.data = _climate(reading)
        assert entity.is_on is True, reading


def test_the_switch_gives_up_holding_after_a_while(volvo, monkeypatch):
    entity, car, timers = _switch(volvo, monkeypatch)
    asyncio.run(entity.async_turn_on())
    assert timers[-1][0] == 130.0
    timers[-1][1](None)
    assert entity.is_on is False


def test_the_switch_drops_its_hold_when_the_command_fails(volvo, monkeypatch):
    entity, car, timers = _switch(volvo, monkeypatch)

    async def refused(*args):
        raise RuntimeError("no")

    car.async_send_climate_start = refused
    with pytest.raises(RuntimeError):
        asyncio.run(entity.async_turn_on())
    assert entity.is_on is False


def test_a_stop_not_sent_drops_the_earlier_hold(volvo, monkeypatch):
    entity, car, timers = _switch(volvo, monkeypatch)
    asyncio.run(entity.async_turn_on())
    car.climate_known_off = lambda: True  # the start is long past and the car never began it
    asyncio.run(entity.async_turn_off())
    assert entity.is_on is False
