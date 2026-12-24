# Parts of this file are adapted from volvo2mqtt (https://github.com/Dielee/volvo2mqtt), under this licence:
#
# MIT License
#
# Copyright (c) 2023 Linus Dietz
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Sign in to Volvo ID with an email, password and emailed code, without a browser.

Follows the same pages a browser would: the authorize URL forwards to a Keycloak page that asks for the region
of the Volvo ID (since December 2026), then the login page, which takes the password, then the one-time code,
and redirects back to the app's callback URL with the OAuth code.

The password and code are only sent to https://*.volvocars.com and are never stored or logged. If Volvo shows
a page this doesn't know (or blocks the request), it gives up, and the browser sign-in can be used instead.

Adapted from volvo2mqtt (https://github.com/Dielee/volvo2mqtt); its licence is above.
"""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

from .const import REDIRECT_URI, USER_AGENT

_LOGGER = logging.getLogger(__name__)

_HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
_MAX_REDIRECTS = 15
# The "All other countries" button on the region page. "federated" is the Americas.
_REGION = "local"


class SignInError(Exception):
    """Sign-in failed. ``key`` is the config flow's error key."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


def _context_string(page: str, name: str) -> str | None:
    """Read a string from the page's Keycloak context (``"name": "value"``)."""
    match = re.search(r'"' + re.escape(name) + r'"\s*:\s*"((?:\\.|[^"\\])*)"', page)
    if not match:
        return None
    try:
        return html.unescape(json.loads(f'"{match.group(1)}"'))
    except ValueError:
        return None


def _is_callback(url: str) -> bool:
    got, want = urlparse(url), urlparse(REDIRECT_URI)
    return (got.scheme, got.netloc, got.path) == (want.scheme, want.netloc, want.path)


def _safe_url(url: str) -> str:
    """Return the URL if it is Volvo's and https, or raise.

    Volvo redirects to plain http:// at one point. That one is asked for over https instead.
    """
    try:
        parsed = urlparse(url)
        host, port = (parsed.hostname or "").lower(), parsed.port
    except ValueError as err:
        raise SignInError("signin_unexpected", "unreadable URL in Volvo's sign-in") from err
    if host != "volvocars.com" and not host.endswith(".volvocars.com"):
        raise SignInError("signin_unexpected", f"sign-in led outside Volvo, to {parsed.scheme}://{host}")
    if parsed.scheme == "http" and port in (None, 80):
        return parsed._replace(scheme="https", netloc=host).geturl()
    if parsed.scheme != "https":
        raise SignInError("signin_unexpected", f"unexpected {parsed.scheme} URL in Volvo's sign-in")
    return url


class VolvoSignIn:
    """One sign-in attempt. ``session`` must keep its own cookies."""

    def __init__(self, session: Any, authorize_url: str, state: str) -> None:
        self._session = session
        self._authorize_url = authorize_url
        self._state = state
        self._otp_action: str | None = None

    async def async_submit_password(self, email: str, password: str) -> str | None:
        """Send the email and password.

        Returns the OAuth code if that was enough, or None when Volvo wants the emailed code.
        """
        page = await self._request("GET", self._authorize_url)
        if page.get("code"):
            return page["code"]
        if page["id"] == "region-select" and page["action"]:
            page = await self._request("POST", page["action"], {"region": _REGION})
            if page.get("code"):
                return page["code"]
        if page["id"] != "login" or not page["action"]:
            raise SignInError("signin_unexpected", f"expected the login page, got {page['id']!r}")
        page = await self._request(
            "POST",
            page["action"],
            {"username": email, "password": password, "rememberMe": "on", "credentialId": "", "login": "Sign in"},
        )
        if page.get("code"):
            return page["code"]
        if page["id"] == "login":
            raise SignInError("invalid_auth", "Volvo did not accept the email and password")
        if "otp" not in (page["id"] or "") or not page["action"]:
            raise SignInError("signin_unexpected", f"expected the one-time code page, got {page['id']!r}")
        self._otp_action = page["action"]
        return None

    async def async_submit_otp(self, otp: str) -> str:
        """Send the emailed code and return the OAuth code. After invalid_otp it can be called again."""
        if self._otp_action is None:
            raise SignInError("signin_expired", "no one-time code page is open")
        action, self._otp_action = self._otp_action, None
        page = await self._request("POST", action, {"otp": otp, "login": "Verify"})
        if page.get("code"):
            return page["code"]
        if "otp" in (page["id"] or "") and page["action"]:
            self._otp_action = page["action"]
            raise SignInError("invalid_otp", "Volvo did not accept the one-time code")
        if page["id"] in ("login", "login-page-expired", "error"):
            raise SignInError("signin_expired", f"Volvo ended the sign-in ({page['id']})")
        raise SignInError("signin_unexpected", f"unexpected page after the one-time code: {page['id']!r}")

    async def _request(self, method: str, url: str, data: dict[str, str] | None = None) -> dict[str, Any]:
        """Send one request and follow its redirects to a page (id, action) or the callback (code)."""
        for _ in range(_MAX_REDIRECTS):
            url = _safe_url(url)
            async with self._session.request(
                method, url, data=data, headers=_HEADERS, allow_redirects=False
            ) as response:
                status = response.status
                location = response.headers.get("Location")
                body = "" if 300 <= status < 400 else await response.text()
            parsed = urlparse(url)
            _LOGGER.debug("Volvo sign-in: %s %s%s: %s", method, parsed.hostname, parsed.path, status)
            if 300 <= status < 400:
                if not location:
                    raise SignInError("signin_unexpected", "redirect without a location")
                if method == "POST" and status in (307, 308):
                    raise SignInError("signin_unexpected", "refusing to send the password to a second address")
                url = urljoin(url, location)
                if _is_callback(url):
                    return {"code": self._code_from(url)}
                method, data = "GET", None
                continue
            page = {"id": _context_string(body, "pageId"), "action": None}
            # A Keycloak page can come with a 400 (a wrong or expired code). Anything else without one is a failure.
            if page["id"] is None:
                if status in (403, 429):
                    raise SignInError("signin_blocked", f"Volvo refused the sign-in request (HTTP {status})")
                raise SignInError("signin_unexpected", f"no Volvo sign-in page in the answer (HTTP {status})")
            page["id"] = page["id"].removesuffix(".ftl")
            action = _context_string(body, "loginAction")
            page["action"] = urljoin(url, action) if action else None
            return page
        raise SignInError("signin_unexpected", "too many redirects")

    def _code_from(self, callback: str) -> str:
        query = parse_qs(urlparse(callback).query)
        if query.get("error"):
            raise SignInError("oauth_error", f"Volvo returned {query['error'][0]}")
        if query.get("state", [None])[0] != self._state:
            raise SignInError("oauth_error", "the callback is for a different sign-in")
        code = query.get("code", [None])[0]
        if not code:
            raise SignInError("oauth_error", "the callback has no code")
        return code
