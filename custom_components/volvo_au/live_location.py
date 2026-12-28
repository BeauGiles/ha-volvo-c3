"""The diagnostics check for a live position: whether the car answers, never where it is.

No Home Assistant or network imports, so it can be tested alone.
"""

from __future__ import annotations

import struct
from math import asin, cos, radians, sin, sqrt
from typing import Any


def _pb_walk(data: bytes) -> dict[int, Any]:
    """A protobuf message as {field number: value}: int for varints, float for doubles, bytes for the rest."""
    def _varint(p: int) -> tuple[int, int]:
        r = s = 0
        while True:
            b = data[p]
            p += 1
            r |= (b & 0x7F) << s
            if not b & 0x80:
                return r, p
            s += 7

    out: dict[int, Any] = {}
    p = 0
    try:
        while p < len(data):
            tag, p = _varint(p)
            field, wire = tag >> 3, tag & 7
            if wire == 0:
                out[field], p = _varint(p)
            elif wire == 1:
                out[field] = struct.unpack("<d", data[p : p + 8])[0]
                p += 8
            elif wire == 2:
                length, p = _varint(p)
                out[field] = data[p : p + length]
                p += length
            elif wire == 5:
                out[field] = data[p : p + 4]
                p += 4
            else:
                break
    except (IndexError, struct.error):
        pass
    return out


def _parse(frame: bytes) -> tuple[float, float, int | None] | None:
    """(latitude, longitude, seconds since the epoch) from a GetLastKnownLocation reply, in the shapes Polestar
    C3 reads: a position message in field 5 or 2, or longitude, latitude and seconds in fields 2, 3 and 4."""
    raw = _pb_walk(frame)
    for field in (5, 2):
        if isinstance(raw.get(field), bytes):
            position = _pb_walk(raw[field])
            lon, lat, stamp = position.get(1), position.get(2), position.get(3)
            if isinstance(stamp, bytes):
                stamp = _pb_walk(stamp).get(1)
            break
    else:
        lon, lat, stamp = raw.get(2), raw.get(3), raw.get(4)
    if not isinstance(lat, float) or not isinstance(lon, float):
        return None
    return lat, lon, stamp if isinstance(stamp, int) else None


def _metres_apart(a: tuple[float, float], b: tuple[float, float]) -> float:
    (lat1, lon1), (lat2, lon2) = (tuple(map(radians, a)), tuple(map(radians, b)))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000.0 * asin(sqrt(h))


def describe(frame: bytes | None, parked: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """What a GetLastKnownLocation reply held, with the distance from the parked spot in place of the position."""
    if not frame:
        return {"answered": False}
    out: dict[str, Any] = {"answered": True, "reply_fields": sorted(_pb_walk(frame))}
    position = _parse(frame)
    out["has_position"] = position is not None
    if position is None:
        return out
    lat, lon, stamp = position
    if stamp:
        out["reading_age_s"] = round(now - stamp)
    if parked and parked.get("latitude") is not None and parked.get("longitude") is not None:
        metres = _metres_apart((lat, lon), (parked["latitude"], parked["longitude"]))
        out["metres_from_parked"] = round(metres, -1)
    return out
