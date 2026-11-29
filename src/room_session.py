"""Persist operator status and evaluate patient and system limits with a monotonic clock."""
import math
import time
from uuid import uuid4

from air_quality import (GAS_FAULT_CLEAR_READINGS, GAS_FAULT_MESSAGE, GAS_FAULT_READINGS,
                         air_quality_state, dust_index, gas_stuck, index_word)
from alarm import command_line
from dust import DustBaseline, estimate_dust
from room_store import LIMITED, METRICS, NO_LIMIT, SYSTEM_METRICS
from settings import RUNTIME_DEFAULTS, SYSTEM_DEFAULTS

STORED_READING_FIELDS = ("temp_c", "humidity_pct", "pressure_hpa", "gas_ohms")
PRUNE_INTERVAL_S = 3600


def format_duration(seconds):
    hours, rest = divmod(int(round(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours} h"] if hours else []
    if minutes:
        parts.append(f"{minutes} min")
    if secs or not parts:
        parts.append(f"{secs} s")
    return " ".join(parts)


# Faults that leave a restored row: fault name -> (row kind, what the row says happened).
RESTORED_KINDS = {"Communication": ("communication", "No contact"),
                  "BME680": ("bme680", "BME680 readings missing"),
                  "Dust": ("dust", "Dust sensor readings missing"),
                  "Camera": ("camera", "Camera checks failing")}
RESTORED_MAX = 50
# When a fault's quiet time began, as a clock time: its first sign, not the moment the alert raised.
FAULT_START = {
    "Communication": lambda status, wall: wall - max(0, status["last_contact_age_s"] or 0),
    "BME680": lambda status, wall: wall - max(0, status["measurement_age_s"] or 0),
    "Dust": lambda status, wall: wall - max(0, status["dust"]["age_s"] or 0),
    "Camera": lambda status, wall: (status.get("occupancy_camera") or {}).get("fault_since") or wall,
}

PATIENT = tuple(METRICS)


def system_value(value):
    """A system setting as the code uses it: None when the file says no_limit."""
    return None if value == NO_LIMIT else value
# Measurements checked on each BME680 reading: the patient limits and the Bosch index.
BME_CHECKED = PATIENT
SECTION = {"dust_ugm3": "dust"}


# Occupancy that pauses limit checks: (reason code, page text, alert-end cause). Anything else is unknown.
OCCUPANCY_PAUSE = {
    "not_seen": ("occupancy_not_seen", "No person seen", "because no person is seen"),
    "not_occupied": ("occupancy_manual", "Set to not occupied by hand",
                     "because the room was set to not occupied by hand"),
}
OCCUPANCY_PAUSE.update({
    "camera_fault": ("occupancy_camera_fault", "Camera fault", "because the camera is not working"),
    "camera_starting": ("occupancy_camera_starting", "Camera starting",
                        "because the camera has not made a good check yet"),
    "no_camera": ("occupancy_no_camera", "No camera configured", "because no camera is configured"),
})
# Occupancy words for an empty room: fault alerts do not light the LED then (CR-12). The camera fault
# is not here: the monitor cannot know who is in the room.
EMPTY_ROOM = ("not_seen", "not_occupied")
OCCUPANCY_UNKNOWN = ("occupancy_unknown", "Occupancy is unknown", "because occupancy is unknown")


def occupancy_pause(occupancy):
    return OCCUPANCY_PAUSE.get(occupancy, OCCUPANCY_UNKNOWN)


def quantity(metric, value):
    unit = LIMITED[metric][1]
    return f"{value:.6g} {unit}" if unit else f"{value:.6g}"


def condition(metric, direction, limit):
    word = "below" if direction == "low" else "above"
    return f"{LIMITED[metric][0]} {word} the configured limit of {quantity(metric, limit)}"


def describe_profile(profile):
    label = profile.get("label", "")
    limits = "; ".join(f"{METRICS[metric][0]} {low:.6g} to {quantity(metric, high)}"
                       for metric, (low, high) in profile["limits"].items())
    return (f"Patient profile changed. {f'Label {chr(34)}{label}{chr(34)}.' if label else 'No label.'} "
            f"{limits or 'No measurement limits'}. Sustained duration {format_duration(profile['hold_s'])}.")


def clock_text(wall):
    return time.strftime("%H:%M", time.localtime(wall))


def whole_minutes(seconds):
    """A duration for a restored row: whole minutes from one minute on, so the text stays short."""
    return format_duration(round(seconds / 60) * 60 if seconds >= 60 else seconds)


def communication_fault(status):
    """The communication alert while contact is lost. After contact returns the latch is only a restored row."""
    return bool(status["communication_alert_active"] and status["communication_timed_out"])


def check_state(state, reason, message):
    return {"state": state, "reason": reason, "message": message}



def by_words(by):
    """' by nurse_anna (online)' for an event, or nothing when the request names nobody (an old request)."""
    return f" by {by}" if isinstance(by, str) and by else ""

class RoomSession:
    prune_batch = 5000

    def __init__(self, store, *, demo=False, timing=None, alarm=None, system=None):
        self.store = store
        self.alarm = alarm  # an alarm.AlarmTracker, or None for no local alarm
        self.demo = demo
        self.timing = dict(RUNTIME_DEFAULTS if timing is None else timing)
        self.gap_s = self.timing["reading_gap_limit_s"]
        self.profile = None
        self.profile_seen = False
        # Air quality and dust limits, bands and baseline rule: the system section of src/config.yaml.
        self.system = SYSTEM_DEFAULTS if system is None else system
        dust = self.system["dust"]
        self.baseline = DustBaseline(dust["baseline_window_s"], dust["baseline_min_s"], dust["baseline_gap_s"],
                                     keep_s=dust["baseline_keep_s"])
        # metric -> {"direction", "start", "alert_at", "value"}; times are monotonic receipt times.
        self.breaches = {}
        self.last_bme = None
        self.last_dust = None
        self.previous_faults = set()
        self.fault_started = {}  # fault name -> clock time its quiet period began
        self.restored = []  # rows that wait for Acknowledge: {kind, text, started_at, restored_at}
        self.restored_id = None
        self.gas_stuck_count = 0
        self.gas_fault = False
        self.gas_clear_count = 0
        self.pending_events = []
        self.next_prune = None

    def note_event(self, kind, message):
        """Queue an event; it is logged on the next update."""
        self.pending_events.append((kind, message))

    def note_acknowledgment(self, by=None):
        """Record that a person acknowledged the communication alert; logged on the next update."""
        self.pending_events.append(
            ("communication_acknowledged", "Communication alert acknowledged on the dashboard" + by_words(by) + "."))

    def acknowledge_restored(self, token, by=None):
        """Clear every restored row when the token is the one published; True when rows were cleared."""
        if not self.restored or token is None or token != self.restored_id:
            return False
        names = ", ".join(row["kind"] for row in self.restored)
        self.restored, self.restored_id = [], None
        self.pending_events.append(("restored_acknowledged",
                                    f"Restored alerts acknowledged on the dashboard{by_words(by)}: {names}."))
        return True

    def track_restored(self, faults, status, wall):
        """Start the clock for a new fault; turn an ended fault into a restored row."""
        for name in faults - self.previous_faults:
            self.fault_started[name] = FAULT_START.get(name, lambda _, now: now)(status, wall)
        for name in sorted(self.previous_faults - faults):
            started = self.fault_started.pop(name, wall)
            if name in RESTORED_KINDS:
                kind, what = RESTORED_KINDS[name]
                self.restored.append({"kind": kind, "started_at": started, "restored_at": wall,
                                      "text": f"{what} for {whole_minutes(wall - started)} · "
                                              f"restored {clock_text(wall)}"})
                self.restored_id = uuid4().hex
        del self.restored[:-RESTORED_MAX]
        status["restored"] = list(self.restored)
        status["restored_id"] = self.restored_id

    def alarm_fault_check(self):
        if self.alarm is not None:
            self.alarm.fault_check()

    def silence_alarm(self, token, wall, by=None):
        """Apply a dashboard silence request; True and an event only when applied."""
        if self.alarm is None:
            return False
        keys = self.alarm.silence(token, wall)
        if not keys:
            return False
        conditions = "; ".join(condition(metric, direction, self.limit(metric, direction))
                               for metric, direction, _ in keys)
        self.pending_events.append(("alarm_silenced", (
            f"Local alarm silenced on the dashboard{by_words(by)}. Buzzer off for: {conditions}. "
            "The LED stays on while the alert is active.")))
        return True

    def update_alarm(self, status, now, reply, transport):
        """Decide the level after the limit state is built; send it when due."""
        keys = [(metric, breach["direction"], breach["alert_at"])
                for metric, breach in sorted(self.breaches.items()) if breach["alert_at"] is not None]
        fault = bool(communication_fault(status) or status["sensor_alert_active"]
                     or status["dust"]["alert_active"] or status.get("camera_fault_active"))
        if status["occupancy"] in EMPTY_ROOM:
            fault = False  # the page still shows the fault; the LED waits for a person
        connected = transport is not None and bool(transport.connected)
        level = self.alarm.update(alert_keys=keys, fault_active=fault, connected=connected,
                                  reply=reply, now=now)
        if level is not None:
            try:
                ok = transport.send(command_line(level)) is True
                error = None if ok else getattr(transport, "last_send_error", None)
            except Exception as failure:  # noqa: BLE001 - the alarm must not stop publication
                ok, error = False, str(failure) or type(failure).__name__
            self.alarm.sent(level, ok, now, error)
        status["alarm"] = self.alarm.block(now)
        return self.alarm.take_events()

    def limit(self, metric, direction):
        if metric in SYSTEM_METRICS:
            return system_value(self.system[SECTION[metric]]["upper_limit"])
        low, high = self.profile["limits"][metric]
        return low if direction == "low" else high

    def hold(self, metric):
        if metric in SYSTEM_METRICS:
            return system_value(self.system[SECTION[metric]]["hold_s"])
        return self.profile["hold_s"]

    def end_all(self, kind, because, after, now, metrics, keep_alerts=False):
        """End the breaches of `metrics`. With keep_alerts, an active alert stays and its clear count restarts."""
        events = []
        for metric, breach in sorted(self.breaches.items()):
            if metric not in metrics:
                continue
            if keep_alerts and breach["alert_at"] is not None:
                breach["clear_from"] = None
                continue
            if breach["alert_at"] is not None:
                events.append((kind, (
                    f"{condition(metric, breach['direction'], self.limit(metric, breach['direction']))}: "
                    f"alert stopped after {format_duration(now - breach['alert_at'])} {because}. "
                    f"Last value {quantity(metric, breach['value'])}. {after}")))
            del self.breaches[metric]
        return events

    def check_reading(self, reading, bme_at):
        events = []
        for metric, (low, high) in self.profile["limits"].items():
            value = reading[metric]
            events += self.track(metric, "low" if value < low else "high" if value > high else None,
                                 value, bme_at)
        return events

    def check_upper(self, metric, value, at):
        """One system-limit sample: above the upper limit or not."""
        return self.track(metric, "high" if value > self.limit(metric, "high") else None, value, at)

    def margin(self, metric, limit):
        """How far inside the limit a value must be before the alert can end."""
        margin = self.system["limit_clear"]["margin"]
        if metric == "dust_ugm3":
            return abs(limit) * margin["dust_pct"] / 100
        return margin.get(metric, 0)

    def inside_margin(self, metric, direction, value):
        """True when the value is at least the margin inside the limit; the edge itself counts."""
        limit = self.limit(metric, direction)
        edge = limit + self.margin(metric, limit) if direction == "low" else limit - self.margin(metric, limit)
        # Round so 40.0 - 0.3 and a reading of 39.7 compare equal.
        return round(value - edge, 9) >= 0 if direction == "low" else round(edge - value, 9) >= 0

    def track(self, metric, direction, value, at):
        """Advance one measurement's sustained-breach record; return its events."""
        events = []
        current = self.breaches.get(metric)
        alerting = current is not None and current["alert_at"] is not None
        if alerting and direction is None:
            # Back inside the limit: the alert ends only inside the margin, after the clear time.
            if not self.inside_margin(metric, current["direction"], value):
                current["clear_from"] = None
            else:
                if current.get("clear_from") is None:
                    current["clear_from"] = at
                if at - current["clear_from"] >= self.system["limit_clear"]["clear_s"]:
                    old = condition(metric, current["direction"], self.limit(metric, current["direction"]))
                    events.append(("limit_ended", f"{old}: alert ended after "
                                   f"{format_duration(at - current['alert_at'])}. "
                                   f"Value {quantity(metric, value)} is within the configured limits."))
                    del self.breaches[metric]
                    return events
            current["value"] = value
            return events
        if alerting and current["direction"] != direction:
            old = condition(metric, current["direction"], self.limit(metric, current["direction"]))
            lasted = format_duration(at - current["alert_at"])
            new = condition(metric, direction, self.limit(metric, direction)).split(" ", 1)[1]
            events.append(("limit_reversed", f"{old}: alert ended after {lasted}. "
                           f"Value {quantity(metric, value)} is {new}."))
        if direction is None:
            self.breaches.pop(metric, None)
            return events
        if current is not None and current["direction"] == direction:
            current["clear_from"] = None  # still over the limit: the clear count restarts
        if current is None or current["direction"] != direction:
            current = {"direction": direction, "start": at, "alert_at": None}
        current["value"] = value
        if current["alert_at"] is None and at - current["start"] >= self.hold(metric):
            current["alert_at"] = at
            events.append(("limit_alert", (
                f"{condition(metric, direction, self.limit(metric, direction))} for "
                f"{format_duration(at - current['start'])}. Value {quantity(metric, value)}.")))
        self.breaches[metric] = current
        return events

    def bosch_iaq_block(self, state, iaq, accuracy):
        """The Bosch index for the System page. It has no limit and no alert."""
        fault = self.gas_fault
        return {"name": "Bosch air quality index", "state": state, "value": iaq, "accuracy": accuracy,
                "reason": "gas_sensor_fault" if fault else None,
                "message": GAS_FAULT_MESSAGE if fault else None}

    def air_quality_block(self, dust_block):
        """The Air quality tile: an index computed from the dust estimate. It has no alert of its own."""
        table = self.system["dust_index"]["breakpoints"]
        index = dust_index(dust_block["value"], table)
        return {"name": SYSTEM_METRICS["air_quality"][0], "unit": SYSTEM_METRICS["air_quality"][1],
                "estimate": True, "source": "from dust sensor", "state": dust_block["state"],
                "value": index, "band": index_word(index, table), "dust_ugm3": dust_block["value"],
                "baseline_ready_in_s": dust_block.get("baseline_ready_in_s"),
                "limit": None, "hold_s": None, "breakpoints": table}

    def rebuild_baseline(self, wall_now, mono_now):
        """At start: fill the dust baseline from the stored dust_mv rows of the last window (CR-15).

        Stored times are wall-clock times; the baseline uses the monotonic clock, so each row is
        moved by its age. A row dated after now (a clock jump) is dropped by the baseline.
        """
        window = self.system["dust"]["baseline_window_s"]
        rows = self.store.raw_readings("dust_mv", wall_now - window, wall_now)
        floor = self.system["dust"]["disconnected_below_mv"]  # a stored no-sensor value is not clean air
        self.baseline.rebuild([(mono_now - (wall_now - at), mv) for at, mv in rows if mv >= floor], mono_now)

    def update_dust(self, dust, now, wall, occupancy):
        """Baseline, estimate and system-limit check for the dust record. Returns events, block, samples."""
        settings = self.system["dust"]
        table = self.system["dust_index"]["breakpoints"]
        events, samples = [], []
        dust_at = now - dust["age_s"] if dust["age_s"] is not None else None
        new = dust_at is not None and (self.last_dust is None or abs(dust_at - self.last_dust) > 1e-6)
        gap = new and self.last_dust is not None and dust_at - self.last_dust > self.gap_s
        current = dust["status"] == "fresh" and dust["age_s"] is not None and dust["age_s"] <= self.gap_s
        if new:
            samples.append(("dust_mv", wall - dust["age_s"], dust["sensor_mv"]))
            self.last_dust = dust_at
        # A dust fault adds nothing. When fresh records return, the length of the outage decides:
        # up to baseline_keep_s the baseline stays, longer starts it again (DustBaseline.add).
        if new and dust["status"] == "fresh":
            self.baseline.add(dust["sensor_mv"], dust_at)
        baseline = self.baseline.value(dust_at) if current else None
        value = None
        if baseline is not None:
            value = estimate_dust(dust["sensor_mv"], baseline, settings["sensitivity_mv_per_mg_m3"])
        state = "unavailable" if not current else "establishing_baseline" if value is None else "current"
        if new and value is not None:
            samples.append(("dust_ugm3", wall - dust["age_s"], value))
        dust["estimated_dust_ug_m3"] = value
        # CR-25: seconds until the baseline is ready; None when ready or when no run is going.
        left = self.baseline.seconds_left(now) if current and value is None else None
        dust["calibration"] = "automatic_baseline" if value is not None else "establishing_baseline"

        group = ("dust_ugm3",)
        limited = system_value(settings["upper_limit"]) is not None
        if not current:
            events += self.end_all("limit_reset_reading", "because dust readings are not current",
                                   "The dust check is paused.", now, group, keep_alerts=True)
            check = check_state("paused", "reading_not_current",
                                "The dust reading is not current. The dust check is paused.")
        elif gap:
            events += self.end_all("limit_reset_reading",
                                   f"because dust readings were more than {format_duration(self.gap_s)} apart",
                                   "The sustained timer restarts.", dust_at, group, keep_alerts=True)
        if current and occupancy != "occupied":
            reason, subject, because = occupancy_pause(occupancy)
            events += self.end_all("limit_reset_occupancy", because, "The dust check is paused.", now, group)
            check = check_state("paused", reason, f"{subject}. The dust check is paused.")
        elif current and value is None:
            events += self.end_all("limit_reset_estimate", "because the dust baseline is not established",
                                   "The dust check is paused.", now, group)
            check = check_state("paused", "establishing_baseline",
                                "The dust baseline is being established. The dust check is paused.")
        elif current:
            if new and limited:
                events += self.check_upper("dust_ugm3", value, dust_at)
            check = check_state("running", None, "The dust check is running.")
        if not limited:
            check = check_state("off", "no_limit", "No dust limit is set in the system settings.")
        block = {"name": SYSTEM_METRICS["dust_ugm3"][0], "unit": SYSTEM_METRICS["dust_ugm3"][1],
                 "estimate": True, "source": "estimate", "state": state, "value": value,
                 "level": index_word(dust_index(value, table), table), "baseline_mv": baseline,
                 "baseline_ready_in_s": left,
                 "sensitivity_mv_per_mg_m3": settings["sensitivity_mv_per_mg_m3"],
                 "limit": system_value(settings["upper_limit"]),
                "hold_s": system_value(settings["hold_s"]), "check": check}
        return events, block, samples

    def limit_state(self, now, wall):
        alerts, pending = [], []
        for metric, breach in sorted(self.breaches.items()):
            entry = {"metric": metric, "name": LIMITED[metric][0], "unit": LIMITED[metric][1],
                     "direction": breach["direction"], "limit": self.limit(metric, breach["direction"]),
                     "value": breach["value"], "breach_started_at": wall - (now - breach["start"]),
                     "elapsed_s": now - breach["start"]}
            if breach.get("clear_from") is not None and breach["alert_at"] is not None:
                clear_s = self.system["limit_clear"]["clear_s"]
                entry["clearing_ends_in_s"] = max(1, math.ceil(clear_s - (now - breach["clear_from"])))
            if breach["alert_at"] is None:
                hold = self.hold(metric)
                pending.append({**entry, "hold_s": hold, "remaining_s": max(0, hold - entry["elapsed_s"])})
            else:
                alerts.append({**entry, "alert_started_at": wall - (now - breach["alert_at"])})
        return alerts, pending

    def monitoring_state(self, profile, profile_error, good, occupancy):
        if profile is None and profile_error:
            return "off", "profile_invalid", "The patient profile file is invalid and no valid profile is loaded."
        if profile is None:
            return "off", "no_profile", "No patient profile is configured."
        if not profile["limits"]:
            return "off", "no_limits", "No measurement has patient limits enabled."
        if not good:
            return "paused", "reading_not_current", "The BME680 reading is not current. Limit monitoring is paused."
        if occupancy != "occupied":
            reason, subject, _ = occupancy_pause(occupancy)
            return "paused", reason, f"{subject}. Limit monitoring is paused."
        if profile_error:
            return ("running", "profile_invalid",
                    "The patient profile file is invalid. Monitoring continues on the last valid profile.")
        return "running", None, "Limit monitoring is running."

    def update(self, status, now, wall, occupancy="unknown", *, alarm_reply=None, transport=None):
        events, self.pending_events = self.pending_events, []
        profile_error = None
        try:
            profile = self.store.load_profile()
        except (OSError, ValueError) as error:
            profile = self.profile
            profile_error = str(error)
        if self.profile != profile:
            if self.profile_seen and profile is not None:
                events.append(("profile_changed", describe_profile(profile)))
            events += self.end_all("limit_reset_profile", "because the patient limits changed",
                                   "The sustained timer restarts.", now, PATIENT)
            self.profile = profile
        self.profile_seen = True
        reading = status["last_reading"]
        bme_at = reading["received_at"] if reading else None
        good = status["input_status"] == "fresh" and bme_at is not None and now - bme_at <= self.gap_s
        samples = []
        bme_new = bme_at is not None and bme_at != self.last_bme
        if bme_new:
            samples.extend((field, wall - (now - bme_at), reading[field]) for field in STORED_READING_FIELDS)
        if not good or (bme_new and self.last_bme is not None and bme_at - self.last_bme > self.gap_s):
            self.gas_clear_count = 0  # an outage or restart: earlier normal readings do not count
        if bme_new:
            if gas_stuck(reading["gas_ohms"]):
                self.gas_stuck_count += 1
                self.gas_clear_count = 0
                if self.gas_stuck_count >= GAS_FAULT_READINGS:
                    self.gas_fault = True
            else:
                self.gas_stuck_count = 0
                if self.gas_fault:
                    self.gas_clear_count += 1
                    if self.gas_clear_count >= GAS_FAULT_CLEAR_READINGS:
                        self.gas_fault, self.gas_clear_count = False, 0
        aq_state = air_quality_state(status["bsec_iaq"], status["bsec_iaq_accuracy"], good,
                                     self.gas_fault)
        iaq = status["bsec_iaq"] if aq_state == "current" else None

        if not profile:
            for metric in PATIENT:
                self.breaches.pop(metric, None)
        if not good:
            events += self.end_all("limit_reset_reading", "because readings are not current",
                                   "Limit monitoring is paused.", now, BME_CHECKED, keep_alerts=True)
        elif occupancy != "occupied":
            events += self.end_all("limit_reset_occupancy", occupancy_pause(occupancy)[2],
                                   "Limit monitoring is paused.", now, BME_CHECKED)
        elif bme_new:
            if self.last_bme is not None and bme_at - self.last_bme > self.gap_s:
                events += self.end_all("limit_reset_reading",
                                       f"because readings were more than {format_duration(self.gap_s)} apart",
                                       "The sustained timer restarts.", bme_at, BME_CHECKED,
                                       keep_alerts=True)
            if profile:
                events += self.check_reading(reading, bme_at)
        self.last_bme = bme_at

        dust_events, dust_block, dust_samples = self.update_dust(status["dust"], now, wall, occupancy)
        events += dust_events
        samples += dust_samples
        dust = status["dust"]

        faults = {key for key, active_flag in {
            "Communication": communication_fault(status),
            "BME680": status["sensor_alert_active"],
            "Dust": dust["alert_active"],
            "Camera": bool(status.get("camera_fault_active")),
            "Gas sensor": self.gas_fault,
            "Patient profile": profile_error is not None,
        }.items() if active_flag}
        events += [("fault", f"{name} alert active.") for name in sorted(faults - self.previous_faults)]
        events += [("fault_ended", f"{name} alert cleared.") for name in sorted(self.previous_faults - faults)]
        self.track_restored(faults, status, wall)
        self.previous_faults = faults
        alerts, pending = self.limit_state(now, wall)
        state, reason, message = self.monitoring_state(profile, profile_error, good, occupancy)
        status["bosch_iaq"] = self.bosch_iaq_block(aq_state, iaq, status["bsec_iaq_accuracy"])
        status["dust_ugm3"] = dust_block
        status["air_quality"] = self.air_quality_block(dust_block)
        status["gas_sensor_fault"] = self.gas_fault
        status.update(updated_at=wall, occupancy=occupancy, demo=self.demo,
                      measurement_current=good, profile_error=profile_error,
                      limit_alerts=alerts, limit_pending=pending,
                      limit_monitoring={"state": state, "reason": reason, "message": message},
                      timing=self.timing)
        if self.alarm is not None:
            events += self.update_alarm(status, now, alarm_reply, transport)
        self.store.publish(status, samples, events, wall)
        self.prune(now, wall)

    def prune(self, now, wall):
        """Delete old readings and events at start-up, then hourly, in bounded batches."""
        if self.next_prune is not None and now < self.next_prune:
            return
        cutoff = wall - self.timing["readings_retention_days"] * 86400
        deleted = self.store.prune_readings(cutoff, self.prune_batch)
        event_cutoff = wall - self.timing["events_retention_days"] * 86400
        deleted_events = self.store.prune_events(event_cutoff, self.prune_batch)
        # A full batch of either kind runs again on the next update.
        full = deleted >= self.prune_batch or deleted_events >= self.prune_batch
        self.next_prune = now if full else now + PRUNE_INTERVAL_S
