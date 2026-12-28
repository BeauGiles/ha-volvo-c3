"""Zone only location: the car's zone is reported, never its coordinates."""

import sys
from types import SimpleNamespace

from .ha_stubs import load_volvo
from .test_device_tracker import FakeTrackerEntity


def _zone(entity_id, lat, lon, radius):
    return SimpleNamespace(entity_id=entity_id, attributes={"latitude": lat, "longitude": lon, "radius": radius})


ZONES = [_zone("zone.home", -33.8688, 151.2093, 100), _zone("zone.city", -33.87, 151.21, 5000),
         SimpleNamespace(entity_id="zone.bad", attributes={})]
HASS = SimpleNamespace(states=SimpleNamespace(async_all=lambda domain: ZONES))


def _tracker(monkeypatch, zone_only, lat=-33.8688, lon=151.2093):
    volvo = load_volvo(monkeypatch)
    sys.modules["homeassistant.components.device_tracker"].TrackerEntity = FakeTrackerEntity
    module = volvo.load("device_tracker")
    coordinator = SimpleNamespace(
        client=SimpleNamespace(vin="TESTVIN123"),
        data={"location": {"latitude": lat, "longitude": lon, "timestamp": "t"}},
        zone_only=zone_only,
    )
    tracker = module.VolvoLocationTracker(coordinator)
    tracker.coordinator, tracker.hass = coordinator, HASS
    return tracker


def test_tracker_gives_zones_and_no_position(monkeypatch):
    tracker = _tracker(monkeypatch, True)
    assert (tracker.latitude, tracker.longitude) == (None, None)
    assert tracker.in_zones == ["zone.home", "zone.city"]
    assert "latitude" not in tracker.extra_state_attributes


def test_outside_every_zone_is_an_empty_list(monkeypatch):
    assert _tracker(monkeypatch, True, lat=10.0, lon=10.0).in_zones == []


def test_off_by_default_keeps_the_position(monkeypatch):
    tracker = _tracker(monkeypatch, False)
    assert (tracker.latitude, tracker.in_zones) == (-33.8688, None)
