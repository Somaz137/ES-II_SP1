"""Decide when to ask the board to send its BSEC state or restart its I2C bus (CR-5.c)."""

from settings import RUNTIME_DEFAULTS

BSEC_SAVE_LINE = "BSEC_SAVE\n"
I2C_RESTART_LINE = "I2C_RESTART\n"
ACCURACY_TO_SAVE = 3


def bsec_save_due(accuracy, saved_once, now, last_save_at, period_s):
    """Ask only at IAQ accuracy 3: at once if no state was saved yet, else every period_s."""
    if accuracy is None or accuracy < ACCURACY_TO_SAVE:
        return False
    return not saved_once or now - last_save_at >= period_s


def bsec_retry_allowed(now, last_ask_at, retry_s):
    """After one ask, wait retry_s: a failed save or a lost line must not make a flood."""
    return last_ask_at is None or now - last_ask_at >= retry_s


def i2c_restart_due(now, last_good_at, last_restart_at, restarted_once, after_s, interval_s):
    """No good reading for after_s starts a restart, then at most one in interval_s."""
    if now - last_good_at < after_s:
        return False
    return not restarted_once or now - last_restart_at >= interval_s


class BoardCommander:
    """Sends BSEC_SAVE and I2C_RESTART lines when the rules say so; handle() runs at each publish."""

    def __init__(self, timing):
        self.save_s = timing.get("bsec_state_save_s", RUNTIME_DEFAULTS["bsec_state_save_s"])
        self.retry_s = timing.get("bsec_state_retry_s", RUNTIME_DEFAULTS["bsec_state_retry_s"])
        self.after_s = timing.get("bus_restart_after_s", RUNTIME_DEFAULTS["bus_restart_after_s"])
        self.interval_s = timing.get("bus_restart_interval_s", RUNTIME_DEFAULTS["bus_restart_interval_s"])
        self.start_at = None  # the last time the board was known to start: no reading is due before it
        self.saved_once, self.last_save_at, self.last_ask_at = False, None, None
        self.restarted_once, self.last_restart_at = False, None
        self.seen_states = self.seen_requests = 0

    def handle(self, state, now, transport):
        """Return events as (kind, message). Never raises for a failed write."""
        if self.start_at is None:
            self.start_at = now
        if transport is None or not transport.connected:
            self.start_at = now  # a board that comes back restarts, so its clock starts again
            return []
        events = []
        request = state.bsec_request
        if request is not None and request.count > self.seen_requests:
            # The board asked for a state at start: it restarted and forgot what it saved.
            self.seen_requests = request.count
            self.saved_once, self.last_ask_at = False, None
        report = state.bsec_state
        if report is not None and report.count > self.seen_states:
            self.seen_states = report.count
            self.saved_once, self.last_save_at = True, report.received_at
        reading = state.reading.last_reading
        last_good = self.start_at if reading is None else max(self.start_at, reading.received_at)
        if i2c_restart_due(now, last_good, self.last_restart_at, self.restarted_once,
                           self.after_s, self.interval_s) and self.send(transport, I2C_RESTART_LINE):
            self.restarted_once, self.last_restart_at = True, now
            events.append(("i2c_restart_requested", f"No good reading for {self.after_s:g} s. "
                           "The host asked the board to restart its I2C bus."))
        accuracy = state.gas.iaq_accuracy
        if (bsec_save_due(accuracy, self.saved_once, now, self.last_save_at, self.save_s)
                and bsec_retry_allowed(now, self.last_ask_at, self.retry_s)
                and self.send(transport, BSEC_SAVE_LINE)):
            self.last_ask_at = now
        return events

    @staticmethod
    def send(transport, line):
        try:
            return transport.send(line) is True
        except Exception:  # noqa: BLE001 - a command must not stop the monitor
            return False
