"""Requests to Volvo that get no answer: each read has its own time limit, and one stuck sign-in is waited for once."""

from __future__ import annotations

import ast
import asyncio
import time
from pathlib import Path

SOURCE = (Path(__file__).parents[1] / "custom_components/volvo_au/volvo_api.py").read_text()


def _session_calls() -> list[ast.Call]:
    return [
        node for node in ast.walk(ast.parse(SOURCE))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "post")
        and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "_session"
    ]


def test_every_request_has_a_time_limit():
    calls = _session_calls()
    assert len(calls) >= 6 and "READ_TIMEOUT = aiohttp.ClientTimeout(total=30)" in SOURCE
    assert [c.lineno for c in calls if not any(k.arg == "timeout" for k in c.keywords)] == []


class _Client:
    """VolvoClient's access token handling, run from source (the module itself needs aiohttp)."""

    def __init__(self, answers):
        self._access_token, self._valid = None, False
        self._refresh_lock, self._refresh_timed_out_at = asyncio.Lock(), float("-inf")
        self.answers, self.refreshes = answers, 0

    def _token_valid(self):
        return self._valid

    async def _refresh(self):
        self.refreshes += 1
        await asyncio.sleep(0.01)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        self._access_token, self._valid = answer, True


_CLASS = next(n for n in ast.parse(SOURCE).body if isinstance(n, ast.ClassDef) and n.name == "VolvoClient")
_METHOD = next(n for n in _CLASS.body if getattr(n, "name", "") == "_ensure_access_token")
_NAMESPACE: dict = {"time": time}
exec(compile(ast.Module([_METHOD], []), "volvo_api.py", "exec"), _NAMESPACE)  # noqa: S102
_Client._ensure_access_token = _NAMESPACE["_ensure_access_token"]


def test_reads_waiting_on_a_sign_in_that_times_out_share_it():
    async def run():
        client = _Client([TimeoutError(), "token"])
        results = await asyncio.gather(*(client._ensure_access_token() for _ in range(20)), return_exceptions=True)
        assert client.refreshes == 1 and all(isinstance(r, TimeoutError) for r in results)
        await asyncio.sleep(0.01)
        assert await client._ensure_access_token() == "token"  # the next poll tries again

    asyncio.run(run())


def test_another_failure_is_still_retried_by_the_next_read():
    async def run():
        client = _Client([OSError("reset"), "token"])
        results = await asyncio.gather(*(client._ensure_access_token() for _ in range(3)), return_exceptions=True)
        assert client.refreshes == 2 and results[1:] == ["token", "token"]

    asyncio.run(run())
