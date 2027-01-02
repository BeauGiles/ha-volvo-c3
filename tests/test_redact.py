import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("redact_under_test", Path(__file__).parent.parent / "custom_components/volvo_au/redact.py")
redact = importlib.util.module_from_spec(spec)
spec.loader.exec_module(redact)


def test_redact_removes_secrets_places_and_vin():
    data = {
        "entry": {"refresh_token": "secret", "vin": "YV1ABC", "options": {"idle_interval": 300}},
        "snapshot": {"location": {"latitude": 1.5, "longitude": 2.5, "city": "X"}, "note": "car YV1ABC is ok"},
        "trips": [{"id": "t1", "distance_km": 4.8, "start_place": {"city": "Y"}}],
    }
    out = redact.redact(data, vin="YV1ABC")
    assert out["entry"]["refresh_token"] == redact.REDACTED and out["entry"]["vin"] == redact.REDACTED
    assert out["entry"]["options"] == {"idle_interval": 300}
    assert out["snapshot"]["location"] == {"latitude": redact.REDACTED, "longitude": redact.REDACTED, "city": redact.REDACTED}
    assert out["snapshot"]["note"] == "car <VIN> is ok"
    assert out["trips"][0]["id"] == redact.REDACTED and out["trips"][0]["distance_km"] == 4.8
    assert "YV1ABC" not in str(out)
    assert data["entry"]["refresh_token"] == "secret"  # the input is not changed


def test_secrets_are_removed_from_raw_replies():
    snap = {"car_preview": {"unknown_1": {"unknown_1": "PCID123456", "unknown_3": "SERIAL99"}}}
    out = redact.redact(snap, vin=None, secrets=("PCID123456", "SERIAL99"))
    assert "PCID123456" not in str(out) and "SERIAL99" not in str(out)


def test_visual_id_and_picture_links_are_kept_whole():
    url = "https://cas.volvocars.com/image/dynamic/MY23/536/exterior-v5/RB/73400/default.png?market=kr&angle=3&etag=d2"
    data = {
        "car_record": {"visualId": "536-1112-1402-2023"},
        "extra_reads": {"car_record_grpc": {"unknown_1": [{"unknown_47": "536-1112-1402-2023"}]}},
        "snapshot": {"car_images": {"images": {"exterior_studio_rear": url}}},
    }
    assert redact.redact(data, vin="YV1ABC", secrets=("SERIAL99",)) == data


def test_pollutant_names_are_kept_but_other_names_are_not():
    air = {"pollutants": {"pm25": {"name": "PM2.5", "value": 7.0}}, "pollen": {"grass": {"name": "Grass"}}}
    out = redact.redact({"air_quality": air, "places": [{"name": "Home"}]})
    assert out == {"air_quality": air, "places": [{"name": redact.REDACTED}]}


def test_a_parsed_trips_places_are_redacted():
    spec = importlib.util.spec_from_file_location("journal_under_test", Path(redact.__file__).parent / "journal.py")
    journal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(journal)
    place = {
        "streetName": "Example Street", "streetNumber": "12", "city": "Exampleton", "region": "Exampleshire",
        "postalCode": "9999", "latitude": 1.2345, "longitude": 6.7891,
    }
    trip = journal.parse_trip(
        {"tripDetails": [{"startPosition": place, "endPosition": place}]}, with_coordinates=True
    )
    out = str(redact.redact({"snapshot": {"last_trip": trip}}))
    for value in ("Example Street", "Exampleton", "Exampleshire", "9999", "1.2345", "6.7891"):
        assert value not in out
