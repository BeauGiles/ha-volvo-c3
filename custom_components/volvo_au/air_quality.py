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

# Pollutant key (from its display name) -> SensorDeviceClass value. Carbon monoxide only takes ppm in older
# Home Assistant versions, so it gets the device class only when the reply is in ppm (see pollutant_device_class).
POLLUTANT_DEVICE_CLASSES: dict[str, str] = {
    "pm25": "pm25",
    "pm10": "pm10",
    "no2": "nitrogen_dioxide",
    "o3": "ozone",
    "so2": "sulphur_dioxide",
    "co": "carbon_monoxide",
}
# Pollen types the app knows (PollenType; GRAMINALES is grass).
KNOWN_POLLEN: tuple[str, ...] = (
    "alder", "ash", "birch", "cottonwood", "grass", "hazel", "mugwort", "oak", "olive", "pine", "ragweed",
)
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


def pollutant_device_class(key: str, unit: str | None) -> str | None:
    device_class = POLLUTANT_DEVICE_CLASSES.get(key)
    if device_class == "carbon_monoxide" and unit != "ppm":
        return None
    return device_class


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


def entity_keys(section: Any) -> list[tuple[str, str]]:
    """(kind, key) for every sensor the reply holds data for: "aqi", "level", "pollutant" or "pollen"."""
    if not isinstance(section, dict) or not section or "_error" in section:
        return []
    keys: list[tuple[str, str]] = []
    if section.get("aqi") is not None:
        keys.append(("aqi", ""))
    pollutants = section.get("pollutants") or {}
    if pollutants:
        keys.append(("level", ""))
    keys.extend(("pollutant", key) for key in pollutants)
    keys.extend(("pollen", key) for key in section.get("pollen") or {})
    return keys


def level_attributes(section: Any) -> dict[str, Any]:
    if not isinstance(section, dict):
        return {}
    attrs: dict[str, Any] = {}
    if section.get("report_time"):
        attrs["report_time"] = section["report_time"]
    for key, pollutant in (section.get("pollutants") or {}).items():
        if pollutant.get("level"):
            attrs[key] = pollutant["level"]
    return attrs


def pollutant_attributes(section: Any, key: str) -> dict[str, Any]:
    pollutant = (section.get("pollutants") or {}).get(key) if isinstance(section, dict) else None
    if not pollutant:
        return {}
    attrs: dict[str, Any] = {"level": pollutant.get("level")}
    if pollutant.get("full_name"):
        attrs["full_name"] = pollutant["full_name"]
    if pollutant.get("aqi") is not None:
        attrs["aqi"] = pollutant["aqi"]
    if section.get("report_time"):
        attrs["report_time"] = section["report_time"]
    return attrs


def pollen_attributes(section: Any, key: str) -> dict[str, Any]:
    pollen = (section.get("pollen") or {}).get(key) if isinstance(section, dict) else None
    if not pollen:
        return {}
    attrs: dict[str, Any] = {}
    if pollen.get("level_value") is not None:
        attrs["level_value"] = pollen["level_value"]
    if pollen.get("plants"):
        attrs["plants"] = pollen["plants"]
    return attrs
