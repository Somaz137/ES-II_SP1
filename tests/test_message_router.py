"""Exercise the real parser and trackers together, with supplied event times."""

import json

import pytest

from monitoring_state import (
    acknowledge_monitoring_communication,
    create_monitoring_state,
    evaluate_monitoring_faults,
    monitoring_status,
    process_serial_line,
)

VALID = json.dumps({"type": "reading", "temp_c": 24, "humidity_pct": 45,
                    "pressure_hpa": 1005, "gas_ohms": 12000})
ERROR = '{"type":"error","message":"Sensor unavailable"}'
INCOMPLETE = '{"type":"reading","temp_c":25}'


def start(communication_timeout_s=120, sensor_error_timeout_s=120):
    return create_monitoring_state(0, communication_timeout_s, sensor_error_timeout_s)


def test_startup_waits_with_empty_values_then_communication_times_out():
    state = evaluate_monitoring_faults(start(), 119)
    assert state.reading.last_reading is None
    assert monitoring_status(state) == "waiting_for_first_measurement"
    assert not state.sensor.alert_active
    state = evaluate_monitoring_faults(state, 120)
    assert monitoring_status(state) == "communication_lost"
    assert state.communication.alert_active
    assert state.sensor.paused


def test_valid_reading_updates_both_trackers_and_committed_time():
    original = start()
    state = process_serial_line(original, VALID, 10)
    assert state.reading.last_reading.temp_c == 24
    assert state.reading.last_reading.received_at == 10
    assert state.communication.last_message_at == 10
    assert state.sensor.last_valid_measurement_at == 10
    assert monitoring_status(state) == "fresh"
    assert original.reading.last_reading is None


@pytest.mark.parametrize("line,status", [(ERROR, "sensor_error"), (INCOMPLETE, "incomplete")])
def test_bad_measurement_updates_contact_but_preserves_values_and_time(line, status):
    state = process_serial_line(start(), VALID, 10)
    saved = state.reading.last_reading
    state = process_serial_line(state, line, 20)
    assert state.reading.last_reading is saved
    assert state.reading.last_reading.received_at == 10
    assert state.sensor.last_valid_measurement_at == 10
    assert state.communication.last_message_at == 20
    assert monitoring_status(state) == status
    assert state.reading.diagnostic
    assert state.sensor.error_started_at == 20
    assert not state.sensor.alert_active


def test_error_before_first_measurement_has_empty_values_and_explicit_status():
    state = process_serial_line(start(), ERROR, 10)
    assert state.reading.last_reading is None
    assert monitoring_status(state) == "sensor_error"


def test_repeated_errors_do_not_restart_wait_and_valid_measurement_clears():
    state = process_serial_line(start(), ERROR, 10)
    state = process_serial_line(state, INCOMPLETE, 70)
    state = process_serial_line(state, ERROR, 130)
    assert state.sensor.error_started_at == 10
    assert state.sensor.error_elapsed_s == 120
    assert state.sensor.alert_active
    assert not state.communication.timed_out
    state = process_serial_line(state, VALID, 131)
    state = process_serial_line(state, VALID, 134)
    assert state.sensor.alert_active  # two good readings do not end the alert
    state = process_serial_line(state, VALID, 137)
    assert not state.sensor.alert_active
    assert state.sensor.error_started_at is None
    assert state.sensor.error_elapsed_s == 0
    assert monitoring_status(state) == "fresh"


@pytest.mark.parametrize("line", ["garbage", "[]", '{"type":"other"}'])
def test_ignored_line_still_checks_timeouts_without_changing_input(line):
    state = process_serial_line(start(), VALID, 10)
    saved = state.reading
    state = process_serial_line(state, line, 130)
    assert state.reading is saved
    assert state.communication.last_message_at == 10
    assert state.communication.timed_out
    assert state.communication.alert_active
    assert monitoring_status(state) == "communication_lost"


def test_late_valid_recovery_keeps_communication_alert_until_acknowledged():
    state = process_serial_line(start(), VALID, 120)
    assert not state.communication.timed_out
    assert state.communication.alert_active
    assert not state.sensor.alert_active
    state = acknowledge_monitoring_communication(state, 121)
    assert not state.communication.alert_active
    assert state.communication.last_message_at == 120
    assert state.reading.last_reading.received_at == 120


def test_acknowledgment_during_silence_preserves_pause_and_realerts():
    state = process_serial_line(start(), ERROR, 10)
    state = evaluate_monitoring_faults(state, 130)
    assert state.sensor.paused
    assert not state.sensor.alert_active
    state = acknowledge_monitoring_communication(state, 140)
    assert state.sensor.paused
    assert state.communication.timed_out
    assert not state.communication.alert_active
    assert state.communication.last_message_at == 10
    state = evaluate_monitoring_faults(state, 259)
    assert not state.communication.alert_active
    state = evaluate_monitoring_faults(state, 260)
    assert state.communication.alert_active


def test_pause_excludes_outage_and_returning_error_resumes_remaining_wait():
    state = process_serial_line(start(communication_timeout_s=20), ERROR, 10)
    state = evaluate_monitoring_faults(state, 30)
    assert state.sensor.error_elapsed_s == 20
    state = process_serial_line(state, ERROR, 100)
    assert state.sensor.error_elapsed_s == 20
    assert not state.sensor.paused
    assert state.communication.alert_active
    for now in (110, 120, 130, 140, 150, 160, 170, 180, 190, 200):
        state = process_serial_line(state, ERROR, now)
    assert state.sensor.error_elapsed_s == 120
    assert state.sensor.alert_active


def test_valid_recovery_at_sensor_deadline_clears_without_new_sensor_alert():
    state = process_serial_line(start(), ERROR, 10)
    state = process_serial_line(state, ERROR, 70)
    for at in (130, 133, 136):
        state = process_serial_line(state, VALID, at)
    assert not state.sensor.alert_active
    assert state.sensor.error_elapsed_s == 0


def test_late_error_without_prior_poll_detects_silence_before_resuming():
    state = process_serial_line(start(communication_timeout_s=20), ERROR, 10)
    state = process_serial_line(state, ERROR, 100)
    assert state.communication.alert_active
    assert not state.communication.timed_out
    assert not state.sensor.paused
    # A pause starts only when supplied, not retroactively at physical loss.
    assert state.sensor.error_elapsed_s == 90
    assert not state.sensor.alert_active


def test_custom_sensor_timeout_is_used_independently():
    state = process_serial_line(start(sensor_error_timeout_s=5), ERROR, 10)
    state = evaluate_monitoring_faults(state, 15)
    assert state.sensor.alert_active
    assert not state.communication.timed_out


@pytest.mark.parametrize("operation", [
    lambda s, t: process_serial_line(s, VALID, t),
    lambda s, t: process_serial_line(s, "garbage", t),
    evaluate_monitoring_faults,
    acknowledge_monitoring_communication,
])
@pytest.mark.parametrize("now", [9, True, float("nan"), float("inf")])
def test_operations_reject_invalid_or_backwards_time(operation, now):
    state = process_serial_line(start(), VALID, 10)
    with pytest.raises(ValueError):
        operation(state, now)


def test_non_text_input_remains_a_caller_error_without_mutating_state():
    state = start()
    with pytest.raises(TypeError):
        process_serial_line(state, None, 10)
    assert state.communication.last_updated_at == 0


def bsec_line(stabilization=1, run_in=1, accuracy=3):
    payload = json.loads(VALID)
    payload["bsec"] = {"stabilization_status": stabilization,
                       "run_in_status": run_in, "iaq_accuracy": accuracy}
    return json.dumps(payload)


def test_warmup_does_not_start_sensor_fault_or_block_other_measurements():
    from monitoring_state import current_gas_warmup_status
    state = process_serial_line(start(), bsec_line(0, 0, 0), 10)
    state = process_serial_line(state, bsec_line(0, 0, 0), 70)
    state = process_serial_line(state, bsec_line(0, 0, 0), 130)
    assert state.reading.last_reading.temp_c == 24
    assert state.reading.last_reading.received_at == 130
    assert state.sensor.error_started_at is None
    assert not state.sensor.alert_active
    assert current_gas_warmup_status(state) == "warming_up"


def test_completed_warmup_keeps_calibration_state_separate():
    from gas_readiness import gas_calibration_status
    from monitoring_state import current_gas_warmup_status
    state = process_serial_line(start(), bsec_line(1, 1, 2), 10)
    assert current_gas_warmup_status(state) == "warmup_complete"
    assert gas_calibration_status(state.gas) == "calibrating"


@pytest.mark.parametrize("line", [VALID, bsec_line(1, 1, "3")])
def test_missing_or_bad_metadata_replaces_previous_ready_status(line):
    from monitoring_state import current_gas_warmup_status
    state = process_serial_line(start(), bsec_line(), 10)
    state = process_serial_line(state, line, 20)
    assert monitoring_status(state) == "fresh"
    assert current_gas_warmup_status(state) == "unknown"
    assert not state.sensor.alert_active


def test_silence_hides_ready_status_but_recovery_does_not_require_ack_for_status():
    from monitoring_state import current_gas_warmup_status
    state = process_serial_line(start(), bsec_line(), 10)
    state = process_serial_line(state, "garbage", 20)
    assert current_gas_warmup_status(state) == "warmup_complete"
    state = evaluate_monitoring_faults(state, 130)
    assert current_gas_warmup_status(state) == "unavailable"
    state = process_serial_line(state, bsec_line(), 131)
    assert state.communication.alert_active
    assert current_gas_warmup_status(state) == "warmup_complete"


@pytest.mark.parametrize("payload", [
    {"type": "error", "message": "BSEC error"},
    {"type": "reading", "temp_c": 24},
])
def test_measurement_problem_hides_readiness_even_if_flags_report_complete(payload):
    from monitoring_state import current_gas_warmup_status
    payload["bsec"] = {"stabilization_status": 1, "run_in_status": 1, "iaq_accuracy": 3}
    state = process_serial_line(start(), bsec_line(), 10)
    state = process_serial_line(state, json.dumps(payload), 20)
    assert current_gas_warmup_status(state) == "unavailable"
    assert state.reading.last_reading.received_at == 10
    assert state.sensor.error_started_at == 20


def test_reported_restart_returns_to_warming_without_host_timer():
    from monitoring_state import current_gas_warmup_status
    state = process_serial_line(start(), bsec_line(), 10)
    state = process_serial_line(state, bsec_line(1, 0, 0), 11)
    assert current_gas_warmup_status(state) == "warming_up"


def test_documented_firmware_wire_record_reaches_real_consumer():
    from pathlib import Path
    from gas_readiness import gas_calibration_status
    from monitoring_state import current_gas_warmup_status
    line = (Path(__file__).parent / "fixtures" / "bsec_reading.json").read_text()
    state = process_serial_line(start(), line, 3)
    assert state.reading.last_reading.pressure_hpa == 1005
    assert state.reading.last_reading.gas_ohms == 12000
    assert state.communication.last_message_at == 3
    assert current_gas_warmup_status(state) == "warming_up"
    assert gas_calibration_status(state.gas) == "calibrating"
    assert not state.sensor.alert_active


def test_alarm_reply_is_kept_without_reading_sensor_or_contact_effects():
    state = process_serial_line(start(), VALID, 10)
    before = state
    state = process_serial_line(state, '{"type":"alarm","state":2}', 20)
    assert state.alarm_reply == (2, 20)
    assert state.alarm_reply.level == 2 and state.alarm_reply.received_at == 20
    assert state.reading == before.reading and state.gas == before.gas and state.dust == before.dust
    assert state.communication.last_message_at == 10
    assert state.sensor.last_valid_measurement_at == 10 and not state.sensor.alert_active


def test_alarm_replies_do_not_keep_communication_alive():
    state = process_serial_line(start(), VALID, 0)
    for now in range(5, 125, 5):
        state = process_serial_line(state, '{"type":"alarm","state":1}', now)
    assert state.communication.timed_out and state.communication.alert_active
    assert monitoring_status(state) == "communication_lost"
    assert state.alarm_reply == (1, 120)


def test_malformed_alarm_reply_keeps_the_previous_reply():
    state = process_serial_line(start(), '{"type":"alarm","state":0}', 1)
    state = process_serial_line(state, '{"type":"alarm","state":9}', 2)
    assert state.alarm_reply == (0, 1)
