"""CR-11, CR-12, CR-10: the camera fault alert, the empty-room rule and the manual occupancy setting."""
from config_helper import SHIPPED, section
import sys
import time
from types import SimpleNamespace

import pytest

from alarm import AlarmTracker
from occupancy_override import OverrideTracker, resolve
from occupancy_rule import OccupancyRule
from room_session import RoomSession
from room_store import RoomStore
from monitoring_state import create_monitoring_state, evaluate_monitoring_faults, process_serial_line
from status_output import status_record
from test_alert_end import reading


def make(**options):
    return OccupancyRule(interval_s=10, confirm_s=120, fraction=0.75, hold_s=900, **options)


def entered():
    """12 checks, 9 seen; last sighting at 110."""
    rule = make()
    for t in range(0, 120, 10):
        rule.add("seen" if t not in (20, 50, 80) else "not_seen", t)
    return rule


def test_camera_fault_after_120_s_without_good_check():
    rule = make()
    rule.add("seen", 0)
    for t in range(10, 120, 10):
        rule.add("failed", t)
    assert rule.state(119)["fault"] is False and rule.state(119)["state"] == "not_seen"
    state = rule.state(120)
    assert state["fault"] is True and state["state"] == "camera_fault"
    assert state["fault_since"] == 0  # the last good check


def test_camera_with_no_check_at_all_is_starting_then_a_fault():
    rule = make()
    assert rule.state(0)["state"] == "camera_starting" and rule.state(0)["fault"] is False
    assert rule.state(119)["state"] == "camera_starting"
    assert rule.state(120)["state"] == "camera_fault" and rule.state(120)["fault"] is True


def test_camera_fault_shows_during_hold():
    rule = entered()
    for t in range(120, 400, 10):
        rule.add("failed", t)
    state = rule.state(400)
    assert state["state"] == "occupied" and state["fault"] is True  # the hold still works


def test_camera_fault_ends_after_3_good_checks():
    rule = entered()
    for t in range(120, 400, 10):
        rule.add("failed", t)
    assert rule.state(400)["fault"]
    rule.add("not_seen", 400)
    rule.add("seen", 410)
    assert rule.state(410)["fault"] is True
    rule.add("failed", 420)  # a failed check sets the count to zero
    for t in (430, 440):
        rule.add("not_seen", t)
    assert rule.state(440)["fault"] is True
    rule.add("not_seen", 450)
    assert rule.state(450)["fault"] is False


def test_a_late_good_check_after_a_long_gap_still_counts_the_fault():
    rule = entered()
    rule.add("seen", 500)  # nothing for 390 s: the worker stalled
    assert rule.state(500)["fault"] is True


def test_configured_fault_time_and_clear_count():
    rule = make(fault_after_s=30, clear_checks=2)
    rule.add("seen", 0)
    assert rule.state(29)["fault"] is False and rule.state(30)["fault"] is True
    rule.add("not_seen", 40)
    assert rule.state(40)["fault"] is True
    rule.add("not_seen", 50)
    assert rule.state(50)["fault"] is False


def test_camera_snapshot_gives_the_fault_in_clock_time():
    from occupancy import CameraOccupancy
    timing = dict(camera_interval_s=10, occupancy_confirm_s=120, occupancy_confirm_fraction=0.75,
                  occupancy_hold_s=900, person_confidence=0.5, camera_fault_after_s=120,
                  camera_clear_checks=3)
    camera = CameraOccupancy(0, timing, detector=object())
    camera.record("seen", 0)
    snapshot = camera.snapshot(130, wall=1000130)
    assert snapshot["fault"] and snapshot["fault_since"] == 1000000


def test_missing_model_at_start_is_startup_error(monkeypatch, capsys):
    import monitor
    import person_detector

    def missing():
        raise person_detector.ModelError("The person model file is missing.")

    monkeypatch.setattr(person_detector, "check_model", missing)
    monkeypatch.setattr(sys, "argv", ["monitor.py", "--port", "/dev/does-not-exist", "--camera", "0"])
    with pytest.raises(SystemExit) as stop:
        monitor.main()
    assert stop.value.code == 2 and "model file is missing" in capsys.readouterr().err


# ---- the session: the alert, the restored row, the LED ----

class Camera:
    """A room whose status carries the camera fault fact the monitor publishes."""

    def __init__(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.store = RoomStore(tmp_path / "room.sqlite3")
        self.session = RoomSession(self.store, alarm=AlarmTracker(2, id_prefix="t"))
        self.state = create_monitoring_state(0, 120, 120)
        self.transport = SimpleNamespace(connected=True, last_error=None, send=lambda line: True)
        self.fault = False
        self.fault_since = None

    def tick(self, now, occupancy="occupied", *lines):
        for line in (lines or (reading(24), '{"type":"dust","sensor_mv":920}')):
            self.state = process_serial_line(self.state, line, now)
        self.state = evaluate_monitoring_faults(self.state, now)
        status = status_record(self.state, now, self.transport, monotonic_origin=0, utc_origin=100000)
        status["camera_fault_active"] = self.fault
        status["occupancy_camera"] = {"fault": self.fault, "fault_since": self.fault_since}
        self.session.update(status, now, now + 100000, occupancy, transport=self.transport)
        return status

    def kinds(self):
        return [event["kind"] for event in self.store.events()]


def test_camera_fault_alert_sets_led_level_1_and_logs_start_and_end(tmp_path):
    room = Camera(tmp_path)
    assert room.tick(0)["alarm"]["wanted_level"] == 0
    room.fault, room.fault_since = True, 100000 - 100
    status = room.tick(3)
    assert status["alarm"]["wanted_level"] == 1
    room.fault = False
    status = room.tick(6)
    assert status["alarm"]["wanted_level"] == 0
    messages = [event["message"] for event in room.store.events() if event["message"].startswith("Camera")]
    assert messages == ["Camera alert cleared.", "Camera alert active."]


@pytest.mark.parametrize("occupancy", ["occupied", "not_occupied"])
def test_camera_fault_shows_during_hold_and_with_manual_occupancy(tmp_path, occupancy):
    # The fault is a fact about the camera; hold and manual settings do not hide it.
    room = Camera(tmp_path)
    room.fault, room.fault_since = True, 100000
    status = room.tick(3, occupancy)
    assert status["camera_fault_active"] is True
    assert "fault" in room.kinds()


def test_camera_fault_ends_after_3_good_checks_with_restored_row(tmp_path):
    room = Camera(tmp_path)
    room.fault, room.fault_since = True, 100000 + 0
    room.tick(3)
    room.fault = False
    status = room.tick(364)
    assert status["restored_id"]
    row = status["restored"][-1]
    assert row["kind"] == "camera" and row["text"].startswith("Camera checks failing for 6 min")
    assert row["text"].endswith("restored " + time.strftime("%H:%M", time.localtime(100364)))
    assert row["started_at"] == 100000


@pytest.mark.parametrize("occupancy, level", [
    ("not_seen", 0), ("not_occupied", 0), ("occupied", 1), ("camera_fault", 1),
    ("camera_starting", 1), ("no_camera", 1), ("unknown", 1)])
def test_only_no_person_or_manual_not_occupied_is_empty(tmp_path, occupancy, level):
    room = Camera(tmp_path)
    room.tick(0, occupancy)
    room.state = evaluate_monitoring_faults(room.state, 130)
    status = room.tick(130, occupancy, reading(24))  # BME680 only: the dust alert is on
    assert status["dust"]["alert_active"]
    assert status["alarm"]["wanted_level"] == level


def test_empty_room_fault_has_no_led(tmp_path):
    room = Camera(tmp_path)
    room.fault, room.fault_since = True, 100000
    assert room.tick(3, "not_seen")["alarm"]["wanted_level"] == 0
    status = room.tick(6, "not_seen")
    assert status["camera_fault_active"] and status["alarm"]["wanted_level"] == 0  # the page still shows it
    assert room.tick(9, "occupied")["alarm"]["wanted_level"] == 1  # a person is back: the LED turns on


def test_camera_pauses_reasons_are_named(tmp_path):
    from room_session import occupancy_pause
    assert occupancy_pause("camera_fault")[:2] == ("occupancy_camera_fault", "Camera fault")
    assert occupancy_pause("camera_starting")[1] == "Camera starting"
    assert occupancy_pause("no_camera")[1] == "No camera configured"


# ---- the manual setting ----

def request(mode, set_at, id="a"):
    return {"mode": mode, "set_at": set_at, "set_from": "local", "id": id}


class Store:
    def __init__(self, value=None):
        self.value = value

    def read(self, key, default=None):
        return self.value if self.value is not None else default


class Notes:
    def __init__(self):
        self.events = []

    def note_event(self, kind, message):
        self.events.append((kind, message))


def test_manual_occupied_has_no_end():
    override = {"mode": "occupied", "set_at": 1000, "set_from": "local", "id": "a"}
    for wall in (1900, 100000, 10_000_000):
        occupancy, source, info = resolve("not_seen", override, wall, 900)
        assert (occupancy, source) == ("occupied", "manual") and info["expires_at"] is None


def test_manual_not_occupied_ends_after_900_s():
    override = {"mode": "not_occupied", "set_at": 1000, "set_from": "local", "id": "a"}
    assert resolve("not_seen", override, 1899, 900)[:2] == ("not_occupied", "manual")
    assert resolve("not_seen", override, 1900, 900) == ("not_seen", None, None)


def test_occupied_reminder_after_8_h_one_event():
    notes = Notes()
    tracker = OverrideTracker(Store(request("occupied", 1000)), notes, None, 900, 28800)
    tracker.poll(1000, 1)
    assert tracker.resolve("not_seen", 1000 + 28799)[2]["reminder_age_s"] is None
    assert notes.events[-1][0] == "occupancy_override_set"
    count = len(notes.events)
    info = tracker.resolve("not_seen", 1000 + 28800)[2]
    assert info["reminder_age_s"] == 28800
    assert [kind for kind, _ in notes.events[count:]] == ["occupancy_reminder"]
    assert "Press Automatic" in notes.events[-1][1]
    info = tracker.resolve("not_seen", 1000 + 32400)[2]  # 9 h: the age updates, no second event
    assert info["reminder_age_s"] == 32400 and len(notes.events) == count + 1


def test_manual_occupied_event_says_it_stays():
    notes = Notes()
    tracker = OverrideTracker(Store(request("occupied", 1_700_000_000)), notes, None, 900, 28800)
    tracker.poll(1_700_000_000, 1)
    assert "returns to the camera at" not in notes.events[0][1] and "Automatic" in notes.events[0][1]


def test_old_override_key_refused(tmp_path):
    from settings import load_runtime_settings
    path = tmp_path / "config.yaml"
    path.write_text(section("runtime", "fault_check_interval_s: 5\nserial_retry_interval_s: 5\nserial_poll_interval_s: 0.05\n"
                    "occupancy_override_s: 900\n"))
    with pytest.raises(ValueError, match="not_occupied_override_s"):
        load_runtime_settings(path)


def test_new_runtime_keys_are_validated(tmp_path):
    from settings import load_runtime_settings
    base = "fault_check_interval_s: 5\nserial_retry_interval_s: 5\nserial_poll_interval_s: 0.05\n"
    for bad in ("camera_clear_checks: 0", "camera_clear_checks: 2.5", "camera_fault_after_s: 0",
                "occupied_reminder_s: -1", "not_occupied_override_s: true"):
        path = tmp_path / "config.yaml"
        path.write_text(section("runtime", base + bad + "\n"))
        with pytest.raises(ValueError):
            load_runtime_settings(path)


def test_page_script_words():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static" / "room.js").read_text(encoding="utf-8")
    for text in ("Manual: ${word} since ${clock(over.set_at)}", '"Not occupied"', "Camera fault", "Camera starting", "No camera configured",
                 "No monitor status", "camera checks are failing", "camera_fault_active", "reminder_age_s"):
        assert text in script, text


def test_manual_not_occupied_text_since_hh_mm():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static" / "room.js").read_text(encoding="utf-8")
    assert "Manual: ${word} since ${clock(over.set_at)}" in script
    assert "Press Automatic to return to the camera" in script
