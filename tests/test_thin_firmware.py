"""CR-5.c: each rule the board used to decide gives the same result when the host decides it."""
import json
import math
from types import SimpleNamespace

import pytest

from board_commands import BoardCommander, bsec_retry_allowed, bsec_save_due, i2c_restart_due
from dust import parse_dust
from gas_readiness import GasReadiness
from measurements import validate_measurements
from monitoring_state import create_monitoring_state, evaluate_monitoring_faults, process_serial_line
from serial_parser import parse_serial_line
from status_output import status_record


# ---- the old board rules, copied here as the reference answers -------------------------------

def old_status_value(signal, maximum):
    """roomStatusValue: -1 (printed as null) unless a whole number from 0 to maximum."""
    if not math.isfinite(signal) or signal < 0 or signal > maximum or math.floor(signal) != signal:
        return None
    return int(signal)


def old_index(value):
    return value if math.isfinite(value) and 0 <= value <= 500 else None


def old_dust(total, count, rejected, zero_rejected):
    """reportDust: the decision the board made from one 3 s window."""
    fails = count < 100 or rejected > count
    if fails and zero_rejected * 2 > count + rejected:
        return (0.0, None)
    if fails:
        return (None, "Dust acquisition failed.")
    return (2 * total / count, None)


def raw_text(value):
    """How the board prints a raw value now: %g for a finite number, null otherwise."""
    return "null" if not math.isfinite(value) else f"{value:g}"


def reading_line(stab, run_in, accuracy, iaq):
    return ('{"type":"reading","temp_c":25.00,"humidity_pct":40.00,"pressure_hpa":1000.00,'
            f'"gas_ohms":1000.00,"bsec":{{"stabilization_status":{raw_text(stab)},'
            f'"run_in_status":{raw_text(run_in)},"iaq_accuracy":{raw_text(accuracy)},'
            f'"iaq":{iaq}}}}}')


# ---- bad Bosch status values and IAQ range -----------------------------------------------------

NAN = float("nan")
SIGNALS = [0.0, 1.0, 2.0, -1.0, 0.5, NAN, math.inf, 3.0]


@pytest.mark.parametrize("stab", SIGNALS)
@pytest.mark.parametrize("accuracy", [0, 1, 2, 3, 4, 255])
def test_status_values_filtered_by_host_like_the_board(stab, accuracy):
    old_stab, old_acc = old_status_value(stab, 1), (accuracy if accuracy <= 3 else None)
    parsed = parse_serial_line(reading_line(stab, 1.0, accuracy, "10.00"))
    assert parsed.kind == "valid_reading"
    if old_stab is None or old_acc is None:
        assert parsed.gas == GasReadiness()  # one unusable status: all unknown, as the board's null
    else:
        assert (parsed.gas.stabilization_status, parsed.gas.iaq_accuracy) == (old_stab, old_acc)


@pytest.mark.parametrize("iaq", [-1.0, 0.0, 12.34, 500.0, 500.01, 600.0, NAN, math.inf])
def test_iaq_range_filtered_by_host_like_the_board(iaq):
    text = "null" if not math.isfinite(iaq) else f"{iaq:.2f}"
    parsed = parse_serial_line(reading_line(1.0, 1.0, 3, text))
    assert parsed.kind == "valid_reading"
    expected = old_index(float(text) if text != "null" else NAN)
    assert parsed.gas.iaq == (None if expected is None else pytest.approx(expected))


# ---- a reading that is not a number ------------------------------------------------------------

def test_non_finite_measurement_is_not_committed_and_still_raises_the_sensor_alert():
    """The board used to send an error line; now it sends null and the host rejects the reading."""
    null_line = ('{"type":"reading","temp_c":null,"humidity_pct":40.00,"pressure_hpa":1000.00,'
                 '"gas_ohms":1000.00,"bsec":{"stabilization_status":1,"run_in_status":1,'
                 '"iaq_accuracy":3,"iaq":null}}')
    error_line = '{"type":"error","message":"measurement_serialization_failed","bsec_code":0,"sensor_code":0}'
    assert parse_serial_line(null_line).kind == "incomplete_reading"
    assert parse_serial_line(null_line).measurements is None
    results = []
    for line in (error_line, null_line):
        state = create_monitoring_state(0, 120, 120)
        for at in range(3, 129, 3):
            state = process_serial_line(state, line, at)
        results.append(state)
    assert results[0].sensor.alert_active and results[1].sensor.alert_active
    assert results[0].reading.last_reading is None and results[1].reading.last_reading is None


# ---- the 6 s bsec_measurement_unavailable line -------------------------------------------------

def test_silent_bme680_alert_does_not_need_the_boards_error_line():
    state = create_monitoring_state(0, 120, 120)
    for at in range(3, 125, 3):  # dust lines only, no reading and no error line
        state = process_serial_line(state, '{"type":"dust","sensor_mv":900}', at)
    record = status_record(state, 122, SimpleNamespace(connected=True, last_error=None),
                           monotonic_origin=0, utc_origin=0)
    assert record["sensor_alert_active"] and record["bme_measurement_stale"]
    early = status_record(state, 100, SimpleNamespace(connected=True, last_error=None),
                          monotonic_origin=0, utc_origin=0)
    assert not early["sensor_alert_active"]


# ---- the dust window ---------------------------------------------------------------------------

def dust_line(total, count, rejected, zero_rejected):
    return json.dumps({"type": "dust", "adc_sum_mv": total, "samples": count,
                       "rejected_samples": rejected, "zero_rejected_samples": zero_rejected})


WINDOWS = [
    (90000, 300, 0, 0), (0, 300, 5, 5), (45000, 100, 0, 0), (44000, 99, 0, 0),
    (0, 0, 300, 300), (0, 0, 0, 0), (0, 40, 260, 260), (0, 99, 100, 60), (0, 99, 100, 99),
    (100000, 300, 301, 0), (100000, 300, 300, 0), (0, 10, 10, 10), (0, 10, 10, 11),
    (900000, 300, 0, 0), (0, 100, 150, 126), (0, 100, 150, 125),
]


@pytest.mark.parametrize("window", WINDOWS)
def test_dust_window_decided_by_host_like_the_board(window):
    old = old_dust(*window)
    new = parse_dust(dust_line(*window))
    # The old good value was also range-checked by the host, so the result is the same either way.
    if old[0] is not None and old[0] > 5500:
        old = (None, "Invalid dust sensor voltage.")
    assert new[1] == old[1]
    assert new[0] == (pytest.approx(old[0]) if old[0] is not None else None)


def test_old_dust_lines_still_parse():
    assert parse_dust('{"type":"dust","sensor_mv":900.5,"samples":300,"rejected_samples":0}') == (900.5, None)
    assert parse_dust('{"type":"dust_error","message":"dust_input_at_zero"}') == (0.0, None)
    assert parse_dust('{"type":"dust_error","message":"dust_acquisition_unavailable"}')[1]


def test_dust_window_rules_come_from_the_settings():
    line = dust_line(45000, 100, 0, 0)
    assert parse_dust(line, min_samples=100, divider_ratio=2) == (900.0, None)
    assert parse_dust(line, min_samples=101)[1] == "Dust acquisition failed."
    assert parse_dust(line, divider_ratio=3) == (1350.0, None)
    state = create_monitoring_state(0, 120, 120, dust_min_samples=101, dust_divider_ratio=3)
    state = process_serial_line(state, line, 1)
    assert state.dust.diagnostic and state.dust.last_voltage_mv is None


@pytest.mark.parametrize("bad", [{"adc_sum_mv": -1}, {"samples": 1.5}, {"samples": True},
                                 {"rejected_samples": "0"}, {"zero_rejected_samples": None}])
def test_dust_window_with_unusable_counts_is_invalid(bad):
    data = {"type": "dust", "adc_sum_mv": 90000, "samples": 300, "rejected_samples": 0,
            "zero_rejected_samples": 0, **bad}
    assert parse_dust(json.dumps(data)) == (None, "Invalid dust sensor voltage.")


# ---- the BSEC state save rule (the old host_command.h cases, in seconds) -----------------------

SIX_HOURS = 21600


def test_save_rule_matches_the_board_test():
    assert not bsec_save_due(2, False, 1, 0, SIX_HOURS)
    assert not bsec_save_due(0, False, 1, 0, SIX_HOURS)
    assert not bsec_save_due(None, False, 1, 0, SIX_HOURS)
    assert bsec_save_due(3, False, 1, 0, SIX_HOURS)
    assert not bsec_save_due(3, True, 5 + SIX_HOURS - 1, 5, SIX_HOURS)
    assert bsec_save_due(3, True, 5 + SIX_HOURS, 5, SIX_HOURS)
    assert not bsec_save_due(2, True, 5 + SIX_HOURS, 5, SIX_HOURS)


def test_retry_rule_matches_the_board_test():
    assert bsec_retry_allowed(1, None, 60)
    assert not bsec_retry_allowed(5, 5, 60)
    assert not bsec_retry_allowed(5 + 59, 5, 60)
    assert bsec_retry_allowed(5 + 60, 5, 60)


# ---- the I2C restart rule (the old test_bus_recovery.cpp cases, in seconds) --------------------

def due(now, good, restart, once):
    return i2c_restart_due(now, good, restart, once, 10, 30)


def test_restart_rule_matches_the_board_test():
    assert not due(9.999, 0, 0, False) and due(10, 0, 0, False)
    assert not due(5 + 9.999, 5, 0, False) and due(15, 5, 0, False)
    good, restart = 1, 11
    assert not due(restart + 20, good, restart, True)
    assert not due(restart + 29.999, good, restart, True)
    assert due(restart + 30, good, restart, True)
    after = restart + 25  # a good reading after the restart
    assert not due(restart + 30, after, restart, True)
    assert due(after + 10, after, restart, True)


# ---- the commander in a run --------------------------------------------------------------------

class Wire:
    connected = True
    last_error = None

    def __init__(self):
        self.sent = []

    def send(self, line):
        self.sent.append(line)
        return True


READING = '{"type":"reading","temp_c":25,"humidity_pct":40,"pressure_hpa":1000,"gas_ohms":10000,"bsec":{"stabilization_status":1,"run_in_status":1,"iaq_accuracy":3,"iaq":50}}'


def run(commander, wire, seconds, state, reading_until=None):
    for at in range(0, seconds):
        if reading_until is None or at < reading_until:
            if at % 3 == 0:
                state = process_serial_line(state, READING, at)
        else:
            state = evaluate_monitoring_faults(state, at)
        events = commander.handle(state, at, wire)
        yield at, events, state


def test_good_readings_send_no_restart_and_one_save_request():
    wire, commander = Wire(), BoardCommander({})
    state = create_monitoring_state(0, 120, 120)
    for _ in run(commander, wire, 200, state):
        pass
    assert "I2C_RESTART\n" not in wire.sent
    assert wire.sent[0] == "BSEC_SAVE\n"
    assert 1 <= wire.sent.count("BSEC_SAVE\n") <= 4  # no answer in this test: one retry a minute


def test_no_reading_for_10_s_restarts_then_every_30_s():
    wire, commander = Wire(), BoardCommander({})
    state = create_monitoring_state(0, 120, 120)
    restarts = [at for at, events, _ in run(commander, wire, 100, state, reading_until=30)
                if events]
    assert restarts == [37, 67, 97]  # the last reading was at 27 s


def test_board_restart_asks_for_a_new_save_after_the_state_arrives():
    wire, commander = Wire(), BoardCommander({})
    state = create_monitoring_state(0, 120, 120)
    state = process_serial_line(state, READING, 1)
    commander.handle(state, 1, wire)
    assert wire.sent == ["BSEC_SAVE\n"]
    hex_state = "ab" * 238
    state = process_serial_line(
        state, json.dumps({"type": "bsec_state", "accuracy": 3, "bsec_version": "2.6.1.0",
                           "state": hex_state}), 2)
    commander.handle(state, 3, wire)
    commander.handle(state, 100, wire)
    assert wire.sent.count("BSEC_SAVE\n") == 1  # saved: nothing more for 6 h
    state = process_serial_line(state, READING, 2 + SIX_HOURS)
    commander.handle(state, 2 + SIX_HOURS, wire)
    assert wire.sent.count("BSEC_SAVE\n") == 2
    state = process_serial_line(
        state, '{"type":"bsec_state_request","bsec_version":"2.6.1.0"}', SIX_HOURS + 10)
    state = process_serial_line(state, READING, SIX_HOURS + 99)
    commander.handle(state, SIX_HOURS + 100, wire)
    assert wire.sent.count("BSEC_SAVE\n") == 3  # the board restarted and forgot


def test_no_commands_while_the_board_is_not_connected():
    wire, commander = Wire(), BoardCommander({})
    wire.connected = False
    state = create_monitoring_state(0, 120, 120)
    assert commander.handle(state, 500, wire) == [] and wire.sent == []
    wire.connected = True
    assert commander.handle(state, 505, wire) == [] and wire.sent == []  # the board is starting


def test_failed_write_does_not_stop_the_monitor_and_is_tried_again():
    class Broken(Wire):
        def send(self, line):
            raise OSError("gone")
    commander = BoardCommander({})
    state = create_monitoring_state(0, 120, 120)
    assert commander.handle(state, 0, Broken()) == []
    events = commander.handle(state, 11, Broken())
    assert events == []
    wire = Wire()
    assert commander.handle(state, 12, wire)[0][0] == "i2c_restart_requested"


def test_sensor_check_counts_a_raw_zero_window_as_input_at_zero():
    from tools.sensor_check import _dust_check
    zero, failed, good = dust_line(0, 0, 300, 300), dust_line(0, 50, 300, 0), dust_line(90000, 300, 0, 0)
    parsed = [(0, text, None, json.loads(text)) for text in (zero, failed, good)]
    check = _dust_check(parsed, 100.0)
    assert "dust_window_failed" in check.detail
