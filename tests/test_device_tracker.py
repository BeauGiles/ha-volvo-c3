"""The location tracker doesn't force a state write on every coordinator update."""

import sys
from types import SimpleNamespace

from .ha_stubs import load_volvo


class FakeTrackerEntity:
    """Mirrors Home Assistant's TrackerEntity.force_update."""

    should_poll = False

    @property
    def force_update(self) -> bool:
        return not self.should_poll


def test_location_tracker_does_not_force_update(monkeypatch):
    volvo = load_volvo(monkeypatch)
    sys.modules["homeassistant.components.device_tracker"].TrackerEntity = FakeTrackerEntity
    tracker_module = volvo.load("device_tracker")
    coordinator = SimpleNamespace(client=SimpleNamespace(vin="TESTVIN123"), data=None)
    tracker = tracker_module.VolvoLocationTracker(coordinator)
    assert tracker.force_update is False
