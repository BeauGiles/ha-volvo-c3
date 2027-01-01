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
        "UNSUPPORTED_REPROBE_SECONDS": 24 * 60 * 60,
        "_is_unimplemented": lambda error: "UNIMPLEMENTED" in str(error),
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


def test_a_read_the_car_does_not_support_is_not_asked_again(volvo, monkeypatch):
    failing = {"get_amp_limit": RuntimeError("501 UNIMPLEMENTED"), "get_target_soc": RuntimeError("502 bad gateway")}
    client = _snapshot_client(volvo, failing)
    asked = []
    lookup = type(client).__getattr__

    def recording(self, name):
        read = lookup(self, name)

        async def run():
            asked.append(name)  # a request actually made, not only a reader looked up
            return await read()

        return run

    monkeypatch.setattr(type(client), "__getattr__", recording)

    first = asyncio.run(client.snapshot())
    asked.clear()
    second = asyncio.run(client.snapshot())
    assert "get_amp_limit" not in asked and "get_target_soc" in asked  # only "not supported" is remembered
    assert second["amp_limit"] == first["amp_limit"]

    client._unsupported_reads = {name: (at - 25 * 3600, e) for name, (at, e) in client._unsupported_reads.items()}
    asked.clear()
    asyncio.run(client.snapshot())
    assert "get_amp_limit" in asked  # asked again a day later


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


# ---- starting without a connection --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("snap", "starts"),
    [
        ({"battery": {"_error": "offline"}, "fuel": None, "last_trip": None}, False),
        ({"battery": {"_error": "HTTP 503"}, "odometer": {"odometer": {"odometerMeters": "1000"}}}, True),
        ({"battery": {}, "fuel": None}, True),  # answered, with nothing in it
    ],
)
def test_the_first_poll_needs_something_to_have_been_read(volvo, snap, starts):
    error = volvo.coordinator._nothing_read(snap)
    assert error is None if starts else error == "offline"


def test_starting_offline_fails_the_setup_and_a_later_outage_does_not(volvo, monkeypatch):
    failed = type("UpdateFailed", (Exception,), {})
    monkeypatch.setattr(volvo.coordinator, "UpdateFailed", failed)
    snap = {"battery": {"_error": "offline"}}

    async def snapshot(**kwargs):
        return dict(snap)

    async def no_car_record():
        return None

    coordinator = _coordinator(volvo, None)
    coordinator._streamed_sections_to_skip = lambda: frozenset()
    coordinator.client = SimpleNamespace(snapshot=snapshot, rate_limit=SimpleNamespace(success=lambda: None))
    with pytest.raises(failed, match="offline"):
        asyncio.run(coordinator._async_update_data())

    coordinator.data = {"battery": {"battery": {"batteryChargeLevelPercentage": 84}}}
    coordinator._first_poll_done = True
    coordinator._note_software_state = coordinator._adapt_interval = lambda snap: None
    coordinator._maybe_reload_car_info, coordinator._restart_dead_streams = no_car_record, lambda: None
    assert asyncio.run(coordinator._async_update_data()) == coordinator.data


@pytest.mark.parametrize("first_poll_done", [False, True])
def test_a_car_record_missed_at_setup_is_read_at_the_next_poll(volvo, first_poll_done):
    coordinator = _coordinator(volvo, {})
    coordinator._car_info_read_at, coordinator._first_poll_done = float("-inf"), first_poll_done
    answers = [OSError("offline"), [{"vin": "VIN1"}], AssertionError("read again within the day")]
    applied, reloads = [], []

    async def list_cars():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    coordinator.client = SimpleNamespace(vin="VIN1", list_cars=list_cars)
    coordinator._apply_car_info = applied.append
    coordinator.config_entry = SimpleNamespace(entry_id="entry")
    coordinator.hass = SimpleNamespace(config_entries=SimpleNamespace(async_schedule_reload=reloads.append))
    for _ in range(3):
        asyncio.run(coordinator._maybe_reload_car_info())
    assert applied == [{"vin": "VIN1"}] and len(answers) == 1
    assert reloads == (["entry"] if first_poll_done else [])  # the entities were set up without the record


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
        asyncio.run(volvo.schedule.async_change_schedule(coordinator, "Set charging schedule", lambda now: schedule))
    assert sent == []


def test_quick_schedule_changes_build_on_each_other(volvo):
    coordinator, sent = _car({"global_charge_timer": SCHEDULE})
    start, _, turn_off = _schedule_commands(volvo, coordinator)
    stop = volvo.time.VolvoScheduleTime.__new__(volvo.time.VolvoScheduleTime)
    stop.coordinator, stop._kind = coordinator, "stop"

    async def quickly():  # nothing has been read back in between
        await asyncio.gather(start(), stop.async_set_value(dt_time(14, 30)), turn_off())

    asyncio.run(quickly())
    assert [(s["start_hour"], s["end_hour"], s["end_minute"], s["enabled"]) for s in sent] == [
        (7, 2, 0, True), (7, 14, 30, True), (7, 14, 30, False),
    ]

    in_app = {"start": {"hour": 20}, "stop": {"hour": 23}, "activated": True}
    coordinator.data = {"global_charge_timer": {"globalChargeTimer": in_app}}
    asyncio.run(start())
    assert (sent[-1]["start_hour"], sent[-1]["end_hour"], sent[-1]["enabled"]) == (7, 23, True)


def test_a_refused_schedule_change_is_not_built_on(volvo):
    coordinator, sent = _car({"global_charge_timer": SCHEDULE})
    accept = coordinator.client.set_global_charge_timer

    async def refused(**kwargs):
        return {"ok": False, "error": "no"}

    coordinator.client.set_global_charge_timer = refused
    start, turn_on, _ = _schedule_commands(volvo, coordinator)
    with pytest.raises(Exception, match="failed"):
        asyncio.run(start())
    coordinator.client.set_global_charge_timer = accept
    asyncio.run(turn_on())
    assert sent[0]["start_hour"] == 1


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


@pytest.mark.parametrize(("zone", "shown"), [(None, "Away"), ("Work", "Work")])
def test_with_address_lookup_off_nothing_is_sent(volvo, monkeypatch, zone, shown):
    def session(hass):
        raise AssertionError("looked an address up")

    helper = ModuleType("homeassistant.helpers.aiohttp_client")
    helper.async_get_clientsession = session
    monkeypatch.setitem(sys.modules, helper.__name__, helper)

    cls = volvo.sensor.VolvoLocationAddress
    address = cls.__new__(cls)
    address.coordinator = SimpleNamespace(data={"location": {"latitude": -34.0, "longitude": 151.0}},
                                          zone_only=False, address_lookup=False)
    address._matching_zone = lambda lat, lon: zone
    address.async_write_ha_state = lambda: None

    asyncio.run(address._maybe_geocode())
    assert address._cached == shown


@pytest.mark.parametrize(("stale", "shown"), [(None, "2026-11-28T02:47:43+00:00"), (True, None)])
def test_parked_since_is_left_out_while_the_car_is_driven(volvo, stale, shown):
    cls = volvo.sensor.VolvoLocationAddress
    address = cls.__new__(cls)
    location = {"latitude": -34.0, "longitude": 151.0, "timestamp": 1795834063, "stale": stale}
    address.coordinator = SimpleNamespace(data={"location": location})
    address._cached_attrs = {"zone": "Work"}

    assert address.extra_state_attributes.get("parked_since") == shown
    assert address.extra_state_attributes["zone"] == "Work"


@pytest.mark.parametrize("failing", [False, True])
def test_a_poll_counts_as_successful_only_when_it_read_the_car(volvo, failing):
    client = _snapshot_client(volvo, {})

    async def battery():
        if failing:
            raise _RateLimitedError("offline")
        return {"battery": {"batteryChargeLevelPercentage": 84}}

    client.get_battery = battery
    asyncio.run(client.snapshot())
    assert client.poll_read_car is not failing


def test_the_last_successful_update_tells_its_listeners(volvo):
    coordinator = _coordinator(volvo, {})
    seen = []
    remove = coordinator.async_add_poll_listener(lambda: seen.append(coordinator.last_successful_update))
    coordinator._note_successful_poll()
    remove()
    coordinator._note_successful_poll()
    assert len(seen) == 1 and coordinator.last_successful_update >= seen[0]
