"""The "Send to car" messages (senpai.py, issue #277)."""

import importlib.util
import struct
import sys
import types
from pathlib import Path

import pytest

_DIR = Path(__file__).parents[1] / "custom_components" / "volvo_au"
# A bare package, so senpai's relative import of chronos works without loading Home Assistant.
_PACKAGE = types.ModuleType("volvo_senpai")
_PACKAGE.__path__ = [str(_DIR)]
sys.modules[_PACKAGE.__name__] = _PACKAGE
_SPEC = importlib.util.spec_from_file_location("volvo_senpai.senpai", _DIR / "senpai.py")
senpai = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(senpai)


def test_request_bytes():
    expected = (
        b"\x0a\x07" + b"\x0a\x01i\x12\x02VN"
        + b"\x12\x18" + b"\x09" + struct.pack("<d", -33.5) + b"\x11" + struct.pack("<d", 151.25) + b"\x1a\x04Cafe"
    )
    assert senpai.request("i", "VN", -33.5, 151.25, "Cafe") == expected


def test_a_long_name_outside_ascii():
    name = "é" * 100
    body = senpai.request("i", "VN", 0.0, 0.0, name)
    assert name.encode("utf-8") in body


@pytest.mark.parametrize(("lat", "lon"), [(91, 0), (-91, 0), (0, 181), (float("nan"), 0), (0, float("inf"))])
def test_a_position_off_the_earth(lat, lon):
    with pytest.raises(ValueError):
        senpai.request("i", "VN", lat, lon, "x")


def test_a_reply():
    data = b"\x0a\x01i\x12\x02VN\x18\x06\x22\x02ok\x28\x05"
    assert senpai.reply(data) == {"status": "success", "message": "ok", "timestamp": 5}


def test_a_reply_without_a_status_is_an_unknown_error():
    assert senpai.reply(b"\x0a\x01i")["status"] == "unknown_error"


def test_a_status_not_seen_before():
    assert senpai.reply(b"\x18\x09")["status"] == "unknown_9"


def test_which_statuses_end_the_send():
    assert not senpai.finished("sent") and not senpai.finished("delivered")
    assert senpai.finished("success") and senpai.finished("car_offline") and senpai.finished("unknown_9")
