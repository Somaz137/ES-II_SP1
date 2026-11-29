"""One monitor for all rooms: a runner for each room, started and stopped from the registry."""
import pytest

from room_runner import RoomRunner, RoomSupervisor
from rooms import RoomRegistry
from settings import DEMO_SYSTEM_SETTINGS, RUNTIME_DEFAULTS

BOARD = "/dev/serial/by-id/usb-Espressif_ESP32-S3_AAA-if00"
TIMING = {"fault_check_interval_s": 5, "serial_poll_interval_s": 0.05, "serial_retry_interval_s": 5,
          **RUNTIME_DEFAULTS}
ALERTS = {"communication_timeout_s": 120, "sensor_error_timeout_s": 120}
START_WALL = 1_000_000.0
STEP_S = 0.05


class FakeTransport:
    """A board that never talks; it can fail on poll, and it records close()."""
    connected = True
    last_error = None
    last_send_error = None

    def __init__(self, fail=False):
        self.fail, self.closed = fail, False

    def poll(self, now):
        if self.fail:
            raise RuntimeError("serial exploded")
        return []

    def send(self, line):
        return True

    def close(self):
        self.closed = True


class FakeCamera:
    """A camera worker that records whether it is open."""
    last_check_at = None

    def __init__(self):
        self.open = False

    def __enter__(self):
        self.open = True

    def __exit__(self, *_):
        self.open = False

    def snapshot(self, now, wall=None):
        return {"state": "occupied", "fault": False, "last_seen_at": None, "last_check_at": None,
                "fault_since": None}

    def assume_occupied(self, at):
        pass


@pytest.fixture
def registry(tmp_path):
    return RoomRegistry(tmp_path / "rooms.sqlite3", max_rooms=4, prefix="room-demo")


def build(registry, transports=None, cameras=None):
    transports, cameras = transports or {}, cameras or {}

    def make(room):
        return RoomRunner(room, registry, TIMING, DEMO_SYSTEM_SETTINGS, alerts=ALERTS,
                          transport=transports.get(room.id), camera=cameras.get(room.id))
    return RoomSupervisor(registry, make, TIMING["fault_check_interval_s"])


def run(supervisor, seconds, registry=None, start=0.0, watch=()):
    """Step on a fake clock; return, for each watched room id, the wall times of its status updates."""
    seen = {room_id: [] for room_id in watch}
    for index in range(int(seconds / STEP_S)):
        now = start + index * STEP_S
        supervisor.step(now, START_WALL + now)
        for room_id in watch:
            status = registry.store(room_id).read("status")
            if status and (not seen[room_id] or status["updated_at"] != seen[room_id][-1]):
                seen[room_id].append(status["updated_at"])
    return seen


def three_rooms(registry):
    return [registry.add(f"Room {n}", "simulated", None) for n in (1, 2, 3)]


def gaps(times):
    return [b - a for a, b in zip(times, times[1:])]


def test_each_room_publishes_every_interval_with_three_rooms(registry):
    three_rooms(registry)
    seen = run(build(registry), 60, registry, watch=(1, 2, 3))
    for times in seen.values():
        assert len(times) >= 12 and max(gaps(times)) <= 5.5


def test_one_room_error_does_not_stop_others(registry, monkeypatch):
    three_rooms(registry)
    bad = FakeTransport(fail=True)
    supervisor = build(registry, {2: bad})
    # Room 3 also has a database lock on every publish.
    locked = registry.store(3)
    monkeypatch.setattr(locked, "publish", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database is locked")))
    seen = run(supervisor, 30, registry, watch=(1,))
    assert max(gaps(seen[1])) <= 5.5 and len(seen[1]) >= 6
    kinds = {e["kind"] for e in registry.store(2).events()}
    assert "monitor_error" in kinds
    assert "monitor_error" in {e["kind"] for e in registry.store(3).events()}
    assert not any(e["kind"] == "monitor_error" for e in registry.store(1).events())
    assert set(supervisor.runners) == {1, 2, 3}


def test_room_added_while_running_starts_within_one_check(registry):
    registry.add("Room 1", "simulated", None)
    supervisor = build(registry)
    run(supervisor, 3, registry)
    assert set(supervisor.runners) == {1}
    registry.add("Room 2", "simulated", None)
    run(supervisor, TIMING["fault_check_interval_s"] + 0.1, registry, start=3)
    assert set(supervisor.runners) == {1, 2}
    seen = run(supervisor, 10, registry, start=8.1, watch=(2,))
    assert seen[2]  # the new room publishes


def test_room_removed_stops_runner_and_frees_device(registry):
    board = registry.add("Room 1", BOARD, "/dev/v4l/by-id/usb-Cam_0001-video-index0")
    registry.add("Room 2", "simulated", None)
    transport, camera = FakeTransport(), FakeCamera()
    supervisor = build(registry, {1: transport}, {1: camera})
    run(supervisor, 3, registry)
    assert camera.open and not transport.closed
    registry.remove(board.id)
    run(supervisor, TIMING["fault_check_interval_s"] + 0.1, registry, start=3)
    assert transport.closed and not camera.open
    assert set(supervisor.runners) == {2}
    assert registry.in_use() == {}
    registry.add("Room 3", BOARD, None)  # the device can serve a new room


def test_silence_and_acknowledge_act_on_one_room(registry):
    three_rooms(registry)
    supervisor = build(registry)
    run(supervisor, 6, registry)
    calls = {1: [], 2: []}
    for room_id in calls:
        session = supervisor.runners[room_id][1].session
        session.silence_alarm = lambda token, wall, by=None, calls=calls[room_id]: calls.append(("silence", token))
        session.acknowledge_restored = lambda token, by=None, calls=calls[room_id]: calls.append(("ack", token)) or False
    registry.store(2).write("alarm_silence", "token-b")
    registry.store(2).write("communication_ack", "ack-b")
    run(supervisor, 6, registry, start=6)
    assert calls[1] == []
    assert ("silence", "token-b") in calls[2] and ("ack", "ack-b") in calls[2]


def test_simulated_rooms_marked_simulated_in_status(registry):
    simulated = registry.add("Room 2", "simulated", None)
    real = registry.add("Room 1", BOARD, None)
    run(build(registry, {real.id: FakeTransport()}), 6, registry)
    status = registry.store(simulated.id).read("status")
    assert status["simulated"] is True and status["demo"] is True
    assert status["room_id"] == simulated.id and status["occupancy_source"] == "simulated"
    status = registry.store(real.id).read("status")
    assert status["simulated"] is False and status["occupancy_source"] == "none"


def test_room_with_unusable_profile_does_not_start_but_others_do(registry):
    first, second = registry.add("Room 1", "simulated", None), registry.add("Room 2", "simulated", None)
    registry.store(first.id).profile_path.write_text(
        "limits:\n  temp_c: null\n  humidity_pct: no_limit\nhold_s: 9\n", encoding="utf-8")
    supervisor = build(registry)
    seen = run(supervisor, 20, registry, watch=(2,))
    assert set(supervisor.runners) == {2} and seen[2]
    events = registry.store(first.id).events()
    assert len(events) == 1 and "temp_c" in events[0]["message"]  # said once, not at every check


def test_registry_read_failure_keeps_running_rooms(registry, monkeypatch):
    three_rooms(registry)
    supervisor = build(registry)
    run(supervisor, 3, registry)
    monkeypatch.setattr(registry, "list", lambda: (_ for _ in ()).throw(RuntimeError("locked")))
    run(supervisor, 6, registry, start=3)
    assert set(supervisor.runners) == {1, 2, 3}


def run_cli(monkeypatch, *argv):
    import monitor

    monkeypatch.setattr("sys.argv", ["monitor.py", *argv])
    monitor.main()


def test_cli_adds_and_lists_rooms(tmp_path, monkeypatch, capsys):
    db = str(tmp_path / "rooms.sqlite3")
    run_cli(monkeypatch, "--rooms-db", db, "--list-rooms")
    assert "No rooms yet" in capsys.readouterr().out
    run_cli(monkeypatch, "--rooms-db", db, "--add-room", "Room 1", "--board", BOARD,
            "--camera", "/dev/v4l/by-id/usb-Cam_0001-video-index0")
    run_cli(monkeypatch, "--rooms-db", db, "--add-room", "Room 2", "--board", "simulated")
    run_cli(monkeypatch, "--rooms-db", db, "--list-rooms")
    out = capsys.readouterr().out
    assert BOARD in out and "Room 2: Room 2 | board simulated" in out and "usb-Cam_0001-video-index0" in out
    with pytest.raises(SystemExit) as stop:
        run_cli(monkeypatch, "--rooms-db", db, "--add-room", "Room 3", "--board", "/dev/ttyACM0")
    assert stop.value.code == 2 and "by-id" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, "--rooms-db", db, "--add-room", "Room 3")  # no --board


def test_demo_runs_three_simulated_rooms_with_no_hardware(tmp_path, monkeypatch):
    import monitor

    seen = {}

    def short_run(supervisor, poll_interval_s, **_):
        for index in range(200):
            supervisor.step(index * STEP_S, START_WALL + index * STEP_S)
        seen["rooms"] = {rid: runner.cycle.transport for rid, (_, runner) in supervisor.runners.items()}
        supervisor.close()

    monkeypatch.setattr(monitor, "run_rooms", short_run)
    run_cli(monkeypatch, "--demo", "--rooms-db", str(tmp_path / "rooms-demo.sqlite3"))
    assert sorted(seen["rooms"]) == [1, 2, 3]
    registry = RoomRegistry(tmp_path / "rooms-demo.sqlite3", prefix="room-demo")
    assert [room.simulated for room in registry.list()] == [True, True, True]
    assert all(registry.store(room.id).read("status")["simulated"] for room in registry.list())


def test_camera_occupancy_opens_a_device_path():
    from occupancy import CameraOccupancy

    opened = []

    class Capture:
        def read(self):
            return True, object()

        def release(self):
            pass

    class Detector:
        def detect(self, frame):
            return True

    path = "/dev/v4l/by-id/usb-Cam_0001-video-index0"
    camera = CameraOccupancy(path, RUNTIME_DEFAULTS)
    camera.check_once(lambda device: opened.append(device) or Capture(), Detector(), 1.0)
    assert opened == [path]
