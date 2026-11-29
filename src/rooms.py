"""Room registry: which rooms exist, their board and camera, and each room's own data file."""
from contextlib import contextmanager
from dataclasses import dataclass
import re
import shutil
import sqlite3
import time
from pathlib import Path

from room_store import DEFAULT_DB, RoomStore, validate_label
from settings import SYSTEM_DEFAULTS

DEFAULT_REGISTRY = DEFAULT_DB.with_name("rooms.sqlite3")
DEMO_REGISTRY = DEFAULT_DB.with_name("rooms-demo.sqlite3")
SIMULATED = "simulated"
# Fixed device names only: /dev/ttyACM0 and /dev/video0 can change places after a restart.
BOARD_PATH = re.compile(r"/dev/serial/by-(?:id|path)/[A-Za-z0-9._:+@=,-]+")
CAMERA_PATH = re.compile(r"/dev/v4l/by-(?:id|path)/[A-Za-z0-9._:+@=,-]*-video-index0")
DEMO_ROOMS = ("Room 1", "Room 2", "Room 3")
DEMO_PROFILE = {"limits": {"temp_c": [20, 27]}, "hold_s": 9}


@dataclass(frozen=True)
class Room:
    id: int
    name: str
    board: str  # a /dev/serial/by-id/... path, or "simulated"
    camera: str | None  # a /dev/v4l/... path, or None (simulated occupancy)

    @property
    def simulated(self):
        return self.board == SIMULATED


def validate_board(board):
    if board != SIMULATED and not (isinstance(board, str) and BOARD_PATH.fullmatch(board)
                                   and ".." not in board.split("/")):
        raise ValueError("The board must be a /dev/serial/by-id/... path, or simulated.")


def validate_camera(camera):
    if camera is not None and not (isinstance(camera, str) and CAMERA_PATH.fullmatch(camera)
                                   and ".." not in camera.split("/")):
        raise ValueError("The camera must be a /dev/v4l/by-id/... or /dev/v4l/by-path/... path "
                         "that ends in video-index0, or none.")


class RoomRegistry:
    """Rooms in one SQLite file. Each room has its own data file `<prefix>-<id>.sqlite3` next to it.

    A removed room is only marked: its data stays until the normal deletion. Ids are never used again.
    """

    def __init__(self, path, *, max_rooms=None, new_room_hold_s=None, prefix="room", legacy_db=None):
        self.path = Path(path)
        self.max_rooms = SYSTEM_DEFAULTS["max_rooms"] if max_rooms is None else max_rooms
        self.new_room_hold_s = SYSTEM_DEFAULTS["new_room_hold_s"] if new_room_hold_s is None else new_room_hold_s
        self.prefix = prefix
        self.legacy_db = Path(legacy_db) if legacy_db else None
        self.stores = {}
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, board TEXT NOT NULL,
                camera TEXT, removed INTEGER NOT NULL DEFAULT 0, created_at REAL)""")

    @contextmanager
    def connection(self):
        """A new connection for each call, as RoomStore does: the monitor and the dashboard share the file."""
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def list(self):
        with self.connection() as db:
            rows = db.execute("SELECT id, name, board, camera FROM rooms WHERE removed = 0 ORDER BY id").fetchall()
        return [Room(*row) for row in rows]

    def get(self, room_id):
        return next((room for room in self.list() if room.id == room_id), None)

    def in_use(self):
        """Device path -> id of the room that uses it. A removed room uses nothing."""
        used = {}
        for room in self.list():
            for device in (None if room.simulated else room.board, room.camera):
                if device:
                    used[device] = room.id
        return used

    def add(self, name, board, camera):
        validate_label(name)
        if not name:
            raise ValueError("Give the room a name.")
        validate_board(board)
        validate_camera(camera)
        rooms = self.list()
        if len(rooms) >= self.max_rooms:
            raise ValueError(f"The system runs at most {self.max_rooms} rooms. Remove a room first.")
        if name.casefold() in {room.name.casefold() for room in rooms}:
            raise ValueError(f"A room named {name} exists.")
        used = self.in_use()
        for kind, device in (("board", None if board == SIMULATED else board), ("camera", camera)):
            if device and device in used:
                owner = next(room for room in rooms if room.id == used[device])
                raise ValueError(f"The {kind} {device} is in use by {owner.name}.")
        with self.connection() as db:
            cursor = db.execute("INSERT INTO rooms(name, board, camera, created_at) VALUES (?, ?, ?, ?)",
                                (name, board, camera, time.time()))
            room = Room(cursor.lastrowid, name, board, camera)
        self.prepare_data(room)
        return room

    def remove(self, room_id):
        with self.connection() as db:
            changed = db.execute("UPDATE rooms SET removed = 1 WHERE id = ? AND removed = 0", (room_id,)).rowcount
        if not changed:
            raise ValueError(f"There is no room {room_id}.")

    def store_path(self, room_id):
        return self.path.with_name(f"{self.prefix}-{room_id}.sqlite3")

    def store(self, room_id):
        if room_id not in self.stores:
            self.stores[room_id] = RoomStore(self.store_path(room_id))
        return self.stores[room_id]

    def prepare_data(self, room):
        """Room 1 takes a copy of the old single-room data at first start. Any other room starts empty."""
        path = self.store_path(room.id)
        legacy = self.legacy_db
        if room.id == 1 and legacy is not None and legacy.exists() and not path.exists():
            self.copy_legacy(legacy, path)
        store = self.store(room.id)
        if not store.profile_path.exists() and store.read("profile") is None:
            # No limits at all: a limit is added on purpose, never by accident.
            store.save_profile({"limits": {}, "hold_s": self.new_room_hold_s})

    @staticmethod
    def copy_legacy(legacy, path):
        """Copy, never move: the old files stay as they are. The backup call gives a whole database copy."""
        source = sqlite3.connect(f"file:{legacy}?mode=ro", uri=True)
        target = sqlite3.connect(path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        for suffix in (".profile.yaml", ".bsec_state.json"):
            old = legacy.with_suffix(suffix)
            if old.exists():
                shutil.copy2(old, path.with_suffix(suffix))

DEMO_PROFILES = {
    "Room 1": {"limits": {"temp_c": [20, 26], "humidity_pct": [30, 45]}, "hold_s": 9},
    "Room 2": {"limits": {"temp_c": [20, 29], "humidity_pct": [30, 50]}, "hold_s": 9},
    "Room 3": {"limits": {"temp_c": [20, 33], "humidity_pct": [25, 65]}, "hold_s": 9},
}


def seed_demo(registry):
    """The demonstration has three simulated rooms and needs no hardware."""
    if registry.list():
        return
    for name in DEMO_ROOMS:
        try:
            room = registry.add(name, SIMULATED, None)
        except ValueError:  # the monitor and the dashboard may seed at the same time
            continue
        profile = DEMO_PROFILES.get(name, DEMO_PROFILE)
        registry.store(room.id).save_profile(profile)


def open_registry(*, demo=False, path=None, max_rooms=None, new_room_hold_s=None):
    """The registry the monitor and the dashboard both open. The demonstration has its own files."""
    if demo:
        registry = RoomRegistry(path or DEMO_REGISTRY, prefix="room-demo", max_rooms=max_rooms,
                                new_room_hold_s=new_room_hold_s)
        seed_demo(registry)
        return registry
    return RoomRegistry(path or DEFAULT_REGISTRY, max_rooms=max_rooms, new_room_hold_s=new_room_hold_s,
                        legacy_db=DEFAULT_DB)


class FixedRegistry:
    """One room on a given data file, for `--db`, `--port` and the tests. It has the registry's read calls."""

    def __init__(self, room, path):
        self.room, self.path = room, Path(path)
        self.max_rooms = 1
        self._store = None

    def list(self):
        return [self.room]

    def get(self, room_id):
        return self.room if room_id == self.room.id else None

    def in_use(self):
        return {}

    def store(self, room_id):
        if self._store is None:
            self._store = RoomStore(self.path)
        return self._store


class BroadcastEvents:
    """Events that belong to no one room (sign-in, online access) go to every room's event list."""

    def __init__(self, registry):
        self.registry = registry

    def add_event(self, kind, message, now=None):
        for room in self.registry.list():
            self.registry.store(room.id).add_event(kind, message, now)
