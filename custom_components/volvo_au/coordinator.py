"""DataUpdateCoordinator for Volvo C3 integration.

Cadence:
- idle: POLL_IDLE (5 min, an option) -> parked, even when plugged in but not charging
- active: POLL_ACTIVE (1 min, an option) -> charging, in use, a door/window/lock open, climate running
- after a command: only the sections it changes are re-read, at 3, 5, 10, 15, 30 and 60 s, stopping as soon
  as they change (10 and 60 s when a proven live stream covers them); see polltiers.COMMAND_SECTIONS
- after a trip: the active interval, plus an exterior-only read every 10 s until the car is locked (up to 5 min)
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.util import dt as dt_util
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DOMAIN,
    POLL_ACTIVE,
    POLL_IDLE,
)
from . import ota
from .livestream import BACKOFF_MAX, BACKOFF_START, PROVEN_AFTER_SECONDS, STREAMS, StreamPolicy
from .polltiers import (
    COMMAND_SECTIONS,
    POST_COMMAND_DELAYS,
    POST_TRIP_LOCK_EVERY,
    POST_TRIP_SECONDS,
    STREAMED_POST_COMMAND_DELAYS,
    is_active,
    merge_sections,
    on_a_trip,
    sections_changed,
)
from .climate_timers import max_timers
from .powertrain import capability, has_combustion_engine, sections_without_data, supports_engine_remote_start
from .volvo_api import VolvoApiError, VolvoAuthError, VolvoClient

_LOGGER = logging.getLogger(__name__)


_AUTH_FAILURE_STATUS_CODES = ("400", "401", "403")


def _is_auth_failure(err: VolvoAuthError) -> bool:
    """Best-effort split between a dead refresh token (prompt for reauth)
    and a transient failure at Volvo's token endpoint (just retry later).

    VolvoAuthError's message embeds the HTTP status from
    VolvoClient._refresh()'s "refresh failed: {status} ..." format. A
    400/401/403 there means the refresh token itself was rejected
    (expired/revoked/invalid_grant) — that needs a fresh login. Anything
    else (5xx, timeouts) is treated as transient so a blip on Volvo's side
    doesn't send the user through a reauth prompt for no reason.
    """
    msg = str(err)
    return any(f"refresh failed: {code}" in msg for code in _AUTH_FAILURE_STATUS_CODES)


class VolvoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the iOS gateway with adaptive cadence."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: VolvoClient,
        *,
        model_name: str | None = None,
        model_year: int | str | None = None,
        registration_plate: str | None = None,
        car_info: dict[str, Any] | None = None,
        idle_interval: int = POLL_IDLE,
        active_interval: int = POLL_ACTIVE,
        live_updates: bool = True,
        driving_journal: bool = False,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {client.vin}",
            update_interval=timedelta(seconds=idle_interval),
        )
        self._idle_interval = idle_interval
        self._live_updates = live_updates
        # Opt in (options). Needs a car whose own record says it has a journal (None = not stated, so try).
        self.driving_journal = driving_journal and capability(car_info, "supportsDrivingJournal") is not False
        client.supports_journal = self.driving_journal
        # Fuel is read unless the car record says it has no engine (None = not stated, so try).
        client.has_fuel = has_combustion_engine(car_info) is not False
        # Climate timers are read only for cars that allow them (the XC40 says 8; None = not stated, so try).
        client.supports_climate_timers = max_timers(car_info) > 0
        client.supports_engine_remote_start = (
            has_combustion_engine(car_info) is not False and supports_engine_remote_start(car_info) is not False
        )
        client.local_now = dt_util.now
        self._stream_tasks: dict[str, asyncio.Task[None]] = {}
        # Sections a live stream has delivered; a failed or empty poll keeps their value.
        self._streamed: set[str] = set()
        self.stream_policies: dict[str, StreamPolicy] = {}
        # The active poll is never slower than the idle one.
        self._active_interval = min(active_interval, idle_interval)
        self.client = client
        self.model_name = model_name
        self.model_year = model_year
        self.registration_plate = registration_plate
        # The car's own record from /car-information/car (powertrain, capabilities); None if it could not be read.
        self.car_info = car_info
        self._last_command_at: float = 0.0
        self._post_trip_until: float = 0.0
        self._prev_in_use: bool | None = None
        self._last_software_state: str | None = None
        # Snapshot sections the first poll found empty; entities that depend on them are hidden (see entity.py).
        self.no_data_sections: frozenset[str] = frozenset()
        self._first_poll_done = False
        # Parking climate choices (temperature, seat and steering wheel heating), set by the number/select entities.
        self.climate_temperature: float | None = None
        self.climate_seats: dict[str, str] = {}

    def note_command(self, method: str | None = None) -> None:
        """Call right after a command. Re-reads what ``method`` (the client method) changes until it changes.

        Before 30 Nov 2026 every command started a minute of full 5 s polls (about 24 calls each).
        """
        self._last_command_at = time.time()
        sections = COMMAND_SECTIONS.get(method or "")
        if sections == ():
            return  # horn, flash: nothing to read back
        self.hass.async_create_background_task(
            self._command_refresh(sections), name=f"volvo-{self.client.vin}-{method or 'command'}-refresh"
        )

    async def _command_refresh(self, sections: tuple[str, ...] | None) -> None:
        """Re-read ``sections`` (everything when None) after a command, stopping once the car has reported back."""
        names = sections or tuple((self.data or {}).keys())
        before = {name: (self.data or {}).get(name) for name in names}
        streamed = bool(sections) and all(self._stream_proven(name) for name in sections)
        for delay in STREAMED_POST_COMMAND_DELAYS if streamed else POST_COMMAND_DELAYS:
            await asyncio.sleep(delay)
            if sections_changed(before, self.data):
                return
            try:
                if sections:
                    await self.async_refresh_sections(*sections)
                else:
                    await self.async_request_refresh()
            except Exception as err:  # noqa: BLE001 - a follow-up read must never raise into the event loop
                _LOGGER.debug("Follow-up read after a command failed: %s", err)

    async def async_refresh_sections(self, *sections: str) -> None:
        """Read only these sections and merge them in, without moving the scheduled poll."""
        if self.data is None:
            await self.async_request_refresh()
            return
        fresh = await self.client.snapshot(only=sections)
        data = merge_sections(self.data, fresh)
        if data == self.data:
            return
        self.data = data
        self.last_update_success = True
        if self._adapt_interval(data):
            self._schedule_refresh()
        self.async_update_listeners()

    async def _post_trip_lock_watch(self) -> None:
        """After a trip, re-read the exterior until the car is centrally locked (up to POST_TRIP_SECONDS)."""
        while self._post_trip_until > time.time():
            await asyncio.sleep(POST_TRIP_LOCK_EVERY)
            try:
                await self.async_refresh_sections("exterior")
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Post-trip exterior read failed: %s", err)

    def _stream_proven(self, name: str) -> bool:
        """A live stream for this section is running and has shown that Volvo pushes updates on it."""
        task, policy = self._stream_tasks.get(name), self.stream_policies.get(name)
        return task is not None and not task.done() and policy is not None and policy.proven

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            snap = await self.client.snapshot()
        except VolvoAuthError as e:
            if _is_auth_failure(e):
                raise ConfigEntryAuthFailed(str(e)) from e
            raise UpdateFailed(f"auth: {e}") from e
        except VolvoApiError as e:
            raise UpdateFailed(f"api: {e}") from e

        snap = self._keep_streamed(snap)
        self._note_software_state(snap)

        if not self._first_poll_done:
            self._first_poll_done = True
            self.no_data_sections = sections_without_data(snap)
            if self.no_data_sections:
                _LOGGER.info("No data for %s on the first poll; those entities are hidden", sorted(self.no_data_sections))
        self._adapt_interval(snap)
        return snap

    def _note_software_state(self, snap: dict[str, Any]) -> None:
        """When an OTA install completes, re-read the install time on the next poll rather than within 6 hours."""
        state = ota.state_name(snap.get("software_info") if isinstance(snap.get("software_info"), dict) else None)
        if state is None:
            return
        if state == "installation_completed" and self._last_software_state not in (None, "installation_completed"):
            self.client.software_install_completed()
        self._last_software_state = state

    def _adapt_interval(self, snap: dict[str, Any]) -> bool:
        """Choose the next poll interval from the latest data. Returns True when it changed."""
        previous = self.update_interval
        now = time.time()
        # Detect the end of a trip: the car stops being driven. It goes DRIVING -> INACTIVE as soon as it's
        # parked and only reaches ABANDONED minutes later, after the driver has usually locked it and left, so
        # waiting for ABANDONED started the burst too late. For 5 minutes the exterior is re-read every 10 s so the
        # lock state catches up when the car is locked after parking; that stops once it is centrally locked.
        try:
            trip = on_a_trip(snap)
            if trip is not None:  # a missing or unknown reading neither starts nor ends a trip
                if self._prev_in_use and not trip:
                    self._post_trip_until = now + POST_TRIP_SECONDS
                    self.client.expect_new_trip()
                    _LOGGER.debug("end of trip detected; watching the locks for up to 5 min")
                    if self.hass is not None:
                        self.hass.async_create_background_task(
                            self._post_trip_lock_watch(), name=f"volvo-{self.client.vin}-post-trip-locks"
                        )
                self._prev_in_use = trip
        except Exception:  # noqa: BLE001
            pass

        # End burst early if centrally locked.
        if self._post_trip_until > now:
            try:
                ext = (snap.get("exterior") or {}).get("exterior") or {}
                cl = ext.get("centralLock") or ""
                if cl.endswith("_LOCKED"):
                    _LOGGER.debug("car locked; ending post-trip burst early")
                    self._post_trip_until = 0.0
            except Exception:  # noqa: BLE001
                pass

        if self._post_trip_until > now or is_active(snap):
            self.update_interval = timedelta(seconds=self._active_interval)
        else:
            self.update_interval = timedelta(seconds=self._idle_interval)
        return self.update_interval != previous

    # ----- live update streams -----

    async def async_start_streams(self) -> None:
        """Keep a connection open per state service so pushed updates arrive as they happen.

        The scheduled poll stays as the safety net. A stream that turns out to be a one-line snapshot is
        dropped (see livestream.py) and that service is simply polled.
        """
        if not self._live_updates or self._stream_tasks:
            return
        for name in STREAMS:
            self._stream_tasks[name] = self.hass.async_create_background_task(
                self._run_stream(name), name=f"volvo-{self.client.vin}-{name}-stream"
            )
        self._stream_tasks["charging_error"] = self.hass.async_create_background_task(
            self._run_error_stream(), name=f"volvo-{self.client.vin}-charging-error-stream"
        )

    async def async_stop_streams(self) -> None:
        tasks = list(self._stream_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._stream_tasks.clear()

    async def _run_stream(self, name: str) -> None:
        policy = self.stream_policies[name] = StreamPolicy()
        path = STREAMS[name]
        while True:
            started = time.monotonic()
            lines = 0
            policy.connection_opened()
            try:
                async for frame in self.client.stream_ndjson(path, self.client._vid_body()):
                    lines += 1
                    if lines == 2 and not policy.proven:
                        _LOGGER.info("Volvo pushes %s updates: live updates work for this service", name)
                    policy.line_received(lines, time.time())
                    self._apply_stream_frame(name, frame)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - a broken stream must never take the integration down
                delay = policy.connection_failed()
                _LOGGER.debug("Volvo %s stream failed (%s: %s); retrying in %.0f s", name, type(err).__name__, err, delay)
                await asyncio.sleep(delay)
                continue
            delay = policy.connection_ended(lines, time.monotonic() - started)
            if delay is None:
                _LOGGER.info("Volvo sends %s as a one-off snapshot, not a stream; it is polled instead", name)
                return
            await asyncio.sleep(delay)

    async def _run_error_stream(self) -> None:
        """Listen to the chronos error stream. It's silent while all is well, so a quiet connection is normal.

        The gateway closes a silent connection after STREAM_IDLE_TIMEOUT; that is a clean end, not a failure.
        Each message becomes the ``charging_error`` section (the Last charging error sensor).
        """
        backoff = BACKOFF_START
        while True:
            started = time.monotonic()
            try:
                async for frame in self.client.stream_errors():
                    if isinstance(frame, dict) and frame:
                        _LOGGER.info("Volvo reported a charging or climate timer error: %s", frame)
                        self._apply_stream_frame("charging_error", frame)
            except asyncio.CancelledError:
                raise
            except TimeoutError:  # includes aiohttp's read timeout: silent for the whole idle timeout
                pass  # reconnect at once
            except Exception as err:  # noqa: BLE001 - never take the integration down
                _LOGGER.debug("Volvo error stream failed (%s: %s); retrying in %.0f s", type(err).__name__, err, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
                continue
            if time.monotonic() - started >= PROVEN_AFTER_SECONDS:
                backoff = BACKOFF_START
                continue
            await asyncio.sleep(backoff)  # closed quickly: don't turn it into a request loop
            backoff = min(backoff * 2, BACKOFF_MAX)

    def _keep_streamed(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Keep streamed sections that this poll failed to read or got back empty.

        A live stream may be the only source that works for a section (the same
        bug ericyew fixed for the Polestar odometer). Without this, a failed or
        empty poll would wipe the streamed value until the next stream frame.
        """
        if not self.data or not self._streamed:
            return snap
        kept = {}
        for name in self._streamed:
            new, old = snap.get(name), self.data.get(name)
            if (not new or "_error" in new) and old and "_error" not in old:
                kept[name] = old
        return {**snap, **kept} if kept else snap

    def _apply_stream_frame(self, name: str, frame: dict[str, Any]) -> None:
        if frame:
            self._streamed.add(name)
        if self.data is None or self.data.get(name) == frame:
            return
        data = {**self.data, name: frame}
        self.data = data
        self.last_update_success = True
        if self._adapt_interval(data):
            self._schedule_refresh()  # start the new interval now
        self.async_update_listeners()
