"""The email, password and one-time code sign-in (signin.py), against a scripted Volvo."""

import asyncio
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "volvo_au"
AUTH = "https://auth.volvocars.com/realms/volvocars"
START = "https://volvoid.eu.volvocars.com/as/authorization.oauth2?client_id=x&state=S"
CALLBACK = "volvooncall://auth/callback?code=THECODE&state=S"


@pytest.fixture
def signin(monkeypatch):
    package = types.ModuleType("_volvo_signin")
    package.__path__ = [str(COMPONENT)]
    monkeypatch.setitem(sys.modules, "_volvo_signin", package)
    monkeypatch.delitem(sys.modules, "_volvo_signin.const", raising=False)
    spec = importlib.util.spec_from_file_location("_volvo_signin.signin", COMPONENT / "signin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Response:
    def __init__(self, status=200, location=None, body=""):
        self.status, self.body = status, body
        self.headers = {"Location": location} if location else {}

    async def text(self):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None


class Session:
    """Answers requests in order and records them."""

    def __init__(self, *responses):
        self.responses, self.sent = list(responses), []

    def request(self, method, url, *, data, headers, allow_redirects):
        assert allow_redirects is False
        self.sent.append((method, url, data))
        return self.responses.pop(0)


def page(page_id, action=f"{AUTH}/act?a=1&b=2", status=200):
    escaped = json.dumps(action).replace("/", "\\/").replace("&", "&amp;")
    return Response(status, body=f'<script>kcContext = {{"url": {{"loginAction": {escaped}}}, "pageId": "{page_id}"}}</script>')


def go(status, location):
    return Response(status, location)


def password(signin, *responses):
    session = Session(*responses)
    flow = signin.VolvoSignIn(session, START, "S")
    return flow, session, lambda: asyncio.run(flow.async_submit_password("me@example.com", "pw"))


def test_password_then_code(signin):
    flow, session, submit = password(
        signin,
        go(302, f"{AUTH}/auth"),
        page("login"),
        go(302, "/realms/volvocars/next"),
        page("login-otp-email", f"{AUTH}/otp"),
        go(302, "http://volvoid.eu.volvocars.com/as/abc/resume/as/authorization.ping"),
        go(302, CALLBACK),
    )
    assert submit() is None
    assert asyncio.run(flow.async_submit_otp("123456")) == "THECODE"
    assert [(m, u) for m, u, _ in session.sent] == [
        ("GET", START),
        ("GET", f"{AUTH}/auth"),
        ("POST", f"{AUTH}/act?a=1&b=2"),
        ("GET", f"{AUTH}/next"),
        ("POST", f"{AUTH}/otp"),
        # Volvo's plain http redirect is asked for over https.
        ("GET", "https://volvoid.eu.volvocars.com/as/abc/resume/as/authorization.ping"),
    ]
    # The password and the code each go out once.
    assert [d for _, _, d in session.sent if d and "password" in d][0]["password"] == "pw"
    assert sum(d is not None for _, _, d in session.sent) == 2


def test_region_page_is_answered_before_the_login(signin):
    _, session, submit = password(
        signin,
        go(302, f"{AUTH}/auth"),
        page("region-select", f"{AUTH}/region?a=1&b=2"),
        page("login", f"{AUTH}/login"),
        page("login-otp-email"),
    )
    assert submit() is None
    assert session.sent[2] == ("POST", f"{AUTH}/region?a=1&b=2", {"region": "local"})
    assert session.sent[3][:2] == ("POST", f"{AUTH}/login")
    assert session.sent[3][2]["password"] == "pw"


def test_region_page_can_redirect_to_the_login(signin):
    _, session, submit = password(
        signin, page("region-select"), go(302, f"{AUTH}/login"), page("login"), page("login-otp-email")
    )
    assert submit() is None
    assert session.sent[2] == ("GET", f"{AUTH}/login", None)


def test_no_code_wanted(signin):
    _, _, submit = password(signin, page("login"), go(302, CALLBACK))
    assert submit() == "THECODE"


def test_wrong_code_can_be_retried(signin):
    flow, session, submit = password(
        signin,
        page("login"),
        page("login-otp-email", f"{AUTH}/otp1"),
        page("login-otp-email", f"{AUTH}/otp2", status=400),
        go(302, CALLBACK),
    )
    submit()
    with pytest.raises(signin.SignInError) as err:
        asyncio.run(flow.async_submit_otp("000000"))
    assert err.value.key == "invalid_otp"
    assert asyncio.run(flow.async_submit_otp("123456")) == "THECODE"
    assert session.sent[-1][1] == f"{AUTH}/otp2"


@pytest.mark.parametrize("page_id", ["login", "login-page-expired", "error"])
def test_expired_code(signin, page_id):
    flow, _, submit = password(signin, page("login"), page("login-otp-email"), page(page_id))
    submit()
    with pytest.raises(signin.SignInError) as err:
        asyncio.run(flow.async_submit_otp("123456"))
    assert err.value.key == "signin_expired"


@pytest.mark.parametrize(
    ("key", "responses"),
    [
        ("invalid_auth", [page("login"), page("login")]),
        ("signin_blocked", [Response(403, body="Access Denied")]),
        ("signin_blocked", [page("login"), Response(429)]),
        ("signin_unexpected", [Response(200, body="<html>new page</html>")]),
        ("signin_unexpected", [page("login"), page("terms")]),
        ("signin_unexpected", [page("region-select"), page("region-select")]),
        ("signin_unexpected", [page("region-select", "https://evil.example/act")]),
        ("signin_unexpected", [page("login"), go(302, None)]),
        ("signin_unexpected", [go(302, f"{AUTH}/loop")] * 20),
        ("oauth_error", [page("login"), go(302, "volvooncall://auth/callback?error=access_denied&state=S")]),
        ("oauth_error", [page("login"), go(302, "volvooncall://auth/callback?code=X&state=OTHER")]),
        ("oauth_error", [page("login"), go(302, "volvooncall://auth/callback?state=S")]),
    ],
)
def test_failures(signin, key, responses):
    _, _, submit = password(signin, *responses)
    with pytest.raises(signin.SignInError) as err:
        submit()
    assert err.value.key == key


@pytest.mark.parametrize(
    "action",
    [
        "https://evil.example/act",
        "https://volvocars.com.evil.example/act",
        "https://notvolvocars.com/act",
        "https://auth.volvocars.com@evil.example/act",
        "http://auth.volvocars.com:8080/act",
        "ftp://auth.volvocars.com/act",
    ],
)
def test_password_is_only_sent_to_volvo_over_https(signin, action):
    _, session, submit = password(signin, page("login", action))
    with pytest.raises(signin.SignInError):
        submit()
    assert all(method == "GET" for method, _, _ in session.sent)


@pytest.mark.parametrize("status", [307, 308])
def test_password_is_not_sent_again_on_a_redirect(signin, status):
    _, session, submit = password(signin, page("login"), go(status, f"{AUTH}/elsewhere"))
    with pytest.raises(signin.SignInError):
        submit()
    assert len(session.sent) == 2


def test_password_and_code_are_not_logged(signin, caplog):
    caplog.set_level("DEBUG")
    flow, _, submit = password(signin, page("login"), page("login-otp-email"), go(302, CALLBACK))
    submit()
    asyncio.run(flow.async_submit_otp("123456"))
    for secret in ("me@example.com", "pw'", "123456", "THECODE"):
        assert secret not in caplog.text


def test_every_error_has_a_message():
    errors = json.loads((COMPONENT / "strings.json").read_text())["config"]["error"]
    import re

    used = re.findall(r'SignInError\(\s*"(\w+)"', (COMPONENT / "signin.py").read_text())
    assert used and set(used) <= set(errors)
