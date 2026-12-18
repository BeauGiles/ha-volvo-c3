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


def test_visual_id_is_removed_from_the_raw_car_record():
    record = {"unknown_1": [{"unknown_1": {"unknown_6": "XC40", "unknown_47": "536-1112-1402-2023"}}], "unknown_2": 1}
    secrets = redact.visual_ids(record)
    assert secrets == ("536-1112-1402-2023",)
    out = redact.redact({"car_record_grpc": record}, secrets=secrets)
    assert out["car_record_grpc"]["unknown_1"][0]["unknown_1"] == {"unknown_6": "XC40", "unknown_47": redact.REDACTED}
    assert redact.visual_ids("no reply in time") == () and redact.visual_ids(None) == ()
