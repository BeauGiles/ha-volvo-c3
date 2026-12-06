"""The charging schedule follows a change the car hasn't confirmed yet, as the app does."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("schedule", ROOT / "schedule.py")
schedule = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(schedule)


def _timer(start, stop, *, activated=False, status="SYNCED", source="car"):
    tz = {"offsetMinutes": 660}
    return {
        "start": {"hour": start[0], "minute": start[1], "timeZone": tz},
        "stop": {"hour": stop[0], "minute": stop[1], "timeZone": tz},
        "activated": activated,
        "metadata": {"source": source, "syncStatus": {"status": status, "message": ""}},
    }


# XC40, 6 December: the start moved to 11:15 while the car was asleep. The car's own timer stayed at 11:00 until it
# woke 3.5 minutes later; the app showed 11:15 straight away.
XC40_PENDING = {
    "globalChargeTimer": _timer((11, 0), (15, 0)),
    "pendingGlobalChargeTimer": _timer((11, 15), (15, 0), status="SYNCING", source="mapp"),
}


def test_pending_change_wins():
    snap = {"global_charge_timer": XC40_PENDING}
    assert schedule.current_schedule(snap) == {
        "enabled": False, "start_h": 11, "start_m": 15, "end_h": 15, "end_m": 0,
    }
    assert schedule.charge_timer(snap)["metadata"]["syncStatus"]["status"] == "SYNCING"


def test_confirmed_timer_without_a_pending_change():
    snap = {"global_charge_timer": {"globalChargeTimer": _timer((11, 0), (15, 0), activated=True)}}
    assert schedule.current_schedule(snap) == {
        "enabled": True, "start_h": 11, "start_m": 0, "end_h": 15, "end_m": 0,
    }


def test_not_read_yet():
    assert schedule.current_schedule({}) is None
    assert schedule.charge_timer({"global_charge_timer": {}}) is None
