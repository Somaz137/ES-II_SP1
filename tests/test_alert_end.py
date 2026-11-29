"""CR-3: a limit or sensor alert ends only inside a margin and after a clear time."""
from types import SimpleNamespace

from alarm import AlarmTracker
from dust import DustState, dust_status, parse_dust, record_dust
from monitoring_state import create_monitoring_state, process_serial_line
from room_session import RoomSession
from room_store import RoomStore
from sensor_fault import (create_sensor_state, evaluate_sensor_fault, record_sensor_error,
                          record_valid_measurement)
from status_output import status_record

PROFILE = {"limits": {"temp_c": [20, 40.0]}, "hold_s": 3}


def reading(temp):
    return ('{"type":"reading","temp_c":%s,"humidity_pct":48,"pressure_hpa":1008,"gas_ohms":12000}' % temp)


class Room:
    """Readings through the real state and status record into one session, with a fake alarm link."""

    def __init__(self, tmp_path, profile=PROFILE, alarm=False):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.store = RoomStore(tmp_path / "room.sqlite3")
        self.store.save_profile(profile)
        self.session = RoomSession(self.store, alarm=AlarmTracker(2, id_prefix="t") if alarm else None)
        self.state = create_monitoring_state(0, 120, 120)
        self.transport = SimpleNamespace(connected=True, last_error=None, send=lambda line: True)

    def step(self, now, temp=None, occupancy="occupied"):
        if temp is not None:
            self.state = process_serial_line(self.state, reading(temp), now)
        status = status_record(self.state, now, self.transport, monotonic_origin=0, utc_origin=100000)
        self.session.update(status, now, now + 100000, occupancy, transport=self.transport)
        return status

    def kinds(self):
        return [event["kind"] for event in self.store.events()]


def alerting(tmp_path, **options):
    room = Room(tmp_path, **options)
    room.step(0, 41)
    assert room.step(3, 41)["limit_alerts"]
    return room


def test_alert_continues_until_inside_margin(tmp_path):
    room = alerting(tmp_path)
    status = room.step(6, 39.8)  # inside the limit, not inside the 0.3 margin
    assert status["limit_alerts"] and "clearing_ends_in_s" not in status["limit_alerts"][0]
    status = room.step(9, 39.7)  # exactly on the margin edge
    assert status["limit_alerts"][0]["clearing_ends_in_s"] == 6


def test_alert_ends_after_6_s_inside_margin(tmp_path):
    room = alerting(tmp_path)
    assert room.step(6, 39)["limit_alerts"]
    status = room.step(9, 39)
    assert status["limit_alerts"][0]["clearing_ends_in_s"] == 3
    assert not room.step(12, 39)["limit_alerts"]
    assert room.kinds() == ["limit_ended", "limit_alert"]


def test_bad_value_during_clear_resets_count(tmp_path):
    room = alerting(tmp_path)
    room.step(6, 39)
    room.step(9, 39)
    assert room.step(12, 39.9)["limit_alerts"]  # between the margin and the limit
    assert room.step(15, 39)["limit_alerts"]
    assert room.step(18, 41)["limit_alerts"][0]["value"] == 41  # over the limit again
    room.step(21, 39)
    assert room.step(24, 39)["limit_alerts"]
    assert not room.step(27, 39)["limit_alerts"]
    assert room.kinds().count("limit_alert") == 1  # no new hold timer: no second alert


def test_value_on_margin_edge_does_not_flap(tmp_path):
    room = alerting(tmp_path)
    for now, value in ((6, 39.7), (9, 40.0), (12, 39.7), (15, 40.0), (18, 39.7)):
        assert room.step(now, value)["limit_alerts"]  # the limit itself is not inside the margin
    assert room.step(21, 39.7)["limit_alerts"]
    assert not room.step(24, 39.7)["limit_alerts"]
    for now in range(27, 90, 3):
        status = room.step(now, 39.7)
        assert not status["limit_alerts"] and not status["limit_pending"]
    assert room.kinds() == ["limit_ended", "limit_alert"]


def test_reading_gap_does_not_end_alert(tmp_path):
    room = alerting(tmp_path)
    assert room.step(17)["limit_alerts"]  # readings are not current; the alert stays
    assert room.step(40, 41)["limit_alerts"]  # a new reading after a long gap
    assert room.step(43, 39)["limit_alerts"]
    assert room.step(46, 39)["limit_alerts"]
    assert not room.step(49, 39)["limit_alerts"]
    assert room.kinds() == ["limit_ended", "limit_alert"]


def test_gap_resets_clear_count(tmp_path):
    room = alerting(tmp_path)
    room.step(6, 39)
    assert room.step(30, 39)["limit_alerts"]  # first reading after the gap restarts the count
    assert room.step(33, 39)["limit_alerts"][0]["clearing_ends_in_s"] == 3


def test_empty_room_still_ends_alert(tmp_path):
    room = alerting(tmp_path)
    assert not room.step(6, 41, "not_seen")["limit_alerts"]
    assert room.kinds() == ["limit_reset_occupancy", "limit_alert"]


def test_buzzer_stays_on_during_clear_and_silence_works(tmp_path):
    room = alerting(tmp_path, alarm=True)
    status = room.step(6, 39)
    assert status["alarm"]["wanted_level"] == 2
    status = room.step(9, 39)
    assert status["limit_alerts"][0]["clearing_ends_in_s"] and status["alarm"]["wanted_level"] == 2
    assert room.session.silence_alarm(status["alarm"]["silence_token"], 100009)
    status = room.step(10, 39)
    assert status["alarm"]["silenced"] and status["alarm"]["wanted_level"] == 1
    assert not room.step(15, 39)["limit_alerts"]


def test_page_shows_back_in_range_ends_in_n_s():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static" / "room.js").read_text(encoding="utf-8")
    assert "clearing_ends_in_s" in script and "Back in range" in script and "alert ends in" in script


def test_margin_settings_are_in_system_yaml():
    from pathlib import Path
    from settings import SYSTEM_DEFAULTS, load_system_settings
    loaded = load_system_settings(Path(__file__).resolve().parents[1] / "src" / "config" / "system.yaml")
    assert loaded["limit_clear"] == {"margin": {"temp_c": 0.3, "humidity_pct": 2.0, "dust_pct": 10}, "clear_s": 6}
    assert SYSTEM_DEFAULTS["limit_clear"] == loaded["limit_clear"]


# ---- sensor alerts: three good readings in a row ----

def test_sensor_alert_ends_after_3_good_readings():
    state = create_sensor_state(0, 120, clear_readings=3)
    state = record_sensor_error(state, 1)
    state = evaluate_sensor_fault(state, 121, communication_timed_out=False)
    assert state.alert_active
    state = record_valid_measurement(state, 124)
    state = record_valid_measurement(state, 127)
    assert state.alert_active
    assert not record_valid_measurement(state, 130).alert_active


def test_sensor_error_during_clear_resets_count():
    state = create_sensor_state(0, 120, clear_readings=3)
    state = evaluate_sensor_fault(record_sensor_error(state, 1), 121, communication_timed_out=False)
    state = record_valid_measurement(record_valid_measurement(state, 124), 127)
    state = record_sensor_error(state, 128)
    state = record_valid_measurement(record_valid_measurement(state, 131), 134)
    assert state.alert_active
    assert not record_valid_measurement(state, 137).alert_active


def test_sensor_error_timer_resets_only_after_3_good():
    state = create_sensor_state(0, 120, clear_readings=3)
    state = record_sensor_error(state, 10)
    state = record_valid_measurement(state, 70)  # one good reading does not stop the count
    assert state.error_started_at == 10
    state = record_sensor_error(state, 100)
    assert evaluate_sensor_fault(state, 130, communication_timed_out=False).alert_active
    other = record_sensor_error(create_sensor_state(0, 120, clear_readings=3), 10)
    for at in (70, 73, 76):
        other = record_valid_measurement(other, at)
    assert other.error_started_at is None and other.error_elapsed_s == 0
    assert not evaluate_sensor_fault(record_sensor_error(other, 80), 130, communication_timed_out=False).alert_active


def test_good_readings_without_an_error_change_nothing():
    state = record_valid_measurement(create_sensor_state(0, 120, clear_readings=3), 5)
    assert state.error_started_at is None and not state.alert_active


def test_bme_gap_with_dust_alert_also_waits_for_3_good_readings():
    state = create_monitoring_state(0, 120, 120)
    transport = SimpleNamespace(connected=True, last_error=None)
    state = process_serial_line(state, reading(24), 1)
    for at in range(10, 200, 5):
        state = process_serial_line(state, '{"type":"dust","sensor_mv":920}', at)
    assert status_record(state, 200, transport, monotonic_origin=0, utc_origin=0)["sensor_alert_active"]
    for at in (201, 204):
        state = process_serial_line(state, reading(24), at)
        assert status_record(state, at, transport, monotonic_origin=0, utc_origin=0)["sensor_alert_active"]
    state = process_serial_line(state, reading(24), 207)
    assert not status_record(state, 207, transport, monotonic_origin=0, utc_origin=0)["sensor_alert_active"]


# ---- dust alert: three good dust values in a row ----

def dust_line(mv):
    return '{"type":"dust","sensor_mv":%s}' % mv


def feed(state, mv, at):
    parsed = parse_dust(dust_line(mv))
    return record_dust(state, parsed, at)


def test_dust_alert_ends_after_3_good_readings():
    state = DustState(started_at=0, timeout_s=120, clear_readings=3)
    assert dust_status(state, 130, 120, False)["alert_active"]
    state = feed(state, 900, 131)
    assert dust_status(state, 131, 120, False)["alert_active"]
    state = feed(state, 900, 134)
    assert dust_status(state, 134, 120, False)["alert_active"]
    state = feed(state, 900, 137)
    assert not dust_status(state, 137, 120, False)["alert_active"]


def test_dust_error_during_clear_resets_count():
    state = DustState(started_at=0, timeout_s=120, clear_readings=3)
    state = feed(feed(state, 900, 131), 900, 134)
    state = record_dust(state, parse_dust('{"type":"dust_error","message":"x"}'), 135)
    state = feed(feed(state, 900, 137), 900, 140)
    assert dust_status(state, 140, 120, False)["alert_active"]
    assert not dust_status(feed(state, 900, 143), 143, 120, False)["alert_active"]


def test_short_dust_gap_does_not_start_an_alert():
    state = feed(DustState(started_at=0, timeout_s=120, clear_readings=3), 900, 3)
    state = feed(state, 900, 100)
    assert not dust_status(state, 100, 120, False)["alert_active"]


def test_dust_alert_margin_is_a_percent_of_the_limit(tmp_path):
    import copy
    from settings import SYSTEM_DEFAULTS
    system = copy.deepcopy(SYSTEM_DEFAULTS)
    system["dust"].update(upper_limit=100, hold_s=3)
    session = RoomSession(RoomStore(tmp_path / "room.sqlite3"), system=system)
    session.check_upper("dust_ugm3", 120, 0)
    session.check_upper("dust_ugm3", 120, 3)
    assert session.breaches["dust_ugm3"]["alert_at"] == 3
    for at, value in ((6, 90.1), (9, 90.0), (12, 90.0)):
        session.check_upper("dust_ugm3", value, at)
    assert "dust_ugm3" in session.breaches  # 90.1 did not count; 90.0 counts from 9 s
    events = session.check_upper("dust_ugm3", 90.0, 15)
    assert [kind for kind, _ in events] == ["limit_ended"] and "dust_ugm3" not in session.breaches
