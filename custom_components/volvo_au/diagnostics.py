"""Diagnostics download for Volvo C3: settings, the car's capability flags and the latest snapshot, minus personal data."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_VIN, DOMAIN
from .powertrain import sections_without_data, seconds_since
from .redact import redact

# Identifying values in the car record, scrubbed wherever they turn up (raw replies have no key names to go by).
_SECRET_KEYS = ("batteryPackSerialNumber", "plugAndChargePcid", "registrationPlate")


async def _extra_reads(client: Any, parked: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read-only calls the integration doesn't poll, made once when diagnostics are downloaded.

    Raw gRPC replies are shown by field number (unknown_<n>). The gRPC car record is included because it carries
    fields the REST car record leaves out (for example 43, 44, 45 and 92). Car images are links that expire.
    """
    vin_field = client._pb_len_delim(1, client.vin.encode("ascii"))
    raw = {
        "car_preview": ("/car_information.CarInformation/GetCarPreview", vin_field),
        "car_record_grpc": ("/car_information.CarInformation/GetMyCars", b""),
        "pnc_enabled": ("/pnc_enabled.PncEnabledService/GetPncEnabled", vin_field),
        "connected_car_contract": (
            "/onboarding.ConnectedCarContractStatusService/GetConnectedCarContractStatusByVin",
            vin_field + client._pb_len_delim(2, b"en"),
        ),
        # The car's official pictures (as built: paint, wheels, trim). ImageDataRequest: 1 vin, 2 image size
        # (0 = large, left out), 4 dark mode. The reply has 1 sync id, 2 expiry, 3 [{1 key, 2 urls}], 4 paint colour.
        "car_images": ("/visualizationprovider.ImageUrlService/GetImageUrlCollections", vin_field),
    }
    jobs: dict[str, Any] = {name: client.read_raw(path, body) for name, (path, body) in raw.items()}
    jobs["battery_grpc"] = client.describe_battery()
    jobs["live_location"] = client.probe_last_known_location(parked)
    # Silent while there are no errors, so a timeout here is normal.
    jobs["chronos_errors"] = asyncio.wait_for(
        client._ndjson_first_frame("/chronos.services.v1.ErrorService/GetErrors", client._chronos_body()), 5
    )
    results = await asyncio.gather(*(asyncio.wait_for(job, 15) for job in jobs.values()), return_exceptions=True)
    out: dict[str, Any] = {}
    for name, result in zip(jobs, results, strict=True):
        if isinstance(result, TimeoutError):
            out[name] = "no reply in time"
        elif isinstance(result, BaseException):
            out[name] = f"{type(result).__name__}: {str(result)[:200]}"
        else:
            out[name] = result
    return out


_MIN_SECONDS_FOR_RATE = 3600  # the startup burst (every read once) would make a shorter window look huge


def _api_call_diagnostics(client: Any) -> dict[str, Any]:
    """Requests per method since setup, and the daily rate once an hour has been counted."""
    total = sum(client.api_calls.values())
    elapsed = max((datetime.now(UTC) - client.api_calls_since).total_seconds(), 1.0)
    return {
        "total": total,
        "per_method": dict(sorted(client.api_calls.items())),
        "since": client.api_calls_since.isoformat(),
        "minutes_counted": round(elapsed / 60, 1),
        "per_day_rate": (
            round(total * 86400 / elapsed, 1) if elapsed >= _MIN_SECONDS_FOR_RATE else "counted after the first hour"
        ),
    }


def _stream_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Every stream's counts, the charging error listener's included once live updates have started it."""
    policies = dict(coordinator.stream_policies)
    if coordinator._live_updates:
        policies["charging_error"] = coordinator.errors_policy
    return {name: policy.summary() for name, policy in policies.items()}


def _last_command(client: Any) -> dict[str, Any] | None:
    """The last command sent from Home Assistant and how Volvo answered, or None before the first."""
    last = client.last_command
    return {**last, "at": last["at"].isoformat()} if last else None


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    vin = entry.data.get(CONF_VIN)
    streams = _stream_diagnostics(coordinator)
    interval = coordinator.update_interval
    car = coordinator.car_info or {}
    secrets = tuple(
        s for s in (*(car.get(k) for k in _SECRET_KEYS), coordinator.registration_plate) if isinstance(s, str)
    )
    try:
        extra = await _extra_reads(coordinator.client, (coordinator.data or {}).get("location"))
    except Exception as err:  # noqa: BLE001 - diagnostics must still download
        extra = {"_error": f"{type(err).__name__}: {err}"}
    return redact(
        {
            "entry": {"data": dict(entry.data), "options": dict(entry.options)},
            "car_record": coordinator.car_info,
            "snapshot": coordinator.data,
            "last_command": _last_command(coordinator.client),
            "polling": {
                "update_interval_s": interval.total_seconds() if interval else None,
                "poll_count": getattr(coordinator, "_poll_count", 0),
                # Seconds since each section was last read by a poll (a healthy live stream is read less often).
                "seconds_since_poll_read": seconds_since(coordinator.__dict__.get("_polled_at"), time.time()),
                # Sections and fields the car answered with nothing; the unsupported ones are left out (see
                # unsupported_fetches), so this lists only what the car supports but hasn't given yet.
                "sections_without_data": sorted(
                    set(sections_without_data(coordinator.data))
                    - set(getattr(coordinator, "no_data_sections", ()) or ())
                ),
                # Sections hidden since the first poll because the car had no data for them (their entities are hidden).
                "hidden_sections": sorted(getattr(coordinator, "no_data_sections", ()) or ()),
                "last_update_success": coordinator.last_update_success,
                "live_updates": coordinator._live_updates,
                "streams": streams,
                "stream_pacing": coordinator.stream_pacing(),
                # As Polestar C3 lists them: what this car can't give or do, so its entities and calls are left out.
                # Fetches: sections the first poll found empty. Streams: sent as a one-off snapshot, so polled instead.
                # Commands: turned off by the car's own record.
                "unsupported_fetches": sorted(getattr(coordinator, "no_data_sections", ()) or ()),
                "unsupported_streams": sorted(
                    name for name, policy in (getattr(coordinator, "stream_policies", None) or {}).items()
                    if getattr(policy, "snapshot_only", False)
                ),
                "unsupported_commands": _unsupported_commands(coordinator),
                "charging_error_listener": coordinator.charging_error_listener(),
                "driving_journal": coordinator.driving_journal,
                "climate_timers": coordinator.climate_timers,
                "slow_readers_in_use_mode": coordinator.client._tiers.in_use,
                "too_many_requests": {
                    "times": coordinator.client.rate_limit.hits,
                    "paused_for_s": round(coordinator.client.rate_limit.remaining()),
                },
            },
            # What happened over the last 24 hours (at most 5,000 lines, oldest first): stream connections, usage mode,
            # lookout changes, stream wakes and poll interval changes. Empty after a restart or reload.
            "event_history": history.lines() if (history := getattr(coordinator, "events", None)) is not None else [],
            "api_calls": _api_call_diagnostics(coordinator.client),
            "c3_discovery": getattr(coordinator.client, "c3_discovery", None),
            "extra_reads": extra,
        },
        vin=vin,
        secrets=secrets,
    )


# Feature, the client flag the car record turns off, and the option that also turns it off (None: no option).
_COMMAND_FLAGS = {
    "climate_timers": ("supports_climate_timers", "_climate_timers_wanted"),
    "climate_timer_settings": ("supports_timer_settings", "_climate_timers_wanted"),
    "driving_journal": ("supports_journal", "_journal_wanted"),
    "engine_remote_start": ("supports_engine_remote_start", None),
}


def _unsupported_commands(coordinator: Any) -> list[str]:
    """Features off because of the car, not because an option turned them off."""
    client = coordinator.client
    return sorted(
        name for name, (flag, option) in _COMMAND_FLAGS.items()
        if getattr(client, flag, True) is False and (option is None or getattr(coordinator, option, True))
    )
