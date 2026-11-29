"""Run one room (board, session, camera) in steps, and run all rooms from the room registry."""
import json
import sys
import time
from uuid import uuid4

from alarm import AlarmTracker
from board_commands import BoardCommander
from bsec_state_store import BsecStateKeeper, state_path
from monitoring_loop import MonitorCycle
from monitoring_state import acknowledge_monitoring_communication
from occupancy import CameraOccupancy
from occupancy_override import OverrideTracker
from room_session import RoomSession
from serial_transport import SerialTransport
from settings import RUNTIME_DEFAULTS
from simulated_input import SimulatedTransport
from status_output import status_record
from systemd_notify import notify as systemd_notify


class RoomRunner:
    """One room: its own transport, session, camera and data file. step() never raises (CR-19, per room).

    `timing` is the runtime settings. `transport` and `camera` are for tests; normally the room's
    board and camera decide them.
    """

    def __init__(self, room, registry, timing, system, *, alerts, baud=115200, transport=None, camera=None,
                 clock=time.monotonic, wall_clock=time.time, rebuild_baseline=None):
        self.room, self.store = room, registry.store(room.id)
        self.timing, self.system = timing, system
        self.now, self.wall = clock(), wall_clock()  # step() sets them; a test clock gives the times
        self.store.load_profile()  # an unusable profile stops this room at start, with its message
        if transport is None:
            transport = (SimulatedTransport() if room.simulated
                         else SerialTransport(room.board, baud, timing["serial_retry_interval_s"]))
        if camera is None and room.camera is not None:
            camera = CameraOccupancy(room.camera, timing)
        self.camera = camera
        self.rebuild_baseline = (not room.simulated) if rebuild_baseline is None else rebuild_baseline
        session_timing = {key: timing[key] for key in RUNTIME_DEFAULTS}
        session_timing["fault_check_interval_s"] = timing["fault_check_interval_s"]
        self.session = RoomSession(self.store, demo=room.simulated, timing=session_timing, system=system,
                                   alarm=AlarmTracker(timing["alarm_confirm_timeout_s"]))
        self.bsec = BsecStateKeeper(state_path(self.store.path))  # the board's calibration, next to the data file
        self.board = BoardCommander(timing)  # I2C restart and BSEC save requests (CR-5.c)
        self.override = OverrideTracker(self.store, self.session, self.camera, timing["not_occupied_override_s"],
                                        timing["occupied_reminder_s"])
        self.last_ack = self.store.read("communication_ack")
        self.last_silence = self.store.read("alarm_silence")
        self.displayed_alert = None
        self.origins = None
        self.started = self.camera_open = False
        self.transport, self.alerts = transport, alerts
        self.cycle = None  # made at the first step, so its start time is the monitor's clock at that time

    def begin(self):
        """What must happen once before the first cycle. A failure here is tried again at the next step."""
        if self.camera is not None and not self.camera_open:
            self.camera.__enter__()
            self.camera_open = True
        self.origins = self.origins or (self.now, self.wall)
        if self.rebuild_baseline:
            # The dust baseline comes from the stored values, so a restart does not lose it (CR-15).
            self.session.rebuild_baseline(self.wall, self.now)
        # A manual setting made while the monitor was stopped applies at start if it has not expired.
        self.override.poll(self.wall, self.now, log=False)
        self.started = True

    def step(self, now, wall):
        self.now, self.wall = now, wall
        if self.cycle is None:
            self.cycle = MonitorCycle(self.transport, self.alerts, self.timing, self.publish,
                                      clock=lambda: self.now, apply_controls=self.apply_controls,
                                      check_requests=self.check_requests,
                                      record_event=self.store.add_event,
                                      dust_floor_mv=self.system["dust"]["disconnected_below_mv"])
        try:
            if not self.started:
                self.begin()
            self.cycle.step()
        except Exception as error:  # the other rooms go on
            self.cycle.failed(error, now)

    def close(self):
        """Free the board and the camera. Safe to call twice."""
        for release in (self.transport.close, self.close_camera):
            try:
                release()
            except Exception as error:
                print(f"Room {self.room.id}: close failed: {error!r}", file=sys.stderr, flush=True)

    def close_camera(self):
        if self.camera is not None and self.camera_open:
            self.camera_open = False
            self.camera.__exit__(None, None, None)

    def check_requests(self, state, now):
        """Dashboard requests for this room (CR-24). Returns the state and whether anything was applied.

        Runs every 0.5 s and at each fault check. A saved profile counts as a request, so it
        takes effect at the next check.
        """
        changed = False
        silence = self.store.read("alarm_silence")
        if silence != self.last_silence:
            self.last_silence, changed = silence, True
            self.session.silence_alarm(silence, self.wall, self.store.read("alarm_silence_by"))
        key = self.override.key
        self.override.poll(self.wall, now)
        changed = changed or key != self.override.key
        try:
            changed = changed or self.store.load_profile() != self.session.profile
        except (OSError, ValueError):
            pass  # an unusable profile is reported by the next status update
        request = self.store.read("communication_ack")
        if request != self.last_ack:
            self.last_ack, changed = request, True
            # One Acknowledge clears every restored row of the room, and the latched communication alert.
            who = self.store.read("communication_ack_by")
            cleared = self.session.acknowledge_restored(request, who)
            latched = state.communication.alert_active and not state.communication.timed_out
            if latched and (cleared or request == self.displayed_alert):
                if not cleared:
                    self.session.note_acknowledgment(who)
                state = acknowledge_monitoring_communication(state, now)
        return state, changed

    def apply_controls(self, state, now):
        """Runs at each fault check: dashboard requests for this room, then the alarm resend."""
        state, _ = self.check_requests(state, now)
        self.session.alarm_fault_check()
        return state

    def publish(self, state, now, connection):
        mono_origin, utc_origin = self.origins or (self.now, self.wall)
        record = status_record(state, now, connection, monotonic_origin=mono_origin, utc_origin=utc_origin)
        if state.communication.alert_active:
            if self.displayed_alert is None:
                self.displayed_alert = uuid4().hex
        else:
            self.displayed_alert = None
        record["communication_alert_id"] = self.displayed_alert
        record.update(room_id=self.room.id, room_name=self.room.name, simulated=self.room.simulated)
        camera = self.camera
        snapshot = camera.snapshot(now, self.wall) if camera else None
        automatic = snapshot["state"] if camera else "occupied" if self.room.simulated else "no_camera"
        occupancy, manual, info = self.override.resolve(automatic, self.wall)
        record["occupancy_source"] = manual or ("camera" if camera else "simulated" if self.room.simulated else "none")
        record["occupancy_override"] = info
        record["occupancy_camera"] = snapshot
        record["camera_fault_active"] = bool(snapshot and snapshot["fault"])
        last_check = camera.last_check_at if camera else None
        record["occupancy_observation_age_s"] = None if last_check is None else now - last_check
        # Replies to BSEC state requests go out through the same send path as ALARM commands.
        self.session.pending_events.extend(self.bsec.handle(state, now, self.wall, connection))
        self.session.pending_events.extend(self.board.handle(state, now, connection))
        record["bsec_state"] = self.bsec.block()
        self.session.update(record, now, self.wall, occupancy, alarm_reply=state.alarm_reply, transport=connection)
        if self.print_status:
            print(json.dumps(record, allow_nan=False), flush=True)

    print_status = False  # the status line on stdout is for one room; the monitor sets it for a dev run


class RoomSupervisor:
    """Starts and stops one RoomRunner for each room in the registry, and steps them all.

    The registry is read at each fault check, so a new room starts and a removed room stops (and
    frees its board and camera) without a restart.
    """

    def __init__(self, registry, make_runner, check_interval_s):
        self.registry, self.make_runner, self.interval = registry, make_runner, check_interval_s
        self.runners = {}  # room id -> (Room, RoomRunner)
        self.next_sync = None
        self.start_errors = {}  # room id -> the message already recorded

    def sync(self):
        try:
            rooms = {room.id: room for room in self.registry.list()}
        except Exception as error:  # the registry file is busy: keep the rooms that run
            print(f"Room list not read: {error!r}", file=sys.stderr, flush=True)
            return
        for room_id, (room, runner) in list(self.runners.items()):
            if rooms.get(room_id) != room:
                del self.runners[room_id]
                runner.close()
        for room_id, room in rooms.items():
            if room_id not in self.runners:
                self.start(room)
        self.start_errors = {i: m for i, m in self.start_errors.items() if i in rooms}

    def start(self, room):
        try:
            self.runners[room.id] = (room, self.make_runner(room))
        except Exception as error:  # an unusable profile or a missing device stops this room only
            message = f"Room {room.name} did not start. {error}"
            if self.start_errors.get(room.id) != message:
                self.start_errors[room.id] = message
                try:
                    self.registry.store(room.id).add_event("monitor_error", message)
                except Exception:
                    print(message, file=sys.stderr, flush=True)

    def step(self, now, wall):
        if self.next_sync is None or now >= self.next_sync:
            self.sync()
            self.next_sync = now + self.interval
        for _, runner in list(self.runners.values()):
            runner.step(now, wall)

    def close(self):
        for _, runner in self.runners.values():
            runner.close()
        self.runners = {}


def run_rooms(supervisor, poll_interval_s, *, clock=time.monotonic, wall_clock=time.time, sleep=time.sleep,
              should_stop=lambda: False, notify=systemd_notify):
    """Step every room until stopped. systemd gets READY after the first pass and WATCHDOG after each pass."""
    try:
        first = True
        while not should_stop():
            supervisor.step(clock(), wall_clock())
            if first:
                notify("READY=1")
                first = False
            notify("WATCHDOG=1")
            sleep(poll_interval_s)
    finally:
        supervisor.close()
