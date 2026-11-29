"""Connect bounded serial polling to pure routing and periodic fault checks."""

import sys
import time

from settings import RUNTIME_DEFAULTS

# Dashboard requests (silence, acknowledge, occupancy, limits) are looked for this often (CR-24),
# separate from the full fault check every fault_check_interval_s.
REQUEST_CHECK_INTERVAL_S = 0.5
from systemd_notify import notify as systemd_notify
from monitoring_state import (
    create_monitoring_state,
    evaluate_monitoring_faults,
    process_serial_line,
)


class MonitorCycle:
    """One transport, stepped from outside: publish at start, then one guarded cycle for each step().

    run_monitor drives one of these with a sleep loop. The room monitor drives one for each room, so
    an error in one room is recorded for that room and the other rooms go on.
    """

    def __init__(self, transport, alert_settings, runtime_settings, publish, *, clock=time.monotonic,
                 apply_controls=lambda state, now: state, dust_floor_mv=100.0, record_event=None,
                 check_requests=None):
        self.check_requests = check_requests  # (state, now) -> (state, changed); None: no quick check
        self.request_interval = runtime_settings.get("request_check_interval_s", REQUEST_CHECK_INTERVAL_S)
        self.transport, self.publish, self.clock = transport, publish, clock
        self.apply_controls, self.record_event = apply_controls, record_event
        self.report_s = runtime_settings.get("monitor_error_report_s", RUNTIME_DEFAULTS["monitor_error_report_s"])
        self.interval = runtime_settings["fault_check_interval_s"]
        self.failing = {"count": 0, "first": None, "last_report": None}
        self.started = clock()
        self.state = create_monitoring_state(
            self.started, alert_settings["communication_timeout_s"],
            alert_settings["sensor_error_timeout_s"], dust_floor_mv,
            alert_settings.get("sensor_clear_readings", 3),
            runtime_settings.get("dust_min_samples", RUNTIME_DEFAULTS["dust_min_samples"]),
            runtime_settings.get("dust_divider_ratio", RUNTIME_DEFAULTS["dust_divider_ratio"]),
        )
        self.next_check = self.started + self.interval
        self.next_request = self.started + self.request_interval
        self.published_first = False

    def say(self, kind, message):
        try:
            if self.record_event is None:
                raise LookupError("no event store")
            self.record_event(kind, message)
        except Exception as error:  # the event store fails: the line goes to the terminal (journal)
            print(f"{kind}: {message} (event not stored: {error!r})", file=sys.stderr, flush=True)

    def failed(self, error, now):
        failing = self.failing
        failing["count"] += 1
        text = f"{type(error).__name__}: {error}"
        if failing["first"] is None:
            failing["first"] = failing["last_report"] = now
            self.say("monitor_error", f"The monitor had an error and keeps running. {text}")
        elif now - failing["last_report"] >= self.report_s:
            failing["last_report"] = now
            self.say("monitor_error", f"The monitor is still failing ({failing['count']}). {text}")

    def recovered(self):
        if self.failing["first"] is not None:
            self.say("monitor_error_end", f"The monitor recovered after {self.failing['count']} failed cycles.")
            self.failing.update(count=0, first=None, last_report=None)

    def start(self):
        """The first publish. An error here goes to the caller."""
        self.publish(self.state, self.started, self.transport)
        self.published_first = True

    def cycle(self, state, next_check):
        """One pass. Returns the new state and next check time; changes nothing on an error."""
        previous = state
        transport, clock = self.transport, self.clock
        old_transport = (transport.connected, transport.last_error)
        for line in transport.poll(clock()):
            state = process_serial_line(state, line, clock())
        now = clock()
        periodic = now >= next_check
        if periodic:
            state = evaluate_monitoring_faults(state, now)
            state = self.apply_controls(state, now)
            # Skip missed ticks instead of replaying old timestamps.
            next_check += (int((now - next_check) // self.interval) + 1) * self.interval
            self.next_request = now + self.request_interval
        changed = False
        if not periodic and self.check_requests is not None and now >= self.next_request:
            self.next_request = now + self.request_interval
            state, changed = self.check_requests(state, now)
        if periodic or changed or state != previous or old_transport != (transport.connected, transport.last_error):
            self.publish(state, now, transport)
        return state, next_check

    def step(self):
        """Run one cycle and never raise. Returns True after a good cycle."""
        previous = self.state
        try:
            if not self.published_first:
                self.start()
            self.state, self.next_check = self.cycle(self.state, self.next_check)
        except Exception as error:
            self.state = previous  # keep the last good state
            self.failed(error, self.clock())
            return False
        self.recovered()
        return True

    def close(self):
        self.transport.close()


def run_monitor(
    transport, alert_settings, runtime_settings, publish,
    *, clock=time.monotonic, sleep=time.sleep, should_stop=lambda: False,
    apply_controls=lambda state, now: state, dust_floor_mv=100.0,
    record_event=None, notify=systemd_notify,
):
    """Run until stopped; publish startup and changes without opening a camera.

    Times are host monotonic receipt times, not sensor acquisition times.
    Reconnection never creates a new fault/reading state. The publisher
    must be fast: a blocking consumer delays this single-threaded loop.
    Always close the transport, including on KeyboardInterrupt.
    An error inside one cycle is recorded with record_event(kind, message) and the loop goes on
    with the last good state. systemd gets READY once and WATCHDOG after each good cycle.
    """
    monitor = MonitorCycle(transport, alert_settings, runtime_settings, publish, clock=clock,
                           apply_controls=apply_controls, dust_floor_mv=dust_floor_mv,
                           record_event=record_event)
    try:
        monitor.start()
        notify("READY=1")
        while not should_stop():
            if monitor.step():
                notify("WATCHDOG=1")
            sleep(runtime_settings["serial_poll_interval_s"])
        return monitor.state
    finally:
        monitor.close()
