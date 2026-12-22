"""The charging status sensor rides out the car's brief mid-charge "idle" reports."""

from types import SimpleNamespace

import pytest

from .ha_stubs import load_volvo


def _battery(status, connection="CHARGER_CONNECTION_STATUS_CONNECTED"):
    return {"battery": {"battery": {"chargingStatusV2": status, "chargerConnectionStatus": connection}}}


@pytest.fixture
def volvo(monkeypatch):
    return load_volvo(monkeypatch)


@pytest.mark.parametrize(
    ("shown", "raw", "connection", "held"),
    [
        ("charging", "idle", "CHARGER_CONNECTION_STATUS_CONNECTED", True),
        ("charging", "idle", "CHARGER_CONNECTION_STATUS_DISCONNECTED", False),  # unplugged: show at once
        ("charging", "done", "CHARGER_CONNECTION_STATUS_CONNECTED", False),
        ("charging", "charging", "CHARGER_CONNECTION_STATUS_CONNECTED", False),
        ("idle", "charging", "CHARGER_CONNECTION_STATUS_CONNECTED", False),
        ("done", "idle", "CHARGER_CONNECTION_STATUS_CONNECTED", False),
    ],
)
def test_hold_charging(volvo, shown, raw, connection, held):
    assert volvo.sensor.hold_charging(shown, raw, _battery("x", connection)) is held


class _Timers:
    def __init__(self):
        self.pending = []

    def call_later(self, hass, delay, action):
        # Home Assistant runs an unmarked function on a worker thread, where writing state raises
        assert getattr(action, "_hass_callback", False)
        timer = SimpleNamespace(delay=delay, action=action, cancelled=False)
        self.pending.append(timer)

        def cancel():
            timer.cancelled = True

        return cancel

    def fire(self):
        timer = self.pending.pop()
        assert not timer.cancelled
        timer.action(None)


def _sensor(volvo, monkeypatch, status):
    timers = _Timers()
    monkeypatch.setattr(volvo.sensor, "async_call_later", timers.call_later)
    description = next(d for d in volvo.sensor.SENSORS if d.key == "charging_status")
    coordinator = SimpleNamespace(data=_battery(f"CHARGING_STATUS_V2_{status}"), client=SimpleNamespace(vin="VIN"), car_info={})
    entity = volvo.sensor._sensor_for(coordinator, description)
    assert isinstance(entity, volvo.sensor.VolvoChargingStatusSensor)
    entity.hass = None
    entity.writes = []
    entity.async_write_ha_state = lambda: entity.writes.append(entity.native_value)
    monkeypatch.setattr(
        volvo.sensor.VolvoSensor, "_handle_coordinator_update",
        lambda self: self.async_write_ha_state(), raising=False,
    )
    entity._shown = entity._latest()
    return entity, coordinator, timers


def _report(entity, coordinator, status, connection="CHARGER_CONNECTION_STATUS_CONNECTED"):
    coordinator.data = _battery(f"CHARGING_STATUS_V2_{status}", connection)
    entity._handle_coordinator_update()


def test_a_short_idle_blip_never_shows(volvo, monkeypatch):
    entity, coordinator, timers = _sensor(volvo, monkeypatch, "CHARGING")
    _report(entity, coordinator, "IDLE")
    assert entity.native_value == "charging"
    assert [t.delay for t in timers.pending] == [15]
    _report(entity, coordinator, "IDLE")  # a second idle report doesn't restart the hold
    assert len(timers.pending) == 1
    _report(entity, coordinator, "CHARGING")
    assert timers.pending[0].cancelled
    assert entity.writes == ["charging"]


def test_idle_that_lasts_shows_after_the_hold(volvo, monkeypatch):
    entity, coordinator, timers = _sensor(volvo, monkeypatch, "CHARGING")
    _report(entity, coordinator, "IDLE")
    timers.fire()
    assert entity.native_value == "idle"
    assert entity.writes == ["idle"]


def test_unplugging_and_done_show_at_once(volvo, monkeypatch):
    entity, coordinator, timers = _sensor(volvo, monkeypatch, "CHARGING")
    _report(entity, coordinator, "DONE")
    assert entity.native_value == "done"
    entity._shown = "charging"
    _report(entity, coordinator, "IDLE", "CHARGER_CONNECTION_STATUS_DISCONNECTED")
    assert entity.native_value == "idle"
    assert timers.pending == []
