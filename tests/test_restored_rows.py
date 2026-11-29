"""CR-2: the LED goes off when a fault ends; a restored row stays until Acknowledge."""
import time

from monitoring_state import evaluate_monitoring_faults, process_serial_line
from status_output import status_record
from test_alert_end import Room, reading

BAD = '{"type":"sensor_error","message":"read_failed"}'
DUST = '{"type":"dust","sensor_mv":920}'
GOOD = (reading(24), DUST)  # a BME680 reading and a dust record


class FaultRoom(Room):
    """A room that can also run the periodic fault check and feed any serial line."""

    def tick(self, now, *lines, occupancy="occupied"):
        for line in lines:
            self.state = process_serial_line(self.state, line, now)
        self.state = evaluate_monitoring_faults(self.state, now)
        status = status_record(self.state, now, self.transport, monotonic_origin=0, utc_origin=100000)
        self.session.update(status, now, now + 100000, occupancy, transport=self.transport)
        return status


def clock(wall):
    return time.strftime("%H:%M", time.localtime(wall))


def lost_contact(tmp_path, alarm=True):
    room = FaultRoom(tmp_path, alarm=alarm)
    room.tick(1, *GOOD)
    status = room.tick(121)
    assert status["communication_alert_active"] and status["communication_timed_out"]
    return room


def test_led_off_when_contact_returns(tmp_path):
    room = lost_contact(tmp_path)
    assert room.tick(122)["alarm"]["wanted_level"] == 1  # LED on during the outage
    status = room.tick(130, *GOOD)
    assert status["communication_alert_active"]  # the latch stays for the Acknowledge button
    assert status["alarm"]["wanted_level"] == 0  # but the LED goes off
    assert [e["message"] for e in room.store.events() if e["kind"] == "fault_ended"] == [
        "Communication alert cleared."]


def test_restored_row_stays_until_acknowledge(tmp_path):
    room = lost_contact(tmp_path)
    assert room.tick(121)["restored"] == [] and room.tick(122)["restored_id"] is None
    status = room.tick(130, *GOOD)
    assert len(status["restored"]) == 1 and status["restored_id"]
    token = status["restored_id"]
    for now in (133, 136, 300):
        status = room.tick(now, *GOOD)
        assert len(status["restored"]) == 1 and status["restored_id"] == token
    assert room.session.acknowledge_restored(token)
    status = room.tick(303, *GOOD)
    assert status["restored"] == [] and status["restored_id"] is None
    assert "restored_acknowledged" in room.kinds()


def test_acknowledge_with_a_wrong_token_clears_nothing(tmp_path):
    room = lost_contact(tmp_path)
    room.tick(130, *GOOD)
    assert not room.session.acknowledge_restored("old") and not room.session.acknowledge_restored(None)
    assert len(room.tick(133, *GOOD)["restored"]) == 1


def test_restored_row_text_has_duration_and_clock(tmp_path):
    room = lost_contact(tmp_path)
    row = room.tick(130, *GOOD)["restored"][0]
    # Last contact at 1 s; contact back at 130 s: 129 s, shown as whole minutes.
    assert row["text"] == f"No contact for 2 min · restored {clock(100130)}"
    assert (row["kind"], row["started_at"], row["restored_at"]) == ("communication", 100001, 100130)


def test_each_fault_kind_makes_restored_row(tmp_path):
    # Communication.
    comm = lost_contact(tmp_path / "a", alarm=False)
    assert [r["kind"] for r in comm.tick(130, *GOOD)["restored"]] == ["communication"]
    # BME680 sensor errors for 120 s, then 3 good readings.
    bme = FaultRoom(tmp_path / "b")
    bme.tick(1, *GOOD)
    for now in range(4, 130, 6):
        status = bme.tick(now, BAD, DUST)
    assert status["sensor_alert_active"]
    for now in (130, 133):
        assert bme.tick(now, reading(24), DUST)["restored"] == []
    status = bme.tick(136, reading(24), DUST)
    assert not status["sensor_alert_active"]
    row = status["restored"][0]
    assert row["kind"] == "bme680" and row["text"].startswith("BME680 readings missing for ")
    assert row["text"].endswith(f"restored {clock(100136)}")
    # Dust sensor: readings missing for 120 s while the BME680 works, then 3 good records.
    dust = FaultRoom(tmp_path / "c")
    for now in range(1, 130, 3):
        status = dust.tick(now, reading(24))
    assert status["dust"]["alert_active"]
    for now in (130, 133):
        assert dust.tick(now, reading(24), DUST)["restored"] == []
    status = dust.tick(136, reading(24), DUST)
    assert not status["dust"]["alert_active"]
    assert [r["kind"] for r in status["restored"]] == ["dust"]
    assert status["restored"][0]["text"].startswith("Dust sensor readings missing for ")


def test_dashboard_accepts_the_restored_token(tmp_path):
    from dashboard import create_app
    from room_store import RoomStore
    path = tmp_path / "room.sqlite3"
    store, client = RoomStore(path), create_app(path).test_client()
    store.write("status", {"updated_at": time.time(), "restored_id": "r1", "restored": [{"kind": "dust"}]})
    assert client.post("/room/1/acknowledge", data={"alert_id": "other"}).status_code == 409
    assert client.post("/room/1/acknowledge", data={"alert_id": "r1"}).status_code == 303
    assert store.read("communication_ack") == "r1"


def test_page_script_lists_restored_rows():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static" / "room.js").read_text(encoding="utf-8")
    assert "status.restored" in script and "restored_id" in script
