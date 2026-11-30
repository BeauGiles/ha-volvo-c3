"""The Last command sensor: how Volvo answered each command sent from Home Assistant (commands.py, pure Python)."""

import asyncio
import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "volvo_commands", Path(__file__).parents[1] / "custom_components" / "volvo_au" / "commands.py"
)
commands = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(commands)


def _reply(status: int) -> dict:
    # request id, VIN, field 3 = status: the usual invocation reply
    return {"ok": True, "frames": [(b"\x0a\x02id\x12\x03VIN\x18" + bytes([status])).hex()]}


def test_outcome_from_the_reply():
    assert commands.command_outcome(_reply(2)) == ("sent", "")  # Volvo's usual answer to a command that worked
    assert commands.command_outcome(_reply(4)) == ("delivered", "")
    assert commands.command_outcome(_reply(6)) == ("success", "")
    assert commands.command_outcome({"ok": True}) == ("sent", "")
    assert commands.command_outcome(_reply(6), invocation=False) == ("sent", "")  # charging settings


def test_failures_carry_the_reason():
    assert commands.command_outcome({"ok": False, "error": "privacy mode is on"}) == ("failed", "privacy mode is on")
    assert commands.command_outcome({"ok": False, "grpc_message": "busy"}) == ("failed", "busy")
    assert commands.command_outcome({"ok": False, "http_status": 429}) == ("failed", "HTTP 429")
    assert commands.command_outcome({"ok": False}) == ("failed", "no answer")


def test_status_is_found_on_its_own_or_wrapped():
    inner = b"\x18\x06"
    assert commands.command_status([inner]) == 6
    assert commands.command_status([b"\x0a" + bytes([len(inner)]) + inner]) == 6
    assert commands.command_status([b""]) is None


class _Client:
    def __init__(self, answer):
        self.answer = answer
        self.last_command = None
        self.updates = 0
        self.on_command = lambda: setattr(self, "updates", self.updates + 1)

    def _record_command(self, what, res, invocation):
        result, message = commands.command_outcome(res, invocation)
        self.last_command = {"command": what, "result": result, "message": message}
        self.on_command()

    @commands._command("Unlock")
    async def unlock(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    @commands._command(lambda open: "Open windows" if open else "Close windows")
    async def window_control(self, open):
        return self.answer


def test_the_decorator_records_each_command():
    client = _Client({"ok": False, "error": "another command is still in progress"})
    asyncio.run(client.unlock())
    assert client.last_command == {"command": "Unlock", "result": "failed", "message": "another command is still in progress"}
    assert client.updates == 1
    client.answer = _reply(2)
    asyncio.run(client.window_control(open=False))
    assert client.last_command == {"command": "Close windows", "result": "sent", "message": ""}


def test_an_exception_is_recorded_and_raised():
    client = _Client(TimeoutError("no reply"))
    with pytest.raises(TimeoutError):
        asyncio.run(client.unlock())
    assert client.last_command["result"] == "failed" and "no reply" in client.last_command["message"]
