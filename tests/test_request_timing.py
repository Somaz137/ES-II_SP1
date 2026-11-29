"""CR-24 request check interval, CR-25 baseline seconds left, CR-26 pending fault timers."""
import pytest

from dust import DustBaseline
from fault_pending import pending_faults
from monitoring_state import create_monitoring_state, evaluate_monitoring_faults, process_serial_line
from room_runner import RoomRunner, RoomSupervisor
from rooms import RoomRegistry
from settings import DEMO_SYSTEM_SETTINGS, RUNTIME_DEFAULTS
from status_output import status_record
from types import SimpleNamespace

TIMING = {"fault_check_interval_s": 5, "serial_poll_interval_s": 0.05, "serial_retry_interval_s": 5,
          **RUNTIME_DEFAULTS}
ALERTS = {"communication_timeout_s": 60, "sensor_error_timeout_s": 60}
WALL = 1_000_000.0
READING = ('{"type":"reading","temp_c":24,"humidity_pct":45,"pressure_hpa":1005,"gas_ohms":12000,'
           '"bsec":{"stabilization_status":1,"run_in_status":1,"iaq_accuracy":3}}')
DUST = '{"type":"dust","sensor_mv":900}'


# ---- CR-25 ----

def test_baseline_seconds_left_counts_down_the_unbroken_run():
    baseline = DustBaseline(window_s=3600, min_s=300, gap_s=60)
    assert baseline.seconds_left(0) is None
    baseline.add(900, 100)
    assert baseline.seconds_left(100) == 300
    assert baseline.seconds_left(250) == 150
    assert baseline.seconds_left(1000) == 0


def test_a_gap_restarts_the_seconds_left():
    baseline = DustBaseline(window_s=3600, min_s=300, gap_s=60)
    baseline.add(900, 0)
    baseline.add(900, 200)  # more than gap_s later: the run starts again
    assert baseline.seconds_left(200) == 300


# ---- CR-26 ----

def fault_state():
    return create_monitoring_state(0, 60, 60)


def test_communication_timer_shows_and_ends_at_the_alert():
    state = fault_state()
    assert pending_faults(state, 5) == []
    entry = {e["key"]: e for e in pending_faults(evaluate_monitoring_faults(state, 20), 20)}["communication"]
    assert entry["key"] == "communication" and entry["elapsed_s"] == 20 and entry["remaining_s"] == 40
    late = evaluate_monitoring_faults(state, 61)
    assert not any(e["key"] == "communication" for e in pending_faults(late, 61))


def test_bme_silent_while_dust_arrives_shows_a_timer_that_ends_with_the_alert():
    state = fault_state()
    for at in range(0, 80, 3):
        state = process_serial_line(state, DUST, at)
        if at == 0:
            state = process_serial_line(state, READING, at)
        if at == 24:
            [entry] = pending_faults(state, at)
            assert entry["key"] == "bme680" and entry["remaining_s"] == 36
    record = status_record(state, 78, SimpleNamespace(connected=True, last_error=None),
                           monotonic_origin=0, utc_origin=0)
    assert record["sensor_alert_active"]
    assert not any(e["key"] == "bme680" for e in record["fault_pending"])


def test_dust_timer_shows_while_readings_are_missing_and_goes_when_they_return():
    state = fault_state()
    for at in range(0, 31, 3):
        state = process_serial_line(state, READING, at)
    [entry] = pending_faults(state, 30)
    assert entry["key"] == "dust" and entry["remaining_s"] == 30
    state = process_serial_line(state, DUST, 31)
    assert pending_faults(state, 31) == []


def test_sensor_error_episode_shows_a_bme_timer():
    state = fault_state()
    for at in range(0, 31, 3):
        state = process_serial_line(state, '{"type":"sensor_error","message":"bme680_read_failed"}', at)
        state = process_serial_line(state, DUST, at)
    entries = {e["key"]: e for e in pending_faults(state, 30)}
    assert entries["bme680"]["remaining_s"] == pytest.approx(30)


# ---- CR-24 ----

@pytest.fixture
def supervisor(tmp_path):
    registry = RoomRegistry(tmp_path / "rooms.sqlite3", max_rooms=4, prefix="room-demo")
    registry.add("Room 1", "simulated", None)
    make = lambda room: RoomRunner(room, registry, TIMING, DEMO_SYSTEM_SETTINGS, alerts=ALERTS)
    return registry, RoomSupervisor(registry, make, TIMING["fault_check_interval_s"])


def advance(supervisor, start, seconds, step=0.05):
    for index in range(int(round(seconds / step))):
        now = start + index * step
        supervisor.step(now, WALL + now)
    return start + seconds


def test_an_occupancy_request_is_applied_within_one_second_not_five(supervisor):
    registry, sup = supervisor
    store = registry.store(1)
    now = advance(sup, 0, 7.2)  # just after a fault check
    assert store.read("status")["occupancy_source"] != "manual"
    store.write("occupancy_override", {"mode": "not_occupied", "set_at": WALL + now, "set_from": "local",
                                       "by": "tester", "id": "one"})
    advance(sup, now, 0.8)
    assert store.read("status")["occupancy_source"] == "manual"


def test_a_saved_profile_is_applied_within_one_second(supervisor):
    registry, sup = supervisor
    store = registry.store(1)
    now = advance(sup, 0, 7.2)
    store.save_profile({"limits": {}, "hold_s": 9, "label": "Bed 3"})
    advance(sup, now, 0.8)
    assert "profile_changed" in {e["kind"] for e in store.events()}


def test_the_status_carries_the_new_fields(supervisor):
    registry, sup = supervisor
    advance(sup, 0, 6)
    status = registry.store(1).read("status")
    assert isinstance(status["fault_pending"], list)
    assert "baseline_ready_in_s" in status["dust_ugm3"] and "baseline_ready_in_s" in status["air_quality"]
