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


def test_sensors_follow_what_the_reply_holds():
    assert aq.entity_keys(aq.parse(LIVE_REPLY)) == [
        ("level", ""), ("pollutant", "pm25"), ("pollutant", "no2"), ("pollutant", "o3"),
        ("pollutant", "pm10"), ("pollutant", "co"), ("pollutant", "so2"), ("pollen", "grass"),
    ]
    assert aq.entity_keys(aq.parse({"aqiData": {"aqi": 12}})) == [("aqi", "")]
    assert aq.entity_keys({}) == [] and aq.entity_keys({"_error": "x"}) == [] and aq.entity_keys(None) == []


def test_attributes_and_device_classes():
    section = aq.parse(LIVE_REPLY)
    assert aq.pollutant_attributes(section, "no2") == {
        "level": "good", "full_name": "Nitrogen dioxide", "report_time": "2026-12-05T10:00:00+00:00",
    }
    assert aq.pollen_attributes(section, "grass") == {"level_value": 3, "plants": {"Graminales": "low"}}
    assert aq.level_attributes(section)["so2"] == "good"
    assert aq.pollutant_device_class("no2", MU) == "nitrogen_dioxide"
    assert aq.pollutant_device_class("co", MU) is None  # older Home Assistant takes CO only in ppm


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
    client._count = lambda path: captured.setdefault("counted", path)
    client._check_limited = lambda *a, **k: None

    def get(url, headers=None):
        captured.update(url=url, headers=headers)
        return _Response(status, body)

    client._session = SimpleNamespace(get=get)
    client.get_air_quality.__func__.__globals__.update(
        air_quality=aq, API_BASE="https://cepmobtoken.kr.prod.c3.volvocars.com", time=_CLOCK,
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


def test_sensors_from_a_reply(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    sensor = volvo.sensor
    section = aq.parse({
        **LIVE_REPLY,
        "pollenData": {"pollenTypes": [{"displayName": "Grass", "overallLevel": 3}, {"displayName": "Plane tree", "overallLevel": 5}]},
    })
    coordinator = SimpleNamespace(data={"air_quality": section}, client=SimpleNamespace(vin="VIN1"))
    entities = {
        (kind, key): sensor._air_quality_entity(coordinator, kind, key) for kind, key in aq.entity_keys(section)
    }
    level = entities[("level", "")]
    assert (level._attr_unique_id, level.native_value) == ("volvo_au_VIN1_outside_air_quality", "good")
    no2 = entities[("pollutant", "no2")]
    assert (no2._attr_unique_id, no2.native_value, no2._attr_translation_key) == ("volvo_au_VIN1_outside_no2", 6.0, "outside_no2")
    assert no2.extra_state_attributes["level"] == "good"
    grass = entities[("pollen", "grass")]
    assert (grass.native_value, grass._attr_translation_key) == ("low", "pollen_grass")
    other = entities[("pollen", "planetree")]
    assert (other.native_value, other._attr_translation_key) == ("high", "pollen")
    assert other._attr_translation_placeholders == {"pollen": "Plane tree"}
    # A failed read leaves the sensors without a value rather than raising.
    coordinator.data = {"air_quality": {"_error": "VolvoApiError: x"}}
    assert level.native_value is None and grass.native_value is None and no2.extra_state_attributes == {}


def test_weather_condition_sensor(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    desc = next(d for d in volvo.sensor.SENSORS if d.key == "weather_condition")
    assert desc.value_fn({"weather": {"condition_code": 3}}) == "sunny"
    assert desc.value_fn({"weather": {"condition_code": 0}}) is None
    assert desc.value_fn({}) is None


def test_weather_condition_icons(monkeypatch):
    volvo = load_volvo(monkeypatch, FakeRegistry())
    desc = next(d for d in volvo.sensor.SENSORS if d.key == "weather_condition")
    assert [desc.icon_fn(s) for s in ("cloudy", "partly_cloudy", "sunny", "rainy", "snowy", None)] == [
        "mdi:weather-cloudy", "mdi:weather-partly-cloudy", "mdi:weather-sunny", "mdi:weather-rainy",
        "mdi:weather-snowy", "mdi:weather-partly-cloudy",
    ]


def test_not_offered_is_asked_again_after_a_day():
    captured: dict = {}
    client = _client(404, None, captured)
    _CLOCK.now = 1000.0
    assert asyncio.run(client.get_air_quality()) == {}
    captured.clear()
    _CLOCK.now = 1000.0 + 23 * 3600
    assert asyncio.run(client.get_air_quality()) == {}
    assert "url" not in captured  # no request within the day
    _CLOCK.now = 1000.0 + 24 * 3600 + 1
    asyncio.run(client.get_air_quality())
    assert "url" in captured  # asked again
    captured.clear()
    client._air_quality_off_until = _CLOCK.now + 3600  # as after another 404
    client.force_full_read()  # the Refresh button asks again at once
    asyncio.run(client.get_air_quality())
    assert "url" in captured
