"""The Location tracker becomes Parked location, keeping the same registry entry."""

from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


class Registry:
    def __init__(self, entity_id, taken=()):
        self.entity_id, self.taken, self.changes = entity_id, set(taken), None

    def async_get_entity_id(self, domain, platform, unique_id):
        return self.entity_id if unique_id == "volvo_au_VIN_location" else None

    def async_get(self, entity_id):
        return object() if entity_id in self.taken else None

    def async_update_entity(self, entity_id, **changes):
        self.changes = changes


@pytest.mark.parametrize(
    ("old", "taken", "new"),
    [
        ("device_tracker.xc40_location", (), "device_tracker.xc40_parked_location"),
        ("device_tracker.where_is_it", (), None),
        ("device_tracker.xc40_location", ("device_tracker.xc40_parked_location",), None),
    ],
)
def test_migration(monkeypatch, old, taken, new):
    package = load_volvo(monkeypatch).load("__init__")
    registry = Registry(old, taken)
    monkeypatch.setattr(package, "er", SimpleNamespace(async_get=lambda hass: registry))
    package._migrate_parked_location_tracker(None, SimpleNamespace(data={"vin": "VIN"}))
    assert registry.changes["new_unique_id"] == "volvo_au_VIN_parked_location"
    assert registry.changes.get("new_entity_id") == new
