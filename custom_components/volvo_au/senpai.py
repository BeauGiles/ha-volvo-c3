"""Messages for "Send to car" (``senpai.SenpaiService/SendPoi``), as the Volvo Cars app sends them (issue #277).

Pure Python (no Home Assistant imports) so it can be tested on its own. Read from the app. On 2 Jan 2027 an XC40
2023 and a Polestar 2 2026 (both without the flag below) answered with no status (``unknown_error``); the Polestar's
reply echoed the id and VIN. No delivery has been seen yet.

SendPoi is a server stream on the location (``c3_lbs``) host from the C3 host lookup (see discovery.py).
Request: 1 = {1 id, 2 vin}, 2 = point of interest {1 latitude, 2 longitude, 3 name}.
Reply: 1 = id, 2 = vin, 3 = status, 4 = message, 5 = timestamp.

The app offers it only on cars whose record has ``supportsSendNavigationDestination``, and so does the
``send_destination`` action (car_actions.py).
"""

from __future__ import annotations

import math
import struct
from typing import Any

from .chronos import fields

PATH = "/senpai.SenpaiService/SendPoi"
# The car record flag the app shows "Send to car" for.
FLAG = "supportsSendNavigationDestination"

# A status left off the wire is 0. 3 isn't used by the app.
_STATUSES = {
    0: "unknown_error",
    1: "sent",
    2: "car_offline",
    4: "delivered",
    5: "delivery_timeout",
    6: "success",
    7: "response_timeout",
    8: "unknown_car_error",
}
# The app keeps waiting after these; every other status ends the send.
_PENDING = ("sent", "delivered")


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _text(field: int, value: str | bytes) -> bytes:
    data = value.encode("utf-8") if isinstance(value, str) else value
    return _varint(field << 3 | 2) + _varint(len(data)) + data


def _double(field: int, value: float) -> bytes:
    return _varint(field << 3 | 1) + struct.pack("<d", value)


def request(request_id: str, vin: str, latitude: float, longitude: float, name: str) -> bytes:
    """The SendPoiRequest message (without the gRPC frame). Raises ValueError for a position that isn't on Earth."""
    for what, value, limit in (("latitude", latitude, 90), ("longitude", longitude, 180)):
        if not (math.isfinite(value) and -limit <= value <= limit):
            raise ValueError(f"{what} must be between -{limit} and {limit}, not {value}")
    header = _text(1, request_id) + _text(2, vin)
    poi = _double(1, latitude) + _double(2, longitude) + _text(3, name)
    return _text(1, header) + _text(2, poi)


def reply(data: bytes) -> dict[str, Any]:
    """{"status": "success", "message": str or None, "timestamp": int or None} from one SendPoiResponse.

    A status this doesn't know is "unknown_<n>". Raises ValueError on a malformed message.
    """
    code, message, timestamp = 0, None, None
    for num, wire, value in fields(data):
        if num == 3 and wire == 0:
            code = value
        elif num == 4 and wire == 2:
            message = value.decode("utf-8", "replace") or None
        elif num == 5 and wire == 0:
            timestamp = value
    return {"status": _STATUSES.get(code, f"unknown_{code}"), "message": message, "timestamp": timestamp}


def finished(status: str) -> bool:
    """True once no further reply changes the outcome."""
    return status not in _PENDING
