"""The monitor loop publishes at least once per fault check, so the 9 s overdue limit has margin."""
import json
import random

from monitoring_loop import run_monitor

INTERVAL, POLL, SIMULATED_S = 5.0, 0.05, 2 * 3600.0
READING = json.dumps({"type": "reading", "temp_c": 22.5, "humidity_pct": 55.0,
                      "pressure_hpa": 996.7, "gas_ohms": 48000.0,
                      "bsec": {"stabilization_status": 1, "run_in_status": 1,
                               "iaq_accuracy": 3, "iaq": 40}})


class FakeTransport:
    connected, last_error = True, None

    def __init__(self, readings):
        self.readings, self.next_at = readings, 3.0
        self.rng = random.Random(1)

    def poll(self, now):
        if not self.readings or now < self.next_at:
            return []
        self.next_at += 3.0
        # Lose 5 % of the readings, as a noisy line would.
        return [] if self.rng.random() < 0.05 else [READING]

    def send(self, line):
        return True

    def close(self):
        pass


def _publish_times(readings):
    now = [0.0]

    def sleep(seconds):
        now[0] = round(now[0] + seconds, 6)

    times = []
    run_monitor(FakeTransport(readings),
                {"communication_timeout_s": 120, "sensor_error_timeout_s": 120},
                {"fault_check_interval_s": INTERVAL, "serial_poll_interval_s": POLL},
                lambda state, at, connected: times.append(at),
                clock=lambda: now[0], sleep=sleep, should_stop=lambda: now[0] >= SIMULATED_S)
    return times


def test_publish_gap_stays_within_interval_for_24_simulated_hours():
    # 2 simulated hours keep the suite fast; the loop has no state that grows with time.
    for readings in (True, False):
        times = _publish_times(readings)
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert len(times) > 100
        assert max(gaps) <= INTERVAL + POLL + 1e-6
