"""Bosch index parsing, its state and word band, and the system settings file."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gas_readiness import GasReadiness, parse_gas_readiness
from monitoring_state import create_monitoring_state, process_serial_line
from serial_parser import parse_serial_line
from status_output import status_record

ROOT = Path(__file__).resolve().parents[1]
BSEC = {"stabilization_status": 1, "run_in_status": 1, "iaq_accuracy": 3}


def reading(**bsec):
    return json.dumps({"type": "reading", "temp_c": 24, "humidity_pct": 45, "pressure_hpa": 1005,
                       "gas_ohms": 12000, "bsec": bsec})


def test_index_is_kept_with_the_status_fields():
    assert parse_gas_readiness({**BSEC, "iaq": 57.25}) == GasReadiness(1, 1, 3, 57.25)
    assert parse_serial_line(reading(**BSEC, iaq=182)).gas.iaq == 182


def test_record_without_index_still_parses():
    line = (ROOT / "tests" / "fixtures" / "bsec_reading.json").read_text()
    parsed = parse_serial_line(line)
    assert parsed.kind == "valid_reading"
    assert parsed.gas == GasReadiness(1, 0, 2, None)


@pytest.mark.parametrize("bad", [None, True, "57", -0.1, 500.1, float("nan"), float("inf"), [1]])
def test_unusable_index_is_null_and_does_not_reject_the_reading(bad):
    parsed = parse_serial_line(reading(**BSEC, iaq=bad))
    assert parsed.kind == "valid_reading"
    assert parsed.gas == GasReadiness(1, 1, 3, None)


def test_index_needs_valid_status_fields():
    assert parse_gas_readiness({"iaq": 50}) == GasReadiness()


def test_status_record_reports_the_retained_index_and_accuracy():
    state = create_monitoring_state(0, 120, 120)
    state = process_serial_line(state, reading(**{**BSEC, "iaq_accuracy": 1}, iaq=75.5), 1)
    record = status_record(state, 2, SimpleNamespace(connected=True, last_error=None),
                           monotonic_origin=0, utc_origin=0)
    assert record["bsec_iaq"] == 75.5 and record["bsec_iaq_accuracy"] == 1


def test_state_follows_bosch_accuracy_and_reading_freshness():
    from air_quality import IAQ_MIN_ACCURACY, air_quality_state

    assert IAQ_MIN_ACCURACY == 2
    assert air_quality_state(80, 3, True) == "current"
    assert air_quality_state(80, 2, True) == "current"
    assert air_quality_state(80, 1, True) == "calibrating"
    assert air_quality_state(80, 0, True) == "calibrating"
    assert air_quality_state(None, 0, True) == "calibrating"
    assert air_quality_state(None, 3, True) == "unavailable"
    assert air_quality_state(80, None, True) == "unavailable"
    assert air_quality_state(80, 3, False) == "unavailable"


# System settings file.

def test_project_system_file_matches_defaults_and_leaves_limits_off():
    from settings import SYSTEM_DEFAULTS, load_system_settings

    loaded = load_system_settings(ROOT / "src" / "config" / "system.yaml")
    assert loaded == SYSTEM_DEFAULTS
    assert loaded["dust"]["upper_limit"] == "no_limit" and loaded["dust"]["hold_s"] == "no_limit"
    assert loaded["dust"]["sensitivity_mv_per_mg_m3"] == 5000


def test_demo_settings_are_valid_and_set_demonstration_limits():
    from settings import DEMO_SYSTEM_SETTINGS, validate_system_settings

    validate_system_settings(DEMO_SYSTEM_SETTINGS)
    assert DEMO_SYSTEM_SETTINGS["dust"]["upper_limit"] == 100


def changed(path, value):
    from settings import SYSTEM_DEFAULTS

    data = copy.deepcopy(SYSTEM_DEFAULTS)
    target = data
    for key in path[:-1]:
        target = target[key]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


@pytest.mark.parametrize("path, value", [
    (("dust", "upper_limit"), 150),  # a limit without a hold time
    (("dust", "hold_s"), 60),  # a hold time without a limit
    (("dust_index",), KeyError),
    (("air_quality",), {"upper_limit": "no_limit"}),  # the Bosch entry is gone
    (("dust", "sensitivity_mv_per_mg_m3"), 0),
    (("dust", "sensitivity_mv_per_mg_m3"), True),
    (("dust", "baseline_min_s"), 90000),  # longer than the window
    (("dust", "baseline_gap_s"), 0),
    (("dust", "baseline_gap_s"), True),
    (("dust", "baseline_gap_s"), 90000),  # longer than the window
    (("dust", "baseline_window_s"), 8 * 86400),  # beyond the 7-day bound
    (("dust_index", "breakpoints"), []),
    (("dust_index", "breakpoints"), [{"c_low": 0, "c_high": 9, "i_low": 0, "i_high": 50, "word": "a"}]),  # one row
    (("dust_index", "breakpoints"), [  # rows out of order
        {"c_low": 10, "c_high": 20, "i_low": 51, "i_high": 100, "word": "b"},
        {"c_low": 0, "c_high": 9, "i_low": 0, "i_high": 50, "word": "a"}]),
    (("dust_index", "breakpoints"), [  # empty word
        {"c_low": 0, "c_high": 9, "i_low": 0, "i_high": 50, "word": ""},
        {"c_low": 10, "c_high": 20, "i_low": 51, "i_high": 100, "word": "b"}]),
    (("dust_index", "breakpoints"), [  # low not below high
        {"c_low": 9, "c_high": 9, "i_low": 0, "i_high": 50, "word": "a"},
        {"c_low": 10, "c_high": 20, "i_low": 51, "i_high": 100, "word": "b"}]),
    (("dust", "unknown_key"), 1),
])
def test_invalid_system_settings_are_rejected(path, value):
    from settings import validate_system_settings

    with pytest.raises(ValueError):
        validate_system_settings(changed(path, value))


@pytest.mark.parametrize("limit, hold", [(0, 60), (-1, 60), (150, 0), (float("inf"), 60), ("150", 60)])
def test_invalid_dust_limit_pairs_are_rejected(limit, hold):
    from settings import validate_system_settings

    data = changed(("dust", "upper_limit"), limit)
    data["dust"]["hold_s"] = hold
    with pytest.raises(ValueError):
        validate_system_settings(data)


def test_a_complete_limit_pair_is_accepted(tmp_path):
    from settings import load_system_settings

    text = (ROOT / "src" / "config" / "system.yaml").read_text(encoding="utf-8")
    text = text.replace("upper_limit: no_limit", "upper_limit: 150", 1).replace("hold_s: no_limit", "hold_s: 1800", 1)
    path = tmp_path / "system.yaml"
    path.write_text(text, encoding="utf-8")
    loaded = load_system_settings(path)
    assert loaded["dust"]["upper_limit"] == 150 and loaded["dust"]["hold_s"] == 1800


def test_invalid_yaml_is_a_value_error(tmp_path):
    from settings import load_system_settings

    path = tmp_path / "system.yaml"
    path.write_text("air_quality: [\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_system_settings(path)


def test_gas_fault_window_helper():
    from air_quality import GAS_FAULT_OHMS, GAS_FAULT_READINGS, gas_stuck
    assert GAS_FAULT_READINGS == 3
    assert gas_stuck(GAS_FAULT_OHMS) and gas_stuck(GAS_FAULT_OHMS + 1) and gas_stuck(GAS_FAULT_OHMS - 2)
    assert not gas_stuck(GAS_FAULT_OHMS + 3) and not gas_stuck(None) and not gas_stuck(12000)


def test_a_gas_fault_makes_the_state_unavailable():
    from air_quality import air_quality_state
    assert air_quality_state(80, 3, True, gas_fault=True) == "unavailable"
    assert air_quality_state(80, 3, True, gas_fault=False) == "current"


def test_baseline_gap_default_is_60_seconds_and_loads_from_the_shipped_file():
    from settings import SYSTEM_DEFAULTS, load_system_settings

    assert SYSTEM_DEFAULTS["dust"]["baseline_gap_s"] == 60
    assert load_system_settings(ROOT / "src" / "config" / "system.yaml")["dust"]["baseline_gap_s"] == 60


def test_system_yaml_without_air_quality_entry_loads():
    from settings import load_system_settings

    loaded = load_system_settings(ROOT / "src" / "config" / "system.yaml")
    assert set(loaded) == {"max_rooms", "new_room_hold_s", "dust", "dust_index", "limit_clear"}
    assert "levels" not in loaded["dust"]


# The EPA table and equation: see the comment above dust_index in src/config/system.yaml.

EPA_ROWS = [(0.0, 9.0, 0, 50, "Good"), (9.1, 35.4, 51, 100, "Moderate"),
            (35.5, 55.4, 101, 150, "Unhealthy for Sensitive Groups"), (55.5, 125.4, 151, 200, "Unhealthy"),
            (125.5, 225.4, 201, 300, "Very unhealthy"), (225.5, 325.4, 301, 500, "Hazardous")]


def table():
    from settings import load_system_settings

    return load_system_settings(ROOT / "src" / "config" / "system.yaml")["dust_index"]["breakpoints"]


def test_dust_index_matches_epa_rows():
    from air_quality import dust_index, index_word

    breakpoints = table()
    assert [(r["c_low"], r["c_high"], r["i_low"], r["i_high"], r["word"]) for r in breakpoints] == EPA_ROWS
    for c_low, c_high, i_low, i_high, word in EPA_ROWS:
        assert dust_index(c_low, breakpoints) == i_low
        assert dust_index(c_high, breakpoints) == i_high
        assert index_word(i_low, breakpoints) == word and index_word(i_high, breakpoints) == word
    # Midpoint by the EPA equation: (100 - 51) / (35.4 - 9.1) * (22.2 - 9.1) + 51 = 75.40 -> 75
    assert dust_index(22.2, breakpoints) == 75


def test_dust_index_truncates_like_epa():
    from air_quality import dust_index

    breakpoints = table()
    # 35.49 is cut to 35.4 (index 100), not rounded to 35.5 (index 101).
    assert dust_index(35.49, breakpoints) == 100 and dust_index(35.5, breakpoints) == 101
    assert dust_index(9.09, breakpoints) == 50 and dust_index(9.1, breakpoints) == 51
    assert dust_index(0.04, breakpoints) == 0
    assert dust_index(-3, breakpoints) == 0  # the estimate never goes below 0; guard anyway


def test_dust_index_above_325_4_continues_top_slope():
    from air_quality import dust_index

    breakpoints = table()
    # The same slope as 301 to 500 (199 / 99.9 per µg/m³) goes on above the table.
    assert dust_index(425.3, breakpoints) == 699
    assert dust_index(325.4, breakpoints) == 500 and dust_index(325.5, breakpoints) == 500
    assert dust_index(600, breakpoints) > 1000


def test_dust_index_none_without_estimate():
    from air_quality import dust_index, index_word

    breakpoints = table()
    for value in (None, float("nan"), float("inf"), True, "5"):
        assert dust_index(value, breakpoints) is None
    assert dust_index(5, []) is None and index_word(None, breakpoints) is None


def test_index_words_above_the_table_use_the_top_word():
    from air_quality import index_word

    assert index_word(650, table()) == "Hazardous"


def test_index_buckets_are_worked_out_from_the_dust_buckets():
    from air_quality import index_buckets

    buckets = [{"at": 60, "avg": 22.2, "min": 9.1, "max": 35.4}]
    assert index_buckets(buckets, table()) == [{"at": 60, "avg": 75, "min": 51, "max": 100}]
