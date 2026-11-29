"""Independent Sharp dust records and an estimated concentration; not PM2.5 or AQI."""
from collections import deque
from dataclasses import dataclass, replace
import json
import math

# A sensor-side voltage below the floor means no sensor: with the 2:1 divider wired, a
# missing sensor reads near 0 V. Such a record, a 0 mV record and the board's
# dust_input_at_zero report are not readings.
DUST_BELOW_FLOOR = "Dust reading below the not-connected floor."

# The board sends raw sums and counts; the host decides. These are the defaults; the runtime section of config.yaml
# (dust_min_samples, dust_divider_ratio) overrides them.
DUST_MIN_SAMPLES = 100
DUST_DIVIDER_RATIO = 2

@dataclass(frozen=True)
class DustState:
    started_at: float = 0.0
    last_voltage_mv: float | None = None
    received_at: float | None = None
    seen: bool = False
    diagnostic: str | None = None
    floor_mv: float = 100.0
    # Window rules for the board's raw dust line (see decide_dust_window).
    min_samples: int = DUST_MIN_SAMPLES
    divider_ratio: float = DUST_DIVIDER_RATIO
    # Missing-reading alert: timeout_s is the sensor error timeout (None: no latch). An alert that
    # began stays until clear_readings good records arrive in a row.
    timeout_s: float | None = None
    clear_readings: int = 3
    good_count: int = 0
    alert: bool = False

_WINDOW_FIELDS = ("adc_sum_mv", "samples", "rejected_samples", "zero_rejected_samples")


def decide_dust_window(data, min_samples=DUST_MIN_SAMPLES, divider_ratio=DUST_DIVIDER_RATIO):
    """Decide one 3 s window from the board's raw counts: (sensor_mv, None) or (value, error).

    The rules the board used to apply: input at zero when the window fails and more than half of
    all samples were rejected only for reading 0 mV; failed when fewer than min_samples were good
    or more samples were rejected than accepted; otherwise the mean, with the divider undone.
    """
    values = [data.get(name) for name in _WINDOW_FIELDS]
    if any(type(value) is not int or value < 0 for value in values):
        return (None, "Invalid dust sensor voltage.")
    total, count, rejected, zero_rejected = values
    fails = count < min_samples or rejected > count
    if fails and zero_rejected * 2 > count + rejected:
        return (0.0, None)
    if fails:
        return (None, "Dust acquisition failed.")
    return (float(divider_ratio * total / count), None)


def parse_dust(line, min_samples=DUST_MIN_SAMPLES, divider_ratio=DUST_DIVIDER_RATIO):
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("type") not in ("dust", "dust_error"):
        return None
    if data["type"] == "dust_error":
        if data.get("message") == "dust_input_at_zero":
            # More than half the board's samples read 0 V: a missing sensor, below any floor.
            return (0.0, None)
        return (None, "Dust acquisition failed.")
    if "adc_sum_mv" in data:
        decided = decide_dust_window(data, min_samples, divider_ratio)
        if decided[1] is not None or 0 <= decided[0] <= 5500:
            return decided
        return (None, "Invalid dust sensor voltage.")
    value = data.get("sensor_mv")
    # 0 is accepted: it is below any floor (the floor is above 0), so it is not a reading.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 5500:
        return (None, "Invalid dust sensor voltage.")
    return (float(value), None)

def record_dust(state, parsed, now, after_outage=False):
    """after_outage: contact with the board had been lost, so the quiet time is not a dust fault."""
    value, error = parsed
    if error:
        return replace(state, seen=True, diagnostic=error, good_count=0)
    if value < state.floor_mv:
        # Not a reading: keep the last reading and its time, so the timeout still runs.
        return replace(state, seen=True, diagnostic=DUST_BELOW_FLOOR, good_count=0)
    reference = state.started_at if state.received_at is None else state.received_at
    count, alert = state.good_count, state.alert
    if state.timeout_s is not None and not after_outage and now - reference >= state.timeout_s:
        count, alert = 0, True  # the readings were missing long enough to be an alert
    count += 1
    if alert and count >= state.clear_readings:
        count, alert = 0, False
    return replace(state, seen=True, last_voltage_mv=value, received_at=now, diagnostic=None,
                   good_count=count, alert=alert)

def dust_status(state, now, timeout_s, disconnected):
    reference = state.started_at if state.received_at is None else state.received_at
    stale = now - reference >= timeout_s
    status = "communication_lost" if disconnected else (
        ("not_connected" if state.diagnostic == DUST_BELOW_FLOOR else "stale") if stale else
        "sensor_error" if state.diagnostic else
        "waiting_for_first_measurement" if state.received_at is None else "fresh")
    return {"status": status, "sensor_mv": state.last_voltage_mv,
            "age_s": None if state.received_at is None else now-state.received_at,
            "alert_active": (stale or state.alert) and not disconnected,
            "diagnostic": state.diagnostic, "calibration": "not_configured",
            "estimated_dust_ug_m3": None, "floor_mv": state.floor_mv}


def estimate_dust(sensor_mv, baseline_mv, sensitivity_mv_per_mg_m3):
    """Return an estimate in ug/m3; caller supplies measured calibration."""
    for value in (sensor_mv, baseline_mv, sensitivity_mv_per_mg_m3):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Calibration values must be finite numbers.")
        try:
            valid = math.isfinite(value)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("Calibration values must be finite numbers.")
    if not 0 <= baseline_mv <= 5500 or not 0 < sensor_mv <= 5500 or sensitivity_mv_per_mg_m3 <= 0:
        raise ValueError("Invalid calibration range.")
    result = max(0.0, sensor_mv-baseline_mv) * 1000 / sensitivity_mv_per_mg_m3
    if not math.isfinite(result):
        raise ValueError("Dust estimate overflow.")
    return result


# A bucket counts toward the baseline only with this many fresh readings (a full 60 s bucket
# holds about 20 at 3 s per record), so one low reading cannot become the baseline.
BASELINE_BUCKET_MIN_READINGS = 5


class DustBaseline:
    """Clean-air baseline: the lowest bucket mean of fresh sensor voltage in the last window_s.

    Keeps the sum and count of readings per bucket_s, so memory is bounded by
    window_s / bucket_s. Only buckets with BASELINE_BUCKET_MIN_READINGS or more readings count.
    The baseline exists only after an unbroken run of fresh records lasting min_s. A gap up to
    gap_s (one lost record) changes nothing. A gap over gap_s and up to keep_s is a short outage
    (sensor unplugged, board without power, monitor stopped): a ready baseline stays, and a run
    that was not ready starts again with the data kept. A gap over keep_s clears everything,
    because the sensor may have been changed or moved. keep_s defaults to gap_s (no short outage).
    The history is in memory; at start, rebuild() fills it again from the stored values.
    """

    def __init__(self, window_s, min_s, gap_s, keep_s=None, bucket_s=60):
        self.window_s, self.min_s, self.gap_s, self.bucket_s = window_s, min_s, gap_s, bucket_s
        self.keep_s = gap_s if keep_s is None else max(keep_s, gap_s)
        self.buckets = deque(maxlen=int(math.ceil(window_s / bucket_s)) + 1)
        self.run_start = None
        self.last_at = None

    def reset(self):
        self.buckets.clear()
        self.run_start = self.last_at = None

    def rebuild(self, rows, now):
        """Fill the baseline from stored (at, dust_mv) rows, at on the same clock as now.

        The rows pass the same rules as live records. Rows outside the last window_s, or after
        now (a clock jump), are ignored. The gap between the last stored row and the first live
        record is the restart: it is an outage like any other (kept up to keep_s).
        """
        self.reset()
        for at, sensor_mv in sorted(rows):
            if now - self.window_s < at <= now:
                self.add(sensor_mv, at)

    def add(self, sensor_mv, at):
        """Record one fresh voltage at monotonic time `at`."""
        if self.last_at is not None and at - self.last_at > self.keep_s:
            self.reset()
        elif self.last_at is not None and at - self.last_at > self.gap_s:
            if self.run_start is not None and self.last_at - self.run_start < self.min_s:
                self.run_start = None  # a short outage while learning: the run starts again
        if self.run_start is None:
            self.run_start = at
        self.last_at = at
        key = math.floor(at / self.bucket_s)
        if self.buckets and self.buckets[-1][0] == key:
            self.buckets[-1][1] += sensor_mv
            self.buckets[-1][2] += 1
        else:
            self.buckets.append([key, sensor_mv, 1])
        while self.buckets and (self.buckets[0][0] + 1) * self.bucket_s <= at - self.window_s:
            self.buckets.popleft()

    def seconds_left(self, at):
        """Seconds until the baseline can exist: min_s minus the age of the unbroken run. None with no run."""
        if self.run_start is None:
            return None
        return max(0.0, self.min_s - (at - self.run_start))

    def value(self, at):
        """The baseline in mV, or None while it is being established."""
        if self.run_start is None or at - self.run_start < self.min_s:
            return None
        means = [total / count for _, total, count in self.buckets
                 if count >= BASELINE_BUCKET_MIN_READINGS]
        return min(means) if means else None
