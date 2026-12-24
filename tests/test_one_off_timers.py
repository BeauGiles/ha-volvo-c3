"""When a one-off climate timer is due, and when it counts as finished."""

from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

FILE = next((Path(__file__).resolve().parents[1] / "custom_components").glob("*/one_off_timers.py"))
SPEC = spec_from_file_location("one_off_timers_under_test", FILE)
MODULE = module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

DUE = datetime(2026, 12, 25, 8, 30, tzinfo=timezone(timedelta(hours=11)))  # a Friday
FRIDAY = MODULE.OneOff("a", 8, 30, frozenset({4}))
BEFORE, AFTER = DUE - timedelta(minutes=10), DUE + timedelta(seconds=8)


def _timers(*timers, now=BEFORE):
    known = MODULE.OneOffTimers()
    known.update(timers, now)
    return known


def test_a_timer_is_finished_once_its_time_passes():
    known = _timers(FRIDAY)
    assert known.finished(BEFORE) == known.finished(DUE) == frozenset()
    known.update([FRIDAY], AFTER)
    assert known.finished(AFTER) == {"a"}


def test_a_timer_still_on_an_hour_later_is_next_weeks():
    known = _timers(FRIDAY)
    later = DUE + timedelta(hours=1)
    known.update([FRIDAY], later)
    assert known.finished(later) == frozenset()


def test_a_changed_or_set_again_timer_starts_afresh():
    known = _timers(FRIDAY)
    known.update([FRIDAY._replace(hour=9)], AFTER)  # moved to 09:00 today
    assert known.finished(AFTER) == frozenset()
    known = _timers(FRIDAY)
    known.update([], AFTER)  # off, then on again
    known.update([FRIDAY], AFTER)
    assert known.finished(AFTER) == frozenset()
    known = _timers(FRIDAY)
    known.forget("a")
    known.update([FRIDAY], AFTER)
    assert known.finished(AFTER) == frozenset()


def test_which_timers_just_ran():
    saturday = MODULE.OneOff("b", 8, 30, frozenset({5}))
    assert _timers(FRIDAY, saturday).just_ran(DUE - timedelta(seconds=46)) == {"a"}


def test_a_timer_without_days_runs_on_any_day():
    assert MODULE.next_due(MODULE.OneOff("c", 7, 0, frozenset()), BEFORE) == DUE.replace(hour=7, minute=0) + timedelta(days=1)
