"""Charge-now state, the chronos error stream and raw protobuf helpers (pure Python, no Home Assistant imports).

Field numbers come from the Volvo and Polestar apps; the shapes were checked against an XC40 on 28 Nov 2026.
"""

from __future__ import annotations

import struct
from datetime import UTC, datetime
from typing import Any

# ----- charge now (ChargeNowService/GetEnabledOverrideChargeTimerAction, gateway JSON) -----

_ACTIVE_STATES = ("STATE_OVERRIDE_ACTIVE", "STATE_OVERRIDE_ACTIVE_PENDING")


def charge_now_active(reply: dict[str, Any] | None) -> bool | None:
    """True while charge now overrides the charge timer (or is about to), None when unknown.

    An XC40 parked and unplugged sends ``STATE_OVERRIDE_NOT_ACTIVE``.
    """
    state = (reply or {}).get("overrideChargeTimerState")
    if not isinstance(state, str) or state.endswith("_UNSPECIFIED"):
        return None
    return state in _ACTIVE_STATES


def charge_now_attributes(reply: dict[str, Any] | None) -> dict[str, Any]:
    """{"state": "override_not_active", "app_offers": "not_applicable"} from the gateway reply."""
    reply = reply or {}
    state = reply.get("overrideChargeTimerState")
    action = reply.get("enabledOverrideChargeTimerAction")
    attrs: dict[str, Any] = {}
    if isinstance(state, str):
        attrs["state"] = state.removeprefix("STATE_").lower()
    if isinstance(action, str):
        # Which charge-now button the app offers now: charge_now, resume_schedule or not_applicable.
        attrs["app_offers"] = action.removeprefix("ACTION_").lower()
    return attrs


# ----- chronos errors (ErrorService/GetErrors, gateway JSON) -----

# Gateway key -> (setting name, the key of its action enum or None).
_ERROR_DOMAINS: tuple[tuple[str, str, str | None], ...] = (
    ("ampLimitError", "amp_limit", None),
    ("chargeLocationError", "charge_location", "chargeLocationAction"),
    ("chargeNowError", "charge_now", "chargeNowAction"),
    ("globalChargeTimerError", "global_charge_timer", None),
    ("parkingClimateTimerError", "parking_climate_timer", "parkingClimateTimerAction"),
    ("targetSocError", "target_soc", None),
)
_ACTION_PREFIXES = ("CHARGE_LOCATION_ACTION_", "CHARGE_NOW_ACTION_", "PARKING_CLIMATE_TIMER_ACTION_")


def error_time(frame: dict[str, Any] | None) -> datetime | None:
    """When the error happened. The gateway sends a Timestamp as {seconds, nanos} (or an ISO string)."""
    value = (frame or {}).get("errorTime")
    if isinstance(value, dict):
        try:
            seconds = int(value.get("seconds") or 0)
        except (TypeError, ValueError):
            return None
        return datetime.fromtimestamp(seconds, tz=UTC) if seconds > 0 else None
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def error_attributes(frame: dict[str, Any] | None) -> dict[str, Any]:
    """What failed and why, e.g. {"setting": "charge_now", "error": "car", "action": "start_override_charge_timer"}."""
    for key, setting, action_key in _ERROR_DOMAINS:
        detail = (frame or {}).get(key)
        if not isinstance(detail, dict):
            continue
        attrs: dict[str, Any] = {"setting": setting}
        error = detail.get("error")
        # The gateway leaves out the first enum value (ERROR_UNSPECIFIED), so a missing error is "unspecified".
        attrs["error"] = error.removeprefix("ERROR_").lower() if isinstance(error, str) else "unspecified"
        action = detail.get(action_key) if action_key else None
        if isinstance(action, str):
            for prefix in _ACTION_PREFIXES:
                action = action.removeprefix(prefix)
            attrs["action"] = action.lower()
        return attrs
    return {}


# ----- whether a setting has reached the car (chronos Metadata / updatedAt, gateway JSON) -----


def updated_at_attributes(item: dict[str, Any] | None) -> dict[str, Any]:
    """{"updated_at": ISO time, "changed_by": "mapp"} from a chronos setting (int64 ms as a string, as the gateway sends).

    ``changed_by`` is the backend's source: ``mapp`` (the app) or ``car`` on an XC40 (28 Nov 2026).
    """
    if not isinstance(item, dict):
        return {}
    attrs: dict[str, Any] = {}
    try:
        millis = int(item.get("updatedAt") or 0)
    except (TypeError, ValueError):
        millis = 0
    if millis > 0:
        attrs["updated_at"] = datetime.fromtimestamp(millis / 1000, tz=UTC).isoformat()
    source = item.get("source")
    if isinstance(source, str) and source:
        attrs["changed_by"] = source
    return attrs


def target_soc_attributes(reply: dict[str, Any] | None) -> dict[str, Any]:
    """updated_at and changed_by from a GetTargetSoc reply, and ``pending_target`` while the car hasn't confirmed a new one."""
    reply = reply if isinstance(reply, dict) else {}
    attrs = updated_at_attributes(reply.get("targetSoc"))
    pending = reply.get("pendingTargetSoc")
    try:
        level = int((pending or {}).get("batteryChargeTargetLevel") or 0) if isinstance(pending, dict) else 0
    except (TypeError, ValueError):
        level = 0
    if level > 0:
        attrs["pending_target"] = level
    return attrs


def sync_attributes(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """updated_at, changed_by and whether the change has reached the car, from chronos Metadata.

    ``sync_status`` is ``synced`` once the car has it; ``syncing``, ``retrying`` or ``retrying_car_offline`` while
    it's on its way, and ``error`` if the car refused it. The gateway leaves out SYNC_STATUS_UNKNOWN.
    """
    attrs = updated_at_attributes(metadata)
    sync = (metadata or {}).get("syncStatus") if isinstance(metadata, dict) else None
    if isinstance(sync, dict):
        status = sync.get("status")
        if isinstance(status, str) and status and status != "SYNC_STATUS_UNKNOWN":
            attrs["sync_status"] = status.lower()
        if sync.get("message"):
            attrs["sync_message"] = sync["message"]
    return attrs


# ----- air purification (PreCleaningService/GetPreCleaning, gateway JSON) -----


def _iso(value: Any) -> str | None:
    if isinstance(value, dict):
        try:
            seconds = int(value.get("seconds") or 0)
        except (TypeError, ValueError):
            return None
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat() if seconds > 0 else None
    return None


def air_purification_attributes(info: dict[str, Any] | None) -> dict[str, Any]:
    """Attributes for Air purification last cycle: when it started, when the air was measured and what it read.

    ``air_quality_index`` is the car's own index; ``pm2_5`` is what the Air quality sensor would show. Zero means
    not measured, so both are left out then (an XC40 sends 0 for both, 28 Nov 2026).
    """
    if not isinstance(info, dict):
        return {}
    attrs: dict[str, Any] = {}
    for name, key in (("started_at", "startedAt"), ("measured_at", "measurementDate")):
        stamp = _iso(info.get(key))
        if stamp:
            attrs[name] = stamp
    for name, key in (("air_quality_index", "measuredAirQualityIndex"), ("pm2_5", "measuredParticulateMatter25")):
        value = info.get(key)
        if isinstance(value, int) and value > 0:
            attrs[name] = value
    if _iso(info.get("lastCycleCompleted")):
        attrs["last_cycle_valid"] = bool(info.get("lastCycleValid", False))
    health = info.get("airFilterHealthStatus")
    if isinstance(health, str) and not health.endswith("_UNSPECIFIED"):
        attrs["air_filter_health"] = health.removeprefix("AIR_FILTER_HEALTH_STATUS_").lower()
    return attrs


# The cabin air filter ratings the iOS app 7.7.0 shows. It says to replace the filter at moderate or poor.
AIR_FILTER_OPTIONS = ("excellent", "good", "moderate", "poor")
AIR_FILTER_REPLACE = frozenset({"moderate", "poor"})


def air_filter_health(info: dict[str, Any] | None) -> str | None:
    """The cabin air filter rating from PreCleaningService (``airFilterHealthStatus``), or None.

    The app's labels are known but not the server's enum names, so the value is taken as
    ``AIR_FILTER_HEALTH_STATUS_<RATING>``; anything outside AIR_FILTER_OPTIONS is None. An XC40 sends
    ``UNSPECIFIED`` (28 Nov 2026).
    """
    raw = (info or {}).get("airFilterHealthStatus") if isinstance(info, dict) else None
    if not isinstance(raw, str):
        return None
    rating = raw.removeprefix("AIR_FILTER_HEALTH_STATUS_").lower()
    return rating if rating in AIR_FILTER_OPTIONS else None


def air_filter_needs_replacing(info: dict[str, Any] | None) -> bool | None:
    """True when the cabin air filter rating is moderate or poor; None when the car doesn't rate it."""
    rating = air_filter_health(info)
    return None if rating is None else rating in AIR_FILTER_REPLACE


# ----- raw protobuf (for replies outside the JSON gateway) -----


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return result, pos


def fields(data: bytes) -> list[tuple[int, int, Any]]:
    """[(field number, wire type, value)]: varints as int, length-delimited as bytes, fixed as raw bytes.

    Raises ValueError when ``data`` isn't a valid message.
    """
    out: list[tuple[int, int, Any]] = []
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        num, wire = key >> 3, key & 7
        if num == 0:
            raise ValueError("field 0")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 2:
            length, pos = _varint(data, pos)
            if pos + length > len(data):
                raise ValueError("truncated bytes")
            value, pos = data[pos:pos + length], pos + length
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            if pos + size > len(data):
                raise ValueError("truncated fixed")
            value, pos = data[pos:pos + size], pos + size
        else:
            raise ValueError(f"wire type {wire}")
        out.append((num, wire, value))
    return out


def describe(data: bytes, depth: int = 0) -> Any:
    """Best guess for a raw message with no schema: {"unknown_<n>": value}, text, or hex. For diagnostics."""
    if not data:
        return ""
    try:
        text = data.decode("utf-8")
        if text.isprintable():
            return text
    except UnicodeDecodeError:
        pass
    if depth < 8:
        try:
            out: dict[str, Any] = {}
            for num, wire, value in fields(data):
                shown = describe(value, depth + 1) if wire == 2 else (value if wire == 0 else "hex:" + value.hex())
                key = f"unknown_{num}"
                if key in out:
                    prev = out[key]
                    out[key] = (prev if isinstance(prev, list) else [prev]) + [shown]
                else:
                    out[key] = shown
            return out
        except ValueError:
            pass
    return "hex:" + data.hex()


def battery_field_32_from_reply(reply: bytes | None) -> int | None:
    """Field 32 of the battery in a raw GetBattery reply (1 = id, 2 = vin, 3 = battery), or None when it isn't sent.

    It is the number of charging phases. A Polestar 2 (22 Dec 2026) sent 1 or 3 in step with its charging power, about
    1.4 or 4.3 kW at the same 6 A, over 14 AC sessions, and an S60 (31 Dec 2026) sent 1 here with ``chargingPhases:
    CHARGING_PHASES_ONE_PHASE_AC`` in its JSON reply. Not every JSON reply names it. The Polestar 2 sent 1 also while
    plugged in and idle, and 4 while unplugged or away from home (likely DC). Raises ValueError on a malformed reply.
    """
    for num, wire, battery in fields(reply or b""):
        if num == 3 and wire == 2:
            return next((v for n, w, v in fields(battery) if n == 32 and w == 0), None)
    return None


def health_12v_level_from_reply(reply: bytes | None) -> float | None:
    """Field 49 of the health in a raw GetHealth reply: the 12V battery charge in percent, or None when it isn't sent.

    The JSON reply leaves it out. Community testing only (credit: github.com/hugo-nz), and only some cars send it. A float on the wire.
    Raises ValueError on a malformed reply.
    """
    for num, wire, health in fields(reply or b""):
        if num == 3 and wire == 2:
            value = next((v for n, w, v in fields(health) if n == 49 and w == 5), None)
            if isinstance(value, bytes):
                value = struct.unpack("<f", value)[0]
            if isinstance(value, float) and 0 <= value <= 100:
                return round(value, 1)
    return None


def _my_car_fields(reply: bytes | None, vin: str) -> list[tuple[int, int, Any]] | None:
    """The fields of ``vin``'s car message in a raw GetMyCars reply, or None.

    GetMyCarsResponse: 1 = repeated MyCar; MyCar: 1 = car; car: 1 = vin. Raises ValueError on a malformed reply.
    """
    if not reply:
        return None
    for num, wire, my_car in fields(reply):
        if num != 1 or wire != 2:
            continue
        car = next((v for n, w, v in fields(my_car) if n == 1 and w == 2), None)
        if car is None:
            continue
        car_fields = fields(car)
        car_vin = next((v for n, w, v in car_fields if n == 1 and w == 2), b"")
        if car_vin.decode("utf-8", "replace") == vin:
            return car_fields
    return None


def installed_at_from_my_cars(reply: bytes | None, vin: str) -> int | None:
    """Car record field 92 (``car_software_updated_at``, a Timestamp) for ``vin`` in a raw GetMyCars reply.

    Unnamed until the iOS app 7.7.0 named it. An XC40 sends it about 47 s after its last OTA install finished;
    a car with no OTA yet doesn't. Epoch seconds, or None.
    """
    try:
        car_fields = _my_car_fields(reply, vin)
        if car_fields is None:
            return None
        stamp = next((v for n, w, v in car_fields if n == 92 and w == 2), None)
        if stamp is None:
            return None
        seconds = next((v for n, w, v in fields(stamp) if n == 1 and w == 0), 0)
        return seconds if seconds > 0 else None
    except ValueError:
        return None


def installed_version_from_my_cars(reply: bytes | None, vin: str) -> str | None:
    """Car record field 9 (``consumer_software_version``) for ``vin`` in a raw GetMyCars reply: the installed version.

    The same value the app's Garage screen shows (5.2.16 on the XC40, 29 Nov 2026). OTA discovery's version is the
    *offered* update instead, so this comes first (as kildahldev e96711e does for Polestar, upstream #43).
    """
    try:
        car_fields = _my_car_fields(reply, vin)
        if car_fields is None:
            return None
        version = next((v for n, w, v in car_fields if n == 9 and w == 2), b"")
        return version.decode("utf-8", "replace") or None
    except ValueError:
        return None


# ElectricInletType, in the order the iOS app 7.7.0 lists it. An AU XC40 sends 3 (CCS Type 2).
ELECTRIC_INLET_TYPES = {
    1: "none",
    2: "ccs_type_1",
    3: "ccs_type_2",
    4: "gb_t_ac_and_dc",
    5: "chademo_and_type_1",
    6: "nacs",
    7: "type_1",
    8: "type_2",
    9: "gb_t_ac",
}


def charging_inlet_from_my_cars(reply: bytes | None, vin: str) -> dict[str, Any]:
    """The car's charging inlet from a raw GetMyCars reply: {inlet_type, supports_ac_charging, supports_dc_charging}.

    Car field 35 = charging; charging 43 = electric_inlet_type, 44 = supports_ac_charging, 45 = supports_dc_charging
    (named by the iOS app 7.7.0). Empty when the server doesn't send field 43, since then it doesn't know about
    44 and 45 either; otherwise a missing 44 or 45 is false (proto3 leaves out false). An unknown inlet value
    comes back as ``unknown_<n>``.
    """
    try:
        car_fields = _my_car_fields(reply, vin)
        if car_fields is None:
            return {}
        charging = next((v for n, w, v in car_fields if n == 35 and w == 2), None)
        if charging is None:
            return {}
        values = {n: v for n, w, v in fields(charging) if w == 0 and n in (43, 44, 45)}
    except ValueError:
        return {}
    inlet = values.get(43)
    if not inlet:
        return {}
    return {
        "inlet_type": ELECTRIC_INLET_TYPES.get(inlet, f"unknown_{inlet}"),
        "supports_ac_charging": bool(values.get(44, 0)),
        "supports_dc_charging": bool(values.get(45, 0)),
    }


def avg_consumption_bug_from_my_cars(reply: bytes | None, vin: str) -> bool | None:
    """Whether Volvo flags this car's average electric consumption as wrong, from a raw GetMyCars reply.

    Car field 74 = restricted (per-software quirks); restricted 12 = has_reports_avg_electric_consumption_bug
    (named by the iOS app 7.7.0, which then shows "Average electric consumption unavailable"). None when the
    reply has no restricted message; a restricted message without field 12 means false.
    """
    try:
        car_fields = _my_car_fields(reply, vin)
        if car_fields is None:
            return None
        restricted = next((v for n, w, v in car_fields if n == 74 and w == 2), None)
        if restricted is None:
            return None
        return any(n == 12 and w == 0 and v for n, w, v in fields(restricted))
    except ValueError:
        return None


def data_sharing_from_reply(reply: bytes | None) -> dict[str, bool] | None:
    """{"enabled", "car_in_sync", "read_only"} from a raw GetRemoteFunctionDataSharing reply (fields 1, 2, 3).

    Proto3 leaves out false values, so a missing field is false. An XC40 sends all three true.
    """
    if reply is None:
        return None
    try:
        values = {n: bool(v) for n, w, v in fields(reply) if w == 0}
    except ValueError:
        return None
    return {"enabled": values.get(1, False), "car_in_sync": values.get(2, False), "read_only": values.get(3, False)}


# ----- saved charge locations (ChargeLocationService) -----


def at_charge_location(reply: dict[str, Any] | None) -> bool | None:
    """True at a saved charge location, False at none, None when not known (no reply yet, or a failed one)."""
    if not isinstance(reply, dict) or "_error" in reply or not reply:
        return None
    return bool(reply.get("locationId"))


def at_charge_location_attributes(reply: dict[str, Any] | None, locations: dict[str, Any] | None) -> dict[str, Any]:
    """The location's id and name, when it arrived, and how many locations are saved."""
    saved = [
        loc for key in ("chargeLocations", "pendingChargeLocations") for loc in ((locations or {}).get(key) or [])
        if isinstance(loc, dict)
    ]
    attrs: dict[str, Any] = {
        "saved_locations": len(saved),
        "locations": [
            {"location_id": loc.get("locationId"), "name": loc.get("locationAlias")}
            for loc in saved if loc.get("locationId")
        ],
    }
    location_id = (reply or {}).get("locationId") if isinstance(reply, dict) else None
    if location_id:
        attrs["location_id"] = location_id
        match = next((loc for loc in saved if loc.get("locationId") == location_id), None)
        if match and match.get("locationAlias"):
            attrs["location"] = match["locationAlias"]
        try:
            arrived = int((reply or {}).get("arrivedAtTimestamp") or 0)
        except (TypeError, ValueError):
            arrived = 0
        if arrived > 0:
            # Milliseconds like the other chronos times; read as seconds if it is too small to be milliseconds.
            seconds = arrived / 1000 if arrived > 100_000_000_000 else arrived
            attrs["arrived_at"] = datetime.fromtimestamp(seconds, tz=UTC).isoformat()
    return attrs
