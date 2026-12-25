"""Recording a command's answer for the Last command sensor, and reading protobuf replies.

Pure Python (no Home Assistant or HTTP imports) so it can be tested on its own.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Callable, Hashable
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
START_CLIMATE = "Start climate"  # the Last command name of a climate start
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


# A double tap, or an automation that fires twice, used to send the same command again while the first was still on
# its way, or just after it worked. Each extra command is one more call to Volvo's servers and one more request the car
# has to act on. A command is skipped while the same one is being sent, and for REPEAT_COOLDOWN_SECONDS after it worked
# unless another command was sent since. A failed command can be sent again at once.
REPEAT_COOLDOWN_SECONDS = 10.0
# How long after a command the car's reading may still be from before it: as long as the reads after a command go on.
OPPOSITE_COMMAND_SECONDS = 130.0


class CommandGuard:
    """Tracks the commands being sent and the ones that just worked, by key (the command and its values)."""

    def __init__(
        self, cooldown: float = REPEAT_COOLDOWN_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._cooldown = cooldown
        self._clock = clock
        self._in_flight: set[Hashable] = set()
        self._worked_at: dict[Hashable, float] = {}
        self._sent_at: dict[Hashable, float] = {}  # by command name, whatever its values and however it went

    def skip_reason(self, key: Hashable) -> str | None:
        """Why the command with ``key`` shouldn't be sent now, or None to send it."""
        if key in self._in_flight:
            return "the same command is still being sent"
        at = self._worked_at.get(key)
        if at is not None:
            ago = self._clock() - at
            if ago < self._cooldown:
                return f"the same command worked {ago:.0f} s ago"
            del self._worked_at[key]
        return None

    def start(self, key: Hashable) -> None:
        # Another command in between (stop after start, say) means a repeat is meant, not a double tap.
        self._worked_at = {k: at for k, at in self._worked_at.items() if k == key}
        self._in_flight.add(key)
        self._sent_at[key[0] if isinstance(key, tuple) else key] = self._clock()

    def undone_by(self, command: Hashable, *opposites: Hashable) -> bool:
        """Whether one of ``opposites`` was sent lately, after ``command`` was last sent. The car may not have reported
        it yet, so a reading that says it is already in the state ``command`` asks for can't be trusted."""
        last = max((self._sent_at[o] for o in opposites if o in self._sent_at), default=None)
        if last is None or self._clock() - last >= OPPOSITE_COMMAND_SECONDS:
            return False
        own = self._sent_at.get(command)
        return own is None or own <= last

    def sent_lately(self, command: Hashable) -> bool:
        """Whether ``command`` was sent so recently that the car's reading may still be from before it."""
        at = self._sent_at.get(command)
        return at is not None and self._clock() - at < OPPOSITE_COMMAND_SECONDS

    def finish(self, key: Hashable, worked: bool) -> None:
        self._in_flight.discard(key)
        if worked:
            self._worked_at[key] = self._clock()
        else:
            self._worked_at.pop(key, None)


def command_guard(client: Any) -> CommandGuard:
    """The client's guard against sending the same command twice in quick succession."""
    guard = client.__dict__.get("_command_guard")
    if guard is None:
        guard = client._command_guard = CommandGuard()
    return guard


def _command(name: str | Callable[..., str], invocation: bool = True):
    """Record a client command method's answer as the last command (see VolvoClient.last_command).

    The same command with the same values is not sent while it is being sent or just after it worked: the call then
    answers ``{"ok": True, "skipped": True, "reason": ...}`` without recording a last command. ``repeat_ok=True`` sends
    it anyway (the climate stop sent again after an early stop).
    """

    def wrap(fn):
        @functools.wraps(fn)
        async def run(self, *args, repeat_ok: bool = False, **kwargs):
            what = name(*args, **kwargs) if callable(name) else name
            guard = command_guard(self)
            key = (fn.__name__, repr(args), repr(sorted(kwargs.items())))
            reason = None if repeat_ok else guard.skip_reason(key)
            if reason is not None:
                _LOGGER.info("%s not sent: %s", what, reason)
                return {"ok": True, "skipped": True, "reason": reason}
            guard.start(key)
            worked = False
            try:
                res = await fn(self, *args, **kwargs)
            except Exception as err:
                self._record_command(what, {"ok": False, "error": f"{type(err).__name__}: {err}"}, invocation)
                raise
            else:
                worked = isinstance(res, dict) and command_outcome(res, invocation)[0] != "failed"
            finally:
                guard.finish(key, worked)
            self._record_command(what, res, invocation)
            return res

        return run

    return wrap


def undone_by(client: Any, command: str, *opposites: str) -> bool:
    """Whether an opposite command (client method names) was sent lately, after ``command`` was (see CommandGuard)."""
    return command_guard(client).undone_by(command, *opposites)


def skip_in_state(what: str, state: str) -> None:
    """Log a command not sent because the car already reports the state it asks for."""
    _LOGGER.info("%s not sent: the car is already %s", what, state)


def skipped(res: Any) -> bool:
    """The command answer says nothing was sent (see _command)."""
    return isinstance(res, dict) and bool(res.get("skipped"))
