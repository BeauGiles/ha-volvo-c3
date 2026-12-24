"""Live update streams: the policy that decides whether a service really pushes updates."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "volvo_au"
_SPEC = importlib.util.spec_from_file_location("livestream", ROOT / "livestream.py")
livestream = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(livestream)


def test_a_one_line_snapshot_that_closes_at_once_is_given_up_on():
    policy = livestream.StreamPolicy()
    assert policy.connection_ended(lines=1, seconds=0.4) is None
    assert policy.snapshot_only is True and policy.proven is False


def test_a_second_line_proves_the_stream_and_it_reconnects_after_a_pause():
    policy = livestream.StreamPolicy()
    assert policy.connection_ended(lines=5, seconds=30) == livestream.BACKOFF_START
    assert policy.proven is True and policy.snapshot_only is False


def test_a_long_quiet_connection_also_proves_the_stream():
    policy = livestream.StreamPolicy()
    assert policy.connection_ended(lines=1, seconds=300) == livestream.BACKOFF_START
    assert policy.proven is True


def test_once_proven_a_short_session_is_retried_not_dropped_and_backoff_grows():
    policy = livestream.StreamPolicy()
    policy.connection_ended(lines=3, seconds=500)
    first = policy.connection_failed()
    second = policy.connection_failed()
    assert second == min(first * 2, livestream.BACKOFF_MAX)
    assert policy.connection_ended(lines=1, seconds=2) is not None  # proven: keep trying


def test_backoff_is_capped_and_resets_after_a_healthy_session():
    policy = livestream.StreamPolicy()
    for _ in range(20):
        delay = policy.connection_failed()
    assert delay == livestream.BACKOFF_MAX
    assert policy.connection_ended(lines=10, seconds=600) == livestream.BACKOFF_START  # start over


def test_the_first_failure_after_a_healthy_session_waits_the_shortest_time():
    policy = livestream.StreamPolicy()
    for _ in range(3):  # Volvo ends a healthy connection about every 2 minutes
        assert policy.connection_ended(lines=1, seconds=120) == livestream.BACKOFF_START
    assert policy.connection_failed() == livestream.BACKOFF_START
    assert policy.connection_failed() == livestream.BACKOFF_START * 2


def test_a_quiet_timeout_after_data_reconnects_at_once():
    policy = livestream.StreamPolicy()
    policy.connection_failed()
    assert policy.connection_went_quiet(lines=1, seconds=900) == 0.0  # parked, nothing changed
    assert policy.proven
    fresh = livestream.StreamPolicy()
    assert fresh.connection_went_quiet(lines=0, seconds=900) == livestream.BACKOFF_START  # never delivered


def test_the_parked_location_is_polled_not_streamed():
    assert "location" not in livestream.STREAMS and "location" not in livestream.GRPC_STREAMS


def test_streams_cover_the_state_services_the_poll_reads():
    assert set(livestream.STREAMS) == {
        "battery", "odometer", "exterior", "availability", "parking_climatization", "pre_cleaning"
    }
    assert all(path.startswith("/services.vehiclestates.") and "/Get" in path for path in livestream.STREAMS.values())


def test_stream_is_wired_into_setup_options_and_unload():
    init = (ROOT / "__init__.py").read_text()
    assert "await coordinator.async_start_streams()" in init
    assert "entry.async_on_unload(coordinator.async_stop_streams)" in init
    coordinator = (ROOT / "coordinator.py").read_text()
    assert "self._adapt_interval(data)" in coordinator  # a pushed frame can change the poll speed too
    assert "CONF_LIVE_UPDATES" in (ROOT / "config_flow.py").read_text()


def test_a_second_line_proves_the_stream_while_it_is_still_open():
    # A connection that never closes was never judged before, so diagnostics could not say whether Volvo pushes.
    policy = livestream.StreamPolicy()
    policy.connection_opened()
    policy.line_received(1, 1795900000.0)
    assert policy.proven is False and policy.connected is True
    policy.line_received(2, 1795900060.0)
    assert policy.proven is True
    summary = policy.summary()
    assert summary["lines_received"] == 2 and summary["pushed_updates"] == 1 and summary["connections"] == 1
    assert summary["last_line_at"].startswith("2026-11-28T")
    policy.connection_ended(lines=2, seconds=90)
    assert policy.summary()["connected"] is False


def test_a_fresh_stream_reports_no_lines():
    assert livestream.StreamPolicy().summary() == {
        "proven": False, "pushes_updates": False, "snapshot_only": False, "connected": False, "connections": 0,
        "lines_received": 0, "pushed_updates": 0, "last_connection_s": None, "last_line_at": None,
    }


def test_only_a_pushed_line_lets_the_poll_rely_on_a_stream():
    policy = livestream.StreamPolicy()
    policy.line_received(1, 0.0)
    assert policy.connection_went_quiet(lines=1, seconds=900) == 0.0
    assert policy.proven and not policy.pushed  # open and quiet: a stream, but no evidence Volvo pushes
    policy.line_received(2, 1.0)
    assert policy.pushed and policy.summary()["pushes_updates"] is True


def test_pushed_updates_ignore_connections_that_sent_nothing():
    policy = livestream.StreamPolicy()
    for _ in range(3):  # quiet connections while parked: opened, timed out, nothing sent
        policy.connection_opened()
        policy.connection_went_quiet(0, 120.0)
    policy.connection_opened()
    for line in (1, 2, 3):
        policy.line_received(line, 0.0)
    policy.connection_ended(3, 120.0)
    summary = policy.summary()
    assert summary["connections"] == 4 and summary["lines_received"] == 3 and summary["pushed_updates"] == 2


def _shared(name):
    import importlib.util
    import sys
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "custom_components/volvo_au" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_shared_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_only_unusual_stream_connects_and_closes_are_logged():
    log = _shared("events").StreamLog()
    assert log.opened("battery") is True  # the first
    assert log.closed("battery", 120) is False
    assert log.opened("battery") is False and log.closed("battery", 120) is False  # routine
    assert log.closed("battery", 22) is True and log.opened("battery") is True  # early, then back
    assert log.closed("battery", 120) is False
    log.failed("battery")
    assert log.opened("battery") is True
    assert log.opened("exterior") is True  # each stream on its own


def test_unmapped_field_changes_are_logged_without_values_that_could_identify():
    watch = _shared("events").FieldWatch()
    assert watch.changes("battery", {}) == []  # the baseline
    assert watch.changes("battery", {"unknown_32": 1}) == ["unmapped field battery.unknown_32: not sent -> 1"]
    assert watch.changes("battery", {"unknown_32": 1}) == []
    assert watch.changes("battery", {}) == ["unmapped field battery.unknown_32: 1 -> not sent"]
    assert watch.changes("battery", {"mode": "CHARGING_MODE_X"}) == [
        "unmapped field battery.mode: not sent -> CHARGING_MODE_X"
    ]
    secret = watch.changes("battery", {"mode": "YV1ABCDEFGH123456", "place": -3387654, "raw": b"abc"})
    assert len(secret) == 3 and not any(s in str(secret) for s in ("YV1", "3387654", "abc"))
    lines = [line for n in range(60) for line in watch.changes("clock", {"t": n})]
    assert len(lines) == 20 and lines[-1].endswith("(further changes not listed)")


def test_a_short_trip_counts_only_once_the_odometer_moves():
    trips = _shared("trips")
    watch = trips.TripWatch()
    watch.started(0, 1000)
    assert watch.ended(25, 1000) is False
    assert watch.moved(26, 1000) is False
    assert watch.moved(30, 1100) is True and watch.moved(31, 1100) is False  # once
    watch.started(100, 1100)
    assert watch.ended(110, 1200) is True  # moved already
    watch.started(200, 1200)
    assert watch.ended(300, 1200) is True  # a long one always counts
    watch.started(400, None)
    assert watch.ended(405, None) is True  # odometer unknown
    assert trips.TripWatch().ended(5, 1200) is True  # the start was missed
    watch.started(500, 1200)
    assert watch.ended(510, 1200) is False
    assert watch.moved(811, 1300) is False  # too late to belong to it
    # Two short ones in a row, the odometer arriving during the second
    watch.started(900, 1300)
    assert watch.ended(910, 1300) is False
    watch.started(915, 1400)
    assert watch.ended(920, 1400) is True
