#!/usr/bin/env python3
"""Run the serial monitor or a hardware-free demonstration."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import time
from uuid import uuid4

from alarm import AlarmTracker
from bsec_state_store import BsecStateKeeper, state_path
from room_store import DEFAULT_DB, DEMO_DB, RoomStore
from room_session import RoomSession
from simulated_input import SimulatedTransport
from occupancy import CameraOccupancy
from occupancy_override import OverrideTracker
from monitoring_state import acknowledge_monitoring_communication
from monitoring_loop import run_monitor
from serial_transport import SerialTransport
from status_output import status_record
from settings import ALERT_DEFAULTS, DEMO_SYSTEM_SETTINGS, RUNTIME_DEFAULTS


def main():
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="Explicit ESP32 serial device")
    source.add_argument("--demo", action="store_true", help="Simulated sensor and occupancy data")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--camera", type=int, help="OpenCV camera device index")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--alerts", type=Path, default=root / "config/alerts.yaml")
    parser.add_argument("--runtime", type=Path, default=root / "config/runtime.yaml")
    parser.add_argument("--system", type=Path, default=root / "config/system.yaml",
                        help="Air quality and dust limits, words and baseline rule")
    args = parser.parse_args()
    if args.camera is not None and (args.demo or args.camera < 0):
        parser.error("Choose a nonnegative camera index in serial mode.")
    if args.camera is not None:
        try:
            import cv2
        except ImportError:
            parser.error("Camera mode needs the project's pinned OpenCV package.")
        from person_detector import ModelError, check_model
        try:
            check_model()
        except ModelError as error:
            parser.error(str(error))
    if args.baud <= 0:
        parser.error("--baud must be positive")
    if args.demo:
        alerts = {"communication_timeout_s": 120, "sensor_error_timeout_s": 120, **ALERT_DEFAULTS}
        runtime = {"fault_check_interval_s": 5, "serial_poll_interval_s": 0.05, **RUNTIME_DEFAULTS}
        # Demonstration limits, not recommendations: see settings.DEMO_SYSTEM_SETTINGS.
        system = DEMO_SYSTEM_SETTINGS
        transport = SimulatedTransport()
    else:
        from settings import load_alert_settings, load_runtime_settings, load_system_settings
        try:
            alerts = load_alert_settings(args.alerts)
            runtime = load_runtime_settings(args.runtime)
            system = load_system_settings(args.system)
        except ValueError as error:
            # An old or wrong file stops the start with its message, not a traceback.
            parser.error(str(error))
        transport = SerialTransport(args.port, args.baud, runtime["serial_retry_interval_s"])
    store = RoomStore(args.db or (DEMO_DB if args.demo else DEFAULT_DB))
    try:
        store.load_profile()
    except ValueError as error:
        parser.error(f"The patient profile {store.profile_path} cannot be used. {error}")
    # The board's BSEC calibration state, kept next to the database.
    bsec = BsecStateKeeper(state_path(store.path))
    timing = {key: runtime[key] for key in RUNTIME_DEFAULTS}
    timing["fault_check_interval_s"] = runtime["fault_check_interval_s"]
    session = RoomSession(store, demo=args.demo, timing=timing, system=system,
                          alarm=AlarmTracker(runtime["alarm_confirm_timeout_s"]))
    if not args.demo:
        # The dust baseline comes from the stored values, so a restart does not lose it (CR-15).
        session.rebuild_baseline(time.time(), time.monotonic())
    if args.demo and not store.profile_path.exists() and store.load_profile() is None:
        store.save_profile({"limits": {"temp_c": [20, 27]}, "hold_s": 9})
    mono_origin, utc_origin = time.monotonic(), time.time()

    camera = CameraOccupancy(args.camera, runtime) if args.camera is not None else None
    override = OverrideTracker(store, session, camera, runtime["not_occupied_override_s"],
                               runtime["occupied_reminder_s"])
    # A manual setting made while the monitor was stopped applies at start if it has not expired.
    override.poll(time.time(), time.monotonic(), log=False)
    last_ack = store.read("communication_ack")
    last_silence = store.read("alarm_silence")
    displayed_alert = None

    def apply_controls(state, now):
        """Runs at each fault check: dashboard requests, then the alarm resend."""
        nonlocal last_ack, last_silence
        silence = store.read("alarm_silence")
        if silence != last_silence:
            last_silence = silence
            session.silence_alarm(silence, time.time())
        override.poll(time.time(), now)
        session.alarm_fault_check()
        request = store.read("communication_ack")
        if request != last_ack:
            last_ack = request
            # One Acknowledge clears every restored row of the room, and the latched communication alert.
            cleared = session.acknowledge_restored(request)
            latched = state.communication.alert_active and not state.communication.timed_out
            if latched and (cleared or request == displayed_alert):
                if not cleared:
                    session.note_acknowledgment()
                return acknowledge_monitoring_communication(state, now)
        return state

    def publish(state, now, connection):
        nonlocal displayed_alert
        record = status_record(
            state, now, connection, monotonic_origin=mono_origin, utc_origin=utc_origin
        )
        if state.communication.alert_active:
            if displayed_alert is None:
                displayed_alert = uuid4().hex
        else:
            displayed_alert = None
        record["communication_alert_id"] = displayed_alert
        snapshot = camera.snapshot(now, time.time()) if camera else None
        automatic = "occupied" if args.demo else snapshot["state"] if camera else "no_camera"
        occupancy, manual, info = override.resolve(automatic, time.time())
        record["occupancy_source"] = manual or ("simulated" if args.demo else "camera" if camera else "none")
        record["occupancy_override"] = info
        record["occupancy_camera"] = snapshot
        record["camera_fault_active"] = bool(snapshot and snapshot["fault"])
        last_check = camera.last_check_at if camera else None
        record["occupancy_observation_age_s"] = None if last_check is None else now - last_check
        # Replies to BSEC state requests go out through the same send path as ALARM commands.
        session.pending_events.extend(bsec.handle(state, now, time.time(), connection))
        record["bsec_state"] = bsec.block()
        session.update(record, now, time.time(), occupancy,
                       alarm_reply=state.alarm_reply, transport=connection)
        print(json.dumps(record, allow_nan=False), flush=True)

    try:
        with camera if camera else nullcontext():
            run_monitor(transport, alerts, runtime, publish, apply_controls=apply_controls,
                        dust_floor_mv=system["dust"]["disconnected_below_mv"],
                        record_event=store.add_event)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
