"""DataUpdateCoordinator for Volvo C3 integration.

Cadence:
- idle: POLL_IDLE (10 min, an option) -> parked, even when plugged in, unlocked or INACTIVE (live streams still push)
- active: POLL_ACTIVE (2 min, an option) -> charging (unless a proven battery stream pushes it), in use (convenience, active, driving, engine on/off),
  the alarm, climate running
- sections a live stream delivered in the last 10 min aren't polled (polltiers.STREAM_FRESH_SECONDS); a proven
  stream's sections are polled at most every 30 min (polltiers.STREAMED_POLL_SECONDS)
- slow readers (weather, health, fuel, parked location, settings, OTA) follow polltiers.SLOW_TTLS, faster while the
  car is awake (IN_USE_TTLS); the Refresh button reads everything
- unreachable (power saving, no internet) for an hour: 3x the idle interval, at most 30 min
- "too many requests" from Volvo: no polls for 5 min, doubling each time, up to an hour
- after a command: only the sections it changes are re-read, at 3, 5, 10, 15, 30 and 60 s, stopping as soon
  as they change (10 and 60 s when a proven live stream covers them); see polltiers.COMMAND_SECTIONS
- after a trip: the active interval, plus an exterior-only read every 10 s until the car is locked (up to 5 min)
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.util import dt as dt_util
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .events import EventHistory, FieldWatch, StreamLog
from .const import (
    DEFAULT_SETTINGS_MINUTES,
    DOMAIN,
    POLL_ACTIVE,
    POLL_IDLE,
)
from . import ota, preconditioning, timer_settings
from .livestream import (
    BACKOFF_MAX,
    BACKOFF_START,
    CHARGING_STREAMS,
    GRPC_STREAMS,
    DRIVING_PAUSED_STREAMS,
    DRIVING_RECHECK_SECONDS,
    LOOKOUT_RECONNECT_SECONDS,
    LOOKOUT_STREAMS,
    PARKED_RECONNECT_SECONDS,
    LOOKOUT_LIVELY_SECONDS,
    PARKED_WAITS,
    PROVEN_AFTER_SECONDS,
    STALE_POLL_INTERVALS,
    STREAMS,
    StreamPolicy,
)
from .polltiers import (
    COMMAND_SECTIONS,
    POST_COMMAND_DELAYS,
    POST_TRIP_LOCATION_READS,
    POST_TRIP_SECONDS,
    PollGrid,
    STREAM_FRESH_SECONDS,
    STREAMED_POLL_SECONDS,
    STREAMED_POST_COMMAND_DELAYS,
    UNREACHABLE_AFTER_SECONDS,
    UNREACHABLE_FACTOR,
    UNREACHABLE_MAX_SECONDS,
    car_awake,
    active_reason,
    odometer_metres,
    is_active,
    merge_sections,
    on_a_trip,
    plugged_in,
    sections_changed,
    unreachable,
)
from .climate import CLIMATE_START_LAG, EarlyStopWatch
from .climate_start import ClimateStartWatch, StartsInFlight, never_started_reason
from .commands import START_CLIMATE, command_guard, skipped
from .online import ensure_car_online
from .climate_timers import max_timers, one_offs
from .one_off_timers import OneOffTimers
from . import climate as climate_state
from .redact import vin_tail
from .trips import TripWatch
from .powertrain import (
    CHARGING_SECTIONS,
    NO_CHARGING,
    battery_reports_charge,
    capability,
    has_charging,
    has_combustion_engine,
    is_charging,
    sections_without_data,
    supports_engine_remote_start,
)
from .volvo_api import VolvoApiError, VolvoAuthError, VolvoClient, VolvoRateLimitedError

_LOGGER = logging.getLogger(__name__)


_AUTH_FAILURE_STATUS_CODES = ("400", "401", "403")
# The car record (powertrain and capabilities) is re-read this often, and by the Refresh button.
CAR_INFO_REFRESH_SECONDS = 24 * 3600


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


def _nothing_read(snap: dict[str, Any]) -> str | None:
    """An error from a poll where no section was read and at least one failed, else None."""
    errors = [v["_error"] for v in snap.values() if isinstance(v, dict) and "_error" in v]
    read = any(v and not (isinstance(v, dict) and "_error" in v) for v in snap.values())
    return errors[0] if errors and not read else None


def _without_timestamps(value: Any) -> Any:
    """A reading with its timestamps left out, so a reconnect's repeat of the same state is not a change."""
    if isinstance(value, dict):
        return {k: _without_timestamps(v) for k, v in value.items() if k != "timestamp" and not k.endswith("Timestamp")}
    if isinstance(value, list):
        return [_without_timestamps(v) for v in value]
    return value


# Fields Volvo sends by name that have only ever been "unspecified", so nobody knows what they show. Their changes go in
# the event history. By section, which is also the name of the reading inside it.
UNMAPPED_FIELDS = {"battery": ("chargingMode",), "availability": ("carMode",)}

# Usage modes that both mean parked. An XC40 can swap between them every few minutes for an hour or more after
# parking on a hot day (29 Nov 2026: about 30 swaps an hour), so a swap is not someone at the car.
_PARKED_USAGE_MODES = frozenset({"USAGE_MODE_INACTIVE", "USAGE_MODE_ABANDONED"})


# Fields of a reading that change on every message without the car changing: Volvo gives each message a new
# random ``id`` (29 Nov 2026: comparing it made every lookout reconnect look like someone at the car, so a parked
# car's streams never waited), and the VIN is there for routing.
_LOOKOUT_IGNORED_KEYS = frozenset({"id", "vin", "timestamp"})


def _lookout_view(value: Any) -> Any:
    """What the lookout compares: the reading without its message id and timestamps, with INACTIVE and ABANDONED
    counted as one."""
    if isinstance(value, dict):
        return {
            k: ("PARKED" if k == "usageMode" and v in _PARKED_USAGE_MODES else _lookout_view(v))
            for k, v in value.items()
            if k not in _LOOKOUT_IGNORED_KEYS and not k.endswith("Timestamp")
        }
    if isinstance(value, list):
        return [_lookout_view(v) for v in value]
    return value


def _lookout_changes(previous: Any, current: Any, path: str = "") -> list[str]:
    """Every field the lookout saw change, each as ``path: old -> new``, for diagnostics. One reading can carry
    several (the car unlocks and a door opens)."""
    a, b = _lookout_view(previous), _lookout_view(current)
    if isinstance(a, dict) and isinstance(b, dict):
        lines = [
            line
            for key in sorted(set(a) | set(b))
            for line in _lookout_changes(a.get(key), b.get(key), f"{path}.{key}" if path else key)
        ]
        if lines:
            return lines  # else equal, or a key that is missing in one and None in the other: the line below
    return [f"{path or 'value'}: {a} -> {b}"] if a != b else []


# Charging errors: listen for this long after plugging in and after a command (2 or 3 connections of ~2 minutes).
ERRORS_LISTEN_SECONDS = 300.0
# ``chargingPhases`` in the battery reply. One phase seen on an S60 (31 Dec 2026); the three-phase name is assumed, and
# any other value falls back to reading field 32.
CHARGING_PHASES = {"CHARGING_PHASES_ONE_PHASE_AC": 1, "CHARGING_PHASES_THREE_PHASE_AC": 3}
# Reading the charging phases when a charge starts: tries, and the wait between them.
PHASES_READ_ATTEMPTS = 3
PHASES_RETRY_SECONDS = 60.0
# While neither applies, re-check this often (a timer, not a request); plugging in or a command wakes it at once.
ERRORS_RECHECK_SECONDS = 60.0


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
        climate_timers: bool = False,
        settings_minutes: int = DEFAULT_SETTINGS_MINUTES,
        zone_only: bool = False,
        address_lookup: bool = True,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {vin_tail(client.vin)}",
            update_interval=timedelta(seconds=idle_interval),
        )
        self._idle_interval = idle_interval
        self._live_updates = live_updates
        self._journal_wanted = driving_journal
        self._climate_timers_wanted = climate_timers
        self.zone_only = zone_only
        self.address_lookup = address_lookup
        self.client = client
        client.on_command = self.async_update_listeners  # the Last command sensor
        tiers = getattr(client, "_tiers", None)
        if tiers is not None:
            tiers.settings_seconds = float(settings_minutes) * 60
        self._apply_car_info(car_info)
        # Not read at setup (Volvo or the network was down): the first poll tries again.
        self._car_info_read_at = time.monotonic() if car_info is not None else float("-inf")
        client.local_now = dt_util.now
        self._stream_tasks: dict[str, asyncio.Task[None]] = {}
        # Set when something happens (a command, the car waking, plugging in): ends a parked reconnect wait early.
        self._stream_wake = asyncio.Event()
        # The charging error listener's own wake (see _wait_until_errors_matter).
        self._errors_wake = asyncio.Event()
        # 1 or 3 while charging on AC, else None (see _watch_charging_phases).
        self.charging_phases: int | None = None
        # Sections a live stream has delivered; a failed or empty poll keeps their value.
        self._streamed: set[str] = set()
        self.stream_policies: dict[str, StreamPolicy] = {}
        # The charging error listener's counts, for diagnostics. Not in stream_policies: polls and restarts go by those.
        self.errors_policy = StreamPolicy()
        # The last 24 hours of stream, usage mode and poll events, for diagnostics (see events.py).
        self.events = EventHistory()
        # The active poll is never slower than the idle one.
        self._active_interval = min(active_interval, idle_interval)
        self.model_name = model_name
        self.model_year = model_year
        self.registration_plate = registration_plate
        self._last_command_at: float = 0.0
        self._post_trip_until: float = 0.0
        self._prev_in_use: bool | None = None
        self._last_software_state: str | None = None
        self._unreachable_since: float | None = None
        # Snapshot sections the first poll found empty; entities that depend on them are hidden (see entity.py).
        self.no_data_sections: frozenset[str] = frozenset()
        self._first_poll_done = False
        # Parking climate choices (temperature, seat and steering wheel heating), set by the number/select entities.
        self.climate_temperature: float | None = None
        self.climate_seats: dict[str, str] = {}
        self._early_stop = EarlyStopWatch()
        self._climate_start = ClimateStartWatch()
        self.one_off_timers = OneOffTimers()

    def _apply_car_info(self, car_info: dict[str, Any] | None) -> None:
        """Take the car's own record (powertrain, capabilities) and set what the client reads from it."""
        client = self.client
        # The car's own record from /car-information/car; None if it could not be read.
        self.car_info = car_info
        # Opt in (options). Needs a car whose own record says it has a journal (None = not stated, so try).
        self.driving_journal = self._journal_wanted and capability(car_info, "supportsDrivingJournal") is not False
        client.supports_journal = self.driving_journal
        # Fuel is read unless the car record says it has no engine (None = not stated, so try).
        client.has_fuel = has_combustion_engine(car_info) is not False
        # Opt in (options). Read only for cars that allow them (the XC40 says 8; None = not stated, so try).
        self.climate_timers = self._climate_timers_wanted and max_timers(car_info) > 0
        client.supports_climate_timers = self.climate_timers
        client.supports_manual_preconditioning = capability(car_info, preconditioning.FLAG) is True
        # Climate timer settings (temperature, heating, preconditioning): only for cars whose record says they have
        # them, and only with the timers themselves turned on. The XC40 says false.
        self.timer_settings = self.climate_timers and capability(car_info, timer_settings.FLAG) is True
        client.supports_timer_settings = self.timer_settings
        client.supports_engine_remote_start = (
            has_combustion_engine(car_info) is not False and supports_engine_remote_start(car_info) is not False
        )
        # Battery and charging are read unless the record says the car has no plug (None = not stated, so try).
        # Nor on a car whose first battery read showed it has none, which the record can't tell.
        no_plug = NO_CHARGING in self.__dict__.get("no_data_sections", ())
        client.has_charging = has_charging(car_info) is not False and not no_plug

    async def _maybe_reload_car_info(self, force: bool = False) -> None:
        """Re-read the car record once a day. A failed read keeps the old one; with none yet, every poll tries again."""
        now = time.monotonic()
        if not force and now - self._car_info_read_at < CAR_INFO_REFRESH_SECONDS:
            return
        never_read = self._car_info_read_at == float("-inf")
        try:
            cars = await self.client.list_cars()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not re-read the car record: %s", err)
            if not never_read:
                self._car_info_read_at = now
            return
        self._car_info_read_at = now
        car = next((c for c in cars or () if isinstance(c, dict) and c.get("vin") == self.client.vin), None)
        if car is None:
            return
        self._apply_car_info(car)
        if never_read and self._first_poll_done:
            # The entities were set up without knowing what the car has: set them up again now that we do.
            _LOGGER.info("Read the car record of %s for the first time; reloading", vin_tail(self.client.vin))
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    # When a poll last got an answer from Volvo. Kept apart from the data: with always_update=False a poll that finds
    # nothing new writes no entity, so the "Last successful update" sensor listens here instead.
    last_successful_update: datetime | None = None

    def async_add_poll_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after every successful poll; returns the function that removes it."""
        listeners = self.__dict__.setdefault("_poll_listeners", set())
        listeners.add(listener)
        return lambda: listeners.discard(listener)

    def _note_successful_poll(self) -> None:
        self.last_successful_update = datetime.now(UTC)
        for listener in list(self.__dict__.get("_poll_listeners", ())):
            listener()

    async def async_full_refresh(self) -> None:
        """The Refresh button: read everything now, the slow readers and the car record included."""
        self.client.force_full_read()
        await self._maybe_reload_car_info(force=True)
        await self.async_request_refresh()

    def note_command(self, method: str | None = None, res: Any = None) -> None:
        """Call right after a command. Re-reads what ``method`` (the client method) changes until it changes.

        Before 30 Nov 2026 every command started a minute of full 5 s polls (about 24 calls each). Does nothing when
        ``res`` says the command was skipped (sent nothing).
        """
        if skipped(res):
            return
        self._last_command_at = time.time()
        self._wake_streams("command")
        sections = COMMAND_SECTIONS.get(method or "")
        if sections == ():
            return  # horn, flash: nothing to read back
        self.hass.async_create_background_task(
            self._command_refresh(sections), name=f"volvo-{self.client.vin}-{method or 'command'}-refresh"
        )

    async def async_send_climate_start(self, temperature: float | None, seats: dict[str, str] | None) -> dict[str, Any]:
        """Send a climate start and, unless a stop was asked for before it was answered, check that the car begins."""
        flight = self._starts_in_flight()
        stops = flight.stops
        with flight.sending():
            res = await self.client.climatization_start(temperature, seats)
        if res.get("ok") and not res.get("skipped") and flight.stops == stops:
            self.note_climate_start(temperature, seats)
        return res

    async def async_send_climate_stop(self) -> dict[str, Any]:
        """Send a climate stop and watch for the car starting anyway, unless a start was sent before it was answered."""
        flight = self._starts_in_flight()
        starts = flight.starts
        before = self.data
        res = await self.client.climatization_stop()
        if res.get("ok") and not res.get("skipped") and flight.starts == starts:
            self.note_climate_stop(before)
        return res

    def _starts_in_flight(self) -> StartsInFlight:
        return self.__dict__.setdefault("_starts", StartsInFlight())

    def note_climate_start(self, temperature: float | None = None, seats: dict[str, str] | None = None) -> None:
        """A climate start with these settings was accepted. Sent once more if the car doesn't begin it, and shown as
        failed if that doesn't help."""
        self._early_stop.started(time.monotonic())
        watch = self._start_watch()
        # Just after a stop, "running" may be the reading from before it, and the car can drop a start sent this soon.
        if climate_state.starting_or_running(self.data) and not command_guard(self.client).sent_lately("climatization_stop"):
            watch.end()  # new settings for a running climate: nothing to wait for
            return
        start = watch.begin()

        async def resend() -> bool:
            self._event("climate start not acted on: sending it again")
            _LOGGER.info("Volvo %s took the climate start but didn't begin; sending it again", vin_tail(self.client.vin))
            try:
                ensure_car_online(self)
                with self._starts_in_flight().sending():
                    res = await self.client.climatization_start(temperature, seats, repeat_ok=True)
            except Exception as err:  # noqa: BLE001 - a background re-send must never raise into the event loop
                self._climate_start_failed(str(err))
                return False
            if not res.get("ok"):
                _LOGGER.warning("Sending the climate start again failed: %s", res)
                return False
            if watch.following(start):  # not stopped, or begun, while it was being sent
                self._early_stop.started(time.monotonic())
            self.note_command("climatization_start", res)
            return True

        def failed() -> None:
            self._event("climate start not acted on after a second try")
            errors = (climate_state.attributes(climate_state.record(self.data)) or {}).get("errors") or []
            self._climate_start_failed(never_started_reason(errors))

        self.hass.async_create_background_task(
            watch.follow(start, still_off=self._climate_still_off, resend=resend, failed=failed),
            name=f"volvo-{self.client.vin}-climate-start-check",
        )

    def note_climate_stop_wanted(self) -> None:
        """A climate stop was asked for: don't send a start again."""
        self._start_watch().end()
        flight = self._starts_in_flight()
        flight.stops += 1
        if flight.pending:  # not answered yet: count it as sent, so this stop goes out and is watched
            self._early_stop.started(time.monotonic())

    def _start_watch(self) -> ClimateStartWatch:
        return self.__dict__.setdefault("_climate_start", ClimateStartWatch())

    def _climate_start_failed(self, reason: str) -> None:
        """Show the start as failed in Last command, unless another command was sent since."""
        _LOGGER.warning("Volvo %s: Start climate failed: %s", vin_tail(self.client.vin), reason)
        if (self.client.last_command or {}).get("command") == START_CLIMATE:
            self.client.record_command_failure(START_CLIMATE, reason)

    async def _climate_still_off(self) -> bool:
        """Read the climate now: True only when that reading says off and nobody is using the car."""
        try:
            fresh = await self.client.snapshot(only=("parking_climatization",))
        except Exception as err:  # noqa: BLE001 - the next poll reports it
            _LOGGER.debug("Reading the climate after a start failed: %s", err)
            return False
        self._merge_sections(fresh)
        if climate_state.running_status(climate_state.record(fresh)) != "idle":
            return False
        # A push during the read may be newer than it. Only the usage mode counts as in use, not air purification.
        return not climate_state.starting_or_running(self.data) and not car_awake(
            {"availability": (self.data or {}).get("availability")}
        )

    def climate_known_off(self) -> bool:
        """The car reports the climate off (not unknown), and no start was sent from here in the last minute."""
        pc = ((self.data or {}).get("parking_climatization") or {}).get("parkingClimatization") or {}
        if pc.get("runningStatus") != "RUNNING_STATUS_OFF":
            return False
        watch = self.__dict__.get("_early_stop")
        started = watch.started_at if watch is not None else None
        return started is None or time.monotonic() - started >= CLIMATE_START_LAG

    def note_climate_stop(self, snap_before: dict[str, Any] | None) -> None:
        """A climate stop was accepted; ``snap_before`` is the data from just before it was sent."""
        self._early_stop.stopped(time.monotonic(), snap_before)
        self._check_early_stop()  # the car may have reported while the stop was being sent

    def async_update_listeners(self) -> None:
        """Every data change (poll, section read, stream frame) passes here: check for a climate that started after
        an early stop first."""
        if self._start_watch().waiting and climate_state.starting_or_running(self.data):
            self._start_watch().end()
        self._check_early_stop()
        if getattr(self, "climate_timers", False):
            self._update_one_off_timers()
        self._check_timer_climate_end()
        super().async_update_listeners()

    def _check_early_stop(self) -> bool:
        watch = self.__dict__.get("_early_stop")
        if watch is None or not watch.should_resend(time.monotonic(), self.data):
            return False
        _LOGGER.info("Volvo %s started climate after it was asked to stop; sending the stop again", vin_tail(self.client.vin))
        self.hass.async_create_background_task(
            self._resend_climate_stop(), name=f"volvo-{self.client.vin}-climate-stop-again"
        )
        return True

    def _update_one_off_timers(self) -> datetime:
        """Note when the one-off timers in the latest data are due. Returns the time now, in Home Assistant's zone."""
        now = dt_util.now().astimezone(dt_util.DEFAULT_TIME_ZONE)
        self.one_off_timers.update(one_offs((self.data or {}).get("climate_timers")), now)
        return now

    def finished_climate_timers(self) -> frozenset[str]:
        """One-off timers that have run but still say they are on, until the car switches them off."""
        now = self._update_one_off_timers()
        return self.one_off_timers.finished(now)

    def _check_timer_climate_end(self) -> bool:
        """When a climate a one-off timer started ends, read the timers until that timer shows off.

        The car switches a one-off timer off once it has run; without this its switch and calendar showed it on until
        the next settings read (up to 30 minutes). Returns whether a read was started.
        """
        pc = climate_state.record(self.data)
        if pc is None:
            return False
        was = self.__dict__.get("_timer_climate_running", False)
        running = climate_state.running_status(pc) == "active" and climate_state.start_reason(pc) == "timer"
        self._timer_climate_running = running
        if not was or climate_state.running_status(pc) == "active" or not getattr(self, "climate_timers", False):
            return False
        ran = self.one_off_timers.just_ran(self._update_one_off_timers())
        if not ran:
            return False
        tiers = getattr(self.client, "_tiers", None)
        if tiers is not None:
            tiers.invalidate("climate_timers")
        self.hass.async_create_background_task(
            self._read_timers_until_off(ran), name=f"volvo-{self.client.vin}-climate-timers-refresh"
        )
        return True

    async def _read_timers_until_off(self, timer_ids: frozenset[str]) -> None:
        """Read the timers until none of these is on. Unlike _command_refresh, another change doesn't end it: a poll
        in the same second, with a new "updated at" and the timer still on, did (XC40, 25 Dec 2026)."""
        for delay in POST_COMMAND_DELAYS:
            await asyncio.sleep(delay)
            if timer_ids.isdisjoint(t.timer_id for t in one_offs((self.data or {}).get("climate_timers"))):
                return
            try:
                await self.async_refresh_sections("climate_timers")
            except Exception as err:  # noqa: BLE001 - a follow-up read must never raise into the event loop
                _LOGGER.debug("Reading the climate timers after one ran failed: %s", err)

    async def _resend_climate_stop(self) -> None:
        try:
            res = await self.client.climatization_stop(repeat_ok=True)
            if not res.get("ok"):
                _LOGGER.warning("Sending the climate stop again failed: %s", res)
        except Exception as err:  # noqa: BLE001 - a background re-send must never raise into the event loop
            _LOGGER.warning("Sending the climate stop again failed: %s", err)
            return
        self.note_command("climatization_stop")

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
        self._merge_sections(await self.client.snapshot(only=sections))

    def _merge_sections(self, fresh: dict[str, Any]) -> None:
        """Merge sections just read into the data."""
        data = merge_sections(self.data, fresh)
        if data == self.data:
            return
        self.data = data
        self.last_update_success = True
        if self._adapt_interval(data):
            self._schedule_refresh()
        self.async_update_listeners()

    async def _post_trip_location_reads(self) -> None:
        """After a trip, read the parked location at POST_TRIP_LOCATION_READS, locked or not.

        Volvo may only update the parked position a little after the car stops, so one read at the end of the trip
        can still return the previous spot.
        """
        waited = 0
        for delay in POST_TRIP_LOCATION_READS:
            await asyncio.sleep(delay - waited)
            waited = delay
            try:
                await self.async_refresh_sections("location")
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Post-trip parked location read failed: %s", err)

    def _stream_proven(self, name: str) -> bool:
        """A live stream for this section is running and Volvo has actually pushed an update on it.

        A connection that merely stays open and quiet is not enough: the poll would then trust a stream that may
        never deliver (0.5.8 counted that too).
        """
        tasks, policies = getattr(self, "_stream_tasks", None) or {}, getattr(self, "stream_policies", None) or {}
        task, policy = tasks.get(name), policies.get(name)
        return task is not None and not task.done() and policy is not None and policy.pushed

    def _streamed_sections_to_skip(self) -> set[str]:
        """Sections the poll can leave to their live stream.

        A running stream that delivered a line within STREAM_FRESH_SECONDS: each connection opens with the car's
        current state, so that line is as fresh as a poll read. A proven stream (Volvo has pushed on it) is also
        trusted for up to STREAMED_POLL_SECONDS since a poll or a line read it.
        """
        if self.data is None:
            return set()
        now = time.time()
        polled = self.__dict__.setdefault("_polled_at", {})
        grid = self.__dict__.setdefault("_stream_poll_grid", PollGrid())
        grid.poll_started(now)
        tasks = getattr(self, "_stream_tasks", None) or {}
        skip = set()
        for name in (*STREAMS, *GRPC_STREAMS):
            task, policy = tasks.get(name), (getattr(self, "stream_policies", None) or {}).get(name)
            if task is None or task.done() or policy is None:
                continue
            if policy.last_update is not None and now - policy.last_update < STREAM_FRESH_SECONDS:
                skip.add(name)
                continue
            if not self._stream_proven(name):
                continue
            last = max(polled.get(name, 0.0), self.stream_policies[name].last_update or 0.0)
            if grid.fresh(last, STREAMED_POLL_SECONDS, now):  # on the poll grid, see polltiers.PollGrid
                skip.add(name)
        return skip

    async def _async_update_data(self) -> dict[str, Any]:
        skip = self._streamed_sections_to_skip()
        try:
            snap = await self.client.snapshot(skip=skip) if skip else await self.client.snapshot()
        except VolvoRateLimitedError as e:
            pause = self.client.rate_limit.remaining()
            self._event("poll skipped: paused %.0f s after too many requests", pause)
            self.update_interval = timedelta(seconds=max(pause, self._idle_interval))
            if self.data is not None:
                return self.data  # keep showing what we had; nothing new was read
            raise UpdateFailed(f"api: {e}") from e
        except VolvoAuthError as e:
            if _is_auth_failure(e):
                raise ConfigEntryAuthFailed(str(e)) from e
            if self.data is not None:  # Volvo's sign-in service has a problem: keep what we have and try again
                self._note_failed_reads({"sign-in": str(e)}, {"sign-in"})
                return self.data
            raise UpdateFailed(f"auth: {e}") from e
        except VolvoApiError as e:
            raise UpdateFailed(f"api: {e}") from e

        if self.data is None and (error := _nothing_read(snap)):
            # Home Assistant tries the setup again shortly, rather than starting with every entity unknown.
            raise UpdateFailed(f"nothing could be read: {error}")

        self.client.rate_limit.success()
        if getattr(self.client, "poll_read_car", False):
            self._note_successful_poll()
        now = time.time()
        self._poll_count = getattr(self, "_poll_count", 0) + 1
        polled = self.__dict__.setdefault("_polled_at", {})
        for name, value in snap.items():
            if isinstance(value, dict) and value and "_error" not in value:
                polled[name] = now
        if skip and self.data:
            snap = {**snap, **{name: self.data[name] for name in skip if name in self.data}}
        snap = self._keep_streamed(snap)
        self._note_software_state(snap)
        await self._maybe_reload_car_info()
        self._restart_dead_streams()

        if not self._first_poll_done:
            self._first_poll_done = True
            self.no_data_sections = sections_without_data(snap)
            if has_combustion_engine(self.car_info) is True and battery_reports_charge(snap) is False:
                # A car with an engine whose battery read has no charge level has no plug, whatever its record says.
                self.client.has_charging = False
                self.no_data_sections |= {NO_CHARGING}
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
        usage = self._describe_availability(snap.get("availability"))
        if usage != "none" and usage != self.__dict__.get("_last_usage"):
            self._event("usage mode changed: %s -> %s", self.__dict__.get("_last_usage") or "none", usage)
            self._last_usage = usage
        self._watch_unmapped_fields(snap)
        self._watch_charging_phases(snap)
        # Detect the end of a trip: the car stops being driven. It goes DRIVING -> INACTIVE as soon as it's
        # parked and only reaches ABANDONED minutes later, so waiting for ABANDONED started too late. For 5 minutes
        # the car counts as active, and the parked location is re-read 1 and 3 minutes in.
        try:
            trip = on_a_trip(snap)
            if trip is not None:  # a missing or unknown reading neither starts nor ends a trip
                watch, odometer = self.__dict__.setdefault("_trip_watch", TripWatch()), odometer_metres(snap)
                ended = False
                if trip and not self._prev_in_use:
                    watch.started(now, odometer)
                elif self._prev_in_use and not trip:
                    ended = watch.ended(now, odometer)
                    if not ended:
                        self._event("short trip, odometer not moved: not counted as a trip unless it moves")
                        self._wake_streams("short trip ended")  # the held odometer stream shows whether it moved
                elif not trip:
                    ended = watch.moved(now, odometer)
                if ended:
                    self._post_trip_until = now + POST_TRIP_SECONDS
                    self.client.expect_new_trip()
                    self._event("end of trip: re-reading the parked location after 1 and 3 min")
                    tiers = getattr(self.client, "_tiers", None)
                    if tiers is not None:
                        tiers.invalidate("location")  # the spot read during the drive is the previous one
                    if self.hass is not None:
                        self.hass.async_create_background_task(
                            self._post_trip_location_reads(), name=f"volvo-{self.client.vin}-post-trip-location"
                        )
                self._prev_in_use = trip
        except Exception:  # noqa: BLE001
            pass

        post_trip = self._post_trip_until > now
        # Fuel follows the main poll, and weather and health are read more often, while the car is awake or just parked.
        self.client._tiers.in_use = post_trip or car_awake(snap)
        # The charge now override only matters while a charger is connected.
        was_plugged_in = self.client._tiers.plugged_in
        self.client._tiers.plugged_in = plugged_in(snap)
        if self.client._tiers.plugged_in and not was_plugged_in:
            self._plugged_in_at = now
            self._wake_streams("plugged in")  # start listening for charging errors

        if unreachable(snap):
            self._unreachable_since = self._unreachable_since or now
        else:
            self._unreachable_since = None

        # Reconnect parked streams now: something is happening. Not for charging alone: the battery changes every few
        # seconds then, and only CHARGING_STREAMS need to stay live (plugging in wakes the rest once).
        reason = "trip just ended" if post_trip else active_reason(snap, charging_counts=False)
        if reason is not None:
            self._wake_streams(reason)
        # A proven battery stream pushes the charge level, so charging alone doesn't need the faster poll.
        active = post_trip or is_active(snap, charging_counts=not self._stream_proven("battery"))
        if active:
            seconds = float(self._active_interval)
        elif self._unreachable_since is not None and now - self._unreachable_since >= UNREACHABLE_AFTER_SECONDS:
            seconds = max(float(self._idle_interval), min(self._idle_interval * UNREACHABLE_FACTOR, UNREACHABLE_MAX_SECONDS))
        else:
            seconds = float(self._idle_interval)
        seconds = max(seconds, self.client.rate_limit.remaining())
        self.update_interval = timedelta(seconds=seconds)
        if self.update_interval != previous:
            self._event("poll interval now %.0f s (%s)", seconds, "active" if active else "idle")
        return self.update_interval != previous

    # ----- live update streams -----

    async def async_start_streams(self) -> None:
        """Keep a connection open per state service so pushed updates arrive as they happen.

        The scheduled poll stays as the safety net. A stream that turns out to be a one-line snapshot is
        dropped (see livestream.py) and that service is simply polled.
        """
        if not self._live_updates or self._stream_tasks:
            return
        for name in self._wanted_streams():
            self._start_stream(name)
        if getattr(self.client, "has_charging", True):
            self._stream_tasks["charging_error"] = self.hass.async_create_background_task(
                self._run_error_stream(), name=f"volvo-{self.client.vin}-charging-error-stream"
            )

    def _wanted_streams(self) -> tuple[str, ...]:
        """The state streams to run: all of them, less the battery on a car without a charging plug."""
        names = (*STREAMS, *GRPC_STREAMS)
        if getattr(self.client, "has_charging", True):
            return names
        return tuple(name for name in names if name not in CHARGING_SECTIONS)

    async def async_stop_streams(self) -> None:
        self._start_watch().end()
        tasks = list(self._stream_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._stream_tasks.clear()

    def _start_stream(self, name: str) -> None:
        self._stream_tasks[name] = self.hass.async_create_background_task(
            self._run_stream(name), name=f"volvo-{self.client.vin}-{name}-stream"
        )

    def _open_stream(self, name: str):
        if name in GRPC_STREAMS:
            return getattr(self.client, GRPC_STREAMS[name])()
        return self.client.stream_ndjson(STREAMS[name], self.client._vid_body())

    def _streams_lively(self, name: str = "") -> bool:
        """Reconnect closed streams at once: the car is active (awake, climate, the alarm), a trip just ended, or
        a command was sent in the last PARKED_RECONNECT_SECONDS. Charging alone only counts for CHARGING_STREAMS
        (and when no stream is named)."""
        return self._lively_reason(name) is not None

    def _lively_reason(self, name: str = "") -> str | None:
        """Why closed streams reconnect at once right now (see _streams_lively), or None while they wait."""
        now = time.time()
        if now - getattr(self, "_last_command_at", 0.0) < PARKED_RECONNECT_SECONDS:
            return "command in the last 5 min"
        if getattr(self, "_activity_until", 0.0) > now:
            return f"lookout change in the last 3 min ({getattr(self, '_activity_cause', '?')})"
        if getattr(self, "_post_trip_until", 0.0) > now:
            return "trip ended in the last 5 min"
        if self.data is None:
            return "no data yet"
        reason = active_reason(self.data, charging_counts=False)
        if reason is None and (not name or name in CHARGING_STREAMS):
            reason = active_reason(self.data)
        return reason

    def _note_reconnect(self, how: str) -> None:
        counts = self.__dict__.setdefault("_reconnects", {})
        counts[how] = counts.get(how, 0) + 1

    def stream_pacing(self) -> dict[str, Any]:
        """For diagnostics: why streams reconnect when they do. ``reconnects`` counts each decision after Volvo
        closed a stream; ``wakes`` counts what cut a parked wait short."""
        last = getattr(self, "_last_wake", None)
        return {
            "lively_now": self._lively_reason(),
            "reconnects": dict(sorted(getattr(self, "_reconnects", {}).items())),
            "wakes": dict(sorted(getattr(self, "_wakes", {}).items())),
            "last_wake": (
                {"reason": last[0], "at": datetime.fromtimestamp(last[1], tz=timezone.utc).isoformat()}
                if last else None
            ),
        }

    def _driving(self) -> bool:
        return bool(self.data) and on_a_trip(self.data) is True

    async def _wait_until_trip_ends(self) -> None:
        """Hold a DRIVING_PAUSED_STREAMS stream while the car is driven; the trip ending wakes it."""
        while self._driving():
            wake = self._stream_wake
            wake.clear()  # while driving every stream reconnects at once, so no parked wait is cut short here
            try:
                # Not _wait_for_wake: nearly every reading while driving ends this wait, and the stream is held, not
                # parked, so it isn't a wake to count or log.
                await asyncio.wait_for(wake.wait(), timeout=DRIVING_RECHECK_SECONDS)
            except TimeoutError:
                pass
            await asyncio.sleep(0)

    def charging_error_listener(self) -> dict[str, Any]:
        """For diagnostics: is the charging error stream open, and why (see _errors_matter)."""
        if time.time() - getattr(self, "_last_command_at", 0.0) < ERRORS_LISTEN_SECONDS:
            reason = "after a command"
        elif self._errors_matter():
            reason = "just plugged in"
        else:
            reason = "waiting: no plug-in or command in the last 5 min"
        return {"listening": bool(getattr(self, "_errors_connected", False)), "reason": reason}

    def _stream_log(self) -> StreamLog:
        return self.__dict__.setdefault("_stream_log_state", StreamLog())

    def _watch_unmapped_fields(self, snap: dict[str, Any]) -> None:
        """Record changes of fields Volvo sends whose meaning isn't known yet (UNMAPPED_FIELDS)."""
        watch = self.__dict__.setdefault("_field_watch", FieldWatch())
        for section, names in UNMAPPED_FIELDS.items():
            reading = (snap.get(section) or {}).get(section)
            if isinstance(reading, dict) and reading:
                for line in watch.changes(section, {name: reading[name] for name in names if name in reading}):
                    self._event("%s", line)

    def _watch_charging_phases(self, snap: dict[str, Any]) -> None:
        """The number of AC phases while charging, and None once it stops.

        The battery reply names it (``chargingPhases``). A reply that leaves it out takes a request of its own, once
        each time the car starts drawing current: a charger that changes phases stops the current first.
        """
        battery = (snap.get("battery") or {}).get("battery") or {}
        charging = is_charging(snap)
        named = CHARGING_PHASES.get(str(battery.get("chargingPhases"))) if charging else None
        if named:
            self.charging_phases = named
            self._phases_start = object()  # known for this charge: no request, and a late reply is dropped
            return
        if not (charging and battery.get("chargingCurrentAmps")):
            self.charging_phases = None
            self._phases_start = None
            return
        if self.__dict__.get("_phases_start") is None and self.hass is not None:
            self.charging_phases = None
            start = self._phases_start = object()
            self.hass.async_create_background_task(
                self._read_charging_phases(start), name=f"volvo-{self.client.vin}-charging-phases"
            )

    async def _read_charging_phases(self, start: object) -> None:
        """``start`` is the charge this read is for: a reply that comes after it stopped is dropped."""
        for attempt in range(PHASES_READ_ATTEMPTS):
            if attempt:
                await asyncio.sleep(max(PHASES_RETRY_SECONDS, self.client.rate_limit.remaining()))
            if self._phases_start is not start:
                return
            try:
                value = await self.client.get_battery_field_32()
            except Exception as err:  # noqa: BLE001 - an extra detail: it must never disturb the battery readings
                _LOGGER.debug("Reading the charging phases failed: %s", err)
                continue
            if self._phases_start is not start:
                return
            self._event("charging started, battery.unknown_32: %s", "not sent" if value is None else value)
            self.charging_phases = value if value in (1, 3) else None
            self.async_update_listeners()
            return

    def _event(self, line: str, *args: Any, keep: bool = True) -> None:
        """Add to the diagnostics event history (unless ``keep`` is False), and to the debug log. No identifiers or
        positions in ``line``."""
        text = line % args if args else line
        if not keep:
            _LOGGER.debug("%s", text)
            return
        history = self.__dict__.get("events")
        if history is None:
            history = self.events = EventHistory()
        history.add(text)
        _LOGGER.debug("%s", text)

    @staticmethod
    def _describe_availability(section: Any) -> str:
        avail = (section or {}).get("availability") if isinstance(section, dict) else None
        if not isinstance(avail, dict):
            return "none"
        mode = str(avail.get("usageMode", "?")).removeprefix("USAGE_MODE_")
        status = str(avail.get("availabilityStatus", "?")).removeprefix("AVAILABILITY_STATUS_")
        reason = str(avail.get("unavailableReason", "?")).removeprefix("UNAVAILABLE_REASON_")
        return f"usage mode {mode}, {status}" + ("" if status == "AVAILABLE" else f" ({reason})")

    def _wake_streams(self, reason: str = "other") -> None:
        if (errors_wake := self.__dict__.get("_errors_wake")) is not None:
            errors_wake.set()
        wake = self.__dict__.get("_stream_wake")
        if wake is None:
            return
        # Count and log only what cuts a wait short: nearly every reading while the car is active calls this.
        if not wake.is_set() and self.__dict__.get("_streams_waiting", 0) > 0:
            self._event("waking parked streams: %s", reason)
            wakes = self.__dict__.setdefault("_wakes", {})
            wakes[reason] = wakes.get(reason, 0) + 1
            self._last_wake = (reason, time.time())
        wake.set()

    async def _wait_for_wake(self, wake: asyncio.Event, timeout: float) -> None:
        """Wait for something to happen, at most ``timeout`` seconds (then TimeoutError), counted as a waiting stream."""
        self._streams_waiting = self.__dict__.get("_streams_waiting", 0) + 1
        try:
            await asyncio.wait_for(wake.wait(), timeout=timeout)
        finally:
            self._streams_waiting -= 1

    async def _reconnect_pause(self, name: str, delay: float, *, healthy: bool = True) -> None:
        """Wait before reconnecting a stream Volvo closed.

        While something is happening: at once after a normal close (``healthy``), else ``delay`` (backoff).
        While parked: lookout streams (doors and locks only) after LOOKOUT_RECONNECT_SECONDS, the rest up to
        their PARKED_WAITS (PARKED_RECONNECT_SECONDS if not listed), cut short as soon as something happens.
        """
        wake = self._stream_wake
        if name in DRIVING_PAUSED_STREAMS and self._driving():
            await self._wait_until_trip_ends()
            return
        wake.clear()
        lively = self._lively_reason(name)
        if lively is not None:
            wait = 0.0 if healthy else delay
            self._note_reconnect(f"at once: {lively}")
        elif name in LOOKOUT_STREAMS:
            wait = max(delay, LOOKOUT_RECONNECT_SECONDS) if not healthy else LOOKOUT_RECONNECT_SECONDS
            self._note_reconnect("lookout wait")
        else:
            parked = PARKED_WAITS.get(name, PARKED_RECONNECT_SECONDS)
            timeout = parked if healthy else max(delay, parked)
            try:
                await self._wait_for_wake(wake, timeout)
                last = getattr(self, "_last_wake", None)
                self._note_reconnect(f"parked wait cut short: {last[0] if last else '?'}")
            except TimeoutError:
                self._note_reconnect(f"parked wait ({f'{parked / 60:.0f} min' if parked >= 60 else f'{parked:.0f} s'})")
            return
        if wait > 0:
            await asyncio.sleep(wait)

    def _restart_dead_streams(self) -> None:
        """After a good poll: restart a state stream whose task died, or whose open connection has delivered
        nothing for STALE_POLL_INTERVALS idle intervals."""
        if not self._live_updates or not self._stream_tasks:
            return
        stale_after = self._idle_interval * STALE_POLL_INTERVALS
        now = time.time()
        for name in self._wanted_streams():
            task, policy = self._stream_tasks.get(name), self.stream_policies.get(name)
            if policy is not None and policy.snapshot_only:
                continue  # a one-line snapshot: polled instead, on purpose
            dead = task is None or task.done()
            silent = (
                not dead and policy is not None and policy.connected and policy.last_update is not None
                and now - policy.last_update > stale_after
            )
            if not (dead or silent):
                continue
            _LOGGER.info("Volvo %s stream %s; restarting it", name, "stopped" if dead else "went silent")
            if task is not None and not task.done():
                task.cancel()
            self._start_stream(name)

    async def _run_stream(self, name: str) -> None:
        policy = self.stream_policies.get(name) or StreamPolicy()
        self.stream_policies[name] = policy
        while True:
            started = time.monotonic()
            lines = 0
            policy.connection_opened()
            self._event("%s stream: connecting", name, keep=self._stream_log().opened(name))
            try:
                async for frame in self._open_stream(name):
                    lines += 1
                    if lines == 2 and not policy.proven:
                        _LOGGER.info("Volvo pushes %s updates: live updates work for this service", name)
                    policy.line_received(lines, time.time())
                    self._apply_stream_frame(name, frame, line=lines)
            except asyncio.CancelledError:
                policy.connected = False
                raise
            except TimeoutError:
                # Silent for the whole read timeout: on a parked car that just means nothing changed.
                delay = policy.connection_went_quiet(lines, time.monotonic() - started)
                self._stream_log().failed(name)
                self._event("%s stream: quiet for the whole read timeout after %d line(s)", name, lines)
                if delay:
                    await asyncio.sleep(delay)
                continue
            except VolvoRateLimitedError:
                policy.connected = False
                self._stream_log().failed(name)
                self._event("%s stream: too many requests, waiting %.0f s", name, self.client.rate_limit.remaining())
                await asyncio.sleep(max(self.client.rate_limit.remaining(), BACKOFF_START))
                continue
            except Exception as err:  # noqa: BLE001 - a broken stream must never take the integration down
                delay = policy.connection_failed()
                self._stream_log().failed(name)
                self._event("%s stream: failed (%s), retrying in %.0f s", name, type(err).__name__, delay)
                await asyncio.sleep(delay)
                continue
            lasted = time.monotonic() - started
            self._event("%s stream: closed after %.0f s, %d line(s)", name, lasted, lines,
                        keep=self._stream_log().closed(name, lasted))
            delay = policy.connection_ended(lines, time.monotonic() - started)
            if delay is None:
                self._event("%s stream: a one-off snapshot, not a stream; polled instead", name)
                _LOGGER.info("Volvo sends %s as a one-off snapshot, not a stream; it is polled instead", name)
                return
            await self._reconnect_pause(name, delay, healthy=policy.last_end_healthy)

    def _errors_matter(self) -> bool:
        """Listen for charging errors only for ERRORS_LISTEN_SECONDS after plugging in or a command.

        Volvo sends an error only at the moment a charging or timer change fails and keeps no error state, so a poll
        would miss it. Listening the whole time the car was plugged in cost a reconnect every 2 minutes (24 December: 496
        requests in 27 hours on an XC40, and no errors) for an error that can only follow a change; the Volvo app shows
        errors from changes made there itself.
        """
        if time.time() - getattr(self, "_last_command_at", 0.0) < ERRORS_LISTEN_SECONDS:
            return True
        return time.time() - getattr(self, "_plugged_in_at", 0.0) < ERRORS_LISTEN_SECONDS

    async def _wait_until_errors_matter(self) -> None:
        """Wait until charging errors matter, re-checked on every wake and every ERRORS_RECHECK_SECONDS.

        It has its own event, cleared before each wait. The streams' shared one stays set until a stream next
        reconnects, up to 2 minutes, and waiting on an event that is already set returns at once: until 0.6.5b5 this
        loop then kept a processor core busy, mostly in the 5 minutes after a trip.
        """
        wake = self.__dict__.setdefault("_errors_wake", asyncio.Event())
        while True:
            wake.clear()  # before the check, so a wake after it isn't lost
            if self._errors_matter():
                return
            try:
                await asyncio.wait_for(wake.wait(), timeout=ERRORS_RECHECK_SECONDS)
            except TimeoutError:
                pass

    async def _run_error_stream(self) -> None:
        """Listen to the chronos error stream just after plugging in or a command (see _errors_matter).

        It's silent while all is well, so a quiet connection is normal. The gateway closes a silent connection after
        STREAM_IDLE_TIMEOUT; that is a clean end, not a failure. Each message becomes the ``charging_error``
        section (the Last charging error sensor).
        """
        backoff = BACKOFF_START
        while True:
            await self._wait_until_errors_matter()
            started = time.monotonic()
            self._errors_connected = True
            policy = self.__dict__.setdefault("errors_policy", StreamPolicy())
            policy.connection_opened()
            lines = 0
            try:
                try:
                    async for frame in self.client.stream_errors():
                        lines += 1
                        policy.line_received(lines, time.time())
                        if isinstance(frame, dict) and frame:
                            _LOGGER.info("Volvo reported a charging or climate timer error: %s", frame)
                            self._event("charging_error stream: an error was reported")
                            self._apply_stream_frame("charging_error", frame)
                finally:
                    self._errors_connected = False
                    policy.silent_connection_ended(time.monotonic() - started)
            except asyncio.CancelledError:
                raise
            except TimeoutError:  # includes aiohttp's read timeout: silent for the whole idle timeout
                pass  # reconnect at once
            except VolvoRateLimitedError:
                pause = max(self.client.rate_limit.remaining(), BACKOFF_START)
                self._event("charging_error stream: too many requests, waiting %.0f s", pause)
                await asyncio.sleep(pause)
                continue
            except Exception as err:  # noqa: BLE001 - never take the integration down
                self._event("charging_error stream: failed (%s), retrying in %.0f s", type(err).__name__, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
                continue
            if time.monotonic() - started >= PROVEN_AFTER_SECONDS:
                backoff = BACKOFF_START
                continue  # at once while errors matter; otherwise _wait_until_errors_matter waits
            await asyncio.sleep(backoff)  # closed quickly: don't turn it into a request loop
            backoff = min(backoff * 2, BACKOFF_MAX)

    def _keep_streamed(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Keep the last value of sections this poll failed to read, and of streamed ones it got back empty.

        A live stream may be the only source that works for a section (the same
        bug ericyew fixed for the Polestar odometer). Without this, a failed
        poll would wipe the value until the next good read or stream frame.
        """
        failed = {n: v["_error"] for n, v in snap.items() if isinstance(v, dict) and "_error" in v}
        kept = {}
        for name in {*failed, *self._streamed}:
            old = (self.data or {}).get(name)
            if (name in failed or not snap.get(name)) and old and "_error" not in old:
                kept[name] = old
        self._note_failed_reads({n: e for n, e in failed.items() if n in kept}, {*snap, "sign-in"})
        return {**snap, **kept} if kept else snap

    def _note_failed_reads(self, failed: dict[str, str], tried: set[str]) -> None:
        """Log a section once when its last value is kept because it can't be read, and once when it can again."""
        before = self.__dict__.setdefault("_failing_reads", set())
        for name in sorted(failed.keys() - before):
            _LOGGER.warning("Reading %s failed (%s); keeping the last value until it recovers", name, failed[name])
            self._event("reading %s failed", name)
        recovered = (before & tried) - failed.keys()
        for name in sorted(recovered):
            _LOGGER.info("Reading %s recovered", name)
            self._event("reading %s recovered", name)
        self._failing_reads = (before | failed.keys()) - recovered

    def _apply_stream_frame(self, name: str, frame: dict[str, Any], line: int | None = None) -> None:
        if frame:
            self._streamed.add(name)
            tiers = getattr(self.client, "_tiers", None)
            if tiers is not None and tiers.is_slow(name):
                tiers.put(name, frame)  # a poll served from the cache must not undo a newer streamed value
        if self.data is None or self.data.get(name) == frame:
            return
        previous = self.data.get(name)
        # The first line of a connection is the car's current state, which differs from the poll's copy in small ways
        # (timestamps) even when nothing happened: only later lines are pushes. Real door, lock and window changes
        # are recorded as lookout changes below; usage mode changes in _adapt_interval.
        if name != "availability" and line is not None and line >= 2:
            self._event("%s stream: pushed a change", name)
        if name in LOOKOUT_STREAMS and previous and _lookout_view(previous) != _lookout_view(frame):
            # A door, lock or the alarm changed: someone is at the car. Keep every stream live for a
            # while and reconnect the waiting ones now.
            self._activity_until = time.time() + LOOKOUT_LIVELY_SECONDS
            changes = _lookout_changes(previous, frame)
            self._activity_cause = changes[0]  # one is enough to say why the streams are quick
            for change in changes:
                self._event("lookout change: %s", change)
            self._wake_streams(f"lookout: {self._activity_cause}")
        data = {**self.data, name: frame}
        self.data = data
        self.last_update_success = True
        if self._adapt_interval(data):
            self._schedule_refresh()  # start the new interval now
        self.async_update_listeners()
