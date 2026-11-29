"""The car's own pictures from Volvo's image service (GetImageUrlCollections), for the Car images sensor.

Pure Python (no Home Assistant imports) so it can be tested on its own.

One request returns every picture of the car as built (paint, wheels, trim): studio and location photos
(``exterior-studio-side-left``, ``interior-studio-driver``, ...) and the app's top-view layers
(``top-view-component-lfdo`` = left front door open, ``...-chargingcable-charging``, ...). The links point at Volvo's
image server and are built from the car's model and option codes, not signed. The reply has no field names
(ImageDataResponse): 1 sync id, 2 refresh time {1 seconds}, 3 repeated {1 name, 2 link or links}, 4 colours.
"""

from __future__ import annotations

import re
from typing import Any

# Names some Lovelace cards look for, pointing at the matching picture.
ALIASES = {
    "exterior_back": "exterior_studio_rear",
    "exterior_front": "exterior_studio_front",
    "exterior_side_left": "exterior_studio_side_left",
    "exterior_side_right": "exterior_studio_side_right",
}

# The picture shown as the sensor's own picture, the first one the car has.
PICTURE_PREFERENCE = (
    "exterior_studio_three_quarters_front_left",
    "exterior_studio_side_left",
    "exterior_studio_front",
)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _links(value: Any) -> str | list[str] | None:
    if isinstance(value, str) and value.startswith("https://"):
        return value
    if isinstance(value, list):
        links = [item for item in value if isinstance(item, str) and item.startswith("https://")]
        return links or None
    return None


def parse(reply: Any) -> dict[str, Any] | None:
    """{"images": {name: link or [links]}, "refresh_at": epoch seconds or None, "paint_colour": "#RRGGBB" or None}.

    ``None`` when the reply has no pictures. Names are snake_case (``exterior_studio_side_left``).
    """
    if not isinstance(reply, dict):
        return None
    entries = reply.get("unknown_3")
    if isinstance(entries, dict):
        entries = [entries]  # a single picture is not a list
    images: dict[str, Any] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("unknown_1"), str):
            continue
        links = _links(entry.get("unknown_2"))
        if links:
            images[_key(entry["unknown_1"])] = links
    if not images:
        return None
    refresh = reply.get("unknown_2")
    seconds = refresh.get("unknown_1") if isinstance(refresh, dict) else None
    colours = reply.get("unknown_4")
    paint = colours.get("unknown_1") if isinstance(colours, dict) else None
    return {
        "images": dict(sorted(images.items())),
        "refresh_at": seconds if isinstance(seconds, int) and seconds > 0 else None,
        "paint_colour": paint if isinstance(paint, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", paint) else None,
    }


def picture(parsed: dict[str, Any] | None) -> str | None:
    images = (parsed or {}).get("images") or {}
    for name in PICTURE_PREFERENCE:
        if isinstance(images.get(name), str):
            return images[name]
    return None


def attributes(parsed: dict[str, Any] | None) -> dict[str, Any]:
    """Every picture by name, the card aliases, the paint colour."""
    if not parsed:
        return {}
    images = parsed.get("images") or {}
    attrs: dict[str, Any] = dict(images)
    for alias, name in ALIASES.items():
        if name in images and alias not in attrs:
            attrs[alias] = images[name]
    if parsed.get("paint_colour"):
        attrs["paint_colour"] = parsed["paint_colour"]
    return attrs
