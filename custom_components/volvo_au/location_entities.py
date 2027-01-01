"""Entities for each saved charge location (EXPERIMENTAL: no test car has a saved location)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory

from .car_actions import _send_location_change, saved_locations
from .const import DOMAIN
from .coordinator import VolvoCoordinator
from .entity import VolvoEntity, async_gate_unsupported


def locations_by_id(data: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The saved locations by id. A change still on its way to the car wins; one being deleted is gone."""
    reply = (data or {}).get("charge_locations")
    if not isinstance(reply, dict):
        return {}
    gone = {
        item.get("locationId") if isinstance(item, dict) else item
        for item in reply.get("pendingDeleteChargeLocations") or []
    }
    return {
        str(loc["locationId"]): loc for loc in saved_locations(data or {})
        if loc.get("locationId") and loc["locationId"] not in gone
    }


@callback
def async_add_per_location(
    hass: HomeAssistant, entry: Any, coordinator: VolvoCoordinator, domain: str,
    async_add_entities: Callable, build: Callable[[str], list[VolvoEntity]],
) -> None:
    """Add entities for each saved location, now and when one is saved later."""
    known: set[str] = set()

    @callback
    def _add() -> None:
        new = [location_id for location_id in locations_by_id(coordinator.data) if location_id not in known]
        if not new:
            return
        known.update(new)
        entities = [entity for location_id in new for entity in build(location_id)]
        if entities := async_gate_unsupported(hass, coordinator, domain, entities):
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(_add))
    _add()


class VolvoLocationEntity(VolvoEntity):
    """One setting of one saved charge location; unavailable once the location is deleted."""

    _attr_entity_category = EntityCategory.CONFIG
    requires_charging = True
    _setting: str  # as update_charge_location names it

    def __init__(self, coordinator: VolvoCoordinator, location_id: str) -> None:
        super().__init__(coordinator)
        self._location_id = location_id
        self._attr_unique_id = f"{DOMAIN}_{coordinator.client.vin}_charge_location_{location_id}_{self._setting}"
        alias = (self.location or {}).get("locationAlias") or "Charge location"
        self._attr_translation_placeholders = {"location": str(alias)}

    @property
    def location(self) -> dict[str, Any] | None:
        return locations_by_id(self.coordinator.data).get(self._location_id)

    @property
    def available(self) -> bool:
        return super().available and self.location is not None

    async def _send(self, value: Any) -> None:
        label = f"Update charge location ({self._setting})"
        await _send_location_change(
            self.coordinator, "update_charge_location", label, self._location_id, self._setting, value, what=label
        )
        await self.coordinator.async_request_refresh()
