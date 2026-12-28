"""Volvo C3 device_tracker — last parked GPS location."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity
from .zone_only import zones_containing

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VolvoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([VolvoLocationTracker(coordinator)])


class VolvoLocationTracker(VolvoEntity, TrackerEntity):
    _attr_translation_key = "parked_location"

    def __init__(self, coordinator: VolvoCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_parked_location"

    def _loc(self) -> dict[str, Any] | None:
        return (self.coordinator.data or {}).get("location") or None

    @property
    def force_update(self) -> bool:
        """Write the state only when the position, its attributes or the zone change."""
        # TrackerEntity returns True for non-polling entities and ignores
        # _attr_force_update, so every coordinator update would reset last_changed.
        return False

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def _zone_only(self) -> bool:
        return getattr(self.coordinator, "zone_only", False)

    @property
    def in_zones(self) -> list[str] | None:
        """With Zone only location, the zones the car is in, in place of its coordinates."""
        if not self._zone_only:
            return None
        loc = self._loc() or {}
        lat, lon = loc.get("latitude"), loc.get("longitude")
        if lat is None or lon is None:
            return None
        return zones_containing(self.hass, lat, lon)

    @property
    def latitude(self) -> float | None:
        if self._zone_only:
            return None
        loc = self._loc()
        return loc.get("latitude") if loc else None

    @property
    def longitude(self) -> float | None:
        if self._zone_only:
            return None
        loc = self._loc()
        return loc.get("longitude") if loc else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        loc = self._loc()
        if not loc:
            return None
        return {
            "last_parked_timestamp": loc.get("timestamp"),
            # Volvo marks the parked position out of date: true while an XC40 was driven, cleared once it parked.
            "location_stale": loc.get("stale"),
        }
