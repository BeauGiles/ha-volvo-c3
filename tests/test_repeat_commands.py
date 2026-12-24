"""The same command is not sent twice in quick succession, and lock, climate and charging commands are not sent when
the car is already in the state asked for."""

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo

_SPEC = importlib.util.spec_from_file_location(
    "volvo_commands_repeat", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "commands.py"
)
commands = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(commands)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_guard_skips_while_sending_and_just_after_it_worked():
    clock = Clock()
    guard = commands.CommandGuard(cooldown=10, clock=clock)
    guard.start("lock")
    assert guard.skip_reason("lock") == "the same command is still being sent"
    assert guard.skip_reason("unlock") is None
    guard.finish("lock", worked=True)
    clock.now += 4
    assert guard.skip_reason("lock") == "the same command worked 4 s ago"
    clock.now += 6
    assert guard.skip_reason("lock") is None


def test_guard_sends_again_after_a_failure_or_another_command():
    guard = commands.CommandGuard(cooldown=10, clock=Clock())
    guard.start("lock")
    guard.finish("lock", worked=False)
    assert guard.skip_reason("lock") is None

    guard.start("lock")
    guard.finish("lock", worked=True)
    guard.start("unlock")
    guard.finish("unlock", worked=True)
    assert guard.skip_reason("lock") is None
    assert guard.skip_reason("unlock") is not None


class Client:
    def __init__(self, ok=True):
        self.sent = []
        self.recorded = []
        self.ok = ok
        self.release = None

    def _record_command(self, what, res, invocation):
        self.recorded.append(what)

    @commands._command("Horn")
    async def honk(self):
        self.sent.append("honk")
        if self.release is not None:
            await self.release.wait()
        return {"ok": self.ok}

    @commands._command("Set amp limit", invocation=False)
    async def set_amp_limit(self, amps):
        self.sent.append(amps)
        return {"ok": True}

    @commands._command("Stop climate")
    async def climatization_stop(self):
        self.sent.append("stop")
        return {"ok": True}


def test_a_double_tap_sends_one_command():
    async def run():
        client = Client()
        client.release = asyncio.Event()
        first = asyncio.ensure_future(client.honk())
        await asyncio.sleep(0)
        res = await client.honk()
        assert commands.skipped(res) and res["reason"] == "the same command is still being sent"
        client.release.set()
        await first
        assert commands.skipped(await client.honk())
        return client

    client = asyncio.run(run())
    assert client.sent == ["honk"]
    assert client.recorded == ["Horn"]  # a skipped command isn't the last command


def test_a_failed_command_can_be_sent_again():
    async def run():
        client = Client(ok=False)
        await client.honk()
        await client.honk()
        return client

    assert asyncio.run(run()).sent == ["honk", "honk"]


def test_a_setting_with_another_value_is_sent():
    async def run():
        client = Client()
        for amps in (16, 16, 32):
            await client.set_amp_limit(amps)
        return client

    assert asyncio.run(run()).sent == [16, 32]


def test_repeat_ok_sends_it_anyway():
    async def run():
        client = Client()
        await client.climatization_stop()
        await client.climatization_stop(repeat_ok=True)
        return client

    assert asyncio.run(run()).sent == ["stop", "stop"]


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


class FakeClient:
    def __init__(self):
        self.sent = []

    def __getattr__(self, name):
        async def send(*args, **kwargs):
            self.sent.append(name)
            return {"ok": True}

        return send


def _entity(cls, data):
    entity = cls.__new__(cls)
    entity.coordinator = SimpleNamespace(data=data, client=FakeClient())
    return entity


def _ext(central):
    return {"exterior": {"exterior": {"centralLock": central}}}


def test_lock_sends_nothing_when_already_there(volvo):
    entity = _entity(volvo.lock.VolvoLock, _ext("LOCK_STATUS_LOCKED"))
    asyncio.run(entity.async_lock())
    assert entity.coordinator.client.sent == []

    entity = _entity(volvo.lock.VolvoLock, _ext("LOCK_STATUS_UNLOCKED"))
    asyncio.run(entity.async_unlock())
    assert entity.coordinator.client.sent == []


def _climate(status):
    return {"parking_climatization": {"parkingClimatization": {"runningStatus": status}}}


def test_climate_switch_sends_no_start_while_starting_or_running(volvo):
    for status in ("RUNNING_STATUS_ON", "RUNNING_STATUS_PENDING"):
        entity = _entity(volvo.switch.VolvoClimatizationSwitch, _climate(status))
        asyncio.run(entity.async_turn_on())
        assert entity.coordinator.client.sent == []


def _coordinator(volvo, data, started_at=None):
    coord = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coord.data = data
    coord._early_stop = volvo.climate.EarlyStopWatch()
    coord._early_stop.started_at = started_at
    return coord


def test_climate_known_off(volvo, monkeypatch):
    monkeypatch.setattr(volvo.coordinator.time, "monotonic", lambda: 1000.0)
    assert _coordinator(volvo, _climate("RUNNING_STATUS_OFF")).climate_known_off()
    assert _coordinator(volvo, _climate("RUNNING_STATUS_OFF"), started_at=900.0).climate_known_off()
    # Started from here moments ago and the car hasn't caught up: the stop must go (the early stop).
    assert not _coordinator(volvo, _climate("RUNNING_STATUS_OFF"), started_at=990.0).climate_known_off()
    assert not _coordinator(volvo, _climate("RUNNING_STATUS_UNSPECIFIED")).climate_known_off()
    assert not _coordinator(volvo, {}).climate_known_off()
    assert not _coordinator(volvo, _climate("RUNNING_STATUS_ON")).climate_known_off()


def test_climate_switch_sends_no_stop_while_off(volvo):
    entity = _entity(volvo.switch.VolvoClimatizationSwitch, _climate("RUNNING_STATUS_OFF"))
    entity.coordinator.climate_known_off = lambda: True
    entity.coordinator.note_climate_stop_wanted = lambda: None
    asyncio.run(entity.async_turn_off())
    assert entity.coordinator.client.sent == []


def _battery(status, connection):
    return {"battery": {"battery": {"chargingStatusV2": status, "chargerConnectionStatus": connection}}}


def test_charging_switch_sends_nothing_when_already_there(volvo):
    entity = _entity(
        volvo.switch.VolvoChargingSwitch,
        _battery("CHARGING_STATUS_V2_CHARGING", "CHARGER_CONNECTION_STATUS_CONNECTED"),
    )
    asyncio.run(entity.async_turn_on())
    assert entity.coordinator.client.sent == []

    entity = _entity(
        volvo.switch.VolvoChargingSwitch,
        _battery("CHARGING_STATUS_V2_IDLE", "CHARGER_CONNECTION_STATUS_DISCONNECTED"),
    )
    asyncio.run(entity.async_turn_off())
    assert entity.coordinator.client.sent == []
