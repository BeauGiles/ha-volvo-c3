"""The diagnostics check for a live position says what came back without saying where the car is."""

import struct

from .ha_stubs import load_volvo


def _double(field, value):
    return bytes([field << 3 | 1]) + struct.pack("<d", value)


def _message(field, payload):
    return bytes([field << 3 | 2, len(payload)]) + payload


PARKED = {"latitude": -33.8688, "longitude": 151.2093}
REPLY = _message(2, _double(1, 151.2093) + _double(2, -33.8788))


def _describe(monkeypatch, frame):
    return load_volvo(monkeypatch).load("live_location").describe(frame, PARKED, 1000.0)


def test_answer_gives_distance_not_position(monkeypatch):
    out = _describe(monkeypatch, REPLY)
    assert out == {"answered": True, "reply_fields": [2], "has_position": True, "metres_from_parked": 1110}


def test_no_reply(monkeypatch):
    assert _describe(monkeypatch, None) == {"answered": False}


def test_reply_without_a_position(monkeypatch):
    assert _describe(monkeypatch, _message(1, b"TESTVIN123")) == {
        "answered": True, "reply_fields": [1], "has_position": False,
    }
