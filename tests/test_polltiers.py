"""Slow-poll tiers (pure module, no Home Assistant needed)."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("polltiers", ROOT / "polltiers.py")
polltiers = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(polltiers)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_value_is_fresh_until_its_tier_is_due():
    clock = Clock()
    tiers = polltiers.SlowTiers({"weather": 900.0}, clock)
    assert tiers.cached("weather") == (False, None)  # nothing yet: must read
    tiers.put("weather", {"temperature_c": 21})
    clock.t += 894
    assert tiers.cached("weather") == (True, {"temperature_c": 21})
    clock.t += 2  # within POLL_GRID_SLACK_SECONDS of the tier: a poll that starts a moment early still reads it
    fresh, stale = tiers.cached("weather")
    assert fresh is False and stale == {"temperature_c": 21}  # due, but a stale fallback is kept


def test_invalidate_forces_a_read():
    tiers = polltiers.SlowTiers({"target_soc": 900.0}, Clock())
    tiers.put("target_soc", 80)
    tiers.invalidate("target_soc", "unknown")
    assert tiers.cached("target_soc") == (False, None)
    assert not tiers.has("target_soc")


def test_only_listed_readers_are_slow():
    tiers = polltiers.SlowTiers()
    for slow in ("software_info", "weather", "health", "fuel", "location"):
        assert tiers.is_slow(slow)
    for fast in ("battery", "exterior", "parking_climatization", "availability"):
        assert not tiers.is_slow(fast)


def test_awake_car_reads_weather_and_health_more_often_but_not_the_parked_location():
    clock = Clock()
    tiers = polltiers.SlowTiers(clock=clock)
    for name in ("weather", "health", "location", "software_info"):
        tiers.put(name, {"x": 1})
    clock.t += 301
    assert tiers.cached("weather")[0] and tiers.cached("health")[0]  # parked: 15 minutes
    tiers.in_use = True
    assert not tiers.cached("weather")[0]  # awake: 5 minutes
    assert tiers.cached("location")[0]  # only changes after a trip, which drops it from the cache
    assert not tiers.cached("health")[0]  # awake: every 5 minutes (301 s since the read)
    tiers.put("health", {"x": 2})
    clock.t += 120
    assert tiers.cached("health")[0]  # not every poll any more
    assert tiers.cached("software_info")[0]  # OTA stays hourly


def test_charge_now_is_read_every_poll_only_while_plugged_in():
    clock = Clock()
    tiers = polltiers.SlowTiers(clock=clock)
    tiers.put("charge_now", {"x": 1})
    clock.t += 600
    assert tiers.cached("charge_now")[0]  # unplugged: hourly
    tiers.plugged_in = True
    assert not tiers.cached("charge_now")[0]  # plugged in: every poll
    plugged = {"battery": {"battery": {"chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}}}
    unplugged = {"battery": {"battery": {"chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_DISCONNECTED"}}}
    assert polltiers.plugged_in(plugged) and not polltiers.plugged_in(unplugged) and not polltiers.plugged_in({})
    assert polltiers.SLOW_TTLS["data_sharing"] == 86400.0


def test_refresh_makes_every_slow_reader_due_but_keeps_a_fallback():
    tiers = polltiers.SlowTiers(clock=Clock())
    tiers.put("software_info", {"v": 1})
    tiers.expire_all()
    assert tiers.cached("software_info") == (False, {"v": 1})


def test_too_many_requests_pauses_and_doubles_then_starts_over():
    clock = Clock()
    limit = polltiers.RateLimit(clock)
    assert limit.hit() == 300 and limit.remaining() == 300
    assert limit.hit() == 300  # the same burst of replies does not double it again
    clock.t += 301
    assert limit.hit() == 600
    clock.t += 601
    assert limit.hit(retry_after=5000) == 5000  # Volvo's Retry-After wins when longer
    clock.t += 5001
    limit.success()
    assert limit.hit() == 300
    assert limit.hits == 4


def test_every_setter_invalidates_its_reader():
    src = (ROOT / "volvo_api.py").read_text()
    for reader in ("target_soc", "amp_limit", "global_charge_timer"):
        assert polltiers.SLOW_TTLS[reader]
        assert re.search(rf'self\._tiers\.invalidate\("{reader}"\)', src), reader


def test_plugged_in_but_not_charging_is_not_active():
    plugged = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_IDLE", "chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}}}
    assert polltiers.is_active(plugged) is False


def test_charging_or_in_use_is_active():
    assert polltiers.is_active({"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}) is True
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_DRIVING"}}}) is True
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_CONVENIENCE"}}}) is True
    assert polltiers.is_active({"parking_climatization": {"parkingClimatization": {"runningStatus": "RUNNING_STATUS_ON"}}}) is True
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}) is False
    assert polltiers.is_active({}) is False


def test_something_left_open_is_not_active():
    for key in ("frontLeftDoor", "frontLeftWindow", "sunroof", "hood", "tailgate", "tankLid"):
        for state in ("OPEN_STATUS_OPEN", "OPEN_STATUS_AJAR"):
            ext = {key: state}
            assert polltiers.is_active({"exterior": {"exterior": ext}}) is False, key
            assert polltiers.active_reason({"exterior": {"exterior": {**ext, "alarm": "ALARM_STATUS_TRIGGERED"}}}) == "alarm: alarm"


def test_charging_counts_unless_a_stream_pushes_it():
    charging = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}
    assert polltiers.is_active(charging, charging_counts=False) is False


def test_charge_settings_and_timers_every_30_minutes_parked_and_5_in_use_or_plugged_in():
    settings = ("target_soc", "amp_limit", "global_charge_timer", "climate_timers")
    clock = Clock()
    tiers = polltiers.SlowTiers(clock=clock)
    for name in settings:
        tiers.put(name, {"x": 1})
    clock.t += 301
    assert all(tiers.cached(name)[0] for name in settings)  # parked, unplugged: 30 minutes
    tiers.plugged_in = True
    assert not any(tiers.cached(name)[0] for name in settings)  # plugged in: 5 minutes
    tiers.plugged_in, tiers.in_use = False, True
    assert not any(tiers.cached(name)[0] for name in settings)  # in use: 5 minutes
    tiers.in_use = False
    clock.t += 1500
    assert not any(tiers.cached(name)[0] for name in settings)  # 30 minutes on
    assert polltiers.SLOW_TTLS["engine_remote_start"] == 300.0
    assert polltiers.STREAMED_POLL_SECONDS == 1800.0
    assert polltiers.SLOW_TTLS["car_images"] == 86400.0  # one request a day for every picture


def test_unlocked_or_inactive_alone_is_not_active():
    # Both cars report INACTIVE while charging and for ~10 min after parking; that used to poll every minute all night.
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_INACTIVE"}}}) is False
    assert polltiers.is_active({"exterior": {"exterior": {"centralLock": "CENTRAL_LOCK_UNLOCKED"}}}) is False


def test_unreachable_means_power_saving_or_offline_not_in_use():
    def avail(status, reason):
        return {"availability": {"availability": {"availabilityStatus": status, "unavailableReason": reason}}}

    assert polltiers.unreachable(avail("AVAILABILITY_STATUS_UNAVAILABLE", "UNAVAILABLE_REASON_POWER_SAVING_MODE"))
    assert polltiers.unreachable(avail("AVAILABILITY_STATUS_UNAVAILABLE", "UNAVAILABLE_REASON_NO_INTERNET"))
    assert not polltiers.unreachable(avail("AVAILABILITY_STATUS_UNAVAILABLE", "UNAVAILABLE_REASON_CAR_IN_USE"))
    assert not polltiers.unreachable(avail("AVAILABILITY_STATUS_AVAILABLE", None))
    assert not polltiers.unreachable({})


def test_poll_intervals_are_options_and_the_active_one_is_capped():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "volvo_au"
    coordinator = (root / "coordinator.py").read_text()
    assert "min(active_interval, idle_interval)" in coordinator
    assert "idle_interval=entry.options.get(CONF_IDLE_INTERVAL, POLL_IDLE)" in (root / "__init__.py").read_text()
    flow = (root / "config_flow.py").read_text()
    assert "CONF_IDLE_INTERVAL" in flow and "CONF_ACTIVE_INTERVAL" in flow


def _avail(mode):
    return {"availability": {"availability": {"usageMode": mode}}}


def test_a_trip_ends_when_the_car_stops_driving_not_when_abandoned():
    # 28 Nov 2026, XC40: DRIVING while driven, INACTIVE straight after parking, ABANDONED ~10 min later.
    assert polltiers.on_a_trip(_avail("USAGE_MODE_DRIVING")) is True
    assert polltiers.on_a_trip(_avail("USAGE_MODE_ENGINE_ON")) is True
    assert polltiers.on_a_trip(_avail("USAGE_MODE_INACTIVE")) is False
    assert polltiers.on_a_trip(_avail("USAGE_MODE_ABANDONED")) is False
    assert polltiers.on_a_trip(_avail("USAGE_MODE_ACTIVE")) is False


def test_no_usable_usage_mode_is_not_the_end_of_a_trip():
    assert polltiers.on_a_trip({}) is None
    assert polltiers.on_a_trip({"availability": None}) is None
    assert polltiers.on_a_trip(_avail("USAGE_MODE_UNSPECIFIED")) is None
    assert polltiers.on_a_trip(_avail("")) is None


def test_every_command_names_a_real_client_method_and_every_button_is_mapped():
    api = (ROOT / "volvo_api.py").read_text()
    methods = set(re.findall(r"async def (\w+)\(", api))
    assert set(polltiers.COMMAND_SECTIONS) <= methods
    buttons = set(re.findall(r'"(\w+)", \{', (ROOT / "button.py").read_text()))
    assert buttons <= set(polltiers.COMMAND_SECTIONS)
    sections = set(re.findall(r'^            "(\w+)": self\.get_', api, re.M))
    for method, names in polltiers.COMMAND_SECTIONS.items():
        assert set(names) <= sections, method
    # Every note_command call names its command, so none falls back to a full refresh by accident.
    for path in ROOT.glob("*.py"):
        assert "note_command()" not in path.read_text(), path.name


def test_a_command_refresh_stops_once_its_section_changes():
    before = {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}}}
    assert polltiers.sections_changed(before, dict(before)) is False
    assert polltiers.sections_changed(before, {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}}})


def test_a_failed_targeted_read_keeps_the_previous_value():
    data = {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_LOCKED"}}, "battery": {"b": 1}}
    merged = polltiers.merge_sections(data, {"exterior": {"_error": "TimeoutError: "}})
    assert merged == data
    merged = polltiers.merge_sections(data, {"exterior": {"exterior": {"centralLock": "LOCK_STATUS_UNLOCKED"}}})
    assert merged["exterior"]["exterior"]["centralLock"] == "LOCK_STATUS_UNLOCKED" and merged["battery"] == {"b": 1}
    # A section that was missing takes even an error, so the failure is visible.
    assert polltiers.merge_sections({}, {"exterior": {"_error": "x"}}) == {"exterior": {"_error": "x"}}


def test_old_default_intervals_are_moved_to_the_new_ones_once():
    migrate = polltiers.migrated_interval_options
    old = {"idle_interval": 300, "active_interval": 60, "live_updates": True}
    new = migrate(old, 600, 120)
    assert new == {"idle_interval": 600, "active_interval": 120, "live_updates": True, "intervals_0_5_14": True}
    assert migrate(new, 600, 120) is None  # done once
    chosen = migrate({"idle_interval": 180, "active_interval": 60}, 600, 120)
    assert (chosen["idle_interval"], chosen["active_interval"]) == (180, 60)  # a deliberate choice is kept
    later = {"idle_interval": 300, "active_interval": 60, "intervals_0_5_14": True}
    assert migrate(later, 600, 120) is None  # 300/60 chosen after the move stays


def test_a_tier_stays_on_the_poll_grid():
    """6 December: a read stored a moment after its poll started made the matching later poll miss it by
    milliseconds, so hourly readers came every 70 minutes and 30 minute ones every 40."""
    clock = Clock()
    tiers = polltiers.SlowTiers({"air_quality": 3600.0, "climate_timers": 1800.0}, clock)
    reads = {"air_quality": [], "climate_timers": []}
    for poll in range(13):  # two hours of 10 minute polls, each read finishing 0.8 s after its poll starts
        clock.t = 1000.0 + poll * 600.0 - (0.4 if poll % 2 else 0.0)  # Home Assistant may start a poll a bit early
        tiers.poll_started()
        due = [name for name in reads if not tiers.cached(name)[0]]
        clock.t += 0.8
        for name in due:
            tiers.put(name, {"x": poll})
            reads[name].append(poll)
    assert reads == {"air_quality": [0, 6, 12], "climate_timers": [0, 3, 6, 9, 12]}


def test_a_read_between_polls_counts_from_the_poll_before():
    clock = Clock()
    tiers = polltiers.SlowTiers({"climate_timers": 1800.0}, clock)
    tiers.poll_started()  # poll at 1000
    clock.t = 1250.0
    tiers.put("climate_timers", [])  # a command's follow-up read
    clock.t = 1000.0 + 1800.0
    tiers.poll_started()
    assert not tiers.cached("climate_timers")[0]  # due 30 minutes after the 1000 poll, not at the 40 minute one


def test_the_15_minute_tier_still_reads_every_second_poll():
    clock = Clock()
    tiers = polltiers.SlowTiers({"weather": 900.0}, clock)
    reads = []
    for poll in range(7):
        clock.t = 1000.0 + poll * 600.0
        tiers.poll_started()
        if not tiers.cached("weather")[0]:
            tiers.put("weather", {})
            reads.append(poll)
    assert reads == [0, 2, 4, 6]


def test_requests_are_counted_by_a_useful_name():
    """6 December: the air quality read showed in diagnostics as "{vin}" and the car record as "car"."""
    name = polltiers.call_name
    assert name("/air-quality/current-conditions/{vin}", "VIN1") == "air-quality/current-conditions"
    assert name("/air-quality/current-conditions/VIN1", "VIN1") == "air-quality/current-conditions"
    assert name("/car-information/car") == "car-information/car"
    assert name("/dtlinternet.DtlInternetService/StreamLastParkedLocations") == "StreamLastParkedLocations"
    assert name("token refresh") == "token refresh"


@pytest.mark.parametrize("in_use", [False, True])
def test_the_parked_location_is_read_every_30_minutes(in_use):
    clock = Clock()
    tiers = polltiers.SlowTiers(clock=clock)
    tiers.in_use = in_use
    tiers.put("location", {"x": 1})
    clock.t += 1500
    assert tiers.cached("location")[0]
    clock.t += 301
    assert not tiers.cached("location")[0]
