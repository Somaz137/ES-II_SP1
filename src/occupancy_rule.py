"""Pure occupancy rule: camera check results in, automatic state out.

No I/O and no clock reads. Callers pass the times (monotonic seconds).
"""
from collections import deque
from math import ceil


class OccupancyRule:
    def __init__(self, interval_s, confirm_s, fraction, hold_s, fault_after_s=120, clear_checks=3):
        self.fault_after_s = fault_after_s
        self.clear_checks = clear_checks
        self.interval_s = interval_s
        self.confirm_s = confirm_s
        self.fraction = fraction
        self.hold_s = hold_s
        self.expected = max(1, round(confirm_s / interval_s))
        self.needed = ceil(round(fraction * self.expected, 9))
        self._checks = deque()  # (at, seen) of the checks in the window
        self._last_ok_at = None  # last check that was not "failed"
        self._last_seen_at = None
        self._entered = False
        self._last_result = None
        self._last_check_at = None
        # Camera fault: no good check for fault_after_s. It ends after clear_checks good checks in a row.
        self._began_at = None  # first check or first look, the start of the wait when no check is good yet
        self._fault = False
        self._good_run = 0

    def _refresh_fault(self, now):
        """Raise the fault when the last good check (or the start) is fault_after_s old."""
        if self._began_at is None:
            self._began_at = now
        if not self._fault and now - self._fault_reference() >= self.fault_after_s:
            self._fault = True
            self._good_run = 0

    def _fault_reference(self):
        return self._began_at if self._last_ok_at is None else self._last_ok_at

    def _window(self, now):
        return [c for c in self._checks if c[0] > now - self.confirm_s]

    def _window_full(self, window, now):
        return bool(window) and now - window[0][0] >= self.confirm_s - self.interval_s

    def add(self, result, at):
        self._refresh_fault(at)  # a stalled worker is a fault even when its next check is good
        if result == "failed":
            self._good_run = 0
        else:
            self._good_run += 1
            if self._fault and self._good_run >= self.clear_checks:
                self._fault, self._good_run = False, 0
        if self._entered and at - self._last_seen_at >= self.hold_s:
            self._entered = False
        seen = result == "seen"
        self._last_result, self._last_check_at = result, at
        self._checks.append((at, seen))
        while self._checks and self._checks[0][0] <= at - self.confirm_s:
            self._checks.popleft()
        if result != "failed":
            self._last_ok_at = at
        if seen:
            self._last_seen_at = at
        window = self._window(at)
        if (self._window_full(window, at)
                and sum(1 for c in window if c[1]) >= self.needed):
            self._entered = True

    def assume_occupied(self, at):
        if self._last_seen_at is None or at > self._last_seen_at:
            self._last_seen_at = at
        self._entered = True

    def state(self, now):
        self._refresh_fault(now)
        window = self._window(now)
        seen = sum(1 for c in window if c[1])
        working = (self._last_ok_at is not None
                   and now - self._last_ok_at <= 3 * self.interval_s)
        in_hold = (self._entered
                   and now - self._last_seen_at < self.hold_s)
        if in_hold:
            state = "occupied"
        elif self._fault:
            state = "camera_fault"
        elif self._last_ok_at is None:
            state = "camera_starting"
        else:
            state = "not_seen"
        confirmed = self._window_full(window, now) and seen >= self.needed
        return {
            "state": state,
            "camera_working": working,
            "fault": self._fault,
            "fault_since": self._fault_reference() if self._fault else None,
            "last_seen_at": self._last_seen_at,
            "last_result": self._last_result,
            "last_check_at": self._last_check_at,
            "seen": seen,
            "checks": len(window),
            "needed": self.needed,
            "held": in_hold and not confirmed,
        }
