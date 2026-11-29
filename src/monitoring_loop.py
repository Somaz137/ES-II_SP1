"""Connect bounded serial polling to pure routing and periodic fault checks."""

import sys
import time

from settings import RUNTIME_DEFAULTS
from systemd_notify import notify as systemd_notify
from monitoring_state import (
    create_monitoring_state,
    evaluate_monitoring_faults,
    process_serial_line,
)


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
    report_s = runtime_settings.get("monitor_error_report_s", RUNTIME_DEFAULTS["monitor_error_report_s"])
    failing = {"count": 0, "first": None, "last_report": None}

    def say(kind, message, now):
        try:
            if record_event is None:
                raise LookupError("no event store")
            record_event(kind, message)
        except Exception as error:  # the event store fails: the line goes to the terminal (journal)
            print(f"{kind}: {message} (event not stored: {error!r})", file=sys.stderr, flush=True)

    def failed(error, now):
        failing["count"] += 1
        text = f"{type(error).__name__}: {error}"
        if failing["first"] is None:
            failing["first"] = failing["last_report"] = now
            say("monitor_error", f"The monitor had an error and keeps running. {text}", now)
        elif now - failing["last_report"] >= report_s:
            failing["last_report"] = now
            say("monitor_error", f"The monitor is still failing ({failing['count']}). {text}", now)

    def recovered(now):
        if failing["first"] is not None:
            say("monitor_error_end", f"The monitor recovered after {failing['count']} failed cycles.", now)
            failing.update(count=0, first=None, last_report=None)

    started = clock()
    state = create_monitoring_state(
        started, alert_settings["communication_timeout_s"],
        alert_settings["sensor_error_timeout_s"], dust_floor_mv,
        alert_settings.get("sensor_clear_readings", 3),
    )
    interval = runtime_settings["fault_check_interval_s"]
    next_check = started + interval

    def cycle(state, next_check):
        """One pass. Returns the new state and next check time; changes nothing on an error."""
        previous = state
        old_transport = (transport.connected, transport.last_error)
        for line in transport.poll(clock()):
            state = process_serial_line(state, line, clock())
        now = clock()
        periodic = now >= next_check
        if periodic:
            state = evaluate_monitoring_faults(state, now)
            state = apply_controls(state, now)
            # Skip missed ticks instead of replaying old timestamps.
            next_check += (int((now - next_check) // interval) + 1) * interval
        if periodic or state != previous or old_transport != (transport.connected, transport.last_error):
            publish(state, now, transport)
        return state, next_check

    try:
        publish(state, started, transport)
        notify("READY=1")
        while not should_stop():
            previous = state
            try:
                state, next_check = cycle(state, next_check)
            except Exception as error:
                state = previous  # keep the last good state
                failed(error, clock())
            else:
                recovered(clock())
                notify("WATCHDOG=1")
            sleep(runtime_settings["serial_poll_interval_s"])
        return state
    finally:
        transport.close()
