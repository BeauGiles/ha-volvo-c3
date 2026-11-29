"""Slow-poll tiers (pure module, no Home Assistant needed)."""

import importlib.util
import re
from pathlib import Path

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
    clock.t += 899
    assert tiers.cached("weather") == (True, {"temperature_c": 21})
    clock.t += 2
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
    assert tiers.is_slow("software_info") and tiers.is_slow("weather")
    for fast in ("battery", "exterior", "parking_climatization", "health", "location"):
        assert not tiers.is_slow(fast)


def test_every_setter_invalidates_its_reader():
    src = (ROOT / "volvo_api.py").read_text()
    for reader in ("target_soc", "amp_limit", "global_charge_timer"):
        assert polltiers.SLOW_TTLS[reader]
        assert re.search(rf'self\._tiers\.invalidate\("{reader}"\)', src), reader


def test_plugged_in_but_not_charging_is_not_active():
    plugged = {"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_IDLE", "chargerConnectionStatus": "CHARGER_CONNECTION_STATUS_CONNECTED"}}}
    assert polltiers.is_active(plugged) is False


def test_charging_or_something_open_or_in_use_is_active():
    assert polltiers.is_active({"battery": {"battery": {"chargingStatus": "CHARGING_STATUS_CHARGING"}}}) is True
    assert polltiers.is_active({"exterior": {"exterior": {"frontLeftDoor": "DOOR_OPEN"}}}) is True
    assert polltiers.is_active({"exterior": {"exterior": {"centralLock": "CENTRAL_LOCK_UNLOCKED"}}}) is True
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_DRIVING"}}}) is True
    assert polltiers.is_active({"availability": {"availability": {"usageMode": "USAGE_MODE_ABANDONED"}}}) is False
    assert polltiers.is_active({}) is False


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
