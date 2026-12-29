"""Config flow for Volvo C3 integration.

Flow:
1. menu: sign in here (email, password, then the emailed code) or in a browser (paste the callback URL).
2. we exchange the resulting code for tokens (with DPoP) and verify by listing cars.
3. ask which VIN to attach (if multiple); persist refresh_token + DPoP key. The password is never stored.

Reauth and reconfigure use the same two ways to sign in, then update the existing entry.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlparse, parse_qs

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession, async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import (
    ACR_VALUES,
    AUTHORIZE_URL,
    CLIENT_ID,
    CONF_ACTIVE_INTERVAL,
    CONF_APP_INSTALLATION_ID,
    CONF_DPOP_PRIVATE_KEY_PEM,
    CONF_IDLE_INTERVAL,
    CONF_CLIMATE_TIMERS,
    CONF_DRIVING_JOURNAL,
    CONF_LIVE_UPDATES,
    CONF_SETTINGS_INTERVAL,
    DEFAULT_SETTINGS_MINUTES,
    CONF_MODEL_NAME,
    CONF_MODEL_YEAR,
    CONF_REFRESH_TOKEN,
    CONF_REGISTRATION_PLATE,
    CONF_VIN,
    DEFAULT_APP_INSTALLATION_ID,
    POLL_ACTIVE,
    POLL_IDLE,
    DOMAIN,
    REDIRECT_URI,
    SCOPES,
    TOKEN_URL,
    UI_LOCALES,
    USER_AGENT,
)
from .signin import SignInError, VolvoSignIn
from .volvo_api import (
    VolvoApiError,
    VolvoAuthError,
    VolvoClient,
    _basic_auth_header,
    _b64url,
    generate_dpop_key_pem,
    load_dpop_key,
    make_dpop_proof,
)
from .zone_only import CONF_ADDRESS_LOOKUP, CONF_ZONE_ONLY

_LOGGER = logging.getLogger(__name__)

_SIGN_IN_MENU = ["credentials", "browser"]


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_hex(32).upper()
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def _normalise_plate(value: Any) -> str:
    """Return the plate upper-cased with surrounding whitespace removed ('' when unset)."""
    return str(value or "").strip().upper()


class VolvoC3OptionsFlow(config_entries.OptionsFlow):
    """Options: poll intervals, and an optional registration plate that overrides the one Volvo reports."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            plate = _normalise_plate(user_input.get(CONF_REGISTRATION_PLATE))
            options: dict[str, Any] = {
                CONF_IDLE_INTERVAL: user_input[CONF_IDLE_INTERVAL],
                CONF_ACTIVE_INTERVAL: user_input[CONF_ACTIVE_INTERVAL],
                CONF_SETTINGS_INTERVAL: user_input.get(CONF_SETTINGS_INTERVAL, DEFAULT_SETTINGS_MINUTES),
                CONF_LIVE_UPDATES: user_input.get(CONF_LIVE_UPDATES, True),
                CONF_DRIVING_JOURNAL: user_input.get(CONF_DRIVING_JOURNAL, False),
                CONF_CLIMATE_TIMERS: user_input.get(CONF_CLIMATE_TIMERS, False),
                CONF_ADDRESS_LOOKUP: user_input.get(CONF_ADDRESS_LOOKUP, True),
                CONF_ZONE_ONLY: user_input.get(CONF_ZONE_ONLY, False),
            }
            # A blank plate removes the override, so the plate from Volvo is used again.
            if plate:
                options[CONF_REGISTRATION_PLATE] = plate
            # Keep one-time migration markers (e.g. intervals_0_5_14) so a choice made here is never undone.
            options.update({k: v for k, v in self.config_entry.options.items() if k.startswith("intervals_")})
            return self.async_create_entry(title="", data=options)
        opts = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_IDLE_INTERVAL, default=opts.get(CONF_IDLE_INTERVAL, POLL_IDLE)): vol.All(
                        int, vol.Range(min=60, max=86400)
                    ),
                    vol.Optional(
                        CONF_ACTIVE_INTERVAL, default=max(30, opts.get(CONF_ACTIVE_INTERVAL, POLL_ACTIVE))
                    ): vol.All(
                        int, vol.Range(min=30, max=3600)
                    ),
                    vol.Optional(
                        CONF_SETTINGS_INTERVAL, default=opts.get(CONF_SETTINGS_INTERVAL, DEFAULT_SETTINGS_MINUTES)
                    ): vol.All(int, vol.Range(min=5, max=60)),
                    vol.Optional(CONF_LIVE_UPDATES, default=opts.get(CONF_LIVE_UPDATES, True)): bool,
                    vol.Optional(CONF_DRIVING_JOURNAL, default=opts.get(CONF_DRIVING_JOURNAL, False)): bool,
                    vol.Optional(CONF_CLIMATE_TIMERS, default=opts.get(CONF_CLIMATE_TIMERS, False)): bool,
                    vol.Optional(CONF_ADDRESS_LOOKUP, default=opts.get(CONF_ADDRESS_LOOKUP, True)): bool,
                    vol.Optional(CONF_ZONE_ONLY, default=opts.get(CONF_ZONE_ONLY, False)): bool,
                    vol.Optional(
                        CONF_REGISTRATION_PLATE,
                        description={"suggested_value": opts.get(CONF_REGISTRATION_PLATE, "")},
                    ): str,
                }
            ),
        )


class VolvoC3ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Sign in to Volvo ID and pick the car."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return VolvoC3OptionsFlow()

    def __init__(self) -> None:
        self._dpop_pem: str | None = None
        self._verifier: str | None = None
        self._authorize_url: str | None = None
        self._tokens: dict[str, Any] | None = None
        self._cars: list[dict[str, Any]] = []
        self._reauth_entry: config_entries.ConfigEntry | None = None
        self._success_reason = "reauth_successful"
        self._signin: VolvoSignIn | None = None
        self._signin_session: aiohttp.ClientSession | None = None

    # Step 1: choose how to sign in
    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=_SIGN_IN_MENU)

    # Step 2a: email and password, then the emailed code
    async def async_step_credentials(self, user_input=None):
        if user_input is None:
            return self._show_credentials()
        email = user_input["email"].strip()
        state = self._new_login()
        self._close_signin()
        # A session of its own, so Volvo's sign-in cookies stay out of Home Assistant's shared one.
        self._signin_session = async_create_clientsession(
            self.hass,
            auto_cleanup=False,
            cookie_jar=aiohttp.CookieJar(quote_cookie=False),
            timeout=aiohttp.ClientTimeout(total=30),
        )
        self._signin = VolvoSignIn(self._signin_session, f"{self._authorize_url}&{urlencode({'state': state})}", state)
        try:
            code = await self._signin.async_submit_password(email, user_input["password"])
        except SignInError as e:
            _LOGGER.warning("Volvo sign-in failed: %s", e)
            return self._show_credentials(e.key, email)
        except (aiohttp.ClientError, TimeoutError) as e:
            _LOGGER.warning("Could not reach Volvo to sign in: %s", type(e).__name__)
            return self._show_credentials("cannot_connect", email)
        if code is None:
            return await self.async_step_otp()
        result, error = await self._async_signed_in(code)
        return result or self._show_credentials(error, email)

    async def async_step_otp(self, user_input=None):
        error = None
        if user_input is not None:
            assert self._signin is not None
            try:
                # Codes are often pasted with spaces.
                code = await self._signin.async_submit_otp(re.sub(r"\s", "", user_input["otp"]))
            except SignInError as e:
                _LOGGER.warning("Volvo sign-in failed: %s", e)
                if e.key != "invalid_otp":
                    return self._show_credentials(e.key)
                error = e.key
            except (aiohttp.ClientError, TimeoutError) as e:
                _LOGGER.warning("Could not reach Volvo to sign in: %s", type(e).__name__)
                return self._show_credentials("cannot_connect")
            else:
                result, error = await self._async_signed_in(code)
                return result or self._show_credentials(error)
        return self.async_show_form(
            step_id="otp",
            data_schema=vol.Schema(
                {vol.Required("otp"): TextSelector(TextSelectorConfig(autocomplete="one-time-code"))}
            ),
            errors={"base": error} if error else {},
        )

    def _show_credentials(self, error: str | None = None, email: str = ""):
        return self.async_show_form(
            step_id="credentials",
            data_schema=vol.Schema(
                {
                    vol.Required("email", description={"suggested_value": email}): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
                    ),
                    vol.Required("password"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
                    ),
                }
            ),
            errors={"base": error} if error else {},
        )

    # Step 2b: sign in with a browser and paste the callback URL
    async def async_step_browser(self, user_input=None):
        if user_input is None:
            self._new_login()
            return self._show_browser()
        code = self._extract_code(user_input["redirect_url"].strip())
        if code == "__oauth_error__":
            return self._show_browser("oauth_error")
        if not code:
            return self._show_browser("missing_code")
        result, error = await self._async_signed_in(code)
        return result or self._show_browser(error)

    def _show_browser(self, error: str | None = None):
        return self.async_show_form(
            step_id="browser",
            data_schema=vol.Schema({vol.Required("redirect_url"): str}),
            description_placeholders={"authorize_url": self._authorize_url or ""},
            errors={"base": error} if error else {},
        )

    def _new_login(self) -> str:
        """Start a login: a DPoP key (once per flow), a PKCE pair and the authorize URL. Returns a state value."""
        if self._dpop_pem is None:
            self._dpop_pem = generate_dpop_key_pem()
        self._verifier, challenge = _pkce_pair()
        params = {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPES,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "ui_locales": UI_LOCALES,
            "prompt": "login",
            "acr_values": ACR_VALUES,
        }
        self._authorize_url = f"{AUTHORIZE_URL}?{urlencode(params)}"
        return secrets.token_urlsafe(32)

    @callback
    def async_remove(self) -> None:
        """The flow is over (finished or closed)."""
        self._close_signin()

    def _close_signin(self) -> None:
        if self._signin_session is not None:
            self._signin_session.detach()
        self._signin = self._signin_session = None

    async def _async_signed_in(
        self, code: str
    ) -> tuple[config_entries.ConfigFlowResult | None, str | None]:
        """Finish with an OAuth code: returns the flow's next step, or an error to show on the sign-in form."""
        try:
            self._tokens = await self._exchange_code(code)
        except VolvoAuthError as e:
            _LOGGER.warning("Volvo token exchange failed: %s", e)
            return None, "auth_failed"
        except (aiohttp.ClientError, TimeoutError) as e:
            _LOGGER.warning("Could not reach Volvo to sign in: %s", type(e).__name__)
            return None, "cannot_connect"

        # Verify by fetching the car list
        client = VolvoClient(
            async_get_clientsession(self.hass),
            vin="UNKNOWN",  # any value; list_cars doesn't need it
            dpop_key_pem=self._dpop_pem,
            refresh_token=self._tokens["refresh_token"],
        )
        # Seed in-memory access token to skip refresh
        client._access_token = self._tokens["access_token"]
        client._access_token_expires_at = time.time() + int(self._tokens.get("expires_in", 1800))
        try:
            self._cars = await client.list_cars()
        except (VolvoApiError, VolvoAuthError) as e:
            _LOGGER.warning("list_cars failed after login: %s", e)
            return None, "list_cars_failed"
        except (aiohttp.ClientError, TimeoutError) as e:
            _LOGGER.warning("Could not reach Volvo to list the cars: %s", type(e).__name__)
            return None, "cannot_connect"

        if self._reauth_entry is not None:
            return await self._async_relogin()
        if not self._cars:
            return None, "no_cars"
        if len(self._cars) == 1:
            return await self._finish_with_vin(self._cars[0].get("vin")), None
        return await self.async_step_pick_vin(), None

    @staticmethod
    def _extract_code(raw: str) -> str | None:
        """Pull an OAuth code out of whatever the user pasted.

        Accepts:
          - the full callback URL: ``volvooncall://auth/callback?code=ABC&state=...``
          - just the query string: ``code=ABC&state=...``
          - just the code itself: ``ABC``

        Returns ``"__oauth_error__"`` if the URL contains ``error=...``.
        """
        if not raw:
            return None
        # Try as a URL/query string first.
        try:
            parsed = urlparse(raw)
            qs = parse_qs(parsed.query or raw)
        except Exception:  # noqa: BLE001
            qs = {}
        if qs.get("error"):
            return "__oauth_error__"
        code = (qs.get("code") or [None])[0]
        if code:
            return code
        # Fall back: bare code. Volvo codes are URL-safe alnum/_- and ~30+ chars.
        if re.fullmatch(r"[A-Za-z0-9_\-]{16,}", raw):
            return raw
        return None

    # Step 3 (optional): pick VIN when account has more than one car
    async def async_step_pick_vin(self, user_input=None):
        # Build a {vin: friendly_label} mapping so users see car info, not raw VINs.
        choices: dict[str, str] = {}
        # Cars already set up are left out, so a second car is added by running the setup again.
        configured = {entry.data.get(CONF_VIN) for entry in self._async_current_entries()}
        for c in self._cars:
            vin = c.get("vin")
            if not vin or vin in configured:
                continue
            model = c.get("modelName") or "Volvo"
            year = c.get("modelYear")
            plate = c.get("registrationPlate")
            bits = [model]
            if year:
                bits.append(f"({year})")
            label = " ".join(bits)
            if plate:
                label = f"{label} — {plate} — {vin}"
            else:
                label = f"{label} — {vin}"
            choices[vin] = label
        if not choices:
            return self.async_abort(reason="already_configured")
        if user_input is None:
            return self.async_show_form(
                step_id="pick_vin",
                data_schema=vol.Schema({vol.Required(CONF_VIN): vol.In(choices)}),
            )
        return await self._finish_with_vin(user_input[CONF_VIN])

    async def _finish_with_vin(self, vin: str):
        assert self._tokens is not None and self._dpop_pem is not None
        await self.async_set_unique_id(f"{DOMAIN}_{vin}")
        self._abort_if_unique_id_configured()
        # Use model+year for a friendlier entry title (falls back to VIN).
        car = next((c for c in self._cars if c.get("vin") == vin), {})
        model = car.get("modelName") or "Volvo"
        year = car.get("modelYear")
        plate = car.get("registrationPlate")
        title = f"{model} {year}" if year else f"{model} {vin}"
        return self.async_create_entry(
            title=title,
            options={CONF_ADDRESS_LOOKUP: False},
            data={
                CONF_VIN: vin,
                CONF_DPOP_PRIVATE_KEY_PEM: self._dpop_pem,
                CONF_REFRESH_TOKEN: self._tokens["refresh_token"],
                CONF_APP_INSTALLATION_ID: DEFAULT_APP_INSTALLATION_ID,
                CONF_MODEL_NAME: model,
                CONF_MODEL_YEAR: year,
                CONF_REGISTRATION_PLATE: plate,
            },
        )

    # ----- reauth -----
    # Triggered when the coordinator raises ConfigEntryAuthFailed (refresh
    # token dead/revoked) — see coordinator.py's _is_auth_failure(). Signs in
    # the same way as initial setup, then updates the existing entry in place rather than creating a new one.

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        return self.async_show_menu(step_id="reauth_confirm", menu_options=_SIGN_IN_MENU)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Sign in again with a different Volvo ID, keeping the entry, its entity IDs and history.

        The new account must have the same car (VIN), for example a guest login for the same vehicle.
        """
        self._reauth_entry = self._get_reconfigure_entry()
        self._success_reason = "reconfigure_successful"
        return self.async_show_menu(step_id="reconfigure", menu_options=_SIGN_IN_MENU)

    async def _async_relogin(
        self,
    ) -> tuple[config_entries.ConfigFlowResult | None, str | None]:
        """Put the new sign-in on the existing entry.

        It must be for the same car, so an entry can't be moved to another vehicle by mistake.
        """
        assert self._reauth_entry is not None and self._tokens is not None
        expected_vin = self._reauth_entry.data.get(CONF_VIN)
        if expected_vin and not any(c.get("vin") == expected_vin for c in self._cars):
            return None, "vin_mismatch"
        self.hass.config_entries.async_update_entry(
            self._reauth_entry,
            data={
                **self._reauth_entry.data,
                CONF_DPOP_PRIVATE_KEY_PEM: self._dpop_pem,
                CONF_REFRESH_TOKEN: self._tokens["refresh_token"],
            },
        )
        await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
        return self.async_abort(reason=self._success_reason), None

    # ----- internals -----

    async def _exchange_code(self, code: str) -> dict[str, Any]:
        assert self._dpop_pem is not None and self._verifier is not None
        key = load_dpop_key(self._dpop_pem)
        loop = asyncio.get_running_loop()
        dpop = await loop.run_in_executor(
            None, make_dpop_proof, key, "POST", TOKEN_URL
        )
        body = urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": self._verifier,
            }
        )
        headers = {
            "Authorization": _basic_auth_header(),
            "DPoP": dpop,
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        session = async_get_clientsession(self.hass)
        async with session.post(TOKEN_URL, headers=headers, data=body) as r:
            txt = await r.text()
            if r.status != 200:
                nonce = r.headers.get("dpop-nonce")
                if r.status == 400 and nonce:
                    dpop2 = await loop.run_in_executor(
                        None,
                        lambda: make_dpop_proof(key, "POST", TOKEN_URL, nonce=nonce),
                    )
                    headers["DPoP"] = dpop2
                    async with session.post(
                        TOKEN_URL, headers=headers, data=body
                    ) as r2:
                        txt = await r2.text()
                        if r2.status != 200:
                            raise VolvoAuthError(f"token exchange: {r2.status} {txt[:200]}")
                        return json.loads(txt)
                raise VolvoAuthError(f"token exchange: {r.status} {txt[:200]}")
            return json.loads(txt)
