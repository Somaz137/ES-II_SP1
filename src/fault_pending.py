"""Fault timers that run but have not raised their alert yet (CR-26). Display only; no alert logic."""

# A timer shows only after this many seconds, so the normal gap between records is not shown.
SHOW_AFTER_S = 10.0


def _entry(key, name, text, elapsed, timeout):
    return {"key": key, "name": name, "text": text, "elapsed_s": elapsed,
            "remaining_s": max(0.0, timeout - elapsed)}


def pending_faults(state, now):
    """One entry for each running fault timer (BME680, dust, communication) with no alert yet."""
    found = []
    communication, sensor, dust = state.communication, state.sensor, state.dust
    contact = communication.started_at if communication.last_message_at is None else communication.last_message_at
    if communication.timed_out:
        waited = now - communication.alert_wait_started_at  # after an acknowledge, a new full wait starts
        if not communication.alert_active and communication.timeout_s > waited >= 0:
            found.append(_entry("communication", "Communication", "no message", now - contact, communication.timeout_s))
        return found
    if communication.alert_active:
        return found
    if SHOW_AFTER_S <= now - contact < communication.timeout_s:
        found.append(_entry("communication", "Communication", "no message", now - contact, communication.timeout_s))
    # BME680: an error episode (bad or no readings), or a silent BME680 while the dust records arrive.
    if sensor.error_started_at is not None and not sensor.paused and not sensor.alert_active:
        elapsed = sensor.error_elapsed_s + max(0.0, now - sensor.last_updated_at)
        if SHOW_AFTER_S <= elapsed < sensor.timeout_s:
            found.append(_entry("bme680", "BME680", "no good reading", elapsed, sensor.timeout_s))
    elif sensor.error_started_at is None and not sensor.alert_active and dust.seen:
        reading = state.reading.last_reading
        reference = dust.started_at if reading is None else reading.received_at
        if SHOW_AFTER_S <= now - reference < sensor.timeout_s:
            found.append(_entry("bme680", "BME680", "no good reading", now - reference, sensor.timeout_s))
    if dust.timeout_s is not None and not dust.alert:
        reference = dust.started_at if dust.received_at is None else dust.received_at
        if SHOW_AFTER_S <= now - reference < dust.timeout_s:
            found.append(_entry("dust", "Dust sensor", "no good reading", now - reference, dust.timeout_s))
    return found
