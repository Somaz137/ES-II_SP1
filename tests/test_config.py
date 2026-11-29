"""Hardware-free checks for the technical alert configuration."""

from config_helper import EXAMPLE, SHIPPED, section
from pathlib import Path

import pytest

from settings import load_alert_settings, validate_alert_settings


@pytest.mark.parametrize(
    "settings",
    [
        {"communication_timeout_s": 120, "sensor_error_timeout_s": 120},
        {"communication_timeout_s": 30, "sensor_error_timeout_s": 180.5},
        {"communication_timeout_s": 0.25, "sensor_error_timeout_s": 1},
    ],
)
def test_accepts_positive_timeout_values(settings):
    validate_alert_settings(settings)


@pytest.mark.parametrize("settings", [None, [], "settings", 120, True])
def test_rejects_non_mapping_settings(settings):
    with pytest.raises(ValueError, match="mapping"):
        validate_alert_settings(settings)


@pytest.mark.parametrize(
    "missing_key", ["communication_timeout_s", "sensor_error_timeout_s"]
)
def test_requires_each_timeout(missing_key):
    settings = {"communication_timeout_s": 120, "sensor_error_timeout_s": 120}
    del settings[missing_key]

    with pytest.raises(ValueError, match=missing_key):
        validate_alert_settings(settings)


@pytest.mark.parametrize(
    "key", ["communication_timeout_s", "sensor_error_timeout_s"]
)
@pytest.mark.parametrize(
    "value",
    [0, -1, True, False, "120", None, float("inf"), float("-inf"),
     float("nan"), [], {}],
)
def test_rejects_invalid_timeout_values(key, value):
    settings = {"communication_timeout_s": 120, "sensor_error_timeout_s": 120}
    settings[key] = value

    with pytest.raises(ValueError, match=key):
        validate_alert_settings(settings)


def test_loads_independent_values_from_yaml(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        section("alerts", "communication_timeout_s: 45\nsensor_error_timeout_s: 180.5\n"),
        encoding="utf-8",
    )

    assert load_alert_settings(path) == {
        "communication_timeout_s": 45,
        "sensor_error_timeout_s": 180.5,
        "sensor_clear_readings": 3,
    }


def test_existing_settings_remain_unchanged_until_loaded_again(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        section("alerts", "communication_timeout_s: 120\nsensor_error_timeout_s: 120\n"),
        encoding="utf-8",
    )
    initial = load_alert_settings(path)

    path.write_text(
        section("alerts", "communication_timeout_s: 60\nsensor_error_timeout_s: 90\n"),
        encoding="utf-8",
    )

    assert initial == {"communication_timeout_s": 120, "sensor_error_timeout_s": 120,
                       "sensor_clear_readings": 3}
    assert load_alert_settings(path) == {
        "communication_timeout_s": 60,
        "sensor_error_timeout_s": 90,
        "sensor_clear_readings": 3,
    }


@pytest.mark.parametrize(
    "content, message",
    [
        ("", "mapping"),
        ("- 120\n- 120\n", "mapping"),
        ("communication_timeout_s: [\n", "Invalid YAML"),
        ("communication_timeout_s: 120\n", "sensor_error_timeout_s"),
        ("communication_timeout_s: false\nsensor_error_timeout_s: 120\n",
         "communication_timeout_s"),
        ("communication_timeout_s: 120\nsensor_error_timeout_s: .inf\n",
         "sensor_error_timeout_s"),
    ],
)
def test_rejects_invalid_yaml_settings(tmp_path, content, message):
    path = tmp_path / "config.yaml"
    path.write_text(content if message == "Invalid YAML" else section("alerts", content), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_alert_settings(path)


def test_missing_file_reports_its_path(tmp_path):
    path = tmp_path / "missing.yaml"

    with pytest.raises(FileNotFoundError) as error:
        load_alert_settings(path)

    assert Path(error.value.filename) == path



def test_runtime_timers_fit_together():
    from settings import load_runtime_settings

    runtime = load_runtime_settings(SHIPPED)
    assert runtime["reading_gap_limit_s"] == 10
    assert runtime["status_stale_after_s"] == 9
    assert runtime["dashboard_refresh_s"] == 5
    assert runtime["camera_interval_s"] == 5
    assert runtime["status_stale_after_s"] > (runtime["fault_check_interval_s"]
                                             + runtime["serial_poll_interval_s"])
    assert runtime["dashboard_refresh_s"] <= runtime["status_stale_after_s"]


@pytest.mark.parametrize("key, bad, top", [
    ("readings_retention_days", 0, 30), ("readings_retention_days", 31, 30),
    ("events_retention_days", 0, 90), ("events_retention_days", 91, 90)])
def test_retention_days_refused_outside_range(key, bad, top):
    from settings import validate_runtime_settings

    base = {"fault_check_interval_s": 5, "serial_retry_interval_s": 5, "serial_poll_interval_s": 0.05}
    with pytest.raises(ValueError, match=rf"{key}.*1 to {top}"):
        validate_runtime_settings({**base, key: bad})
    validate_runtime_settings({**base, key: top})


def test_system_null_dust_limit_is_refused():
    import copy

    from settings import SYSTEM_DEFAULTS, validate_system_settings

    for key in ("upper_limit", "hold_s"):
        data = copy.deepcopy(SYSTEM_DEFAULTS)
        data["dust"][key] = None
        with pytest.raises(ValueError, match=rf"dust {key}: write a number or no_limit"):
            validate_system_settings(data)


def test_monitor_start_with_old_config_file_prints_fix_not_traceback(tmp_path, monkeypatch, capsys):
    import monitor

    text = SHIPPED.read_text(encoding="utf-8")
    old = tmp_path / "config.yaml"
    old.write_text(text.replace("upper_limit: no_limit", "upper_limit: null"), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["monitor.py", "--port", "/dev/null", "--config", str(old),
                                     "--db", str(tmp_path / "room.sqlite3")])
    with pytest.raises(SystemExit) as stop:
        monitor.main()
    assert stop.value.code == 2
    message = capsys.readouterr().err
    assert "upper_limit: write a number or no_limit" in message and "Traceback" not in message


def test_trends_cache_s_must_be_positive():
    from settings import validate_runtime_settings

    base = {"fault_check_interval_s": 5, "serial_retry_interval_s": 5, "serial_poll_interval_s": 0.05}
    validate_runtime_settings({**base, "trends_cache_s": 60})
    for bad in (0, -1, None, True):
        with pytest.raises(ValueError, match="trends_cache_s"):
            validate_runtime_settings({**base, "trends_cache_s": bad})


def _keys(value):
    """All keys of a nested mapping as dotted paths (lists are leaves)."""
    if not isinstance(value, dict):
        return set()
    return {key for key in value} | {f"{key}.{sub}" for key, item in value.items() for sub in _keys(item)}


def test_example_file_loads_and_has_the_same_keys_as_the_shipped_file():
    import yaml
    from settings import (CONFIG_SECTIONS, load_alert_settings, load_online_settings,
                          load_runtime_settings, load_system_settings)

    for loader in (load_alert_settings, load_runtime_settings, load_online_settings, load_system_settings):
        loader(EXAMPLE)
    shipped, example = (yaml.safe_load(path.read_text(encoding="utf-8")) for path in (SHIPPED, EXAMPLE))
    assert set(shipped) == set(example) == set(CONFIG_SECTIONS)
    for name in CONFIG_SECTIONS:
        assert _keys(shipped[name]) == _keys(example[name]), name
    assert "Safe example with no secrets" in EXAMPLE.read_text(encoding="utf-8").splitlines()[0]


def test_missing_section_names_the_section(tmp_path):
    from settings import load_runtime_settings

    path = tmp_path / "config.yaml"
    path.write_text(section("alerts", "communication_timeout_s: 60\nsensor_error_timeout_s: 60\n"),
                    encoding="utf-8")
    with pytest.raises(ValueError, match="Missing section 'runtime'"):
        load_runtime_settings(path)


def test_unknown_section_names_the_section(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(section("alerts", "communication_timeout_s: 60\nsensor_error_timeout_s: 60\n")
                    + "alert:\n  x: 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown section .*: alert"):
        load_alert_settings(path)
