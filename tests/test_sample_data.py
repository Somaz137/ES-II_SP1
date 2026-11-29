"""The sample serial lines in data/ stay valid and match what src/tools/make_sample_data.py writes."""
from pathlib import Path

from dust import parse_dust
from serial_parser import parse_serial_line
from tools.make_sample_data import sample_lines

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "serial_sample.txt"


def test_every_sample_line_is_a_known_message():
    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    assert lines
    for line in lines:
        # Dust lines belong to dust.py; every other line belongs to serial_parser.py.
        assert parse_dust(line) is not None or parse_serial_line(line).kind != "ignored", line


def test_sample_file_matches_the_generator():
    assert SAMPLE.read_text(encoding="utf-8").splitlines() == [line for _, line in sample_lines(300)]
