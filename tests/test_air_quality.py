"""Outside air quality and pollen: parsing the REST reply, the request, the read tier and the sensors."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo
from .test_entities import FakeRegistry, _client_methods

_spec = importlib.util.spec_from_file_location(
    "volvo_air_quality_under_test", Path(__file__).parents[1] / "custom_components/volvo_au/air_quality.py"
)
aq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aq)

MU = "μg/m³"  # Home Assistant's CONCENTRATION_MICROGRAMS_PER_CUBIC_METER

# The live reply from 5 December 2026 (Australia), unchanged.
LIVE_REPLY = {
    "aqiData": {
        "datetime": 1796464800000,
        "aqi": -1,
        "numLevels": 3,
        "pollutants": [
            {"displayName": "PM2.5", "aqi": -1, "concentration": {"value": "5", "unit": "µg/m³", "level": 1}},
            {"displayName": "NO₂", "fullName": "Nitrogen dioxide", "aqi": -1,
             "concentration": {"value": "6", "unit": "µg/m³", "level": 1}},
            {"displayName": "O₃", "fullName": "Ozone", "aqi": -1,
             "concentration": {"value": "48", "unit": "µg/m³", "level": 1}},
            {"displayName": "PM10", "aqi": -1, "concentration": {"value": "28", "unit": "µg/m³", "level": 1}},
            {"displayName": "CO", "fullName": "Carbon monoxide", "aqi": -1,
             "concentration": {"value": "32", "unit": "µg/m³", "level": 1}},
            {"displayName": "SO₂", "fullName": "Sulfur dioxide", "aqi": -1,
             "concentration": {"value": "2", "unit": "µg/m³", "level": 1}},
        ],
    },
    "pollenData": {
        "numLevels": 6,
        "pollenTypes": [
            {"displayName": "Grass", "overallLevel": 3, "plants": [{"displayName": "Graminales", "level": 3}]}
        ],
    },
    "error": None,
}


def test_parses_the_live_reply():
    section = aq.parse(LIVE_REPLY)
    assert section["report_time"] == "2026-12-05T10:00:00+00:00"
    assert section["aqi"] is None  # -1: no index where the car is
    assert section["level"] == "good"
    assert list(section["pollutants"]) == ["pm25", "no2", "o3", "pm10", "co", "so2"]
    assert section["pollutants"]["no2"] == {
        "name": "NO₂", "full_name": "Nitrogen dioxide", "value": 6.0, "unit": MU, "level": "good", "aqi": None,
    }
    assert section["pollen"]["grass"] == {
        "name": "Grass", "level": "low", "level_value": 3, "plants": {"Graminales": "low"},
    }


def test_levels_index_and_aliases():
    section = aq.parse({
        "aqiData": {"aqi": 57, "pollutants": [
            {"displayName": "PM2.5", "concentration": {"value": "40", "level": 3}},
            {"displayName": "O₃", "concentration": {"value": "", "level": 0}},
        ]},
        "pollenData": {"pollenTypes": [{"displayName": "Graminales", "overallLevel": 6}, {"displayName": "Oak", "overallLevel": 1}]},
    })
    assert (section["aqi"], section["level"]) == (57, "bad")
    assert section["pollutants"]["o3"]["value"] is None and section["pollutants"]["o3"]["level"] is None
    assert section["pollen"]["grass"]["level"] == "very_high"
    assert section["pollen"]["oak"]["level"] == "none"


@pytest.mark.parametrize("reply", [None, [], {}, {"aqiData": {"aqi": -1, "pollutants": []}, "pollenData": None}])
def test_an_empty_reply_is_empty(reply):
    assert aq.parse(reply) == {}


def test_weather_condition_attributes():
    assert aq.attributes(aq.parse(LIVE_REPLY)) == {
        "air_quality": "good",
        "air_quality_time": "2026-12-05T10:00:00+00:00",
        "pm25": 5.0, "pm25_level": "good",
        "no2": 6.0, "no2_level": "good",
        "o3": 48.0, "o3_level": "good",
        "pm10": 28.0, "pm10_level": "good",
        "co": 32.0, "co_level": "good",
        "so2": 2.0, "so2_level": "good",
        "pollutant_unit": MU,
        "pollen_grass": "low",
    }  # no air_quality_index: the provider sent -1
    attrs = aq.attributes(aq.parse({"aqiData": {"aqi": 12, "pollutants": [
        {"displayName": "PM2.5", "concentration": {"value": "1", "unit": "µg/m³", "level": 2}},
        {"displayName": "CO", "concentration": {"value": "0.3", "unit": "ppm", "level": 1}},
    ]}}))
    assert (attrs["air_quality_index"], attrs["air_quality"]) == (12, "moderate")
    assert (attrs["pm25_unit"], attrs["co_unit"]) == (MU, "ppm") and "pollutant_unit" not in attrs
    assert aq.attributes({}) == {} and aq.attributes({"_error": "x"}) == {} and aq.attributes(None) == {}


def test_the_old_air_quality_sensors_are_picked_out_for_removal():
    for suffix in ("outside_air_quality", "outside_air_quality_index", "outside_no2", "outside_nh3",
                   "pollen_grass", "pollen_planetree"):
        assert aq.removed_unique_id_suffix(suffix)
    for suffix in ("exterior_temperature", "weather_condition", "cabin_pm25"):
        assert not aq.removed_unique_id_suffix(suffix)


def test_read_hourly_in_the_slow_tier():
    spec = importlib.util.spec_from_file_location(
        "volvo_polltiers_under_test", Path(__file__).parents[1] / "custom_components/volvo_au/polltiers.py"
    )
    polltiers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(polltiers)
    assert polltiers.SLOW_TTLS["air_quality"] == 3600.0
    assert "air_quality" not in polltiers.IN_USE_TTLS


_CLOCK = SimpleNamespace(now=1000.0)
_CLOCK.monotonic = lambda: _CLOCK.now


class _Response:
    def __init__(self, status, body):
        self.status, self._body, self.headers = status, body, {}

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def _client(status, body, captured):
    client = _client_methods(["get_air_quality", "force_full_read"], lambda: None)
    client._tiers = SimpleNamespace(expire_all=lambda: None)

    async def auth_headers():
        return {"Authorization": "Bearer t"}

    client._auth_headers = auth_headers

    async def base():
        return "https://cepmobtoken.kr.prod.c3.volvocars.com"

    client._base = base
    client._count = lambda path: captured.setdefault("counted", path)
    client._check_limited = lambda *a, **k: None

    def get(url, headers=None, timeout=None):
        captured.update(url=url, headers=headers)
        return _Response(status, body)

    client._session = SimpleNamespace(get=get)
    client.get_air_quality.__func__.__globals__.update(
        air_quality=aq, time=_CLOCK, READ_TIMEOUT=30,
        _AIR_QUALITY_RETRY_SECONDS=86400.0,
        VolvoApiError=type("VolvoApiError", (Exception,), {}),
        _LOGGER=SimpleNamespace(debug=lambda *a, **k: None),
    )
    return client


def test_request_goes_to_the_rest_host_with_the_vin():
    captured: dict = {}
    section = asyncio.run(_client(200, LIVE_REPLY, captured).get_air_quality())
    assert captured["url"] == "https://cepmobtoken.kr.prod.c3.volvocars.com/air-quality/current-conditions/YV1TEST0000000000"
    assert captured["headers"]["vin"] == "YV1TEST0000000000"
    assert captured["headers"]["Authorization"] == "Bearer t"
    assert captured["counted"] == "/air-quality/current-conditions/{vin}"  # no VIN in the request counter
    assert section["pollutants"]["pm10"]["value"] == 28.0


def test_not_offered_is_empty_and_other_failures_raise():
    assert asyncio.run(_client(404, None, {}).get_air_quality()) == {}
    with pytest.raises(Exception, match="500"):
        asyncio.run(_client(500, None, {}).get_air_quality())


def test_weather_condition_sensor(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    desc = next(d for d in volvo.sensor.SENSORS if d.key == "weather_condition")
    assert desc.value_fn({"weather": {"condition_code": 3}}) == "sunny"
    assert desc.value_fn({"weather": {"condition_code": 0}}) is None
    assert desc.value_fn({}) is None
    attrs = desc.attrs_fn({"weather": {"condition_code": 3}, "air_quality": aq.parse(LIVE_REPLY)}, {})
    assert attrs["pollen_grass"] == "low" and attrs["no2"] == 6.0


def test_climate_timer_switches_are_configuration(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    assert volvo.switch.VolvoClimateTimerSwitch._attr_entity_category == volvo.switch.EntityCategory.CONFIG


def test_weather_condition_icons_in_icons_json():
    import json

    icons = json.loads((Path(__file__).parents[1] / "custom_components/volvo_au/icons.json").read_text())
    weather = icons["entity"]["sensor"]["weather_condition"]
    assert weather["default"] == "mdi:weather-partly-cloudy"
    assert weather["state"] == {
        "cloudy": "mdi:weather-cloudy", "partly_cloudy": "mdi:weather-partly-cloudy", "sunny": "mdi:weather-sunny",
        "rainy": "mdi:weather-rainy", "snowy": "mdi:weather-snowy",
    }
