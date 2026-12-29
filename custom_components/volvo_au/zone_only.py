"""Zone only location: say which zone the car is in, never where it is.

No Home Assistant imports, so it can be tested alone.
"""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt
from typing import Any

CONF_ZONE_ONLY = "zone_only"  # options: report the zone only (default off)
# options: look street addresses up in OpenStreetMap. New entries are saved with it off; an entry from before the
# option has no value and keeps the lookup it had, so a missing value means on.
CONF_ADDRESS_LOOKUP = "address_lookup"
AWAY = "Away"  # the address sensor's value outside every zone

_POSITION_KEYS = frozenset({"latitude", "longitude"})


def without_position(value: Any) -> Any:
    """``value`` with every latitude and longitude taken out, however deeply nested."""
    if isinstance(value, dict):
        return {k: without_position(v) for k, v in value.items() if k not in _POSITION_KEYS}
    if isinstance(value, (list, tuple)):
        return [without_position(v) for v in value]
    return value


def zones_containing(hass: Any, lat: float, lon: float) -> list[str]:
    """Entity IDs of the zones the position is inside, for a tracker's ``in_zones``."""
    found = []
    for state in hass.states.async_all("zone"):
        attrs = state.attributes
        try:
            dlat = radians(float(attrs["latitude"]) - lat)
            dlon = radians(float(attrs["longitude"]) - lon)
            a = sin(dlat / 2) ** 2 + cos(radians(lat)) * cos(radians(float(attrs["latitude"]))) * sin(dlon / 2) ** 2
            if 2 * 6371000.0 * asin(sqrt(a)) <= float(attrs["radius"]):
                found.append(state.entity_id)
        except (KeyError, TypeError, ValueError):
            continue
    return found
