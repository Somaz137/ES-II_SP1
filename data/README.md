# Data

`serial_sample.txt` holds 204 serial lines (300 s) of the simulated board. It has no patient data. The values are made up.

Each line is one JSON record, as the real ESP32-S3 board sends it over USB serial:

- `reading`: temperature, humidity, pressure, gas resistance and the Bosch status, about every 3 s.
- `dust`: the dust sensor voltage in mV, every 3 s.
- `bsec_state_request` and `bsec_state`: the board asks for, and later sends, its Bosch calibration state.

The sample shows every episode of the demo once: the temperature goes above 27 C from 18 s to 60 s, the air quality index rises at 120 s, and the dust voltage rises at 220 s.

## How to use it

`monitor.py --demo` makes the same lines with the same code (`src/simulated_input.py`) and feeds them to the monitor. It does not read the file. So the demo is the replay: running `env/bin/python src/monitor.py --demo` gives the monitor exactly these lines. The project has no separate replay command.

To look at the lines, or to make the file again (for example with another length):

```text
env/bin/python src/tools/make_sample_data.py --seconds 300
```

To check a line by hand, give it to the parser:

```text
env/bin/python -c "import sys; sys.path.insert(0, 'src'); from serial_parser import parse_serial_line; print(parse_serial_line(open('data/serial_sample.txt').readlines()[1]))"
```

The test `tests/test_sample_data.py` checks that every line is a known message and that the file matches the generator.
