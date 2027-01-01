"""The client's send_destination: which replies count as sent, and which host it goes to.

Run from source, as test_read_timeouts.py does: the module itself needs aiohttp and httpx.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import sys
import types
import uuid
from pathlib import Path
from typing import Any

import pytest

_DIR = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_PACKAGE = types.ModuleType("volvo_send")
_PACKAGE.__path__ = [str(_DIR)]
sys.modules[_PACKAGE.__name__] = _PACKAGE
_SPEC = importlib.util.spec_from_file_location("volvo_send.senpai", _DIR / "senpai.py")
senpai = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(senpai)

_CLASS = next(
    n for n in ast.parse((_DIR / "volvo_api.py").read_text()).body
    if isinstance(n, ast.ClassDef) and n.name == "VolvoClient"
)
_METHODS = [
    n for n in _CLASS.body
    if isinstance(n, ast.AsyncFunctionDef) and n.name in ("send_destination", "_location_base")
]
for _method in _METHODS:
    _method.decorator_list = []


class _HTTPError(Exception):
    pass


class _Timeout(_HTTPError):
    pass


def _client(statuses: list[int], *, ends: Exception | None = None, lbs: dict | None = None) -> Any:
    namespace: dict[str, Any] = {
        "asyncio": asyncio, "uuid": uuid, "senpai": senpai, "Any": Any, "SEND_DESTINATION_TIMEOUT_S": 5,
        "httpx": types.SimpleNamespace(HTTPError=_HTTPError, TimeoutException=_Timeout),
    }
    module = ast.Module(body=[ast.ImportFrom("__future__", [ast.alias("annotations")], 0), *_METHODS], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), "volvo_api", "exec"), namespace)
    urls: list[str] = []

    async def read_replies(url, headers, body, seen):
        urls.append(url)
        for status in statuses:
            frame = bytes((0x18, status))
            seen.append((senpai.reply(frame), frame))
        if ends:
            raise ends

    async def auth_headers():
        return {}

    async def base():
        return "https://c3.volvocars.com"

    client = types.SimpleNamespace(
        vin="VIN1", c3_discovery={"c3_lbs": lbs}, urls=urls, _auth_headers=auth_headers, _base=base,
        _count=lambda path: None, _grpc_frame=lambda body: body, _read_send_replies=read_replies,
    )
    for method in _METHODS:
        setattr(client, method.name, types.MethodType(namespace[method.name], client))
    return client


def _send(client: Any) -> dict[str, Any]:
    return asyncio.run(client.send_destination(-33.8, 151.2, "x"))


@pytest.mark.parametrize(
    ("statuses", "ok", "status"),
    [([1, 4, 6], True, "success"), ([1, 4], True, "delivered"), ([1, 2], False, "car_offline"),
     ([0], False, "unknown_error")],
)
def test_the_last_status_decides(statuses, ok, status):
    result = _send(_client(statuses))
    assert (result["ok"], result["status"]) == (ok, status)


def test_a_quiet_stream_after_sent_counts_as_sent():
    assert _send(_client([1], ends=_Timeout()))["ok"] is True


def test_no_reply_at_all_is_a_failure():
    result = _send(_client([], ends=_Timeout()))
    assert result["ok"] is False and "no final answer" in result["error"]


@pytest.mark.parametrize(
    ("lbs", "host"),
    [({"grpcHost": "lbs.volvocars.com", "grpcPort": 8443}, "https://lbs.volvocars.com:8443"),
     (None, "https://c3.volvocars.com"),
     ({"grpcHost": "volvocars.com.example"}, "https://c3.volvocars.com")],
)
def test_only_a_volvo_location_host_is_used(lbs, host):
    client = _client([6], lbs=lbs)
    _send(client)
    assert client.urls == [host + senpai.PATH]
