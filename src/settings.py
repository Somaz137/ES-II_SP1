"""Load and validate alert timeouts and host timing settings at startup."""

import math
from pathlib import Path
from typing import Any

from room_store import NO_LIMIT


CONFIG_FILE = Path(__file__).resolve().parent / "config.yaml"
CONFIG_SECTIONS = ("system", "runtime", "alerts")


def read_section(path: str | Path, name: str) -> object:
    """The part of the one settings file (config.yaml) under one top-level section name.

    The file has exactly the sections system, runtime and alerts. A missing or an unknown
    section stops the start with a message that names it. Missing or unreadable files keep
    their native filesystem exceptions.
    """
    import yaml

    config_path = Path(path)
    with config_path.open(encoding="utf-8") as source:
        try:
            data = yaml.safe_load(source)
        except yaml.YAMLError as error:
            raise ValueError(f"Invalid YAML in {config_path}.") from error
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} must have the sections: {', '.join(CONFIG_SECTIONS)}.")
    unknown = sorted(str(key) for key in data if key not in CONFIG_SECTIONS)
    if unknown:
        raise ValueError(f"Unknown section in {config_path}: {', '.join(unknown)}. "
                         f"The sections are: {', '.join(CONFIG_SECTIONS)}.")
    if name not in data:
        raise ValueError(f"Missing section '{name}' in {config_path}.")
    return data[name]


TIMEOUT_KEYS = ("communication_timeout_s", "sensor_error_timeout_s")
# Good readings in a row that end a sensor alert. Optional in the file so an older file loads.
ALERT_DEFAULTS = {"sensor_clear_readings": 3}


def validate_alert_settings(data: object) -> None:
    """Require a mapping containing both finite, positive numeric timeouts.

    Booleans and numeric strings are rejected. Additional keys are left
    untouched so this function only validates the settings it owns.
    """
    if not isinstance(data, dict):
        raise ValueError("Alert settings must be a YAML mapping.")

    for key in TIMEOUT_KEYS:
        if key not in data:
            raise ValueError(f"Missing required alert setting: {key}.")

        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a finite positive number of seconds.")

        # Python integers are finite; only floats can contain NaN or infinity.
        if value <= 0 or (isinstance(value, float) and not math.isfinite(value)):
            raise ValueError(f"{key} must be a finite positive number of seconds.")
    clear = data.get("sensor_clear_readings", ALERT_DEFAULTS["sensor_clear_readings"])
    if isinstance(clear, bool) or not isinstance(clear, int) or clear < 1:
        raise ValueError("sensor_clear_readings must be a whole number of 1 or more.")


def load_alert_settings(path: str | Path) -> dict[str, Any]:
    """Read the alerts section of config.yaml, validate its timeouts, and return the settings.

    The application should call this once during startup and retain the
    result. This function does not watch the file or reload settings.
    Missing or unreadable files retain their native filesystem exceptions.
    """
    settings = read_section(path, "alerts")
    validate_alert_settings(settings)
    return {**ALERT_DEFAULTS, **settings}


# Optional host timing keys. Defined once; the demo and the dashboard use these values too.
RUNTIME_DEFAULTS = {
    "reading_gap_limit_s": 10,
    "status_stale_after_s": 9,
    "dashboard_refresh_s": 5,
    "trends_cache_s": 60,
    "camera_interval_s": 5,
    "readings_retention_days": 30,
    "events_retention_days": 90,
    "alarm_confirm_timeout_s": 2,
    "occupancy_confirm_s": 120,
    "occupancy_confirm_fraction": 0.75,
    "occupancy_hold_s": 900,
    "not_occupied_override_s": 900,
    "occupied_reminder_s": 28800,
    "camera_fault_after_s": 120,
    "camera_clear_checks": 3,
    "person_confidence": 0.5,
    "monitor_error_report_s": 600,
    "not_watched_after_s": 60,
    "camera_preview_s": 60,
    # Board rules that the host decides (CR-5.c). Dust: good samples needed in one 3 s window, and
    # the 2:1 divider ratio of the board wiring. BSEC state: ask the board to send it (IAQ accuracy
    # 3) every 6 h, and wait 60 s before asking again. I2C: restart the board's bus after 10 s
    # without a good reading, then at most every 30 s.
    "dust_min_samples": 100,
    "dust_divider_ratio": 2,
    "bsec_state_save_s": 21600,
    "bsec_state_retry_s": 60,
    "bus_restart_after_s": 10,
    "bus_restart_interval_s": 30,
}
# Keys that were renamed: the loader refuses the old name and says what the new name is.
RENAMED_RUNTIME_KEYS = {"occupancy_override_s": "not_occupied_override_s"}


# Longest time each kind of row is kept (days); the dashboard offers a 30-day trend, no more.
RETENTION_MAX_DAYS = {"readings_retention_days": 30, "events_retention_days": 90}


def load_runtime_settings(path: str | Path) -> dict:
    """These host settings do not configure the ESP32 sampling interval.

    Optional keys absent from the file take their RUNTIME_DEFAULTS value.
    """
    data = read_section(path, "runtime")
    validate_runtime_settings(data)
    return {**RUNTIME_DEFAULTS, **data}


# Optional online-access keys (dashboard.py --online). The local dashboard does not need them.
ONLINE_DEFAULTS = {
    "online_port": 5001,
    "cloudflared_path": "cloudflared",
    "online_session_hours": 8,
    "cloudflared_tunnel": None,
    "online_public_url": None,
    "online_retry_waits_s": [5, 10, 20, 40, 60],
    "cloudflared_log": "logs/cloudflared.log",
}
RETRY_WAITS_MAX = 20
RETRY_WAIT_MAX_S = 3600
LOCAL_DASHBOARD_PORT = 5000


def load_online_settings(path: str | Path) -> dict:
    """The online-access keys of the runtime section, with defaults for absent keys."""
    data = read_section(path, "runtime")
    validate_runtime_settings(data)
    return {key: data.get(key, default) for key, default in ONLINE_DEFAULTS.items()}


def validate_online_settings(data: dict) -> None:
    merged = {**ONLINE_DEFAULTS, **{key: data[key] for key in ONLINE_DEFAULTS if key in data}}
    port = merged["online_port"]
    if (isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535
            or port == LOCAL_DASHBOARD_PORT):
        raise ValueError("online_port must be a whole number from 1024 to 65535, not 5000.")
    binary = merged["cloudflared_path"]
    if not isinstance(binary, str) or not binary.strip():
        raise ValueError("cloudflared_path must be the cloudflared program name or path.")
    _positive("online_session_hours", merged["online_session_hours"])
    name, url = merged["cloudflared_tunnel"], merged["online_public_url"]
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ValueError("cloudflared_tunnel must be null or a named tunnel.")
    if url is not None and (not isinstance(url, str) or not url.startswith("https://")):
        raise ValueError("online_public_url must be null or an https:// address.")
    if name is not None and url is None:
        raise ValueError("A named cloudflared_tunnel needs online_public_url.")
    waits = merged["online_retry_waits_s"]
    message = (f"online_retry_waits_s must be a list of at most {RETRY_WAITS_MAX} waits, each more than 0 "
               f"and at most {RETRY_WAIT_MAX_S} seconds.")
    if not isinstance(waits, list) or len(waits) > RETRY_WAITS_MAX:
        raise ValueError(message)
    for wait in waits:
        try:
            _positive("online_retry_waits_s", wait)
        except ValueError:
            raise ValueError(message) from None
        if wait > RETRY_WAIT_MAX_S:
            raise ValueError(message)
    log = merged["cloudflared_log"]
    if not isinstance(log, str) or not log.strip():
        raise ValueError("cloudflared_log must be a file path (relative paths start at the project folder).")


def _positive(key, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be finite and positive.")
    try:
        valid = math.isfinite(value) and value > 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{key} must be finite and positive.")


def validate_runtime_settings(data: object) -> None:
    """Require finite positive durations, with a responsive poll interval."""
    keys = ("fault_check_interval_s", "serial_retry_interval_s", "serial_poll_interval_s")
    if not isinstance(data, dict):
        raise ValueError("Runtime settings must be a mapping.")
    for key in keys:
        _positive(key, data.get(key))
    for old, new in RENAMED_RUNTIME_KEYS.items():
        if old in data:
            raise ValueError(f"{old} was renamed to {new}. Rename the key in the runtime settings file.")
    for key in RUNTIME_DEFAULTS:
        if key in data and key not in RETENTION_MAX_DAYS:
            _positive(key, data[key])
    clear = data.get("camera_clear_checks", RUNTIME_DEFAULTS["camera_clear_checks"])
    if isinstance(clear, bool) or not isinstance(clear, int):
        raise ValueError("camera_clear_checks must be a whole number of 1 or more.")
    if data["serial_poll_interval_s"] > min(
        data["fault_check_interval_s"], data["serial_retry_interval_s"]
    ):
        raise ValueError("Serial polling must not exceed fault/retry intervals.")
    merged = {**RUNTIME_DEFAULTS, **data}
    # An idle monitor publishes once per fault check, up to one poll interval late.
    if merged["status_stale_after_s"] <= (merged["fault_check_interval_s"]
                                          + merged["serial_poll_interval_s"]):
        raise ValueError("status_stale_after_s must exceed fault_check_interval_s plus "
                         "serial_poll_interval_s; an idle monitor publishes once per fault check.")
    if merged["dashboard_refresh_s"] > merged["status_stale_after_s"]:
        raise ValueError("dashboard_refresh_s must not exceed status_stale_after_s.")
    if merged["alarm_confirm_timeout_s"] <= data["serial_poll_interval_s"]:
        raise ValueError("alarm_confirm_timeout_s must exceed serial_poll_interval_s; "
                         "the board's reply is read at a later poll.")
    for key, top in RETENTION_MAX_DAYS.items():
        value = merged[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= top:
            raise ValueError(f"{key} must be a number from 1 to {top} days.")
    if merged["occupancy_confirm_s"] < merged["camera_interval_s"]:
        raise ValueError("occupancy_confirm_s must not be shorter than camera_interval_s.")
    if not 0 < merged["occupancy_confirm_fraction"] <= 1:
        raise ValueError("occupancy_confirm_fraction must be more than 0 and at most 1.")
    if not 0 < merged["person_confidence"] < 1:
        raise ValueError("person_confidence must be more than 0 and less than 1.")
    validate_online_settings(data)


# System setup for dust and the air quality index. Equal to the system section of src/config.yaml; a test keeps them equal.
# The index table is the US EPA PM2.5 table (see the comment in config.yaml for the source).
SYSTEM_DEFAULTS = {
    # The most rooms one monitor runs, and the hold time (s) of a new room's empty profile.
    "max_rooms": 3,
    "new_room_hold_s": 60,
    "dust": {
        "upper_limit": NO_LIMIT, "hold_s": NO_LIMIT, "sensitivity_mv_per_mg_m3": 5000,
        "baseline_window_s": 86400, "baseline_min_s": 300, "baseline_gap_s": 60, "baseline_keep_s": 1800,
        "disconnected_below_mv": 100,
    },
    # A limit alert ends only when the value is this far inside the limit (dust_pct is a percent of
    # the limit) and stays there for clear_s, from the first to the latest reading inside.
    "limit_clear": {"margin": {"temp_c": 0.3, "humidity_pct": 2.0, "dust_pct": 10}, "clear_s": 6},
    "dust_index": {
        "breakpoints": [
            {"c_low": 0.0, "c_high": 9.0, "i_low": 0, "i_high": 50, "word": "Good"},
            {"c_low": 9.1, "c_high": 35.4, "i_low": 51, "i_high": 100, "word": "Moderate"},
            {"c_low": 35.5, "c_high": 55.4, "i_low": 101, "i_high": 150,
             "word": "Unhealthy for Sensitive Groups"},
            {"c_low": 55.5, "c_high": 125.4, "i_low": 151, "i_high": 200, "word": "Unhealthy"},
            {"c_low": 125.5, "c_high": 225.4, "i_low": 201, "i_high": 300, "word": "Very unhealthy"},
            {"c_low": 225.5, "c_high": 325.4, "i_low": 301, "i_high": 500, "word": "Hazardous"},
        ],
    },
}

# Demonstration values for `monitor.py --demo` only. They are not recommendations: a short
# hold time so the simulator shows a dust alert within minutes.
DEMO_SYSTEM_SETTINGS = {
    "max_rooms": SYSTEM_DEFAULTS["max_rooms"],
    "new_room_hold_s": SYSTEM_DEFAULTS["new_room_hold_s"],
    "dust": {**SYSTEM_DEFAULTS["dust"], "upper_limit": 100, "hold_s": 30,
             "baseline_window_s": 3600, "baseline_min_s": 30},
    "limit_clear": SYSTEM_DEFAULTS["limit_clear"],
    "dust_index": SYSTEM_DEFAULTS["dust_index"],
}

BASELINE_WINDOW_MAX_S = 7 * 86400
_SYSTEM_KEYS = {"dust": {"upper_limit", "hold_s", "sensitivity_mv_per_mg_m3",
                         "baseline_window_s", "baseline_min_s", "baseline_gap_s",
                         "baseline_keep_s", "disconnected_below_mv"},
                "dust_index": {"breakpoints"},
                "limit_clear": {"margin", "clear_s"}}
_ROOM_KEYS = {"max_rooms", "new_room_hold_s"}
_MARGIN_KEYS = {"temp_c", "humidity_pct", "dust_pct"}
_BREAKPOINT_KEYS = {"c_low", "c_high", "i_low", "i_high", "word"}


def _breakpoints(entries):
    """Rows in rising order, each a concentration range and an index range with its word."""
    if not isinstance(entries, list) or len(entries) < 2:
        raise ValueError("dust_index breakpoints needs at least two rows.")
    previous = None
    for row in entries:
        if not isinstance(row, dict) or set(row) != _BREAKPOINT_KEYS:
            raise ValueError("dust_index breakpoints: each row has c_low, c_high, i_low, i_high and word.")
        for key in ("c_low", "c_high", "i_low", "i_high"):
            value = row[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                    or value < 0:
                raise ValueError(f"dust_index breakpoints: {key} must be a number of 0 or more.")
        word = row["word"]
        if not isinstance(word, str) or not word.strip() or len(word) > 40:
            raise ValueError("dust_index breakpoints: each word is non-empty text of at most 40 characters.")
        if row["c_low"] >= row["c_high"] or row["i_low"] >= row["i_high"]:
            raise ValueError("dust_index breakpoints: each low value must be less than its high value.")
        if previous is not None and (row["c_low"] <= previous["c_high"] or row["i_low"] <= previous["i_high"]):
            raise ValueError("dust_index breakpoints: the rows must rise without overlap.")
        previous = row


def validate_system_settings(data: object) -> None:
    """Dust limit and hold both no_limit, or a limit with a hold time; the index table in order."""
    if not isinstance(data, dict) or set(data) != set(_SYSTEM_KEYS) | _ROOM_KEYS:
        raise ValueError("System settings need exactly max_rooms, new_room_hold_s, dust, dust_index "
                         "and limit_clear.")
    for key in _ROOM_KEYS:
        value = data[key]
        if type(value) is not int or value < 1:
            raise ValueError(f"{key}: write a whole number of 1 or more.")
    for name, keys in _SYSTEM_KEYS.items():
        section = data[name]
        if not isinstance(section, dict) or set(section) != keys:
            raise ValueError(f"{name} needs exactly: {', '.join(sorted(keys))}.")
    dust = data["dust"]
    limit, hold = dust["upper_limit"], dust["hold_s"]
    for key, value in (("upper_limit", limit), ("hold_s", hold)):
        if value is None:
            raise ValueError(f"dust {key}: write a number or {NO_LIMIT}.")
    if (limit == NO_LIMIT) != (hold == NO_LIMIT):
        raise ValueError(f"dust: set upper_limit and hold_s together, or write {NO_LIMIT} for both.")
    if limit != NO_LIMIT:
        _positive("dust upper_limit", limit)
        _positive("dust hold_s", hold)
    _breakpoints(data["dust_index"]["breakpoints"])
    clear = data["limit_clear"]
    _positive("limit_clear clear_s", clear["clear_s"])
    margin = clear["margin"]
    if not isinstance(margin, dict) or set(margin) != _MARGIN_KEYS:
        raise ValueError(f"limit_clear margin needs exactly: {', '.join(sorted(_MARGIN_KEYS))}.")
    for key, value in margin.items():
        _positive(f"limit_clear margin {key}", value)
    if margin["dust_pct"] >= 100:
        raise ValueError("limit_clear margin dust_pct must be less than 100.")
    for key in ("sensitivity_mv_per_mg_m3", "baseline_window_s", "baseline_min_s",
                "baseline_gap_s", "baseline_keep_s", "disconnected_below_mv"):
        _positive(f"dust {key}", dust[key])
    if dust["disconnected_below_mv"] > 5500:
        raise ValueError("dust disconnected_below_mv must not exceed 5500 mV.")
    if dust["baseline_window_s"] > BASELINE_WINDOW_MAX_S:
        raise ValueError("dust baseline_window_s must not exceed 7 days.")
    if dust["baseline_min_s"] > dust["baseline_window_s"]:
        raise ValueError("dust baseline_min_s must not exceed baseline_window_s.")
    if dust["baseline_gap_s"] > dust["baseline_window_s"]:
        raise ValueError("dust baseline_gap_s must not exceed baseline_window_s.")
    if not dust["baseline_gap_s"] <= dust["baseline_keep_s"] <= dust["baseline_window_s"]:
        raise ValueError("dust baseline_keep_s must be from baseline_gap_s to baseline_window_s.")


def load_system_settings(path: str | Path) -> dict:
    data = read_section(path, "system")
    validate_system_settings(data)
    return data
