"""Outside air quality and pollen at the car's location (REST ``GET /air-quality/current-conditions/{vin}``).

The Volvo app's OutsideAirQualityService reads it from the same host as the other REST calls, with the same
sign-in. Pure Python (no Home Assistant imports) so it can be tested on its own.

Live reply (Australia, 5 December 2026, read with a Polestar account on the same backend)::

    {"aqiData": {"datetime": 1796464800000, "aqi": -1, "numLevels": 3,
                 "pollutants": [{"displayName": "NO₂", "fullName": "Nitrogen dioxide", "aqi": -1,
                                 "concentration": {"value": "6", "unit": "µg/m³", "level": 1}}, ...]},
     "pollenData": {"numLevels": 6,
                    "pollenTypes": [{"displayName": "Grass", "overallLevel": 3,
                                     "plants": [{"displayName": "Graminales", "level": 3}]}]},
     "error": null}

``aqi`` is -1 where the provider gives no index. Pollutant levels run 1 good, 2 moderate, 3 bad (the app's
PollutantLevel) and pollen levels 1 none to 6 very high (the app's PollenLevel); 0 is unknown.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from typing import Any

PATH = "/air-quality/current-conditions/{vin}"

POLLUTANT_LEVEL_OPTIONS: list[str] = ["good", "moderate", "bad"]
POLLEN_LEVEL_OPTIONS: list[str] = ["none", "very_low", "low", "moderate", "high", "very_high"]

_POLLEN_ALIASES = {"graminales": "grass", "poaceae": "grass", "artemisia": "mugwort", "ambrosia": "ragweed"}


def slug(name: str) -> str:
    """"PM2.5" -> "pm25", "NO₂" -> "no2", "Grass" -> "grass"."""
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKC", name or "").casefold())


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _level(value: Any) -> int | None:
    number = _int(value)
    return number if number is not None and number > 0 else None


def _name(level: int | None, options: list[str]) -> str | None:
    return options[level - 1] if level is not None and 1 <= level <= len(options) else None


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ha_unit(unit: str | None) -> str | None:
    """The reply's "µg/m³" uses the micro sign; Home Assistant's constant uses the Greek mu."""
    if not unit:
        return None
    return unit.replace("µ", "μ").replace("m3", "m³")


def parse(data: Any) -> dict[str, Any]:
    """The reply as a snapshot section; ``{}`` when it holds neither air quality nor pollen.

    ``{"report_time", "aqi", "level", "pollutants": {key: {...}}, "pollen": {key: {...}}}``
    """
    if not isinstance(data, dict):
        return {}
    aqi_data = data.get("aqiData") if isinstance(data.get("aqiData"), dict) else {}
    pollen_data = data.get("pollenData") if isinstance(data.get("pollenData"), dict) else {}
    pollutants: dict[str, dict[str, Any]] = {}
    for item in aqi_data.get("pollutants") or ():
        if not isinstance(item, dict):
            continue
        display = str(item.get("displayName") or "").strip()
        key = slug(display)
        if not key:
            continue
        conc = item.get("concentration") if isinstance(item.get("concentration"), dict) else {}
        level = _level(conc.get("level", item.get("level")))
        aqi = _int(item.get("aqi"))
        pollutants[key] = {
            "name": display,
            "full_name": item.get("fullName") or None,
            "value": _float(conc.get("value")),
            "unit": ha_unit(conc.get("unit")),
            "level": _name(level, POLLUTANT_LEVEL_OPTIONS),
            "aqi": aqi if aqi is not None and aqi >= 0 else None,
        }
    pollen: dict[str, dict[str, Any]] = {}
    for item in pollen_data.get("pollenTypes") or ():
        if not isinstance(item, dict):
            continue
        display = str(item.get("displayName") or "").strip()
        key = slug(display)
        key = _POLLEN_ALIASES.get(key, key)
        if not key:
            continue
        level = _level(item.get("overallLevel", item.get("level")))
        plants = {
            str(p.get("displayName")): _name(_level(p.get("level")), POLLEN_LEVEL_OPTIONS)
            for p in item.get("plants") or ()
            if isinstance(p, dict) and p.get("displayName")
        }
        pollen[key] = {"name": display, "level": _name(level, POLLEN_LEVEL_OPTIONS), "level_value": level, "plants": plants}
    aqi = _int(aqi_data.get("aqi"))
    aqi = aqi if aqi is not None and aqi >= 0 else None
    if not pollutants and not pollen and aqi is None:
        return {}
    levels = [POLLUTANT_LEVEL_OPTIONS.index(p["level"]) for p in pollutants.values() if p["level"]]
    millis = _int(aqi_data.get("datetime"))
    return {
        "report_time": datetime.fromtimestamp(millis / 1000, tz=UTC).isoformat() if millis else None,
        "aqi": aqi,
        "level": POLLUTANT_LEVEL_OPTIONS[max(levels)] if levels else None,
        "pollutants": pollutants,
        "pollen": pollen,
    }


def attributes(section: Any) -> dict[str, Any]:
    """Flat attributes for the Weather condition sensor, only for what the reply holds.

    ``air_quality`` (good, moderate, bad: the worst pollutant), ``air_quality_index`` (only where given),
    ``air_quality_time``, each pollutant's concentration and ``<pollutant>_level``, ``pollutant_unit``, and
    ``pollen_<type>`` (none to very_high). One sensor each (0.5.16b9) cluttered the device page.
    """
    if not isinstance(section, dict) or not section or "_error" in section:
        return {}
    attrs: dict[str, Any] = {}
    if section.get("level"):
        attrs["air_quality"] = section["level"]
    if section.get("aqi") is not None:
        attrs["air_quality_index"] = section["aqi"]
    if section.get("report_time"):
        attrs["air_quality_time"] = section["report_time"]
    pollutants = section.get("pollutants") or {}
    units = {p.get("unit") for p in pollutants.values() if p.get("unit")}
    for key, pollutant in pollutants.items():
        attrs[key] = pollutant.get("value")
        if pollutant.get("level"):
            attrs[f"{key}_level"] = pollutant["level"]
    if len(units) == 1:
        attrs["pollutant_unit"] = units.pop()
    elif units:  # mixed units: name each one
        for key, pollutant in pollutants.items():
            if pollutant.get("unit"):
                attrs[f"{key}_unit"] = pollutant["unit"]
    for key, pollen in (section.get("pollen") or {}).items():
        attrs[f"pollen_{key}"] = pollen.get("level")
    return attrs


def removed_unique_id_suffix(suffix: str) -> bool:
    """Whether a sensor unique ID suffix (after "volvo_au_<vin>_") was one of 0.5.16b9's air quality or pollen
    sensors. No other Volvo sensor starts with "outside_" or "pollen_" (the temperature is exterior_temperature)."""
    return suffix.startswith(("outside_", "pollen_"))
