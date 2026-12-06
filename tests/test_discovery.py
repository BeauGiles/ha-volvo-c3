"""The C3 host lookup probe (discovery.py, pure Python): what diagnostics show (issue #172)."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "volvo_discovery", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "discovery.py"
)
discovery = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(discovery)

KR = "https://cepmobtoken.kr.prod.c3.volvocars.com"


def test_a_reply_for_the_host_in_use():
    reply = {
        "c3": {"url": KR + "/", "grpcHost": "cepmobtoken.kr.prod.c3.volvocars.com", "grpcPort": 443,
               "grpcKeepAliveTime": 30},
        "c3Lbs": {"grpcHost": "lbs.example", "grpcPort": 443},
        "other": {},
    }
    result = discovery.summary(reply, KR)
    assert result["ok"] is True
    assert result["c3"]["grpcHost"] == "cepmobtoken.kr.prod.c3.volvocars.com"
    assert result["c3_lbs"] == {"grpcHost": "lbs.example", "grpcPort": 443}
    assert result["other_keys"] == ["other"]
    assert result["matches_in_use"] is True


def test_a_reply_for_another_host():
    result = discovery.summary({"c3": {"url": "https://cepmobtoken.eu.prod.c3.volvocars.com"}}, KR)
    assert result["ok"] is True and result["matches_in_use"] is False


def test_a_reply_without_c3():
    result = discovery.summary({"something": 1}, KR)
    assert result["ok"] is False and result["c3"] is None and result["matches_in_use"] is None
    assert discovery.summary([], KR) == {"ok": False, "error": "unexpected reply", "reply_type": "list"}
