# Room Environment Safety Control

A monitor for the air and the occupancy of hospital-style rooms. One ESP32-S3 board in each room sends readings to one central computer. The computer shows them on a dashboard and raises alerts.

This is a teaching prototype. It is not a medical device.

## What it does

Some patients must not stay in a room that is too hot, too humid or too dusty. A caregiver cannot watch a screen all the time.
Each room has one ESP32-S3 board with a BME680 sensor (temperature, humidity, pressure, gas) and a Sharp dust sensor. The board sends one reading about every 3 s over USB serial.
The central computer (a laptop now, an NVIDIA Jetson Orin Nano as the target) runs one monitor program. It checks the readings against limits that a nurse sets, and it checks a camera to see if a person is in the room. It stores the data in SQLite and shows it on a local web dashboard.
When a limit is broken for long enough, the dashboard shows an alert, and the board sounds a local buzzer and LED. The system covers up to 3 rooms: room 1 is real, rooms 2 and 3 are simulated.

```text
BME680 + Sharp dust sensor -> ESP32-S3 board -> USB serial -> monitor.py -> SQLite -> dashboard.py (Flask)
                                                                  ^
                                          camera (person yes or no) + limits set by a nurse
```

The [report](report/report.md) has the architecture figure and the full explanation.

## Hardware needed

The demo and the tests need no hardware. Run them first.

For the real system, for each real room:

- one ESP32-S3 board (N16R8-type module, USB through a CH343 bridge)
- one BME680 sensor module (I2C: SDA on GPIO9, SCL on GPIO8, 3.3 V)
- one Sharp GP2Y1010AU0F dust sensor (analog out on GPIO5 through a 2:1 divider, LED drive on GPIO4)
- one red LED with a 220 ohm resistor on GPIO10, and one HW-508 buzzer module on GPIO13
- one USB camera or a laptop webcam
- one computer with Ubuntu 22.04 (the laptop, or a Jetson with JetPack 6)

The wiring and the pin table are in the [system reference](report/reference_files/SYSTEM_REFERENCE.md#hardware-and-status-25-and-28-november-2026).

## Software and setup

- OS: Ubuntu 22.04. Python: 3.10.12.
- Python packages are pinned in `requirements.txt` (numpy, opencv-python, pyserial, Flask, PyYAML, pytest).
- A Chrome or Firefox browser for the dashboard.

```text
git clone https://github.com/Somaz137/ES-II_SP1.git
cd ES-II_SP1
python3 -m venv env
env/bin/python -m pip install -r requirements.txt
env/bin/python src/tools/check_setup.py
```

`check_setup.py` prints the platform, the Python version and the package versions. It does not need a board or a camera.
The camera person model is needed only for a real camera. Download it once with `env/bin/python src/tools/get_person_model.py`. The demo does not need it.

## How to run

Run the monitor and the dashboard in two terminals. Use `env/bin/python` in the project folder.

1. Add the rooms. Room 1 is real (use the names from `ls /dev/serial/by-id/` and `ls /dev/v4l/by-id/`). Rooms 2 and 3 are simulated.

   ```text
   env/bin/python src/monitor.py --add-room "Room 1" --board /dev/serial/by-id/usb-Espressif_ESP32-S3-... --camera /dev/v4l/by-id/usb-...-video-index0
   env/bin/python src/monitor.py --add-room "Room 2" --board simulated
   env/bin/python src/monitor.py --add-room "Room 3" --board simulated
   ```

2. Start the monitor in terminal 1: `env/bin/python src/monitor.py`
3. Start the dashboard in terminal 2: `env/bin/python src/dashboard.py`
4. Open http://127.0.0.1:5000. Set the patient limits on the "Patient limits" page of each room. The project gives no limits.

You can also add and remove rooms on the Rooms page of the dashboard.
To start at boot with systemd, see the [system reference](report/reference_files/SYSTEM_REFERENCE.md#start-at-boot-and-restart-after-a-fault-systemd). To get online access (view-only, with sign-in), see [Online access](report/reference_files/SYSTEM_REFERENCE.md#online-access-opt-in-sign-in-needed).

## How to run the demo (synthetic, no hardware)

```text
env/bin/python src/monitor.py --demo
env/bin/python src/dashboard.py --demo
```

Run each command in its own terminal. Then open http://127.0.0.1:5000.

What you see:

- The All rooms page has three cards for three simulated rooms. Every room page says "SIMULATED".
- About 18 s after the start, the temperature goes above the example limit (27 C). At about 27 s the alert shows, and "Silence alarm" works. At about 60 s the value is back in range. This repeats every 90 s.
- The demo has its own files (`src/rooms-demo.sqlite3` and `src/room-demo-<id>.*`). Git ignores them. Delete them to start fresh.
- To see the "not watched" cover, stop the monitor and wait 60 s.

The serial lines of the simulated board are in `data/serial_sample.txt`. See [data/README.md](data/README.md). Screenshots of the demo are in [demo/](demo/).

## How to run the tests

```text
env/bin/python -m pytest -q
```

The tests need no hardware. Expect a line like `1187 passed` (the number grows with the project). A saved run is in `tests/test_output.txt`.
The five firmware host tests need `g++`:

```text
for t in bsec_serial_format alarm_command sharp_dust_limits host_command bus_recovery; do g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_$t.cpp -o /tmp/test_$t && /tmp/test_$t || break; done
```

## Configuration

Every tunable value is in `src/config/`. See [src/config/README.md](src/config/README.md). The files hold no secrets. Technical settings load once at monitor start.

| Value | File | Default | What it does |
|---|---|---|---|
| `max_rooms` | `system.yaml` | 3 | The most rooms one monitor runs. |
| `dust.upper_limit`, `dust.hold_s` | `system.yaml` | `no_limit` | The dust system limit. Off as shipped. |
| `limit_clear` | `system.yaml` | 0.3 C, 2 %, 6 s | How far inside the limit a value must be, and for how long, to end a limit alert. |
| `dust_index.breakpoints` | `system.yaml` | EPA table | The table for the air quality index and its words. |
| `communication_timeout_s`, `sensor_error_timeout_s` | `alerts.yaml` | 120 s | How long without contact or without a good sensor before a fault alert. |
| `reading_gap_limit_s` | `runtime.yaml` | 10 s | A reading older than this is not current. |
| `fault_check_interval_s` | `runtime.yaml` | 5 s | How often the monitor checks timers and resends the alarm level. |
| `camera_interval_s`, `person_confidence` | `runtime.yaml` | 5 s, 0.5 | How often the camera is checked, and the lowest person score that counts. |
| `occupancy_confirm_s`, `occupancy_hold_s` | `runtime.yaml` | 120 s, 900 s | When a room counts as occupied, and how long it stays so. |
| `readings_retention_days`, `events_retention_days` | `runtime.yaml` | 30, 90 | How long data is kept. |
| `not_watched_after_s` | `runtime.yaml` | 60 s | When the dashboard shows the red "not watched" cover. |

The patient limits (temperature and humidity) are not in these files. A nurse sets them on the dashboard for each room.

## Limitations and safety

- This is a teaching prototype. It is not a medical device. It must not be used to care for a real patient.
- The project supplies no patient limits. The example limits in the demo are made up.
- The camera only says yes or no for "a person is in view". The monitor keeps no camera frame. It stores no image, face or name.
- The BME680 gas element of the test board is faulty, so the Bosch air quality index is not used. The air quality index on the dashboard is computed from the dust sensor reading with the US EPA PM2.5 table. The Sharp sensor is not a true PM2.5 sensor, so treat the value as a rough estimate.
- A patient fully under a blanket is not detected by the camera. A caregiver sets "Occupied" by hand.
- Open hardware steps (29 November 2026): the firmware with the alarm LED (GPIO10), the I2C bus reset and the thin-firmware changes is compiled and host-tested. It is not yet flashed or bench-tested. The systemd install is not yet done on the laptop. The first admin user is not yet created.
- The full list is in the [report](report/report.md#8-limitations-and-ethics).

## Credits

- Group members: TODO (group)
- Group number and case study number: TODO (group)
- Course: NVIDIA Edge Computing Bootcamp, Intelligent Healthcare case studies.
- Sources: Bosch BSEC2 and BME68x libraries, Sharp GP2Y1010AU0F datasheet, OpenCV zoo YOLOX person model (Apache 2.0), US EPA Air Quality Index technical document. See the references in the [report](report/report.md#references).

## More documents

| Path | What it has |
|---|---|
| [report/report.md](report/report.md) | The written report, with the decisions and the remaining work in its appendices. |
| [report/reference_files/SYSTEM_REFERENCE.md](report/reference_files/SYSTEM_REFERENCE.md) | The full technical description: every file, every rule, the hardware results. |
| [report/reference_files/PYTHON_FILE_GUIDE.md](report/reference_files/PYTHON_FILE_GUIDE.md) | What each Python file and test does. |
| [src/firmware/README.md](src/firmware/README.md) | The board sketch, the build commands and the hardware checklist. |
| `report/reference_files/LINUX_VERIFICATION_*.md` | The dated bench and software verification records. |
| [demo/](demo/), [data/](data/), [presentation/](presentation/) | Screenshots, sample data and the slide outline. |
