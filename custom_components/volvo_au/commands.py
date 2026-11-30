"""Recording a command's answer for the Last command sensor, and reading protobuf replies.

Pure Python (no Home Assistant or HTTP imports) so it can be tested on its own.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)


def proto_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    """Top-level (field, wire type, value) triples of a protobuf message; stops at anything malformed."""
    out: list[tuple[int, int, Any]] = []
    p = 0

    def varint() -> int:
        nonlocal p
        r = s = 0
        while True:
            b = buf[p]
            p += 1
            r |= (b & 0x7F) << s
            if not b & 0x80:
                return r
            s += 7

    try:
        while p < len(buf):
            tag = varint()
            fld, wt = tag >> 3, tag & 7
            if wt == 0:
                out.append((fld, wt, varint()))
            elif wt == 2:
                ln = varint()
                out.append((fld, wt, buf[p : p + ln]))
                p += ln
            elif wt == 1:
                out.append((fld, wt, buf[p : p + 8]))
                p += 8
            elif wt == 5:
                out.append((fld, wt, buf[p : p + 4]))
                p += 4
            else:
                break
    except IndexError:
        pass
    return out


# Invocation status (field 3 of the reply) -> the Last command sensor's result. Volvo answers within about a second and
# usually with 2, which the Polestar app calls "car offline" but which was seen on commands that worked (15 Nov 2026),
# so anything that isn't a refusal reads as sent.
_STATUS_RESULTS = {6: "success", 4: "delivered"}
LAST_COMMAND_RESULTS = ("success", "delivered", "sent", "failed")


def command_status(frames: list[bytes]) -> int | None:
    """The invocation status (field 3) in a command reply, on its own or wrapped in field 1; None when absent."""
    for frame in reversed(frames):
        fields = proto_fields(frame)
        for _, wt, val in fields:
            if wt == 2 and not any(f == 3 and w == 0 for f, w, _ in fields):
                inner = proto_fields(val)
                if any(f == 3 and w == 0 for f, w, _ in inner):
                    fields = inner
                    break
        status = next((v for f, w, v in fields if f == 3 and w == 0), None)
        if status is not None:
            return status
    return None


def command_outcome(res: dict[str, Any], invocation: bool = True) -> tuple[str, str]:
    """(result, reason) for a command's answer: success / delivered / sent / failed, and why it failed."""
    if not res.get("ok"):
        reason = res.get("error") or res.get("grpc_message") or (
            f"HTTP {res['http_status']}" if res.get("http_status") else "no answer"
        )
        return "failed", str(reason)
    if not invocation:
        return "sent", ""
    try:
        frames = [bytes.fromhex(f) for f in res.get("frames") or ()]
    except ValueError:
        frames = []
    return _STATUS_RESULTS.get(command_status(frames) or -1, "sent"), ""


def _command(name: str | Callable[..., str], invocation: bool = True):
    """Record a client command method's answer as the last command (see VolvoClient.last_command)."""

    def wrap(fn):
        @functools.wraps(fn)
        async def run(self, *args, **kwargs):
            what = name(*args, **kwargs) if callable(name) else name
            try:
                res = await fn(self, *args, **kwargs)
            except Exception as err:
                self._record_command(what, {"ok": False, "error": f"{type(err).__name__}: {err}"}, invocation)
                raise
            self._record_command(what, res, invocation)
            return res

        return run

    return wrap
