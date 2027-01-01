"""Async Volvo iOS gateway client for Home Assistant.

Ported from projects/volvo-ha/client/{oauth_login,volvo_client}.py.

Design:
- DPoP private key + refresh token live in the config entry (HA encrypts at rest)
- access_token is in-memory only, refreshed via DPoP-bound refresh_token
- data endpoints use plain Bearer (the iOS gateway does not require DPoP there)
- ndjson "stream" endpoints are read first-frame-then-close (= snapshot poll)
- Lock/Unlock use hand-rolled protobuf in a gRPC frame
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any, Callable
from urllib.parse import urlencode, urlparse

import aiohttp
import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from . import air_quality, chronos, climate, discovery, images, journal, ota, senpai, timer_settings
from .live_location import describe as describe_known_location
from .commands import LAST_COMMAND_RESULTS, START_CLIMATE, _command, command_outcome, proto_fields as _proto_fields  # noqa: F401
from .polltiers import RateLimit, SlowTiers, call_name
from .powertrain import CHARGING_SECTIONS
from .const import (
    API_BASE,
    COMMAND_TIMEOUT_S,
    CLIENT_ID,
    DEFAULT_APP_INSTALLATION_ID,
    TOKEN_URL,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)
# Air quality not offered for this car or market (403/404): ask again after this long.
_AIR_QUALITY_RETRY_SECONDS = 86400.0

# Seconds of silence on an open update stream before we give up on that connection and reconnect.
STREAM_IDLE_TIMEOUT = 900.0
# The most a read or a token refresh may take (Home Assistant's session allows 5 minutes, which held up the whole poll).
READ_TIMEOUT = aiohttp.ClientTimeout(total=30)
_BATTERY = "/services.vehiclestates.battery.BatteryService/GetBattery"
_HEALTH = "/services.vehiclestates.health.HealthService/GetHealth"
# How long to wait for the car to take a destination (the app's own limit isn't known).
SEND_DESTINATION_TIMEOUT_S = 60
_PARKED_LOCATIONS = "/dtlinternet.DtlInternetService/StreamLastParkedLocations"
# Where the car is now, not where it parked. Only asked for diagnostics, to learn which cars answer it.
_LAST_KNOWN_LOCATION = "/dtlinternet.DtlInternetService/GetLastKnownLocation"


def _parse_parked_location_frame(frame: bytes) -> dict[str, Any] | None:
    """Decode a StreamLastParkedLocations protobuf frame."""
    def _varint(d: bytes, p: int) -> tuple[int, int]:
        r = 0
        s = 0
        while True:
            b = d[p]
            p += 1
            r |= (b & 0x7F) << s
            if not (b & 0x80):
                return r, p
            s += 7

    # Outer: f1=vin (str), f2=position (msg), f3=stale (bool; true while an XC40 was driven, absent once parked, 28 Nov 2026)
    # Position: f1=longitude (double), f2=latitude (double), f3=timestamp (msg{secs, nanos})
    out: dict[str, Any] = {}
    p = 0
    pos_buf: bytes | None = None
    while p < len(frame):
        tag, p = _varint(frame, p)
        fld = tag >> 3
        wt = tag & 7
        if wt == 2:
            ln, p = _varint(frame, p)
            pay = frame[p : p + ln]
            p += ln
            if fld == 2:
                pos_buf = pay
        elif wt == 0:
            val, p = _varint(frame, p)
            if fld == 3:
                out["stale"] = bool(val)
        else:
            return None
    out.setdefault("stale", False)
    if not pos_buf:
        return None
    p = 0
    while p < len(pos_buf):
        tag, p = _varint(pos_buf, p)
        fld = tag >> 3
        wt = tag & 7
        if wt == 1:  # fixed64 -> double
            val = struct.unpack("<d", pos_buf[p : p + 8])[0]
            p += 8
            if fld == 1:
                out["longitude"] = val
            elif fld == 2:
                out["latitude"] = val
        elif wt == 2:
            ln, p = _varint(pos_buf, p)
            ts_buf = pos_buf[p : p + ln]
            p += ln
            if fld == 3:
                tp = 0
                while tp < len(ts_buf):
                    ttag, tp = _varint(ts_buf, tp)
                    twt = ttag & 7
                    tfld = ttag >> 3
                    if twt == 0:
                        tv, tp = _varint(ts_buf, tp)
                        if tfld == 1:
                            out["timestamp"] = tv
                    else:
                        return out
        else:
            return out
    return out


def _parse_weather_report_frame(frame: bytes) -> dict[str, Any] | None:
    """Decode a GetWeatherReport gRPC frame.

    Schema:
      f1 = msg {
        f1 = timestamp ms (varint)
        f2 = temperature °C (double, wire-type 1 / i64)
        f3 = weather condition (varint): 1 cloudy, 2 partly cloudy, 3 sunny, 4 rainy, 5 snowy
      }
    """

    def _varint(d: bytes, p: int) -> tuple[int, int]:
        r = 0
        s = 0
        while True:
            b = d[p]
            p += 1
            r |= (b & 0x7F) << s
            if not (b & 0x80):
                return r, p
            s += 7

    info: dict[str, Any] = {}
    p = 0
    while p < len(frame):
        try:
            tag, p = _varint(frame, p)
        except IndexError:
            break
        fld = tag >> 3
        wt = tag & 7
        if fld == 1 and wt == 2:
            ln, p = _varint(frame, p)
            sub = frame[p : p + ln]
            p += ln
            q = 0
            while q < len(sub):
                stag, q = _varint(sub, q)
                sf = stag >> 3
                swt = stag & 7
                if swt == 0:
                    v, q = _varint(sub, q)
                    if sf == 1:
                        info["timestamp_ms"] = v
                    elif sf == 3:
                        info["condition_code"] = v
                elif swt == 1:
                    if sf == 2 and q + 8 <= len(sub):
                        info["temperature_c"] = struct.unpack(
                            "<d", sub[q : q + 8]
                        )[0]
                    q += 8
                elif swt == 2:
                    ln2, q = _varint(sub, q)
                    q += ln2
                elif swt == 5:
                    q += 4
                else:
                    break
        elif wt == 0:
            _, p = _varint(frame, p)
        elif wt == 1:
            p += 8
        elif wt == 2:
            ln, p = _varint(frame, p)
            p += ln
        elif wt == 5:
            p += 4
        else:
            break
    return info or None


def _parse_software_info_frame(frame: bytes) -> dict[str, Any] | None:
    """Decode a GetSoftwareInfo gRPC response frame.

    Observed schema:
      f1 = Update msg:
        f1 = update id (uuid str)
        f2 = Content msg:
          f1 = title  (e.g. "5.0.5 Display update")
          f2 = ref label (e.g. "Software update Ref: C00018")
          f3 = release notes (HTML-ish blob)
          f4 = ref code (e.g. "C00018")
          f5 = msg { f1 = some int (e.g. 5400) }
          f6 = version string (e.g. "5.0.5")  <-- what we expose as version
        f4 = status enum (varint)
        f5 = msg { f1 = version str (mirror of content.f6) }
        f10 = msg { f1 = unix timestamp }
    """
    def _varint(d: bytes, p: int) -> tuple[int, int]:
        r = 0
        s = 0
        while True:
            b = d[p]
            p += 1
            r |= (b & 0x7F) << s
            if not (b & 0x80):
                return r, p
            s += 7

    def _walk(buf: bytes) -> list[tuple[int, int, Any]]:
        out: list[tuple[int, int, Any]] = []
        p = 0
        while p < len(buf):
            try:
                tag, p = _varint(buf, p)
            except IndexError:
                break
            fld = tag >> 3
            wt = tag & 7
            if wt == 0:
                v, p = _varint(buf, p)
                out.append((fld, wt, v))
            elif wt == 1:
                out.append((fld, wt, buf[p : p + 8]))
                p += 8
            elif wt == 2:
                ln, p = _varint(buf, p)
                out.append((fld, wt, buf[p : p + ln]))
                p += ln
            elif wt == 5:
                out.append((fld, wt, buf[p : p + 4]))
                p += 4
            else:
                break
        return out

    def _duration_seconds(buf: bytes) -> int | None:
        for dfld, dwt, dval in _walk(buf):
            if dfld == 1 and dwt == 0:
                return dval
        return 0 if not buf else None  # an empty Duration is zero

    info: dict[str, Any] = {}
    for fld, wt, val in _walk(frame):
        if fld == 1 and wt == 2:
            update = val
            for ufld, uwt, uval in _walk(update):
                if ufld == 1 and uwt == 2:
                    try:
                        info["update_id"] = uval.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                elif ufld == 2 and uwt == 2:
                    # Content sub-message: f1=title, f2=ref_label, f3=release_notes
                    for cfld, cwt, cval in _walk(uval):
                        if cwt != 2:
                            continue
                        try:
                            text = cval.decode("utf-8")
                        except UnicodeDecodeError:
                            continue
                        if cfld == 1:
                            info["title"] = text
                        elif cfld == 2:
                            info["ref_label"] = text
                        elif cfld == 3:
                            info["release_notes"] = text
                elif ufld == 3 and uwt == 2:
                    try:
                        info["ref_code"] = uval.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                elif ufld == 4 and uwt == 0:
                    info["status"] = uval
                elif ufld == 5 and uwt == 2:
                    # estimatedInstallationTime: a Duration {f1 = seconds}. The XC40 sent 5400 s for 5.2.16.
                    seconds = _duration_seconds(uval)
                    if seconds:
                        info["estimated_install_seconds"] = seconds
                elif ufld == 9 and uwt == 2:
                    # SchedulingRules: f1 minimum and f2 maximum time from now, f3 reschedule limit (Durations).
                    names = {1: "schedule_min_seconds", 2: "schedule_max_seconds", 3: "reschedule_limit_seconds"}
                    for rfld, rwt, rval in _walk(uval):
                        if rfld in names and rwt == 2:
                            seconds = _duration_seconds(rval)
                            if seconds is not None:
                                info[names[rfld]] = seconds
                elif ufld == 6 and uwt == 2:
                    try:
                        info["version"] = uval.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                elif ufld == 10 and uwt == 2:
                    for tfld, twt, tval in _walk(uval):
                        if tfld == 1 and twt == 0:
                            info["timestamp"] = tval
                elif ufld == 8 and uwt == 2:
                    # ScheduleInfo: f2 = scheduledAt (Timestamp {f1 = seconds})
                    for sfld, swt, sval in _walk(uval):
                        if sfld == 2 and swt == 2:
                            for tfld, twt, tval in _walk(sval):
                                if tfld == 1 and twt == 0 and tval:
                                    info["scheduled_at"] = tval
    return info or None


# What the car's final command answer means, in words for a person (enum values from the Volvo app).
COMMAND_STATUS_REASONS: dict[int, str] = {
    0: "an unknown error",
    5: "the car did not receive the command in time",
    7: "the car did not answer in time",
    8: "the car reported an unknown error",
    9: "privacy mode is on in the car, which blocks remote commands",
    10: "the car is not in a state that allows this command (for example it is being driven)",
    11: "the car rejected this particular command",
    12: "another command is still in progress",
}
# 2 (car offline) is left out on purpose: that value was seen in answers to commands that worked (15 Nov 2026).


def command_refusal(frames: list[bytes]) -> str | None:
    """Why the car refused a command, from the invocation reply (None when it did not refuse).

    The reply is an invocation response (field 3 = status, field 4 = message), either on its own or wrapped
    in field 1. Only statuses in COMMAND_STATUS_REASONS count as a refusal.
    """
    for frame in reversed(frames):
        fields = _proto_fields(frame)
        for _, wt, val in fields:
            if wt == 2 and not any(f == 3 and w == 0 for f, w, _ in fields):
                inner = _proto_fields(val)
                if any(f == 3 and w == 0 for f, w, _ in inner):
                    fields = inner
                    break
        status = next((v for f, w, v in fields if f == 3 and w == 0), None)
        if status is None:
            continue
        reason = COMMAND_STATUS_REASONS.get(status)
        if reason is None:
            return None
        message = next((v for f, w, v in fields if f == 4 and w == 2), b"")
        text = message.decode("utf-8", "replace").strip() if message else ""
        return f"{reason} ({text})" if text else reason
    return None



# Charge now (Start/StopOverrideChargeTimer) answers with one field: 1 = chronos ResponseStatus
# (UNKNOWN_ERROR 0, SUCCESS 1, VALIDATION_ERROR 2, INTERNAL_ERROR 3, NOT_FOUND 4), per the Polestar app's proto
# for the same C3 service; ported from ericyew/unofficial-polestar-api 67952fd (28 Nov 2026).
CHARGE_NOW_REASONS: dict[int, str] = {
    2: "the car's charging service rejected the request",
    3: "the charging service had an internal error",
    4: "the charging service could not find the car",
}
# The chronos "set" verbs (SetAmpLimit, SetTargetSoc, and the climate timers' SetTimers and DeleteTimer) answer
# {1 = id, 2 = vin, 3 = delivery status, 4 = message}, where the
# status is the SENT 1 / DELIVERED 2 / SUCCESS 3 / SYNCED 4 / REPLACED 8 lifecycle. These mean it failed.
CHRONOS_SET_REASONS: dict[int, str] = {
    5: "the car is offline",
    6: "the car reported an error",
    7: "the charging service reported an error",
}


# ChargeLocationService's changes (CreateAtTheCarLocation, UpdateAlias, UpdateAmpLimit, UpdateMinimumSoc,
# UpdateOptimizedSetting, DeleteLocation) answer {1 = status, ...} with the same UNKNOWN 0 / SUCCESS 1 /
# VALIDATION_ERROR 2 / INTERNAL_ERROR 3 / NOT_FOUND 4 status as ChargeNowService, per the Polestar app's proto.
CHARGE_LOCATION_REASONS: dict[int, str] = {
    2: "Volvo rejected the change",
    3: "Volvo's charging service had an internal error",
    4: "Volvo could not find that charge location",
}
_CHARGE_LOCATION_CHANGES = (
    "CreateAtTheCarLocation", "UpdateAlias", "UpdateAmpLimit", "UpdateMinimumSoc", "UpdateOptimizedSetting",
    "DeleteLocation",
)


def _is_charge_location_change(path: str) -> bool:
    return any(path.endswith(f".ChargeLocationService/{verb}") for verb in _CHARGE_LOCATION_CHANGES)


def _is_charge_schedule_change(path: str) -> bool:
    return path.endswith(".GlobalChargeTimerService/SetGlobalChargeTimer")


def _is_chronos_command(path: str) -> bool:
    return (
        _is_charge_location_change(path)
        or ".ChargeNowService/" in path
        or _is_charge_schedule_change(path)
        or ".AmpLimitService/Set" in path
        or ".TargetSocService/Set" in path
        or ".ParkingClimateTimerService/SetTimers" in path
        or ".ParkingClimateTimerService/DeleteTimer" in path
        or ".ParkingClimateTimerService/SetTimerSettings" in path
    )


def chronos_refusal(path: str, frames: list[bytes]) -> str | None:
    """Why a chronos charging command failed, from its reply (None when it did not, or the reply has no status).

    Only a status that is present and listed counts as a failure. Volvo's replies to these commands have not been
    seen yet, so a reply without the status (or with one not listed) is let through as before, and logged.
    """
    if not _is_chronos_command(path):
        return None
    if ".ChargeNowService/" in path:
        field, reasons = 1, CHARGE_NOW_REASONS
    elif _is_charge_location_change(path):
        field, reasons = 1, CHARGE_LOCATION_REASONS
    elif _is_charge_schedule_change(path):
        field, reasons = 2, CHRONOS_SET_REASONS  # {1 = id, 2 = delivery status}: this reply has no VIN
    else:
        field, reasons = 3, CHRONOS_SET_REASONS
    for frame in reversed(frames):
        status = next((v for f, w, v in _proto_fields(frame) if f == field and w == 0), None)
        if status is not None:
            return reasons.get(status)
    return None


# ---------------------------------------------------------------------------
# DPoP helpers (sync; cheap, no I/O)
# ---------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_int(value: int, length: int) -> str:
    return _b64url(value.to_bytes(length, "big"))


def generate_dpop_key_pem() -> str:
    """Make a new P-256 DPoP keypair and return as PEM string."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def load_dpop_key(pem: str) -> ec.EllipticCurvePrivateKey:
    return serialization.load_pem_private_key(pem.encode("ascii"), password=None)


def _jwk_from_key(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    nums = key.public_key().public_numbers()
    return {
        "crv": "P-256",
        "kty": "EC",
        "x": _b64url_int(nums.x, 32),
        "y": _b64url_int(nums.y, 32),
    }


def _es256_sign(key: ec.EllipticCurvePrivateKey, message: bytes) -> bytes:
    der_sig = key.sign(message, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def make_dpop_proof(
    key: ec.EllipticCurvePrivateKey,
    http_method: str,
    http_url: str,
    *,
    nonce: str | None = None,
) -> str:
    parsed = urlparse(http_url)
    htu = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    header = {"alg": "ES256", "typ": "dpop+jwt", "jwk": _jwk_from_key(key)}
    payload: dict[str, Any] = {
        "iat": int(time.time()),
        "htm": http_method.upper(),
        "htu": htu,
        "jti": str(uuid.uuid4()).upper(),
    }
    if nonce is not None:
        payload["nonce"] = nonce
    h = _b64url(json.dumps(header, separators=(",", ":")).encode())
    p = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = _es256_sign(key, f"{h}.{p}".encode())
    return f"{h}.{p}.{_b64url(sig)}"


def _basic_auth_header() -> str:
    raw = f"{CLIENT_ID}:".encode()
    return "Basic " + base64.b64encode(raw).decode()


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class VolvoAuthError(Exception):
    """Auth or token refresh failed."""


class VolvoApiError(Exception):
    """Data API returned non-200."""


# A read the gateway answers "501 UNIMPLEMENTED" (an S60 has no Target SoC or charge current limit) isn't asked again
# for this long, in case Volvo adds it. Not kept across restarts.
UNSUPPORTED_REPROBE_SECONDS = 24 * 60 * 60


def _is_unimplemented(error: Exception) -> bool:
    return isinstance(error, VolvoApiError) and ": 501 " in str(error) and "UNIMPLEMENTED" in str(error)


class VolvoRateLimitedError(VolvoApiError):
    """Volvo said "too many requests" (HTTP 429 or gRPC RESOURCE_EXHAUSTED), or we are still pausing after it did."""


# gRPC status 8 is RESOURCE_EXHAUSTED.
_GRPC_RESOURCE_EXHAUSTED = "8"


def _retry_after(headers: Any) -> float | None:
    try:
        value = headers.get("retry-after") or headers.get("Retry-After")
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class VolvoClient:
    """Async client. One instance per config entry."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        vin: str,
        dpop_key_pem: str,
        refresh_token: str,
        app_installation_id: str = DEFAULT_APP_INSTALLATION_ID,
    ) -> None:
        self._tiers = SlowTiers()
        # The C3 host: looked up once from Volvo's host lookup on the first request, else the built-in API_BASE.
        self.api_base = API_BASE
        self.c3_discovery: dict[str, Any] | None = None
        self._host_lock = asyncio.Lock()
        # Requests per method since setup (shown in diagnostics), and the "too many requests" pause.
        self.api_calls: Counter[str] = Counter()
        self.api_calls_since = datetime.now(UTC)
        self.rate_limit = RateLimit()
        # Sections answered "not supported": {section: (when, the error)}, see UNSUPPORTED_REPROBE_SECONDS.
        self._unsupported_reads: dict[str, tuple[float, Exception]] = {}
        # The last command sent from Home Assistant: {"command", "result", "message", "at"}; None until the first.
        self.last_command: dict[str, Any] | None = None
        self.on_command: Callable[[], None] | None = None  # the coordinator's hook to update the sensor
        self.supports_journal = True  # the coordinator turns this off for cars without a driving journal
        self.has_fuel = True  # the coordinator turns this off for electric cars (no fuel data to read)
        self.reports_12v_level: bool | None = None  # unknown until the first raw health read
        self.has_charging = True  # the coordinator turns this off for a car without a charging plug
        self.supports_climate_timers = True  # the coordinator turns this off for cars without weekday timers
        self.supports_timer_settings = False  # on only for cars whose record says they have climate timer settings
        self.supports_engine_remote_start = True  # the coordinator turns this off for electric cars
        self.engine_runtime_minutes: int | None = None  # set by the run time number; None lets the car choose
        self._last_trip: dict[str, Any] | None = None
        self._last_trip_at = 0.0
        self._trip_expect_until = 0.0
        self.local_now = lambda: datetime.now(UTC)  # the coordinator swaps in Home Assistant's local time
        self._month: dict[str, Any] | None = None
        self._month_key: tuple[Any, ...] | None = None
        self._month_at = 0.0
        # Air quality answered 403/404 (not offered here): not asked again until this time.monotonic() (a day).
        self._air_quality_off_until = 0.0
        self._session = session
        self.vin = vin
        self._dpop_key = load_dpop_key(dpop_key_pem)
        self._refresh_token = refresh_token
        self._app_installation_id = app_installation_id
        # in-memory access token state
        self._access_token: str | None = None
        self._access_token_expires_at: float = 0.0
        # callback invoked with new (refresh_token, dpop_key_pem) when rotated
        self._on_tokens_updated = None

        # CPU work serialised so we don't hammer the executor
        self._refresh_lock = asyncio.Lock()
        self._refresh_timed_out_at = float("-inf")

    def set_token_updated_callback(self, cb) -> None:
        """cb(refresh_token: str) -> None; called when refresh token rotates."""
        self._on_tokens_updated = cb

    # -------- request accounting and "too many requests" --------

    def _count(self, path: str) -> None:
        self.api_calls[call_name(path, self.vin)] += 1

    def _check_limited(self, path: str, http_status: Any, grpc_status: Any = None, headers: Any = None) -> None:
        """Raise VolvoRateLimitedError (and start the pause) when Volvo answered "too many requests"."""
        if http_status == 429 or str(grpc_status) == _GRPC_RESOURCE_EXHAUSTED:
            pause = self.rate_limit.hit(_retry_after(headers or {}))
            _LOGGER.warning("Volvo asked us to slow down (%s); pausing polls for %.0f s", path, pause)
            raise VolvoRateLimitedError(f"{path}: too many requests")

    def force_full_read(self) -> None:
        """The next snapshot reads every section, slow tiers and the trip journal included (the Refresh button)."""
        self._tiers.expire_all()
        self._last_trip_at = 0.0
        self._month_at = 0.0
        self._air_quality_off_until = 0.0

    # -------- access token lifecycle --------

    def _token_valid(self) -> bool:
        return bool(self._access_token) and time.time() < self._access_token_expires_at - 60

    async def _ensure_access_token(self) -> str:
        if self._token_valid():
            return self._access_token
        asked = time.monotonic()
        async with self._refresh_lock:
            if self._token_valid():
                return self._access_token
            if self._refresh_timed_out_at >= asked:
                # Another read's refresh timed out while this one waited for it: don't wait as long again for each.
                raise TimeoutError("Volvo's sign-in service did not answer")
            try:
                await self._refresh()
            except TimeoutError:
                self._refresh_timed_out_at = time.monotonic()
                raise
            assert self._access_token is not None
            return self._access_token

    async def _refresh(self) -> None:
        loop = asyncio.get_running_loop()
        dpop = await loop.run_in_executor(
            None, make_dpop_proof, self._dpop_key, "POST", TOKEN_URL
        )
        headers = {
            "Authorization": _basic_auth_header(),
            "DPoP": dpop,
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        body = urlencode(
            {"grant_type": "refresh_token", "refresh_token": self._refresh_token}
        )
        self._count("token refresh")
        async with self._session.post(TOKEN_URL, headers=headers, data=body, timeout=READ_TIMEOUT) as r:
            text = await r.text()
            if r.status != 200:
                # DPoP nonce dance
                nonce = r.headers.get("dpop-nonce")
                if r.status == 400 and nonce:
                    dpop2 = await loop.run_in_executor(
                        None,
                        lambda: make_dpop_proof(
                            self._dpop_key, "POST", TOKEN_URL, nonce=nonce
                        ),
                    )
                    headers["DPoP"] = dpop2
                    async with self._session.post(
                        TOKEN_URL, headers=headers, data=body, timeout=READ_TIMEOUT
                    ) as r2:
                        text = await r2.text()
                        if r2.status != 200:
                            raise VolvoAuthError(
                                f"refresh failed: {r2.status} {text[:200]}"
                            )
                        data = json.loads(text)
                else:
                    raise VolvoAuthError(f"refresh failed: {r.status} {text[:200]}")
            else:
                data = json.loads(text)

        self._access_token = data["access_token"]
        self._access_token_expires_at = time.time() + int(data.get("expires_in", 1800))
        new_refresh = data.get("refresh_token")
        if new_refresh and new_refresh != self._refresh_token:
            self._refresh_token = new_refresh
            if self._on_tokens_updated:
                # callback may be sync or async; support both
                res = self._on_tokens_updated(new_refresh)
                if asyncio.iscoroutine(res):
                    await res
        _LOGGER.debug(
            "Refreshed Volvo token: expires_in=%ss rotated=%s",
            data.get("expires_in"),
            bool(new_refresh and new_refresh != self._refresh_token),
        )

    # -------- request helpers --------

    async def _auth_headers(self) -> dict[str, str]:
        token = await self._ensure_access_token()
        return {
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "App-Installation-Id": self._app_installation_id,
        }

    async def _json_get(self, path: str, *, with_vin: bool = False) -> Any:
        headers = await self._auth_headers()
        headers["Accept"] = "application/json"
        if with_vin:
            headers["vin"] = self.vin
        self._count(path)
        async with self._session.get(await self._base() + path, headers=headers, timeout=READ_TIMEOUT) as r:
            if r.status != 200:
                self._check_limited(path, r.status, headers=r.headers)
                raise VolvoApiError(f"GET {path}: {r.status} {await r.text()}")
            return await r.json(content_type=None)

    async def _ndjson_first_frame(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = await self._auth_headers()
        headers.update(
            {
                "Accept": "application/x-ndjson",
                "Content-Type": "application/x-ndjson",
                "vin": self.vin,
            }
        )
        self._count(path)
        async with self._session.post(
            await self._base() + path, headers=headers, data=json.dumps(body), timeout=READ_TIMEOUT
        ) as r:
            if r.status != 200:
                self._check_limited(path, r.status, headers=r.headers)
                txt = await r.text()
                raise VolvoApiError(f"POST {path}: {r.status} {txt[:200]}")
            # Read the first non-empty line, then drop the connection
            async for raw in r.content:
                line = raw.strip()
                if line:
                    return json.loads(line)
        raise VolvoApiError(f"No data from {path}")

    async def stream_ndjson(self, path: str, body: dict[str, Any]):
        """Yield every JSON line the gateway sends, until it closes the connection.

        Unlike ``_ndjson_first_frame`` this keeps the connection open, so a car that pushes updates
        delivers them as they happen. The read timeout only fires when the connection goes silent for
        ``STREAM_IDLE_TIMEOUT`` seconds (the caller reconnects).
        """
        headers = await self._auth_headers()
        headers.update({"Accept": "application/x-ndjson", "Content-Type": "application/x-ndjson", "vin": self.vin})
        timeout = aiohttp.ClientTimeout(total=None, connect=15, sock_read=STREAM_IDLE_TIMEOUT)
        self._count(path)
        async with self._session.post(await self._base() + path, headers=headers, data=json.dumps(body), timeout=timeout) as r:
            if r.status != 200:
                self._check_limited(path, r.status, headers=r.headers)
                raise VolvoApiError(f"POST {path}: {r.status} {(await r.text())[:200]}")
            async for raw in r.content:
                line = raw.strip()
                if line:
                    yield json.loads(line)

    async def stream_parked_locations(self):
        """Yield each parked position Volvo pushes on StreamLastParkedLocations (a gRPC server stream).

        The first message is the current position, as the one-off read gets; any later one is a new parking spot.
        Each is {"longitude", "latitude", "timestamp"} like get_last_parked_location().
        """
        body = self._grpc_frame(self._pb_len_delim(1, self.vin.encode("ascii")))
        headers = await self._auth_headers()
        headers.update({"content-type": "application/grpc", "te": "trailers", "vin": self.vin})
        self._count(_PARKED_LOCATIONS)
        timeout = httpx.Timeout(15.0, read=STREAM_IDLE_TIMEOUT)
        try:
            async for parsed in self._parked_location_frames(body, headers, timeout):
                yield parsed
        except httpx.ReadTimeout as err:
            raise TimeoutError("parked-location stream silent for the read timeout") from err

    async def _parked_location_frames(self, body: bytes, headers: dict[str, str], timeout: httpx.Timeout):
        async with httpx.AsyncClient(http2=True, timeout=timeout) as cli:
            async with cli.stream("POST", await self._base() + _PARKED_LOCATIONS, headers=headers, content=body) as r:
                grpc_status = r.headers.get("grpc-status")
                self._check_limited(_PARKED_LOCATIONS, r.status_code, grpc_status, r.headers)
                if r.status_code != 200 or grpc_status not in (None, "0"):
                    raise VolvoApiError(f"{_PARKED_LOCATIONS}: HTTP {r.status_code}, grpc-status {grpc_status}")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    while len(buf) >= 5:
                        length = struct.unpack(">I", bytes(buf[1:5]))[0]
                        if len(buf) < 5 + length:
                            break
                        frame, buf = bytes(buf[5 : 5 + length]), buf[5 + length :]
                        parsed = _parse_parked_location_frame(frame)
                        if parsed:
                            yield parsed

    # -------- send to car --------

    @_command("Send destination")
    async def send_destination(self, latitude: float, longitude: float, name: str) -> dict[str, Any]:
        """Send a place to the car's navigation (SendPoi, see senpai.py). ``status`` is the last one Volvo gave.

        ok is False for a failure status or no reply at all. If Volvo only said "sent" or "delivered" before the
        stream ended or went quiet, ok is True: the place is on its way.
        """
        message = senpai.request(str(uuid.uuid4()), self.vin, latitude, longitude, name)
        headers = await self._auth_headers()
        headers.update({"content-type": "application/grpc", "te": "trailers", "vin": self.vin})
        url = await self._location_base() + senpai.PATH
        self._count(senpai.PATH)
        seen: list[tuple[dict[str, Any], bytes]] = []
        error = None
        try:
            async with asyncio.timeout(SEND_DESTINATION_TIMEOUT_S):
                await self._read_send_replies(url, headers, self._grpc_frame(message), seen)
        except (TimeoutError, httpx.TimeoutException):
            error = f"no final answer after {SEND_DESTINATION_TIMEOUT_S} s"
        except httpx.HTTPError as err:
            error = f"request failed: {type(err).__name__}"
        if not seen:
            return {"ok": False, "status": None, "error": error or "Volvo closed the connection without an answer"}
        reply, frame = seen[-1]
        status = reply["status"]
        ok = status == "success" or not senpai.finished(status)
        why = status.replace("_", " ") + (f" ({reply['message']})" if reply["message"] else "")
        return {"ok": ok, "status": status, "frames": [frame.hex()], **({} if ok else {"error": why})}

    async def _read_send_replies(
        self, url: str, headers: dict[str, str], body: bytes, seen: list[tuple[dict[str, Any], bytes]]
    ) -> None:
        """Add each SendPoi reply to ``seen`` until one ends the send or Volvo closes the stream."""
        async with httpx.AsyncClient(http2=True, timeout=SEND_DESTINATION_TIMEOUT_S) as cli:
            async with cli.stream("POST", url, headers=headers, content=body) as r:
                grpc_status = r.headers.get("grpc-status")
                self._check_limited(senpai.PATH, r.status_code, grpc_status, r.headers)
                if r.status_code != 200 or grpc_status not in (None, "0"):
                    raise VolvoApiError(f"{senpai.PATH}: HTTP {r.status_code}, grpc-status {grpc_status}")
                buf = b""
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    while len(buf) >= 5 and len(buf) >= 5 + int.from_bytes(buf[1:5], "big"):
                        end = 5 + int.from_bytes(buf[1:5], "big")
                        frame, buf = buf[5:end], buf[end:]
                        reply = senpai.reply(frame)
                        seen.append((reply, frame))
                        if senpai.finished(reply["status"]):
                            return

    async def _location_base(self) -> str:
        """The location (``c3_lbs``) host from the C3 host lookup, if it's Volvo's; else the C3 host."""
        base = await self._base()
        lbs = (self.c3_discovery or {}).get("c3_lbs") or {}
        host = str(lbs.get("grpcHost") or "").lower()
        if not host.endswith(".volvocars.com") or "/" in host:
            return base
        return f"https://{host}:{int(lbs.get('grpcPort') or 443)}"

    # -------- protobuf / gRPC bits (same as sync client) --------

    @staticmethod
    def _pb_len_delim(field: int, payload: bytes) -> bytes:
        tag = (field << 3) | 2
        out = bytearray()
        v = tag
        while True:
            byte = v & 0x7F
            v >>= 7
            if v:
                out.append(byte | 0x80)
            else:
                out.append(byte)
                break
        v = len(payload)
        while True:
            byte = v & 0x7F
            v >>= 7
            if v:
                out.append(byte | 0x80)
            else:
                out.append(byte)
                break
        out.extend(payload)
        return bytes(out)

    @staticmethod
    def _pb_varint(field: int, value: int) -> bytes:
        """A varint field: tag (field << 3 | 0) then the value."""
        out = bytearray()
        for v in (field << 3, value):
            while True:
                b = v & 0x7F
                v >>= 7
                if v:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    break
        return bytes(out)

    def record_command_failure(self, what: str, reason: str) -> None:
        """Show a command that was accepted as failed after all."""
        self._record_command(what, {"ok": False, "error": reason}, True)

    def _record_command(self, what: str, res: dict[str, Any], invocation: bool) -> None:
        result, message = command_outcome(res, invocation)
        self.last_command = {"command": what, "result": result, "message": message, "at": datetime.now(UTC)}
        if self.on_command is not None:
            try:
                self.on_command()
            except Exception as err:  # noqa: BLE001 - the sensor update must never break the command
                _LOGGER.debug("Couldn't update the last command: %s", err)

    @classmethod
    def _grpc_frame(cls, payload: bytes) -> bytes:
        return b"\x00" + struct.pack(">I", len(payload)) + payload

    async def _vin_only_grpc(self, path: str, *, timeout: float = 30.0) -> dict[str, Any]:
        vin_bytes = self.vin.encode("ascii")
        inner = self._pb_len_delim(1, vin_bytes)
        outer = self._pb_len_delim(1, inner)
        body = self._grpc_frame(outer)
        return await self._grpc_post(path, body, timeout=timeout)

    async def _chronos_set_int_grpc(
        self, path: str, value: int, *, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Chronos service "set" verb: {request: {id, vin, source: "mapp", time_zone: {1=offset}}, value: <int>}.

        Outer field 1 = Request msg, field 2 = the new value (varint).
        """
        @staticmethod
        def _varint(v: int) -> bytes:
            out = bytearray()
            while True:
                b = v & 0x7F
                v >>= 7
                if v:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        def _varint_fn(v: int) -> bytes:
            out = bytearray()
            while True:
                b = v & 0x7F
                v >>= 7
                if v:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        request_id = str(uuid.uuid4()).lower()
        # Request submessage (ChronosRequest): id(1) + vin(2) + source(3)="mapp" + time_zone(4)={1=offset minutes}
        meta = self._pb_len_delim(4, self._tz_pb())
        req = (
            self._pb_len_delim(1, request_id.encode("ascii"))
            + self._pb_len_delim(2, self.vin.encode("ascii"))
            + self._pb_len_delim(3, b"mapp")
            + meta
        )
        outer = self._pb_len_delim(1, req) + b"\x10" + _varint_fn(value)
        body = self._grpc_frame(outer)
        return await self._grpc_post(path, body, timeout=timeout)

    async def _chronos_set_target_soc_grpc(
        self,
        path: str,
        level: int,
        *,
        setting_type: int = 3,  # ChargeTargetLevelSettingType.CUSTOM
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Chronos "set" verb for SetTargetSoc: same Request envelope as
        _chronos_set_int_grpc, but with two varint fields on the outer
        message — batteryChargeTargetLevel (field 2) and settingType
        (field 3, 1=DAILY/2=LONG_TRIP/3=CUSTOM).
        """

        def _varint(v: int) -> bytes:
            out = bytearray()
            while True:
                b = v & 0x7F
                v >>= 7
                if v:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        request_id = str(uuid.uuid4()).lower()
        meta = self._pb_len_delim(4, self._tz_pb())
        req = (
            self._pb_len_delim(1, request_id.encode("ascii"))
            + self._pb_len_delim(2, self.vin.encode("ascii"))
            + self._pb_len_delim(3, b"mapp")
            + meta
        )
        outer = (
            self._pb_len_delim(1, req)
            + b"\x10" + _varint(level)  # field 2, varint
            + b"\x18" + _varint(setting_type)  # field 3, varint
        )
        body = self._grpc_frame(outer)
        return await self._grpc_post(path, body, timeout=timeout)

    async def _grpc_post(
        self, path: str, body: bytes, *, timeout: float = 30.0
    ) -> dict[str, Any]:
        headers = await self._auth_headers()
        headers.update(
            {
                "content-type": "application/grpc",
                "te": "trailers",
                "vin": self.vin,
            }
        )
        loop = asyncio.get_running_loop()
        # A car command (lock, unlock, climate, ...) normally answers in under 1 s: HTTP 200, one message
        # (request id, VIN, field 3 = 2) and the reply closes (15 Nov 2026). From 22:11 to 22:28 that evening
        # Volvo sent nothing at all, even in 120 s, and then recovered; the Volvo app still worked. A timeout now
        # returns {"ok": False, "timeout": True} and the lock entity reports it, instead of an unexpected error.
        if path.startswith("/invocation."):
            timeout = max(timeout, COMMAND_TIMEOUT_S)
        self._count(path)
        url = await self._base() + path
        t0 = time.monotonic()
        # What arrived so far. _do fills it while it reads, so it is still there when a timeout ends the read.
        prog: dict[str, Any] = {"http_status": None, "headers": {}, "buf": b"", "times": [], "headers_at": None}

        def _do() -> None:
            with httpx.Client(http2=True, timeout=timeout) as cli:
                with cli.stream("POST", url, headers=headers, content=body) as r:
                    prog["http_status"] = r.status_code
                    prog["headers"] = dict(r.headers)
                    prog["headers_at"] = round(time.monotonic() - t0, 1)
                    for chunk in r.iter_bytes():
                        prog["buf"] += chunk
                        prog["times"].append(round(time.monotonic() - t0, 1))

        def _frames(buf: bytes) -> list[bytes]:
            out, i = [], 0
            while i + 5 <= len(buf):
                length = struct.unpack(">I", buf[i + 1 : i + 5])[0]
                if i + 5 + length > len(buf):
                    break
                out.append(buf[i + 5 : i + 5 + length])
                i += 5 + length
            return out

        timed_out, error = False, None
        try:
            await loop.run_in_executor(None, _do)
        except httpx.TimeoutException:
            timed_out = True
        except httpx.HTTPError as err:
            error = f"request failed: {type(err).__name__}"
        waited = round(time.monotonic() - t0, 1)
        frames = _frames(prog["buf"])
        http_status = prog["http_status"]
        grpc_status = prog["headers"].get("grpc-status")
        grpc_message = prog["headers"].get("grpc-message")
        if http_status == 429 or grpc_status == _GRPC_RESOURCE_EXHAUSTED:
            self.rate_limit.hit(_retry_after(prog["headers"]))  # the command result below still reports the failure
        if path.startswith("/invocation.") or _is_chronos_command(path):
            # Kept at INFO while we learn what Volvo sends for a command (15 Nov 2026; chronos charging
            # commands added 28 Nov 2026).
            _LOGGER.info(
                "Volvo %s: HTTP %s (headers at %s s), grpc-status %s, frames %s at %s s, %s after %s s",
                path, http_status, prog["headers_at"], grpc_status, [f.hex() for f in frames], prog["times"],
                "TIMEOUT" if timed_out else (error or "closed"), waited,
            )
        if error:
            _LOGGER.warning("Volvo %s: %s", path, error)
            return {"ok": False, "timeout": False, "error": error}
        if timed_out:
            _LOGGER.warning(
                "Volvo %s: the reply did not end within %s s (HTTP %s, %d message(s) received).",
                path, waited, http_status, len(frames),
            )
            return {"ok": False, "timeout": True, "waited_s": waited, "http_status": http_status,
                    "frame_count": len(frames), "frames": [f.hex() for f in frames],
                    "error": f"no final answer from the car after {waited:.0f} s"}
        refusal = command_refusal(frames) if path.startswith("/invocation.") else chronos_refusal(path, frames)
        if refusal:
            _LOGGER.warning("Volvo %s: the car refused the command: %s", path, refusal)
        return {
            "ok": http_status == 200 and (grpc_status in (None, "0")) and not refusal,
            **({"error": refusal} if refusal else {}),
            "http_status": http_status,
            "grpc_status": grpc_status,
            "grpc_message": grpc_message,
            "frame_count": len(frames),
            "frames": [f.hex() for f in frames],
        }

    # -------- request body templates --------

    def _tz_offset_minutes(self) -> int:
        """The car owner's UTC offset now, in minutes (660 in Sydney summer), from Home Assistant's time zone.

        ChronosRequest field 4 is ``time_zone {offset_minutes}``; the server stores it with every time it is sent
        (the XC40's charge timer and climate timers come back with 660). This used to be fixed at 600, which put
        times an hour out during daylight saving.
        """
        offset = self.local_now().utcoffset()
        return int(offset.total_seconds() // 60) if offset is not None else 0

    def _tz_pb(self) -> bytes:
        """TimeZone message: field 1 = offset minutes (int32; a negative value is a 10-byte varint)."""
        value = self._tz_offset_minutes() & 0xFFFFFFFFFFFFFFFF
        out = bytearray(b"\x08")
        while True:
            b = value & 0x7F
            value >>= 7
            if value:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    def _chronos_request_pb(self) -> bytes:
        """ChronosRequest as raw protobuf: id, vin, source "mapp", time zone."""
        return (
            self._pb_len_delim(1, str(uuid.uuid4()).lower().encode("ascii"))
            + self._pb_len_delim(2, self.vin.encode("ascii"))
            + self._pb_len_delim(3, b"mapp")
            + self._pb_len_delim(4, self._tz_pb())
        )

    def _vid_body(self) -> dict[str, str]:
        return {"vin": self.vin, "id": str(uuid.uuid4())}

    def _chronos_body(self) -> dict[str, Any]:
        return {
            "request": {
                "id": str(uuid.uuid4()),
                "vin": self.vin,
                "source": "c3-package",
            }
        }

    # =====================================================================
    # PUBLIC API
    # =====================================================================

    async def list_cars(self) -> list[dict[str, Any]]:
        return await self._json_get("/car-information/car")

    async def get_battery(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.battery.BatteryService/GetBattery",
            self._vid_body(),
        )

    async def get_battery_field_32(self) -> int | None:
        """Battery field 32, the number of charging phases (see chronos.battery_field_32_from_reply)."""
        return chronos.battery_field_32_from_reply(await self._grpc_first_frame(_BATTERY, self._battery_request()))

    async def describe_battery(self) -> Any:
        """The battery as the car sends it, field by field, with what the JSON reply leaves out (for diagnostics)."""
        reply = await self.read_raw(_BATTERY, self._battery_request())
        return reply.get("unknown_3", "no battery in the reply") if isinstance(reply, dict) else reply

    def _battery_request(self) -> bytes:
        """VehicleRequest: 1 = id, 2 = vin."""
        body = self._vid_body()
        return self._pb_len_delim(1, body["id"].encode("ascii")) + self._pb_len_delim(2, body["vin"].encode("ascii"))

    async def get_fuel(self) -> dict[str, Any] | None:
        """Fuel amount, fuel range and average fuel consumption (petrol, diesel and plug-in hybrid cars).

        Fields as in the app's ``vehiclestates.fuel.Fuel``: ``fuelAmountLiters``, ``distanceToEmptyKm``,
        ``averageFuelConsumptionLitersPer100Km`` (manual trip) and ``...Automatic``. Thanks to the XC90 T8
        owner in seiken27/ha-volvo-au#9 who found and tested it. Not called on an electric car.
        """
        if not self.has_fuel:
            return None
        return await self._ndjson_first_frame(
            "/services.vehiclestates.fuel.FuelService/GetFuel",
            self._vid_body(),
        )

    async def get_engine_remote_start(self) -> dict[str, Any] | None:
        """Engine remote start status and the reason a start was refused. Not called on an electric car."""
        if not self.supports_engine_remote_start:
            return None
        return await self._ndjson_first_frame(
            "/services.vehiclestates.engineremotestart.EngineRemoteStartService/GetEngineRemoteStart",
            self._vid_body(),
        )

    async def get_odometer(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.odometer.OdometerService/GetOdometer",
            self._vid_body(),
        )

    async def get_exterior(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.exterior.ExteriorService/GetExterior",
            self._vid_body(),
        )

    async def get_health(self) -> dict[str, Any]:
        reply = await self._ndjson_first_frame(_HEALTH, self._vid_body())
        record = reply.get("health") if isinstance(reply, dict) else None
        if isinstance(record, dict) and self.reports_12v_level is not False:
            await self._add_12v_level(record)
        return reply

    async def _add_12v_level(self, record: dict[str, Any]) -> None:
        """Add the 12V battery charge, which the JSON reply leaves out, to a health record.

        A car that doesn't send it on the first successful read isn't asked again until a restart.
        """
        try:
            level = chronos.health_12v_level_from_reply(
                await self._grpc_first_frame(_HEALTH, self._battery_request())
            )
        except Exception as exc:  # noqa: BLE001 - an extra detail: it must never disturb the health readings
            _LOGGER.debug("Reading the 12V battery level failed: %s", exc)
            record["lowVoltageBatteryLevelUnread"] = True
            return
        if level is None:
            self.reports_12v_level = self.reports_12v_level or False
            return
        self.reports_12v_level = True
        record["lowVoltageBatteryLevel"] = level

    async def get_availability(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.availability.AvailabilityService/GetAvailability",
            self._vid_body(),
        )

    async def get_parking_climatization(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.parkingclimatization."
            "ParkingClimatizationService/GetParkingClimatization",
            self._vid_body(),
        )

    async def get_pre_cleaning(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/services.vehiclestates.precleaning.PreCleaningService/GetPreCleaning",
            self._vid_body(),
        )

    async def get_last_parked_location(self) -> dict[str, Any] | None:
        """Read the most recent parked GPS coordinate via gRPC streaming.

        Returns {"longitude": float, "latitude": float, "timestamp": int} or None.
        """
        try:
            frame = await self._grpc_first_frame(_PARKED_LOCATIONS, self._pb_len_delim(1, self.vin.encode("ascii")))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("parked-location stream failed: %s", exc)
            return None
        if not frame:
            return None

        # Decode {1: vin, 2: {1: lon double, 2: lat double, 3: {1: secs, 2: nanos}}}
        return _parse_parked_location_frame(frame)

    async def probe_last_known_location(self, parked: dict[str, Any] | None) -> dict[str, Any]:
        """Whether the car answers with its live position, for diagnostics. Never returns the position itself."""
        frame = await self._grpc_first_frame(_LAST_KNOWN_LOCATION, self._pb_len_delim(1, self.vin.encode("ascii")))
        return describe_known_location(frame, parked, time.time())

    async def get_software_info(self) -> dict[str, Any] | None:
        """Read OTA software info (server-streaming gRPC, first frame only).

        Returns a dict with at least {version, title, ref_code, ...} or None.
        """
        payload = self._pb_len_delim(1, self.vin.encode("ascii")) + self._pb_len_delim(
            2, b"en-GB"
        )
        try:
            frame = await self._grpc_first_frame("/ota_mobcache.OtaDiscoveryService/GetSoftwareInfo", payload)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("software-info stream failed: %s", exc)
            return None
        if not frame:
            return None
        parsed = _parse_software_info_frame(frame)
        _LOGGER.debug(
            "GetSoftwareInfo frame len=%d, parsed=%s", len(frame), parsed
        )
        return parsed

    # ----- OTA install scheduling (ota_mobcache.SchedulerService; same messages as the Polestar app) -----

    _OTA_SCHEDULER = "/ota_mobcache.SchedulerService/"

    async def _grpc_first_frame(self, path: str, payload: bytes, *, timeout: float = 20.0) -> bytes | None:
        """POST a gRPC request and return the first reply message (enough for a server stream that stays open)."""
        body = self._grpc_frame(payload)
        headers = await self._auth_headers()
        headers.update({"content-type": "application/grpc", "te": "trailers", "vin": self.vin})
        loop = asyncio.get_running_loop()

        self._count(path)
        url = await self._base() + path

        def _do() -> bytes | None:
            with httpx.Client(http2=True, timeout=timeout) as cli:
                with cli.stream("POST", url, headers=headers, content=body) as r:
                    grpc_status = r.headers.get("grpc-status")
                    self._check_limited(path, r.status_code, grpc_status, r.headers)
                    if r.status_code != 200 or (grpc_status not in (None, "0")):
                        raise VolvoApiError(
                            f"{path} failed: HTTP {r.status_code}, grpc-status {grpc_status} "
                            f"{r.headers.get('grpc-message') or ''}".strip()
                        )
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) >= 5:
                            length = struct.unpack(">I", bytes(buf[1:5]))[0]
                            if len(buf) >= 5 + length:
                                return bytes(buf[5 : 5 + length])
                    return None

        return await loop.run_in_executor(None, _do)

    async def get_ota_schedule(self) -> dict[str, Any] | None:
        """The install schedule the app shows: {status, scheduled_time, software_id, set_by}, or None."""
        try:
            frame = await self._grpc_first_frame(
                self._OTA_SCHEDULER + "GetSchedule", self._pb_len_delim(1, self.vin.encode("ascii"))
            )
        except (VolvoApiError, httpx.HTTPError) as exc:
            _LOGGER.debug("OTA schedule read failed: %s", exc)
            return None
        return ota.parse_scheduler_reply(frame) if frame else None

    async def _ota_command(self, method: str, payload: bytes) -> dict[str, Any] | None:
        try:
            frame = await self._grpc_first_frame(self._OTA_SCHEDULER + method, payload, timeout=30.0)
        finally:
            self._tiers.invalidate("software_info", "ota_schedule")
        return ota.parse_scheduler_reply(frame) if frame else None

    async def ota_schedule(self, software_id: str, relative_seconds: int = 0) -> dict[str, Any] | None:
        """Schedule the install ``relative_seconds`` from now (ScheduleRequest: vin 1, relativeTime 2, softwareId 3)."""
        payload = (
            self._pb_len_delim(1, self.vin.encode("ascii"))
            + self._pb_varint(2, max(0, int(relative_seconds)))
            + self._pb_len_delim(3, software_id.encode())
        )
        return await self._ota_command("Schedule", payload)

    async def ota_install_now(self, software_id: str) -> dict[str, Any] | None:
        """Start the install now (InstallNowRequest: vin 1, softwareId 2)."""
        payload = self._pb_len_delim(1, self.vin.encode("ascii")) + self._pb_len_delim(2, software_id.encode())
        return await self._ota_command("InstallNow", payload)

    async def ota_cancel_schedule(self, software_id: str) -> dict[str, Any] | None:
        """Cancel a scheduled install (CancelScheduleRequest: vin 1, softwareId 2)."""
        payload = self._pb_len_delim(1, self.vin.encode("ascii")) + self._pb_len_delim(2, software_id.encode())
        return await self._ota_command("CancelSchedule", payload)

    async def get_weather_report(self) -> dict[str, Any] | None:
        """Read Volvo's weather report for the car's location.

        Returns {temperature_c, timestamp_ms, condition_code} or None.
        Volvo serves this to the iOS app to show outside temperature.
        """
        try:
            frame = await self._grpc_first_frame(
                "/weather.WeatherService/GetWeatherReport", self._pb_len_delim(1, self.vin.encode("ascii")), timeout=15
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("weather-report stream failed: %s", exc)
            return None
        if not frame:
            return None
        return _parse_weather_report_frame(frame)

    async def _base(self) -> str:
        """The C3 host to send requests to: looked up once (the first time it's needed), else the built-in one."""
        if self.c3_discovery is None:
            async with self._host_lock:
                if self.c3_discovery is None:
                    await self.look_up_c3_host()
        return self.api_base

    async def look_up_c3_host(self) -> dict[str, Any]:
        """Ask Volvo's C3 host lookup which host this account belongs to, as Polestar C3 and the Volvo Cars app do.

        Uses the host it gives; if the lookup fails or gives something unexpected, keeps the built-in API_BASE.
        The answer is kept for diagnostics. Never raises.
        """
        try:
            headers = await self._auth_headers()
            headers["Accept"] = discovery.ACCEPT
            self._count("cnepmob")
            async with self._session.get(
                discovery.URL, headers=headers, timeout=aiohttp.ClientTimeout(total=15)
            ) as r:
                if r.status != 200:
                    result = {"ok": False, "http_status": r.status, "body": (await r.text())[:200]}
                else:
                    result = discovery.summary(await r.json(content_type=None), API_BASE)
        except Exception as err:  # noqa: BLE001 - the built-in host still works if the lookup doesn't
            result = {"ok": False, "error": f"{type(err).__name__}: {err}"}
        self.api_base = discovery.base_url(result) or API_BASE
        result["using"] = self.api_base
        self.c3_discovery = result
        if self.api_base == API_BASE:
            _LOGGER.debug("Volvo C3 host: %s (lookup: %s)", self.api_base, result)
        else:
            _LOGGER.info("Volvo C3 host lookup gives %s, instead of the built-in %s", self.api_base, API_BASE)
        return result

    async def get_air_quality(self) -> dict[str, Any]:
        """Outside air quality and pollen at the car's location (see air_quality.py); ``{}`` when there is none.

        A 403 or 404 (not offered for this car or market) is also ``{}``, and it isn't asked again for a day (or
        until the Refresh button), like Polestar C3's unsupported re-probe.
        """
        if time.monotonic() < getattr(self, "_air_quality_off_until", 0.0):
            return {}
        headers = await self._auth_headers()
        headers.update({"Accept": "application/json", "Accept-Language": "en", "vin": self.vin})
        self._count(air_quality.PATH)
        url = await self._base() + air_quality.PATH.format(vin=self.vin)
        async with self._session.get(url, headers=headers, timeout=READ_TIMEOUT) as r:
            if r.status in (403, 404):
                _LOGGER.debug("air quality not offered for this car (%s); asking again in a day", r.status)
                self._air_quality_off_until = time.monotonic() + _AIR_QUALITY_RETRY_SECONDS
                return {}
            if r.status != 200:
                self._check_limited(air_quality.PATH, r.status, headers=r.headers)
                raise VolvoApiError(f"GET {air_quality.PATH}: {r.status}")
            return air_quality.parse(await r.json(content_type=None))

    async def get_target_soc(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/chronos.services.v1.TargetSocService/GetTargetSoc",
            self._chronos_body(),
        )

    async def get_charge_now_state(self) -> dict[str, Any]:
        """Whether charge now overrides the charge timer: {overrideChargeTimerState, enabledOverrideChargeTimerAction}."""
        return await self._ndjson_first_frame(
            "/chronos.services.v1.ChargeNowService/GetEnabledOverrideChargeTimerAction",
            self._chronos_body(),
        )

    async def get_data_sharing(self) -> dict[str, bool] | None:
        """The "share remote function data" consent: {enabled, car_in_sync, read_only}. Raw gRPC (a server stream)."""
        frame = await self._grpc_first_frame(
            "/userServices.PrivacySettings/GetRemoteFunctionDataSharing",
            self._pb_len_delim(1, self.vin.encode("ascii")),
        )
        return chronos.data_sharing_from_reply(frame)

    async def get_software_installed(self) -> dict[str, Any]:
        """From the gRPC car record, re-read every 6 hours and right after an install. The REST record lacks these.

        {"installed_at": epoch seconds or None (field 92, car_software_updated_at), "version": the installed software
        version or None (field 9), "avg_consumption_bug": True when Volvo flags the average electric consumption as
        wrong, or None, "charging_inlet": {inlet_type, supports_ac_charging, supports_dc_charging} or {}}.
        """
        frame = await self._grpc_first_frame("/car_information.CarInformation/GetMyCars", b"")
        return {
            "installed_at": chronos.installed_at_from_my_cars(frame, self.vin),
            "version": chronos.installed_version_from_my_cars(frame, self.vin),
            "avg_consumption_bug": chronos.avg_consumption_bug_from_my_cars(frame, self.vin),
            "charging_inlet": chronos.charging_inlet_from_my_cars(frame, self.vin),
        }

    def software_install_completed(self) -> None:
        """An OTA install just finished: re-read the install time on the next poll instead of within 6 hours."""
        self._tiers.invalidate("software_installed")

    async def read_raw(self, path: str, payload: bytes, *, timeout: float = 10.0) -> Any:
        """One raw gRPC reply from a read-only method, described field by field (for diagnostics)."""
        if not path.rsplit("/", 1)[-1].startswith(("Get", "Stream", "is")):
            raise ValueError(f"{path} is not a read")
        frame = await self._grpc_first_frame(path, payload, timeout=timeout)
        return chronos.describe(frame) if frame else "no reply message"

    async def get_car_images(self) -> dict[str, Any] | None:
        """Every picture of the car in one request (see images.py). ``None`` when Volvo sends none."""
        reply = await self.read_raw(
            "/visualizationprovider.ImageUrlService/GetImageUrlCollections", self._pb_len_delim(1, self.vin.encode("ascii"))
        )
        return images.parse(reply)

    def stream_errors(self):
        """The chronos error stream: silent until a charging or climate timer change can't be applied."""
        return self.stream_ndjson("/chronos.services.v1.ErrorService/GetErrors", self._chronos_body())

    async def get_amp_limit(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/chronos.services.v1.AmpLimitService/GetAmpLimit",
            self._chronos_body(),
        )

    @_command("Lock")
    async def lock(self) -> dict[str, Any]:
        return await self._vin_only_grpc("/invocation.InvocationService/Lock")

    @_command("Unlock")
    async def unlock(self) -> dict[str, Any]:
        return await self._vin_only_grpc("/invocation.InvocationService/Unlock")

    @_command("Unlock boot")
    async def unlock_tailgate(self) -> dict[str, Any]:
        """Unlock the tailgate only (target=1)."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + b"\x10\x01"  # field 2 varint = 1
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/Unlock", body
        )

    @_command(START_CLIMATE)
    async def climatization_start(
        self, temperature: float | None = None, seats: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Start parking climatization (default ~5min runtime).

        ``temperature`` and ``seats`` (see climate.py) are only sent for cars that support those settings.
        """
        body = self._grpc_frame(climate.start_message(self.vin, temperature, seats))
        return await self._grpc_post(
            "/invocation.InvocationService/ClimatizationStart", body
        )

    @_command("Stop climate")
    async def climatization_stop(self) -> dict[str, Any]:
        return await self._vin_only_grpc(
            "/invocation.InvocationService/ClimatizationStop"
        )

    @_command("Start air purification")
    async def precleaning_start(self) -> dict[str, Any]:
        """Start air purification."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + b"\x10\x01"  # f2 varint 1
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/PreCleaning", body
        )

    @_command("Stop air purification")
    async def precleaning_stop(self) -> dict[str, Any]:
        return await self._vin_only_grpc(
            "/invocation.InvocationService/PreCleaning"
        )

    @_command("Flash lights")
    async def flash(self) -> dict[str, Any]:
        """Flash the side markers (HonkFlash mode=2)."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + b"\x10\x02"  # f2 varint = 2
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/HonkFlash", body
        )

    @_command("Horn")
    async def honk(self) -> dict[str, Any]:
        """Sound the horn only (HonkFlash mode=1)."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + b"\x10\x01"  # f2 varint = 1
        return await self._grpc_post("/invocation.InvocationService/HonkFlash", self._grpc_frame(outer))

    @_command(lambda open: "Open windows" if open else "Close windows")
    async def window_control(self, open: bool) -> dict[str, Any]:
        """Control windows (open or close).
        
        Sends a WindowControl command to the vehicle.
        """
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        mode = b"\x10\x01" if open else b"\x10\x02"  # f2 enum: 1=OPEN_ALL, 2=CLOSE_ALL
        outer = self._pb_len_delim(1, inner) + mode
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/WindowControl", body
        )

    @_command(lambda open: "Open sunroof" if open else "Close sunroof")
    async def sunroof_control(self, open: bool) -> dict[str, Any]:
        """Open or close the sunroof (SunroofControl; f2 enum: 1=OPEN, 2=CLOSE)."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + (b"\x10\x01" if open else b"\x10\x02")
        return await self._grpc_post("/invocation.InvocationService/SunroofControl", self._grpc_frame(outer))

    @_command("Start engine")
    async def engine_remote_start(self) -> dict[str, Any]:
        """Start the engine remotely (EngineStartRequest {1 request, 2 start = true, 3 runtime_minutes})."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + self._pb_varint(2, 1)
        if self.engine_runtime_minutes:
            outer += self._pb_varint(3, int(self.engine_runtime_minutes))
        self._tiers.invalidate("engine_remote_start")
        return await self._grpc_post("/invocation.InvocationService/EngineStart", self._grpc_frame(outer))

    @_command("Stop engine")
    async def engine_remote_stop(self) -> dict[str, Any]:
        """Stop a remote engine start: the same request with start = false (a proto3 false is not sent)."""
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner)
        self._tiers.invalidate("engine_remote_start")
        return await self._grpc_post("/invocation.InvocationService/EngineStart", self._grpc_frame(outer))

    @_command("Lock with reduced alarm")
    async def reduced_alarm(self) -> dict[str, Any]:
        """Lock with reduced alarm level (CarLockRequest alarm_level=2).
        
        Sends a Lock command with ALARM_LEVEL_REDUCED (2) via CarLockRequest.
        """
        # CarLockRequest: field 1=feedback (FEEDBACK_IDLE=1), field 2=alarm_level (ALARM_LEVEL_REDUCED=2)
        # feedback=1 (varint): tag=0x08, value=0x01
        # alarm_level=2 (varint): tag=0x10, value=0x02
        car_lock_req = b"\x08\x01\x10\x02"
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        outer = self._pb_len_delim(1, inner) + self._pb_len_delim(2, car_lock_req)
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/Lock", body
        )

    @_command(lambda open: "Open boot" if open else "Close boot")
    async def tailgate_control(self, open: bool) -> dict[str, Any]:
        """Control the tailgate (open or close).
        
        Sends a TailgateControl command to the vehicle.
        """
        inner = self._pb_len_delim(1, self.vin.encode("ascii"))
        mode = b"\x10\x01" if open else b"\x10\x02"  # f2 enum: 1=OPEN_TAILGATE, 2=CLOSE_TAILGATE
        outer = self._pb_len_delim(1, inner) + mode
        body = self._grpc_frame(outer)
        return await self._grpc_post(
            "/invocation.InvocationService/TailgateControl", body
        )

    async def _charge_now(self, verb: str) -> dict[str, Any]:
        """Both charge now requests are {1 = ChronosRequest}, as the Volvo app sends them, not the VIN alone."""
        body = self._grpc_frame(self._pb_len_delim(1, self._chronos_request_pb()))
        return await self._grpc_post(f"/chronos.services.v1.ChargeNowService/{verb}", body)

    @_command("Start charging", invocation=False)
    async def charge_start(self) -> dict[str, Any]:
        """Start charging the vehicle (ChargeNowService/StartOverrideChargeTimer)."""
        return await self._charge_now("StartOverrideChargeTimer")

    @_command("Stop charging", invocation=False)
    async def charge_stop(self) -> dict[str, Any]:
        """Stop charging the vehicle (ChargeNowService/StopOverrideChargeTimer)."""
        return await self._charge_now("StopOverrideChargeTimer")

    @_command("Honk and flash")
    async def honk_and_flash(self) -> dict[str, Any]:
        """Honk horn and flash side markers (HonkFlash, no mode field = default)."""
        return await self._vin_only_grpc(
            "/invocation.InvocationService/HonkFlash"
        )

    @_command("Set amp limit", invocation=False)
    async def set_amp_limit(self, amps: int) -> dict[str, Any]:
        """Set the AC charge current limit, in amps (the car record gives the range)."""
        if not 1 <= amps <= 100:
            raise ValueError(f"amps out of range: {amps}")
        try:
            return await self._chronos_set_int_grpc(
                "/chronos.services.v1.AmpLimitService/SetAmpLimit", amps
            )
        finally:
            self._tiers.invalidate("amp_limit")

    @_command("Set target SoC", invocation=False)
    async def set_target_soc(self, level: int, setting_type: int = 3) -> dict[str, Any]:
        """Set the charge target state-of-charge (1-100%).

        Writes settingType=CUSTOM (3) unless told otherwise; the Target SoC mode select sends DAILY (1) or
        LONG_TRIP (2) on cars with presets. The car only honours a manually
        entered target level while the setting type is CUSTOM (DAILY/LONG_TRIP
        targets come from the car's own schedule); see the field-2/field-3
        layout documented in unofficial-polestar-api's target_soc.py
        (kildahldev/unofficial-polestar-api).
        """
        if not 1 <= level <= 100:
            raise ValueError(f"target SoC out of range: {level}")
        try:
            return await self._chronos_set_target_soc_grpc(
                "/chronos.services.v1.TargetSocService/SetTargetSoc", level, setting_type=setting_type
            )
        finally:
            self._tiers.invalidate("target_soc")

    @_command("Set charging schedule", invocation=False)
    async def set_global_charge_timer(
        self,
        *,
        start_hour: int,
        start_minute: int,
        end_hour: int,
        end_minute: int,
        enabled: bool,
    ) -> dict[str, Any]:
        """Set the daily charging window."""
        def _varint(v: int) -> bytes:
            out = bytearray()
            while True:
                b = v & 0x7F
                v >>= 7
                if v:
                    out.append(b | 0x80)
                else:
                    out.append(b)
                    return bytes(out)

        def _time_msg(h: int, m: int) -> bytes:
            # Protobuf default: omit zero values
            out = b""
            if h:
                out += b"\x08" + _varint(h)  # field 1 varint
            if m:
                out += b"\x10" + _varint(m)  # field 2 varint
            return out

        request_id = str(uuid.uuid4()).lower()
        meta = self._pb_len_delim(4, self._tz_pb())
        req = (
            self._pb_len_delim(1, request_id.encode("ascii"))
            + self._pb_len_delim(2, self.vin.encode("ascii"))
            + self._pb_len_delim(3, b"mapp")
            + meta
        )
        start_pb = self._pb_len_delim(1, _time_msg(start_hour, start_minute))
        end_pb = self._pb_len_delim(2, _time_msg(end_hour, end_minute))
        enabled_pb = b"\x18" + _varint(1 if enabled else 0)  # field 3 varint
        timer = start_pb + end_pb + enabled_pb
        outer = self._pb_len_delim(1, req) + self._pb_len_delim(2, timer)
        body = self._grpc_frame(outer)
        try:
            return await self._grpc_post(
                "/chronos.services.v2.GlobalChargeTimerService/SetGlobalChargeTimer", body
            )
        finally:
            self._tiers.invalidate("global_charge_timer")

    async def get_global_charge_timer(self) -> dict[str, Any]:
        return await self._ndjson_first_frame(
            "/chronos.services.v2.GlobalChargeTimerService/GetGlobalChargeTimerStream",
            self._chronos_body(),
        )

    # ----- saved charge locations (chronos ChargeLocationService) -----

    async def get_charge_locations(self) -> dict[str, Any]:
        """Saved charge locations, only the lists (an empty reply still has id and vin, which would count as data)."""
        reply = await self._ndjson_first_frame(
            "/chronos.services.v1.ChargeLocationService/GetChargeLocations", self._chronos_body()
        )
        return {
            key: reply.get(key) or []
            for key in ("chargeLocations", "pendingChargeLocations", "pendingDeleteChargeLocations")
        }

    async def get_at_charge_location(self) -> dict[str, Any] | None:
        """Which saved location the car is at: {status, locationId ("" when at none), arrivedAtTimestamp}.

        Only asked once the car has a saved location (from the cached list, so the first poll after a restart
        skips it). The XC40 answers SUCCESS with an empty locationId while it has none.
        """
        locations = self._tiers.cached("charge_locations")[1] or {}
        if not (locations.get("chargeLocations") or locations.get("pendingChargeLocations")):
            return None
        return await self._ndjson_first_frame(
            "/chronos.services.v1.ChargeLocationService/isAtALocation", self._chronos_body()
        )

    async def _charge_location_change(self, verb: str, fields: bytes) -> dict[str, Any]:
        """Send one ChargeLocationService change: {1 = ChronosRequest, then the verb's own fields}."""
        outer = self._pb_len_delim(1, self._chronos_request_pb()) + fields
        try:
            return await self._grpc_post(
                f"/chronos.services.v1.ChargeLocationService/{verb}", self._grpc_frame(outer)
            )
        finally:
            self._tiers.invalidate("charge_locations")
            self._tiers.invalidate("at_charge_location")

    @_command("Create charge location", invocation=False)
    async def create_charge_location(
        self, alias: str, *, amp_limit: int = 0, minimum_soc: int = 0, optimised_charging: bool = False
    ) -> dict[str, Any]:
        """Save the car's current position as a charge location (CreateAtTheCarLocation, EXPERIMENTAL).

        Fields as in the Polestar app: 2 alias, 3 amp limit (0 = none), 4 minimum SoC, 5 optimised charging.
        """
        fields = self._pb_len_delim(2, alias.encode("utf-8"))
        if amp_limit:
            fields += self._pb_varint(3, amp_limit)
        if minimum_soc:
            fields += self._pb_varint(4, minimum_soc)
        if optimised_charging:
            fields += self._pb_varint(5, 1)
        return await self._charge_location_change("CreateAtTheCarLocation", fields)

    @_command(lambda *args, what="Update charge location", **kwargs: what, invocation=False)
    async def update_charge_location(
        self, location_id: str, setting: str, value: Any, *, what: str = "Update charge location"
    ) -> dict[str, Any]:
        """Change one setting of a saved charge location: {2 = location id, 3 = new value} (EXPERIMENTAL)."""
        verbs = {
            "alias": "UpdateAlias",
            "amp_limit": "UpdateAmpLimit",
            "minimum_soc": "UpdateMinimumSoc",
            "optimised_charging": "UpdateOptimizedSetting",
        }
        fields = self._pb_len_delim(2, location_id.encode("utf-8"))
        if setting == "alias":
            fields += self._pb_len_delim(3, str(value).encode("utf-8"))
        else:
            fields += self._pb_varint(3, int(value))
        return await self._charge_location_change(verbs[setting], fields)

    @_command("Delete charge location", invocation=False)
    async def delete_charge_location(self, location_id: str) -> dict[str, Any]:
        """Delete a saved charge location (DeleteLocation {2 = location id}, EXPERIMENTAL)."""
        return await self._charge_location_change(
            "DeleteLocation", self._pb_len_delim(2, location_id.encode("utf-8"))
        )

    # ----- parking climate timers (chronos ParkingClimateTimerService) -----

    async def get_climate_timers(self) -> dict[str, Any] | None:
        """Timers as the gateway sends them: parkingClimateTimers, pendingParkingClimateTimers, pendingDelete...

        Not called on a car whose record says it has no weekday timers (the coordinator clears supports_climate_timers).
        """
        if not self.supports_climate_timers:
            return None
        return await self._ndjson_first_frame(
            "/chronos.services.v1.ParkingClimateTimerService/GetTimers", self._chronos_body()
        )

    @_command(lambda *args, what="Set climate timer", **kwargs: what, invocation=False)
    async def set_climate_timer(
        self, *, timer_id: str, index: int, hour: int, minute: int, activated: bool, repeat: bool,
        weekdays: list[int], what: str = "Set climate timer",
    ) -> dict[str, Any]:
        """Create (empty ``timer_id``) or update one timer: SetTimers {1 request, 2 ParkingClimateTimer}.

        ParkingClimateTimer: 1 timer_id, 2 index, 3 ready_at {1 hour, 2 minute}, 4 activated, 5 repeat,
        6 weekdays (packed, MONDAY 1 .. SUNDAY 7).

        Every field is sent, false and 0 included. The server treats a missing field as "keep the old value", so a
        timer sent without ``activated`` stayed switched on (XC40, 5 Dec 2026). Polestar C3 always sent them.
        """
        ready_at = self._pb_varint(1, hour) + self._pb_varint(2, minute)
        timer = (
            (self._pb_len_delim(1, timer_id.encode("ascii")) if timer_id else b"")
            + self._pb_varint(2, index)
            + self._pb_len_delim(3, ready_at)
            + self._pb_varint(4, 1 if activated else 0)
            + self._pb_varint(5, 1 if repeat else 0)
        )
        if weekdays:
            timer += self._pb_len_delim(6, bytes(weekdays))  # packed varints; 1..7 are one byte each
        outer = self._pb_len_delim(1, self._chronos_request_pb()) + self._pb_len_delim(2, timer)
        try:
            return await self._grpc_post(
                "/chronos.services.v1.ParkingClimateTimerService/SetTimers", self._grpc_frame(outer)
            )
        finally:
            self._tiers.invalidate("climate_timers")

    @_command("Delete climate timer", invocation=False)
    async def delete_climate_timer(self, timer_id: str) -> dict[str, Any]:
        """DeleteTimer {1 request, 2 timer_id}."""
        outer = self._pb_len_delim(1, self._chronos_request_pb()) + self._pb_len_delim(2, timer_id.encode("ascii"))
        try:
            return await self._grpc_post(
                "/chronos.services.v1.ParkingClimateTimerService/DeleteTimer", self._grpc_frame(outer)
            )
        finally:
            self._tiers.invalidate("climate_timers")

    async def get_climate_timer_settings(self) -> dict[str, Any] | None:
        """The settings every climate timer uses (see timer_settings.py). Only for cars whose record has them."""
        if not (self.supports_climate_timers and self.supports_timer_settings):
            return None
        return await self._ndjson_first_frame(
            "/chronos.services.v1.ParkingClimateTimerService/GetTimerSettings", self._chronos_body()
        )

    @_command("Set climate timer settings", invocation=False)
    async def set_climate_timer_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """SetTimerSettings {1 request, 2 TimerSettings}, every field sent (see timer_settings.encode)."""
        outer = self._pb_len_delim(1, self._chronos_request_pb()) + self._pb_len_delim(2, timer_settings.encode(settings))
        try:
            return await self._grpc_post(
                "/chronos.services.v1.ParkingClimateTimerService/SetTimerSettings", self._grpc_frame(outer)
            )
        finally:
            self._tiers.invalidate("climate_timer_settings")

    # ----- driving journal (trips) -----

    def expect_new_trip(self) -> None:
        """A trip just ended: look for it in the journal every 30 s for a while, not every 15 minutes."""
        self._trip_expect_until = time.monotonic() + 1200

    async def get_trips(
        self, *, quantity: int | None = None, start: datetime | None = None, stop: datetime | None = None,
        with_coordinates: bool = False,
    ) -> list[dict[str, Any]]:
        """Trips from the journal, newest first. Raises VolvoApiError when the journal is not available."""
        params: dict[str, Any] = {}
        if quantity:
            params["quantity"] = quantity
        if start:
            params["startDate"] = journal.iso_utc(start)
        if stop:
            params["stopDate"] = journal.iso_utc(stop)
        path = journal.TRIPS_PATH.format(vin=self.vin) + (f"?{urlencode(params)}" if params else "")
        return journal.parse_trips(await self._json_get(path, with_vin=True), with_coordinates=with_coordinates)

    async def get_last_trip(self) -> dict[str, Any] | None:
        """The newest trip, cached: every 15 minutes, or every 30 s while a just-ended trip is awaited."""
        if not self.supports_journal:
            return None
        now = time.monotonic()
        wait = 30.0 if now < self._trip_expect_until else 900.0
        if self._last_trip_at and now - self._last_trip_at < wait:
            return self._last_trip
        trips = await self.get_trips(quantity=1)
        trip = trips[0] if trips else None
        if trip and self._last_trip and trip["id"] != self._last_trip["id"]:
            self._trip_expect_until = 0.0  # the new trip arrived
        self._last_trip, self._last_trip_at = trip or self._last_trip, now
        return self._last_trip

    async def get_trips_month(self) -> dict[str, Any] | None:
        """Totals since the start of this month, cached 15 minutes (and re-read when a new trip arrives or the month turns)."""
        if not self.supports_journal:
            return None
        now = self.local_now()
        start = journal.month_start(now)
        key = (start, (self._last_trip or {}).get("id"))
        mono = time.monotonic()
        if self._month is not None and key == self._month_key and mono - self._month_at < 900:
            return self._month
        summary = await self.get_trips_summary(start, now)
        summary["month_start"] = start.isoformat()
        self._month, self._month_key, self._month_at = summary, key, mono
        return summary

    async def get_trips_summary(self, start: datetime, stop: datetime) -> dict[str, Any]:
        """Totals (count, distance, time, energy, cost) over a time range."""
        body = journal.summary_request(self.vin, int(start.timestamp() * 1000), int(stop.timestamp() * 1000))
        res = await self._grpc_post(journal.SUMMARY_PATH, body)
        if not res.get("ok") or not res.get("frames"):
            raise VolvoApiError(f"trip summary failed: {res.get('grpc_message') or res.get('error') or res.get('http_status')}")
        return journal.parse_summary(bytes.fromhex(res["frames"][0]))

    async def snapshot(
        self, only: tuple[str, ...] | None = None, skip: frozenset[str] | set[str] = frozenset()
    ) -> dict[str, Any]:
        """Pull everything in parallel-ish (sequential is fine; ~1s total).

        ``only`` reads just those sections, always fresh (a command's follow-up read, see polltiers.py).
        ``skip`` leaves sections out (a proven live stream delivers them); they are missing from the result.
        """
        if self.rate_limit.remaining() > 0:
            raise VolvoRateLimitedError(f"pausing after too many requests for {self.rate_limit.remaining():.0f} s")
        out: dict[str, Any] = {}
        readers = {
            "battery": self.get_battery,
            "odometer": self.get_odometer,
            "fuel": self.get_fuel,
            "exterior": self.get_exterior,
            "health": self.get_health,
            "availability": self.get_availability,
            "parking_climatization": self.get_parking_climatization,
            "pre_cleaning": self.get_pre_cleaning,
            "location": self.get_last_parked_location,
            "target_soc": self.get_target_soc,
            "amp_limit": self.get_amp_limit,
            "global_charge_timer": self.get_global_charge_timer,
            "climate_timers": self.get_climate_timers,
            "climate_timer_settings": self.get_climate_timer_settings,
            "engine_remote_start": self.get_engine_remote_start,
            "charge_locations": self.get_charge_locations,
            "at_charge_location": self.get_at_charge_location,
            "charge_now": self.get_charge_now_state,
            "data_sharing": self.get_data_sharing,
            "software_installed": self.get_software_installed,
            "software_info": self.get_software_info,
            "ota_schedule": self.get_ota_schedule,
            "weather": self.get_weather_report,
            "air_quality": self.get_air_quality,
            "last_trip": self.get_last_trip,
            "trips_month": self.get_trips_month,
            "car_images": self.get_car_images,
        }
        if skip:
            readers = {n: fn for n, fn in readers.items() if n not in skip}
        if not self.has_charging:
            readers = {n: fn for n, fn in readers.items() if n not in CHARGING_SECTIONS}
        if only is not None:
            readers = {n: fn for n, fn in readers.items() if n in only}
            due = dict(readers)
        else:
            # Slow readers are served from cache until their tier is due (see polltiers.py).
            self._tiers.poll_started()
            due = {n: fn for n, fn in readers.items() if not (self._tiers.is_slow(n) and self._tiers.cached(n)[0])}
        # Don't ask again for what the car doesn't support; its error still shows as the section's result.
        unsupported = self.__dict__.setdefault("_unsupported_reads", {})
        now = time.monotonic()
        skipped = {
            n: error for n, (at, error) in unsupported.items() if n in due and now - at < UNSUPPORTED_REPROBE_SECONDS
        }
        due = {n: fn for n, fn in due.items() if n not in skipped}
        # Run concurrently — gateway handles parallel requests fine
        fetched = dict(zip(due.keys(), await asyncio.gather(*(fn() for fn in due.values()), return_exceptions=True)))
        for name, res in fetched.items():
            if isinstance(res, Exception) and _is_unimplemented(res):
                unsupported[name] = (now, res)
            elif not isinstance(res, Exception):
                unsupported.pop(name, None)
        if only is None:
            # Whether this poll got car data from Volvo, not only cached values (the "Last successful update" sensor).
            # These sections are read from Volvo whenever they are due, and raise when the read fails.
            car_state = (
                "battery", "odometer", "fuel", "exterior", "health", "availability", "parking_climatization",
                "pre_cleaning", "target_soc", "amp_limit", "global_charge_timer",
            )
            self.poll_read_car = any(
                name in car_state and isinstance(res, dict) and bool(res) for name, res in fetched.items()
            )
        results = []
        for name in readers:
            if name in fetched:
                res = fetched[name]
                if self._tiers.is_slow(name):
                    if res is not None and not isinstance(res, Exception):
                        self._tiers.put(name, res)
                    elif self._tiers.has(name) and not isinstance(res, VolvoAuthError):
                        res = self._tiers.cached(name)[1]  # keep the stale value rather than an error
            elif name in skipped:
                res = skipped[name]
            else:
                res = self._tiers.cached(name)[1]
            results.append(res)
        if self.rate_limit.remaining() > 0:
            # Volvo answered "too many requests" during this read: keep what we had rather than show errors.
            raise VolvoRateLimitedError("too many requests")
        # VolvoAuthError means the access token couldn't be renewed, so nothing can be read. Raise it, or the coordinator
        # never asks for a new sign-in. One is enough: some readers answer from the cache or turn errors into None, so
        # they never all fail. If a later reader did renew the token, it was only a blip.
        auth_error = next((r for r in results if isinstance(r, VolvoAuthError)), None)
        if auth_error is not None and only is None and not self._token_valid():
            raise auth_error

        for name, res in zip(readers.keys(), results):
            if isinstance(res, Exception):
                out[name] = {"_error": f"{type(res).__name__}: {res}"}
            else:
                out[name] = res
        return out
