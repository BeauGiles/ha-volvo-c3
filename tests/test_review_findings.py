"""Faults found in the December 2026 review: each test failed before its fix."""

import ast
import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from .ha_stubs import load_volvo, with_climate_start
from .test_redact import redact
from .test_repeat_commands import Clock, commands

COMPONENT = Path(__file__).parents[1] / "custom_components" / "volvo_au"


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


def test_an_opposite_command_counts_until_the_command_itself_is_sent_or_the_car_has_had_time():
    clock = Clock()
    guard = commands.CommandGuard(clock=clock)
    assert not guard.undone_by("unlock", "lock")
    guard.start(("lock", "()", "[]"))
    assert guard.undone_by("unlock", "lock") and not guard.undone_by("lock", "unlock")
    guard.finish(("lock", "()", "[]"), worked=False)  # it may have worked all the same
    clock.now += 5
    guard.start(("honk", "()", "[]"))  # an unrelated command in between changes nothing
    assert guard.undone_by("unlock", "lock")
    clock.now += 1
    guard.start(("unlock", "()", "[]"))
    assert not guard.undone_by("unlock", "lock") and guard.undone_by("lock", "unlock")
    clock.now += 130
    assert not guard.undone_by("lock", "unlock")


def _car(volvo, monkeypatch, data):
    """A coordinator whose client records what it sends through the real command wrapper."""
    sent = []

    def command(name):
        async def send(self, *args):
            sent.append(name)
            return {"ok": True}

        send.__name__ = name
        return commands._command(name, invocation=False)(send)

    names = ("lock", "unlock", "unlock_tailgate", "climatization_start", "climatization_stop", "charge_start", "charge_stop")
    client = type("Client", (), {name: command(name) for name in names})()
    client.vin = "VIN"
    client._record_command = lambda *args: None

    async def refresh():
        return None

    nothing = lambda *args: None  # noqa: E731
    for module in (volvo.lock, volvo.switch):
        monkeypatch.setattr(module, "ensure_car_online", nothing)
    car = SimpleNamespace(
        data=data, client=client, note_command=nothing, note_climate_stop_wanted=nothing, note_climate_stop=nothing,
        note_climate_start=nothing, climate_known_off=lambda: False, climate_temperature=22, climate_seats={},
        async_request_refresh=refresh,
    )
    return with_climate_start(volvo, car), sent


def _exterior(central, read=0, boot=None):
    ext = {"timestamp": f"t{read}", "centralLock": f"LOCK_STATUS_{central}"}
    if boot:
        ext["tailgateLock"] = f"LOCK_STATUS_{boot}"
    return {"exterior": {"id": f"random-{read}", "vin": "VIN", "exterior": ext}}


def _press(entity, *methods):
    async def run():
        for method in methods:
            await getattr(entity, f"async_{method}")()

    asyncio.run(run())


@pytest.mark.parametrize(("state", "first", "second"), [("UNLOCKED", "lock", "unlock"), ("LOCKED", "unlock", "lock")])
def test_the_opposite_lock_command_is_sent_before_the_car_has_reported(volvo, monkeypatch, state, first, second):
    coordinator, sent = _car(volvo, monkeypatch, _exterior(state))
    _press(volvo.lock.VolvoLock(coordinator), first, second)
    assert sent == [first, second]


def test_nothing_is_sent_when_the_car_is_already_there(volvo, monkeypatch):
    coordinator, sent = _car(volvo, monkeypatch, _exterior("LOCKED"))
    _press(volvo.lock.VolvoLock(coordinator), "lock")
    assert sent == []


def test_unlocking_the_boot_right_after_locking_is_sent(volvo, monkeypatch):
    coordinator, sent = _car(volvo, monkeypatch, _exterior("UNLOCKED", boot="UNLOCKED"))
    monkeypatch.setattr(volvo.lock.VolvoTailgateLock, "async_write_ha_state", lambda self: None, raising=False)
    _press(volvo.lock.VolvoLock(coordinator), "lock")
    _press(volvo.lock.VolvoTailgateLock(coordinator), "unlock")
    assert sent == ["lock", "unlock_tailgate"]


def test_climate_and_charging_start_again_right_after_a_stop(volvo, monkeypatch):
    data = {"parking_climatization": {"parkingClimatization": {"runningStatus": "RUNNING_STATUS_ON"}}}
    coordinator, sent = _car(volvo, monkeypatch, data)
    _press(volvo.switch.VolvoClimatizationSwitch(coordinator), "turn_off", "turn_on")
    assert sent == ["climatization_stop", "climatization_start"]

    coordinator, sent = _car(volvo, monkeypatch, {})
    monkeypatch.setattr(volvo.switch, "is_charging", lambda data: True)
    monkeypatch.setattr(volvo.switch, "_connected", lambda data: True)
    _press(volvo.switch.VolvoChargingSwitch(coordinator), "turn_off", "turn_on")
    assert sent == ["charge_stop", "charge_start"]


def test_a_new_message_id_does_not_end_the_reads_after_a_command(volvo, monkeypatch):
    module = volvo.coordinator
    monkeypatch.setattr(module, "POST_COMMAND_DELAYS", (0,) * 6)
    monkeypatch.setattr(module.VolvoCoordinator, "_stream_proven", lambda self, name: False)
    coordinator = module.VolvoCoordinator.__new__(module.VolvoCoordinator)
    coordinator.data = _exterior("UNLOCKED")
    reads = []

    async def refresh(*sections):
        reads.append(sections)
        coordinator.data = _exterior("LOCKED" if len(reads) >= 3 else "UNLOCKED", len(reads))

    coordinator.async_refresh_sections = refresh
    asyncio.run(coordinator._command_refresh(("exterior",)))
    assert len(reads) == 3


@pytest.mark.parametrize("until", ["20270101", "20270101T000000", "20270101T000000Z"])
def test_a_calendar_event_with_an_end_date_says_so(volvo, until):
    start = datetime(2026, 12, 28, 8, 30, tzinfo=ZoneInfo("Australia/Sydney"))
    with pytest.raises(volvo.climate_timers.TimerError, match="end date"):
        volvo.climate_timers.from_event(start, f"FREQ=WEEKLY;UNTIL={until}")


def test_saved_charge_locations_are_redacted():
    place = {"locationId": "loc-1", "locationAlias": "14 Smith St", "ampLimit": 16}
    out = redact.redact({"charge_locations": {"chargeLocations": [place]}, "at": {"locationId": "loc-1"}})
    assert "loc-1" not in str(out) and "Smith" not in str(out) and "16" in str(out)


@pytest.mark.parametrize(
    ("error", "shown"),
    [("network", "cannot_connect"), ("timeout", "cannot_connect"), ("auth", "list_cars_failed"), ("api", "list_cars_failed")],
)
def test_a_failed_car_list_after_signing_in_is_explained(error, shown):
    # Run just the method from the source: config_flow needs aiohttp and Home Assistant.
    tree = ast.parse((COMPONENT / "config_flow.py").read_text())
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_async_signed_in")
    method.returns = None
    api, auth, client_error = (type(name, (Exception,), {}) for name in ("Api", "Auth", "Client"))
    raised = {"network": client_error, "timeout": TimeoutError, "auth": auth, "api": api}[error]

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def list_cars(self):
            raise raised

    namespace = {
        "VolvoApiError": api, "VolvoAuthError": auth, "aiohttp": SimpleNamespace(ClientError=client_error),
        "VolvoClient": Client, "async_get_clientsession": lambda hass: None, "time": time, "_LOGGER": logging.getLogger("t"),
    }
    exec(compile(ast.Module([method], []), "config_flow", "exec"), namespace)

    async def exchange(code):
        return {"refresh_token": "r", "access_token": "a"}

    flow = SimpleNamespace(hass=None, _dpop_pem="", _exchange_code=exchange)
    assert asyncio.run(namespace["_async_signed_in"](flow, "code")) == (None, shown)
