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

- **OS:** Ubuntu 22.04 (or NVIDIA Jetson with JetPack 6).
- **Python:** 3.10.12.
- **Dependencies:** Pinned in `requirements.txt` (`numpy`, `opencv-python`, `pyserial`, `Flask`, `PyYAML`, `pytest`).
- **Browser:** Chrome or Firefox for viewing the dashboard.

Run each step one at a time in your Ubuntu terminal:

1. **Unzip the submission package and enter the folder** (or `git clone https://github.com/Somaz137/ES-II_SP1.git && cd ES-II_SP1` if using Git):

   ```bash
   unzip Group08_RoomEnvironmentSafetyControl.zip && cd Group08_RoomEnvironmentSafetyControl
   ```

2. **Ensure Python virtual environment support is installed** (needed on fresh Ubuntu installations):

   ```bash
   sudo apt update && sudo apt install -y python3-venv
   ```

3. **Create an isolated virtual environment inside the project folder:**

   ```bash
   python3 -m venv env
   ```

   *Expected result:* A new `env/` folder appears with no error messages.

4. **Install all pinned Python packages:**

   ```bash
   env/bin/python -m pip install -r requirements.txt
   ```

   *Expected result:* Packages install cleanly (`Successfully installed ...`).

5. **Verify the environment setup** (prints OS, Python, and package versions; no hardware needed):

   ```bash
   env/bin/python src/tools/check_setup.py
   ```

6. *(Optional — only needed when using a real USB/laptop webcam, not needed for `--demo`)* **Download the person-detection model:**

   ```bash
   env/bin/python src/tools/get_person_model.py
   ```

## How to run (with hardware)

Run the monitor and dashboard in two separate terminals from the project root folder.

1. **Find your connected ESP32-S3 board and webcam device paths:**

   ```bash
   ls /dev/serial/by-id/ /dev/v4l/by-id/
   ```

2. **Register the rooms** (Room 1 uses real hardware; Rooms 2 and 3 run simulated):

   ```bash
   env/bin/python src/monitor.py --add-room "Room 1" --board /dev/serial/by-id/usb-Espressif_ESP32-S3-... --camera /dev/v4l/by-id/usb-...-video-index0
   ```

   ```bash
   env/bin/python src/monitor.py --add-room "Room 2" --board simulated
   ```

   ```bash
   env/bin/python src/monitor.py --add-room "Room 3" --board simulated
   ```

3. **Open Terminal 1** and start the live monitor:

   ```bash
   env/bin/python src/monitor.py
   ```

4. **Open Terminal 2** and start the web dashboard:

   ```bash
   env/bin/python src/dashboard.py
   ```

5. **Open the dashboard in your browser** (or launch it from a terminal):

   ```bash
   xdg-open [http://127.0.0.1:5000](http://127.0.0.1:5000)
   ```

   Set the patient limits on the **Patient limits** page of each room (the system ships with no default patient limits in live mode).

You can also add or remove rooms on the **Rooms** page of the dashboard. To start at boot with `systemd`, see the [system reference](report/reference_files/SYSTEM_REFERENCE.md#start-at-boot-and-restart-after-a-fault-systemd). For opt-in view-only online access, see [Online access](report/reference_files/SYSTEM_REFERENCE.md#online-access-opt-in-sign-in-needed).

## How to run the demo (synthetic, no hardware)

Follow these three steps in order to reproduce the full demonstration with no sensors or camera attached:

1. **Open Terminal 1** in the project folder and start the simulated monitor:

   ```bash
   env/bin/python src/monitor.py --demo
   ```

2. **Open Terminal 2** in the project folder and start the web dashboard:

   ```bash
   env/bin/python src/dashboard.py --demo
   ```

3. **Open your browser** to view the live dashboard:

   ```bash
   http://127.0.0.1:5000
   ```


**What you should see:**

- The **All rooms** page shows three cards (`Room 1`, `Room 2`, and `Room 3`), each marked **SIMULATED** with distinct default upper temperature limits (`26 °C`, `29 °C`, and `33 °C`).
- About 18 s after startup, simulated temperature rises above Room 1's `26 °C` limit; at ~27 s the alert banner fires and **Silence alarm** becomes active. At ~60 s readings return to range, repeating on a 90 s cycle.
- Demo state is stored separately in `src/rooms-demo.sqlite3` and `src/room-demo-<id>.*` (ignored by Git). Delete those files to reset the demo to initial defaults.
- To test the red **"not watched"** safety cover, stop Terminal 1 (`Ctrl+C`) and wait 60 s.

Sample serial frames are in `data/serial_sample.txt` (see [data/README.md](data/README.md)), and reference screenshots are in [demo/](demo/).

## How to run the tests

Run the automated offline test suite (no hardware required):

```bash
env/bin/python -m pytest -q tests/
```

The tests need no hardware. Expect a line like `1187 passed` (the number grows with the project). A saved run is in `tests/test_output.txt`.
The five firmware host tests need `g++`:

```text
for t in bsec_serial_format alarm_command sharp_dust_limits host_command bus_recovery i2c_retry; do g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_$t.cpp -o /tmp/test_$t && /tmp/test_$t || break; done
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

- Group members: Rimaz Choudhary (2024-MC-08); Syed Dayyan Ali (2024-MC-13); Javeria Sheraz (2024-MC-35)
- Group number: Group 8
- Case study number: 8 
- Course: MCT-336 Embedded Systems-II
- Sources: Bosch BSEC2 and BME68x libraries, Sharp GP2Y1010AU0F datasheet, OpenCV zoo YOLOX person model (Apache 2.0), US EPA Air Quality Index technical document. See the references in the [report](report/report.md#references).

## More documents

| Path | What it has |
|---|---|
| [report/report.md](report/report.md) | The written report, with the decisions and the remaining work in its appendices. |
| [report/reference_files/SYSTEM_REFERENCE.md](report/reference_files/SYSTEM_REFERENCE.md) | The full technical description: every file, every rule, the hardware results. |
| [report/reference_files/PYTHON_FILE_GUIDE.md](report/reference_files/PYTHON_FILE_GUIDE.md) | What each Python file and test does. |
| [src/firmware/README.md](src/firmware/README.md) | The board sketch, the build commands and the hardware checklist. |
| [demo/](demo/), [data/](data/), [presentation/](presentation/) | Screenshots, sample data and the slide outline. |
