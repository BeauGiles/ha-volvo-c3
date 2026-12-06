"""The C3 host lookup (discovery.py and the client): which host is used, and what diagnostics show (issue #172)."""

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


def _result(url):
    return discovery.summary({"c3": {"url": url}}, KR)


def test_base_url_takes_a_volvo_cars_host():
    assert discovery.base_url(_result(KR + "/")) == KR
    assert discovery.base_url(_result("https://cepmobtoken.eu.prod.c3.volvocars.com")) == (
        "https://cepmobtoken.eu.prod.c3.volvocars.com"
    )


def test_base_url_falls_back_on_anything_else():
    assert discovery.base_url({"ok": False, "http_status": 401}) is None
    assert discovery.base_url(discovery.summary({"something": 1}, KR)) is None
    assert discovery.base_url(_result("http://cepmobtoken.kr.prod.c3.volvocars.com")) is None  # not https
    assert discovery.base_url(_result("https://example.com")) is None  # not Volvo Cars
    assert discovery.base_url(_result("https://volvocars.com.example.com")) is None
    assert discovery.base_url(_result(KR + "/some/path")) is None


def _lookup_client(status, reply, raise_error=False):
    """A stand-in client with volvo_api's own _base and look_up_c3_host, and a fake session."""
    import asyncio
    from types import SimpleNamespace

    from .test_entities import _client_methods

    client = _client_methods(["_base", "look_up_c3_host"], lambda: None)
    calls = []

    class _Response:
        async def __aenter__(self):
            if raise_error:
                raise OSError("no route")
            return self

        async def __aexit__(self, *exc):
            return False

        async def json(self, content_type=None):
            return reply

        async def text(self):
            return "nope"

    response = _Response()
    response.status = status

    def get(url, headers=None, timeout=None):
        calls.append(url)
        return response

    async def auth_headers():
        return {"Authorization": "Bearer t"}

    client._auth_headers = auth_headers
    client._count = lambda path: None
    client._session = SimpleNamespace(get=get)
    client.api_base = KR
    client.c3_discovery = None
    client._host_lock = asyncio.Lock()
    client._base.__func__.__globals__.update(
        discovery=discovery, API_BASE=KR,
        aiohttp=SimpleNamespace(ClientTimeout=lambda **k: None),
        _LOGGER=SimpleNamespace(debug=lambda *a, **k: None, info=lambda *a, **k: None),
    )
    return client, calls


def test_the_client_uses_the_looked_up_host_and_asks_once():
    import asyncio

    eu = "https://cepmobtoken.eu.prod.c3.volvocars.com"
    client, calls = _lookup_client(200, {"c3": {"url": eu}})

    async def twice():
        return await client._base(), await client._base()

    assert asyncio.run(twice()) == (eu, eu)
    assert calls == [discovery.URL]
    assert client.c3_discovery["using"] == eu and client.c3_discovery["matches_in_use"] is False


def test_the_client_keeps_the_built_in_host_when_the_lookup_fails():
    import asyncio

    for client, calls in (_lookup_client(401, None), _lookup_client(200, None, raise_error=True)):
        assert asyncio.run(client._base()) == KR
        assert client.c3_discovery["ok"] is False and client.c3_discovery["using"] == KR
