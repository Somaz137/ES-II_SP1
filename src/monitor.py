#!/usr/bin/env python3
"""Run the monitor for all rooms in the room registry, or a hardware-free demonstration."""

import argparse
from pathlib import Path
import sys

from room_runner import RoomRunner, RoomSupervisor, run_rooms
from room_store import DEFAULT_DB
from rooms import DEFAULT_REGISTRY, DEMO_PROFILE, SIMULATED, FixedRegistry, Room, open_registry
from settings import ALERT_DEFAULTS, DEMO_SYSTEM_SETTINGS, RUNTIME_DEFAULTS


def camera_value(text):
    """A camera is a device path, or a number (a development aid; a room keeps a path)."""
    return int(text) if text.isdigit() else text


def room_words(room):
    camera = room.camera if room.camera is not None else "none (simulated occupancy)"
    return f"Room {room.id}: {room.name} | board {room.board} | camera {camera}"


def main():
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true", help="Three simulated rooms, no hardware")
    source.add_argument("--port", help="Development: run one room on this ESP32 serial device, "
                                       "not from the room registry")
    source.add_argument("--add-room", metavar="NAME", help="Add a room to the registry and exit")
    source.add_argument("--list-rooms", action="store_true", help="List the rooms in the registry and exit")
    parser.add_argument("--board", help=f"With --add-room: a /dev/serial/by-id/... path, or {SIMULATED}")
    parser.add_argument("--rooms-db", type=Path, help="The room registry file (default src/rooms.sqlite3)")
    parser.add_argument("--db", type=Path, help="Development: one room on this data file")
    parser.add_argument("--camera", type=camera_value,
                        help="A /dev/v4l/by-id/... or /dev/v4l/by-path/... path (a number only with --port)")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--alerts", type=Path, default=root / "config/alerts.yaml")
    parser.add_argument("--runtime", type=Path, default=root / "config/runtime.yaml")
    parser.add_argument("--system", type=Path, default=root / "config/system.yaml",
                        help="Rooms, air quality and dust limits, words and baseline rule")
    args = parser.parse_args()
    if args.baud <= 0:
        parser.error("--baud must be positive")
    if args.board and not args.add_room:
        parser.error("--board is for --add-room.")
    if args.add_room and not args.board:
        parser.error("--add-room needs --board /dev/serial/by-id/... or --board simulated.")
    if args.camera is not None and (args.demo or (isinstance(args.camera, int) and args.camera < 0)
                                    or (isinstance(args.camera, int) and not args.port)):
        parser.error("--camera takes a device path; a number only with --port.")
    if args.camera is not None and not (args.port or args.add_room):
        parser.error("--camera is for --add-room, or for --port.")
    if args.demo:
        alerts = {"communication_timeout_s": 120, "sensor_error_timeout_s": 120, **ALERT_DEFAULTS}
        runtime = {"fault_check_interval_s": 5, "serial_poll_interval_s": 0.05,
                   "serial_retry_interval_s": 5, **RUNTIME_DEFAULTS}
        # Demonstration limits, not recommendations: see settings.DEMO_SYSTEM_SETTINGS.
        system = DEMO_SYSTEM_SETTINGS
    else:
        from settings import load_alert_settings, load_runtime_settings, load_system_settings
        try:
            alerts = load_alert_settings(args.alerts)
            runtime = load_runtime_settings(args.runtime)
            system = load_system_settings(args.system)
        except ValueError as error:
            # An old or wrong file stops the start with its message, not a traceback.
            parser.error(str(error))
    limits = {"max_rooms": system["max_rooms"], "new_room_hold_s": system["new_room_hold_s"]}

    single = None  # a development run with one room: its status line goes to the terminal
    if args.demo and args.db:
        single = Room(1, "Room 1", SIMULATED, None)
    elif args.port:
        single = Room(1, "Room 1", args.port, args.camera)
    if single is not None:
        registry = FixedRegistry(single, args.db or DEFAULT_DB)
    else:
        registry = open_registry(demo=args.demo, path=args.rooms_db, **limits)

    if args.add_room or args.list_rooms:
        if args.add_room:
            try:
                room = registry.add(args.add_room, args.board, args.camera)
            except ValueError as error:
                parser.error(str(error))
            print(f"Added. {room_words(room)}")
        for room in registry.list():
            print(room_words(room))
        if not registry.list():
            print("No rooms yet. Add one with --add-room NAME --board /dev/serial/by-id/... "
                  "[--camera /dev/v4l/by-id/...], or --board simulated.")
        return

    rooms = registry.list()
    for room in rooms:
        store = registry.store(room.id)
        try:
            store.load_profile()
        except ValueError as error:
            parser.error(f"The patient profile {store.profile_path} cannot be used. {error}")
        if single is not None and args.demo and not store.profile_path.exists() and store.load_profile() is None:
            store.save_profile(DEMO_PROFILE)
    if any(room.camera is not None for room in rooms):
        try:
            import cv2  # noqa: F401
        except ImportError:
            parser.error("Camera mode needs the project's pinned OpenCV package.")
        from person_detector import ModelError, check_model
        try:
            check_model()
        except ModelError as error:
            parser.error(str(error))
    if not rooms:
        print("No rooms yet. The monitor starts a room as soon as one is added "
              "(monitor.py --add-room, or the Rooms page).", file=sys.stderr, flush=True)

    def make_runner(room):
        runner = RoomRunner(room, registry, runtime, system, alerts=alerts, baud=args.baud)
        runner.print_status = single is not None
        print(room_words(room), file=sys.stderr, flush=True)
        return runner

    supervisor = RoomSupervisor(registry, make_runner, runtime["fault_check_interval_s"])
    try:
        run_rooms(supervisor, runtime["serial_poll_interval_s"])
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
