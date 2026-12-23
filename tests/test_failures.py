"""What happens when a read, a sign-in, a lookup or a stream fails, and which commands are refused."""

from __future__ import annotations

import ast
import asyncio
import sys
import time
from datetime import time as dt_time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from .ha_stubs import load_volvo

COMPONENT = Path(__file__).parent.parent / "custom_components/volvo_au"


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


# ---- sign-in ------------------------------------------------------------------------------------------------------


class _AuthError(Exception):
    pass


class _RateLimitedError(Exception):
    pass


def _snapshot_client(volvo, failing, token_expires_at=0.0):
    """volvo_api needs network libraries the tests don't load, so run snapshot() from its source.

    The readers named in ``failing`` raise that error; the rest return None, as those that swallow errors do.
    """
    tree = ast.parse((COMPONENT / "volvo_api.py").read_text())
    client = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VolvoClient")
    client.body = [n for n in client.body if getattr(n, "name", None) in ("snapshot", "_token_valid")]
    client.bases = []
    scope = {
        "Any": object, "asyncio": asyncio, "time": time, "VolvoAuthError": _AuthError,
        "VolvoRateLimitedError": _RateLimitedError, "CHARGING_SECTIONS": frozenset(),
    }
    exec(compile(ast.Module([client], []), "volvo_api.py", "exec"), scope)

    class Client(scope["VolvoClient"]):
        has_charging = True
        rate_limit = SimpleNamespace(remaining=lambda: 0.0)
        _access_token = "token"
        _access_token_expires_at = token_expires_at
        _tiers = SimpleNamespace(poll_started=lambda: None, is_slow=lambda name: False, has=lambda name: False)

        def __getattr__(self, name):
            if not name.startswith("get_"):
                raise AttributeError(name)

            async def read():
                if name in failing:
                    raise failing[name]
                return None

            return read

    return Client()


def test_an_ended_sign_in_is_raised_though_some_readers_hide_it(volvo):
    client = _snapshot_client(volvo, {"get_battery": _AuthError("refresh failed: 400 invalid_grant")})
    with pytest.raises(_AuthError):
        asyncio.run(client.snapshot())


def test_a_sign_in_blip_that_a_later_reader_got_past_is_not_raised(volvo):
    client = _snapshot_client(volvo, {"get_battery": _AuthError("refresh failed: 503")}, time.time() + 3600)
    assert "_error" in asyncio.run(client.snapshot())["battery"]


def _coordinator(volvo, data, streamed=()):
    coordinator = volvo.coordinator.VolvoCoordinator.__new__(volvo.coordinator.VolvoCoordinator)
    coordinator.data, coordinator._streamed, coordinator.events = data, set(streamed), []
    coordinator._event = lambda line, *args, **kwargs: coordinator.events.append(line % args)
    return coordinator


@pytest.mark.parametrize(("status", "kept"), [(400, False), (503, True)])
def test_only_a_refused_sign_in_asks_for_a_new_one(volvo, monkeypatch, status, kept):
    refused = type("ConfigEntryAuthFailed", (Exception,), {})
    monkeypatch.setattr(volvo.coordinator, "ConfigEntryAuthFailed", refused)  # the stub isn't an exception
    data = {"odometer": {"odometer": {"odometerMeters": "1000"}}}
    coordinator = _coordinator(volvo, data)
    coordinator._streamed_sections_to_skip = lambda: frozenset()

    async def snapshot(**kwargs):
        raise volvo.coordinator.VolvoAuthError(f"refresh failed: {status} x")

    coordinator.client = SimpleNamespace(snapshot=snapshot)
    if kept:
        assert asyncio.run(coordinator._async_update_data()) is data
    else:
        with pytest.raises(refused):
            asyncio.run(coordinator._async_update_data())


# ---- failed reads -------------------------------------------------------------------------------------------------


def test_a_failed_read_keeps_the_last_value_without_live_updates(volvo):
    old = {"odometer": {"odometer": {"odometerMeters": "1000"}}, "exterior": {"exterior": {"frontLeftDoor": "X"}}}
    coordinator = _coordinator(volvo, old)
    bad = {"odometer": {"_error": "HTTP 503"}, "exterior": {}, "fuel": {"_error": "HTTP 404"}}

    kept = coordinator._keep_streamed(dict(bad))
    assert kept == {**bad, "odometer": old["odometer"]}  # an empty answer stands, and so does an error with no old value
    coordinator._keep_streamed(dict(bad))
    coordinator._keep_streamed({"exterior": {}})  # odometer not read this time: no news
    assert coordinator.events == ["reading odometer failed"]
    coordinator._keep_streamed({"odometer": old["odometer"]})
    assert coordinator.events == ["reading odometer failed", "reading odometer recovered"]


# ---- commands -----------------------------------------------------------------------------------------------------

SCHEDULE = {"globalChargeTimer": {"start": {"hour": 1}, "stop": {"hour": 2}, "activated": True}}


def _unavailable(reason):
    return {"availability": {"availability": {"availabilityStatus": "AVAILABILITY_STATUS_UNAVAILABLE",
                                              "unavailableReason": f"UNAVAILABLE_REASON_{reason}"}}}


def _car(data):
    sent = []

    async def set_global_charge_timer(**kwargs):
        sent.append(kwargs)
        return {"ok": True}

    async def refresh():
        return None

    client = SimpleNamespace(vin="VIN1", has_charging=True, set_global_charge_timer=set_global_charge_timer)
    return SimpleNamespace(
        data=data, client=client, note_command=lambda *args: None, async_request_refresh=refresh, car_info={}
    ), sent


def _schedule_commands(volvo, coordinator):
    start = volvo.time.VolvoScheduleTime.__new__(volvo.time.VolvoScheduleTime)
    start.coordinator, start._kind = coordinator, "start"
    switch = volvo.switch.VolvoChargeScheduleSwitch.__new__(volvo.switch.VolvoChargeScheduleSwitch)
    switch.coordinator = coordinator
    return [lambda: start.async_set_value(dt_time(7, 0)), switch.async_turn_on, switch.async_turn_off]


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({}, "hasn't been read"),
        ({"global_charge_timer": {"_error": "x"}}, "hasn't been read"),
        ({"global_charge_timer": SCHEDULE, **_unavailable("NO_INTERNET")}, "offline"),
    ],
)
def test_the_schedule_is_not_sent_unread_or_offline(volvo, data, why):
    coordinator, sent = _car(data)
    for command in _schedule_commands(volvo, coordinator):
        with pytest.raises(Exception, match=why):
            asyncio.run(command())
    assert sent == []


def test_the_schedule_action_checks_the_car_is_online(volvo):
    coordinator, sent = _car(_unavailable("NO_INTERNET"))
    schedule = {"start_h": 1, "start_m": 0, "end_h": 2, "end_m": 0, "enabled": True}
    with pytest.raises(Exception, match="offline"):
        asyncio.run(volvo.car_actions._send_charge_timer(coordinator, schedule, "Set charging schedule"))
    assert sent == []


@pytest.mark.parametrize("reason", ["POWER_SAVING_MODE", "UNSPECIFIED", "SOMETHING_NEW"])
def test_a_sleeping_car_is_sent_commands(volvo, reason):
    data = _unavailable(reason)
    volvo.online.ensure_car_online(SimpleNamespace(data=data))
    assert "still sent" in volvo.online.status_detail(volvo.online.car_status(data))


@pytest.mark.parametrize(
    ("reason", "short", "detail"),
    [
        ("OTA_INSTALLATION_IN_PROGRESS", "Offline: updating", "A software update is installing."),
        ("STOLEN_VEHICLE_TRACKING_IN_PROGRESS", "Offline: tracking", "Stolen vehicle tracking is active."),
        ("SERVICE_MODE_ACTIVE", "Offline: service mode", "The car is in service mode."),
    ],
)
def test_connection_names_each_reason_and_refuses_commands(volvo, reason, short, detail):
    status = volvo.online.car_status(_unavailable(reason))
    assert volvo.online.status_text(status) == short
    assert volvo.online.status_detail(status).startswith(detail + " Commands cannot reach")
    with pytest.raises(Exception, match="Nothing was sent"):
        volvo.online.ensure_car_online(SimpleNamespace(data=_unavailable(reason)))


def test_an_open_door_shows_next_to_one_the_car_does_not_report(volvo):
    doors = {"frontLeftDoor": "OPEN_STATUS_OPEN", "frontRightDoor": "OPEN_STATUS_UNSPECIFIED"}
    assert volvo.binary_sensor.any_door_open({"exterior": {"exterior": doors}}) is True
    unknown = dict.fromkeys(volvo.binary_sensor._DOORS, "OPEN_STATUS_UNSPECIFIED")
    assert volvo.binary_sensor.any_door_open({"exterior": {"exterior": unknown}}) is None


# ---- too many requests --------------------------------------------------------------------------------------------


def test_the_error_listener_waits_out_the_pause_after_too_many_requests(volvo, monkeypatch):
    module = volvo.coordinator
    coordinator = _coordinator(volvo, {})
    limit = volvo.polltiers.RateLimit(lambda: 0.0)

    async def refused():
        limit.hit()
        raise module.VolvoRateLimitedError("x")
        yield

    async def now():
        return None

    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            raise asyncio.CancelledError

    coordinator.client = SimpleNamespace(rate_limit=limit, stream_errors=refused)
    coordinator._wait_until_errors_matter = now
    coordinator._stream_log = lambda: SimpleNamespace(
        opened=lambda name: True, failed=lambda name: None, closed=lambda *args: True
    )
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(coordinator._run_error_stream())
    assert slept == [300, 300, 300]


def test_addresses_are_looked_up_at_most_once_a_minute(volvo, monkeypatch):
    lookups = []

    class Refused:
        status = 429

        async def __aenter__(self):
            await asyncio.sleep(0)
            return self

        async def __aexit__(self, *args):
            return None

    def get(*args, **kwargs):
        lookups.append(1)
        return Refused()

    helper = ModuleType("homeassistant.helpers.aiohttp_client")
    helper.async_get_clientsession = lambda hass: SimpleNamespace(get=get)
    monkeypatch.setitem(sys.modules, helper.__name__, helper)
    clock = [5.0]  # just after a restart
    monkeypatch.setattr(volvo.sensor, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    coordinator = SimpleNamespace(data={"location": {"latitude": -34.0, "longitude": 151.0}},
                                  client=SimpleNamespace(vin="VIN1"))
    cls = volvo.sensor.VolvoLocationAddress
    address = cls.__new__(cls)
    address.coordinator, address._last_coords, address._last_lookup, address._cached = coordinator, None, None, None
    address._matching_zone = lambda lat, lon: None
    address.hass = SimpleNamespace()

    async def updates():
        await asyncio.gather(*(address._maybe_geocode() for _ in range(5)))
        clock[0] += 30
        await address._maybe_geocode()
        assert len(lookups) == 1
        clock[0] += 31
        await address._maybe_geocode()

    asyncio.run(updates())
    assert len(lookups) == 2
