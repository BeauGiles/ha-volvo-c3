"""Start and Stop charging send {1 = ChronosRequest}, as the Volvo app does."""

import ast
import asyncio
import importlib.util
import struct
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("volvo_commands_charge", _ROOT / "commands.py")
commands = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(commands)

_NEEDED = ("charge_start", "charge_stop", "_charge_now", "_chronos_request_pb", "_tz_pb", "_tz_offset_minutes",
           "_pb_len_delim", "_grpc_frame")


def _client():
    # Only the methods under test, from volvo_api's source: the module itself needs httpx and cryptography.
    tree = ast.parse((_ROOT / "volvo_api.py").read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VolvoClient")
    cls.body = [n for n in cls.body if getattr(n, "name", None) in _NEEDED]
    cls.bases = []
    namespace = {"Any": Any, "struct": struct, "uuid": uuid, "_command": commands._command}
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    exec(compile(ast.fix_missing_locations(ast.Module([future, cls], [])), "volvo_api", "exec"), namespace)
    client = namespace["VolvoClient"]()
    client.vin = "YV1TESTVIN0000000"
    client.local_now = lambda: datetime(2027, 1, 2, tzinfo=timezone(timedelta(hours=11)))
    client._record_command = lambda *args: None
    return client


def _fields(buf):
    return {field: value for field, _, value in commands.proto_fields(buf)}


@pytest.mark.parametrize(
    ("method", "verb"), [("charge_start", "StartOverrideChargeTimer"), ("charge_stop", "StopOverrideChargeTimer")]
)
def test_charge_now_sends_a_chronos_request(method, verb):
    client = _client()
    sent = []

    async def post(path, body):
        sent.append((path, body))
        return {"ok": True}

    client._grpc_post = post
    asyncio.run(getattr(client, method)())

    ((path, body),) = sent
    assert path == f"/chronos.services.v1.ChargeNowService/{verb}"
    assert struct.unpack(">I", body[1:5])[0] == len(body) - 5
    outer = _fields(body[5:])
    assert list(outer) == [1]
    request = _fields(outer[1])
    uuid.UUID(request[1].decode())
    assert request[2] == client.vin.encode()
    assert request[3] == b"mapp"
    assert _fields(request[4]) == {1: 660}
