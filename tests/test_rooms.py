"""The room registry: rooms, their devices and each room's own data file."""
import pytest

from room_store import NO_LIMIT, RoomStore
from rooms import RoomRegistry

BOARD_1 = "/dev/serial/by-id/usb-Espressif_ESP32-S3_AAA-if00"
BOARD_2 = "/dev/serial/by-id/usb-Espressif_ESP32-S3_BBB-if00"
CAMERA_1 = "/dev/v4l/by-id/usb-Generic_Integrated_Camera_0001-video-index0"
CAMERA_2 = "/dev/v4l/by-path/pci-0000:00:14.0-usb-0:6:1.0-video-index0"


@pytest.fixture
def registry(tmp_path):
    return RoomRegistry(tmp_path / "rooms.sqlite3")


def test_add_room_refused_above_max_rooms(tmp_path):
    registry = RoomRegistry(tmp_path / "rooms.sqlite3", max_rooms=3)
    for number in (1, 2, 3):
        registry.add(f"Room {number}", "simulated", None)
    with pytest.raises(ValueError, match="at most 3 rooms"):
        registry.add("Room 4", "simulated", None)
    registry.remove(2)  # a removed room does not count
    assert registry.add("Room 4", "simulated", None).id == 4  # ids are never used again


def test_device_in_use_cannot_be_added_twice(registry):
    first = registry.add("Room 1", BOARD_1, CAMERA_1)
    assert registry.in_use() == {BOARD_1: first.id, CAMERA_1: first.id}
    with pytest.raises(ValueError, match=r"board .* in use by Room 1"):
        registry.add("Room 2", BOARD_1, None)
    with pytest.raises(ValueError, match=r"camera .* in use by Room 1"):
        registry.add("Room 2", "simulated", CAMERA_1)
    registry.add("Room 2", "simulated", None)
    registry.add("Room 3", "simulated", None)  # "simulated" and no camera can repeat
    registry.remove(first.id)
    assert registry.in_use() == {}
    assert registry.add("Room 4", BOARD_1, CAMERA_1).board == BOARD_1  # a removed room frees its devices


def test_removed_room_keeps_data_file(registry):
    room = registry.add("Room 1", "simulated", None)
    store = registry.store(room.id)
    store.add_event("test", "kept")
    path = store.path
    registry.remove(room.id)
    assert registry.list() == [] and registry.get(room.id) is None
    assert path.exists() and RoomStore(path).events()[0]["message"] == "kept"
    with pytest.raises(ValueError, match="no room"):
        registry.remove(room.id)


def test_new_room_profile_is_all_no_limit(registry):
    room = registry.add("Room 2", "simulated", None)
    store = registry.store(room.id)
    assert store.load_profile() == {"limits": {}, "hold_s": 60}
    text = store.profile_path.read_text(encoding="utf-8")
    assert f"temp_c: {NO_LIMIT}" in text and f"humidity_pct: {NO_LIMIT}" in text


def test_first_start_copies_room1_data(tmp_path):
    legacy = tmp_path / "room.sqlite3"
    old = RoomStore(legacy)
    old.add_event("fault", "old event")
    old.save_profile({"limits": {"temp_c": [20, 27]}, "hold_s": 9, "label": "Bed 4"})
    (tmp_path / "room.bsec_state.json").write_text("{}", encoding="utf-8")
    registry = RoomRegistry(tmp_path / "rooms.sqlite3", legacy_db=legacy)
    room = registry.add("Room 1", BOARD_1, CAMERA_1)
    store = registry.store(room.id)
    assert store.path.name == "room-1.sqlite3"
    assert [e["message"] for e in store.events()] == ["old event"]
    assert store.load_profile()["label"] == "Bed 4"
    assert (tmp_path / "room-1.bsec_state.json").exists()
    assert legacy.exists() and old.events()  # the old file is never deleted or changed
    # Room 2 starts empty with no limits, not with room 1's data.
    second = registry.add("Room 2", "simulated", None)
    assert registry.store(second.id).events() == []
    assert registry.store(second.id).load_profile() == {"limits": {}, "hold_s": 60}


@pytest.mark.parametrize("board, camera", [
    ("/dev/ttyACM0", None),
    ("/dev/serial/by-id/../../ttyACM0", None),
    ("/dev/serial/by-id/", None),
    ("COM3", None),
    ("simulated", "/dev/video0"),
    ("simulated", 0),
    ("simulated", "/dev/v4l/by-id/usb-Cam-video-index1"),
    ("simulated", "/dev/v4l/by-id/../video0"),
])
def test_registry_rejects_non_stable_device_path(registry, board, camera):
    with pytest.raises(ValueError):
        registry.add("Room 9", board, camera)
    assert registry.list() == []


def test_registry_accepts_by_id_and_by_path(registry):
    room = registry.add("Room 1", BOARD_2, CAMERA_2)
    assert (room.board, room.camera) == (BOARD_2, CAMERA_2)
    assert registry.list() == [room] and not room.simulated


def test_name_must_be_new_short_text(registry):
    registry.add("Room 1", "simulated", None)
    for bad in ("", " Room", "Room 1", "room 1", "x" * 41, "a\nb"):
        with pytest.raises(ValueError):
            registry.add(bad, "simulated", None)


def test_registry_survives_reopen(tmp_path):
    first = RoomRegistry(tmp_path / "rooms.sqlite3")
    room = first.add("Room 1", BOARD_1, None)
    assert RoomRegistry(tmp_path / "rooms.sqlite3").list() == [room]
