# Room Environment Safety Control

A monitor for the air and the occupancy of hospital-style rooms. One ESP32-S3 board in each room sends readings to one central computer. The computer shows them on a dashboard and raises alerts.

This is a teaching prototype. It is not a medical device.

## What it does

Some patients must not stay in a room that is too hot, too humid or too dusty. A caregiver cannot keep checking the room all the time.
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

1. **Unzip the submission package and enter the folder** (or `git clone https://github.com/Somaz137/ES-II_SP1.git Group08_RoomEnvironmentSafetyControl && cd Group08_RoomEnvironmentSafetyControl` if using Git):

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

## Flash the ESP32 (optional)

Do this for a new board, or when the firmware changes. The ready-built firmware is in `src/firmware/bin/` (built from `src/firmware/` at commit `93f1f9c`; checksums in `SHA256SUMS`). Connect the board through its CH343 USB port.

1. **Install `esptool` (one time)** in its own environment:

   ```bash
   python3 -m venv ~/esptool-env && ~/esptool-env/bin/pip install esptool
   ```

   This needs the `python3-venv` package from step 2 of [Software and setup](#software-and-setup). If you see "ensurepip is not available", install it, delete the half-made folder, and run the command again:

   ```bash
   sudo apt update && sudo apt install -y python3-venv
   rm -rf ~/esptool-env
   ```

   *Expected result:* `~/esptool-env/bin/esptool version` prints a version number.

2. **Stop the monitor** if it runs (Ctrl+C). The port must be free: `fuser /dev/ttyACM0` shows nothing.

3. **Flash the board** from the project folder:

   ```bash
   cd src/firmware/bin
   ~/esptool-env/bin/esptool --chip esp32s3 --port /dev/ttyACM0 --baud 921600 write-flash \
     0x0 room_environment_safety_control_bme680.ino.bootloader.bin \
     0x8000 room_environment_safety_control_bme680.ino.partitions.bin \
     0xe000 boot_app0.bin \
     0x10000 room_environment_safety_control_bme680.ino.bin
   cd ../../..
   ```

   *Expected result:* `Hash of data verified.`

4. **Check the sensors** *(optional)* (60 s; every line shows `PASS`):

   ```bash
   env/bin/python src/tools/sensor_check.py --port /dev/ttyACM0 --seconds 60
   ```

After a change to the firmware code, build new files with `arduino-cli` (see [src/firmware/README.md](src/firmware/README.md#build-commands)) and replace the files in `src/firmware/bin/`.

## How to run (with hardware)

Run the monitor and dashboard in two separate terminals from the project root folder.

1. *(Optional, with step 2)* **Find your connected ESP32-S3 board and webcam device paths.** Steps 1 and 2 go together: do both to register the rooms from the terminal, or skip both and go to step 3.

   ```bash
   ls /dev/serial/by-id/ /dev/v4l/by-id/
   ```

2. *(Optional, with step 1)* **Register the rooms from the terminal** (Room 1 uses real hardware; Rooms 2 and 3 run simulated). To add the rooms on the dashboard instead, skip steps 1 and 2 and go to step 3. You add the rooms in step 6.

   The commands below are a sample only. Replace the board and camera paths with the names that step 1 shows on your computer.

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
   xdg-open http://127.0.0.1:5000
   ```

6. **Add the rooms on the dashboard** (only if you skipped steps 1 and 2). Open the **Rooms** page (http://127.0.0.1:5000/rooms). For each room, enter a name, choose the board (or `simulated`) and the camera from the lists, and click **Add room**. The lists show only the boards and cameras that are plugged in. The monitor starts each new room at once, with no restart.

7. **Set the patient limits for each room.** The system ships with no default patient limits in live mode, so no limit alert can start until you set them.

   - Open the room (click its card on the **All rooms** page), then open its **Patient limits** page (http://127.0.0.1:5000/room/<ENTER_ROOM-ID>/limits).
   - Enter the **Lower limit** and the **Upper limit** for temperature and humidity. Use **Remove limit** for a measurement that needs no limit.
   - Enter the **Sustained time**: how long a value must stay outside a limit before the alert starts.
   - Click **Save limits**. The **In force now** box on the same page shows the limits that the monitor uses.

You can also add or remove rooms on the **Rooms** page of the dashboard. To start at boot with `systemd`, see the [system reference](report/reference_files/SYSTEM_REFERENCE.md#start-at-boot-and-restart-after-a-fault-systemd). For online access, see [Online access (optional)](#online-access-optional).

## Online access (optional)

Online access gives a public link to the dashboard through a free Cloudflare quick tunnel. Everyone who opens the link must sign in with a user name and an 8-digit PIN.

1. **Install `cloudflared` (one time).** No Cloudflare account is needed. On a laptop (x86-64):

   ```bash
   curl -L -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
   sudo dpkg -i cloudflared.deb
   ```

   On a Jetson (ARM), use `cloudflared-linux-arm64.deb` in the same commands.

2. **Check the installation:**

   ```bash
   cloudflared --version
   ```

3. **Make the first admin user (one time).** Replace `<name>` with your user name: 2 to 32 characters, letters, digits and `_`, starting with a letter. Capital letters are changed to small letters, so `Somaz` becomes `somaz`. The command asks for an 8-digit PIN two times.

   ```bash
   env/bin/python src/dashboard.py --add-user <name> --role admin
   ```

   *(Optional)* Check that the user was added. The list shows each user name and its role:

   ```bash
   env/bin/python src/dashboard.py --list-users
   ```

4. **Open Terminal 1** and start the monitor:

   ```bash
   env/bin/python src/monitor.py
   ```

5. **Open Terminal 2** and start the dashboard with online access (in place of the normal dashboard command):

   ```bash
   env/bin/python src/dashboard.py --online
   ```

6. **Find the public link.** Open http://127.0.0.1:5000 on this computer and go to the **System** page. After a few seconds it shows a `https://....trycloudflare.com` link with a **Copy link** button.

7. **Send the link to the users.** They sign in with their user name and PIN. A sign-in lasts 8 hours.

8. **To stop online access,** push Ctrl+C in Terminal 2. To keep the local dashboard, start it again without `--online`.

The link changes each time the dashboard starts with `--online`. On this computer, the local dashboard needs no sign-in. If online access does not start, the dashboard prints the reason at start, and the **System** page shows it. More detail is in the [system reference](report/reference_files/SYSTEM_REFERENCE.md#online-access-opt-in-sign-in-needed).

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

The tests need no hardware. Expect a line like `1191 passed` (the number grows with the project). A saved run is in `tests/test_output.txt`.
The six firmware host tests need `g++`:

```text
for t in bsec_serial_format alarm_command sharp_dust_limits host_command bus_recovery i2c_retry; do g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_$t.cpp -o /tmp/test_$t && /tmp/test_$t || break; done
```

## Configuration

Every tunable value is in one file, [src/config.yaml](src/config.yaml). It has three sections: `system`, `runtime` and `alerts`. The file holds no secrets, and [src/config.example.yaml](src/config.example.yaml) is a safe copy of it (to start from the copy: `cp src/config.example.yaml src/config.yaml`). Technical settings load once at monitor start: restart the monitor after an edit. A wrong, missing or unknown section or key stops the start with a message that names it. Use `--config FILE` on `monitor.py` or `dashboard.py` to read another file.

Two private files stay in `src/config/` and git ignores them, so a fresh clone does not have them: `online_secret.yaml` (optional session key for online sign-in; the code only reads it, and without it the dashboard makes a new key at each start) and `online_users.yaml` (online user names, roles and PIN hashes; the `--add-user` command and the Users page make it). The demo and the tests do not need them. To make the users file, run `python src/dashboard.py --add-user NAME --role admin`.

| Value | Section of `src/config.yaml` | Default | What it does |
|---|---|---|---|
| `max_rooms` | `system` | 3 | The most rooms one monitor runs. |
| `dust.upper_limit`, `dust.hold_s` | `system` | `no_limit` | The dust system limit. Off as shipped. |
| `limit_clear` | `system` | 0.3 C, 2 %, 6 s | How far inside the limit a value must be, and for how long, to end a limit alert. |
| `dust_index.breakpoints` | `system` | EPA table | The table for the air quality index and its words. |
| `communication_timeout_s`, `sensor_error_timeout_s` | `alerts` | 60 s | How long without contact or without a good sensor before a fault alert. |
| `reading_gap_limit_s` | `runtime` | 10 s | A reading older than this is not current. |
| `fault_check_interval_s` | `runtime` | 5 s | How often the monitor checks timers and resends the alarm level. |
| `camera_interval_s`, `person_confidence` | `runtime` | 5 s, 0.5 | How often the camera is checked, and the lowest person score that counts. |
| `occupancy_confirm_s`, `occupancy_hold_s` | `runtime` | 120 s, 900 s | When a room counts as occupied, and how long it stays so. |
| `readings_retention_days`, `events_retention_days` | `runtime` | 30, 90 | How long data is kept. |
| `not_watched_after_s` | `runtime` | 60 s | When the dashboard shows the red "not watched" cover. |

The patient limits (temperature and humidity) are not in these files. A nurse sets them on the dashboard for each room.

## Limitations and safety

- This is a teaching prototype. It is not a medical device. It must not be used to care for a real patient.
- The project supplies no patient limits. The example limits in the demo are made up.
- The camera only says yes or no for "a person is in view". The monitor keeps no camera frame. It stores no image, face or name.
- The BME680 gas element of the test board is faulty, so the Bosch air quality index is not used. The air quality index on the dashboard is computed from the dust sensor reading with the US EPA PM2.5 table. The Sharp sensor is not a true PM2.5 sensor, so treat the value as a rough estimate.
- A patient fully under a blanket is not detected by the camera. A caregiver sets "Occupied" by hand.
- Open hardware steps (29 November 2026): the firmware with the alarm LED (GPIO10), the I2C bus reset and the thin-firmware changes is compiled and host-tested. It is not yet flashed or bench-tested. The systemd install is not yet done on the laptop. The first admin user is not yet created.
- A Sharp dust sensor that is not connected can read 870 to 930 mV. This looks like a working sensor, and the system cannot detect it.
- The dust value needs 5 minutes of readings at the first start before it shows. An outage longer than 30 minutes starts the dust baseline again. If a different dust sensor is put in within 30 minutes, the old baseline stays, and the dust value can be wrong for up to 24 hours. There is no "reset baseline" button.
- The Bosch calibration is lost when the board loses power, unless it reached accuracy 3 and was saved on the computer.
- The camera cannot tell the patient from a visitor. Any person in view counts.
- A room without a camera needs a manual "Occupied" setting. Without it, no limit alert can start.
- The boards connect only by USB cable. There is no Wi-Fi, so the distance to a room is limited by the cable length.
- There is no Jetson test yet. Only the Ubuntu laptop was tested.
- The online link changes each time the dashboard starts with `--online` (free Cloudflare quick tunnel). It needs internet access and `cloudflared`.
- Start at boot and restart after a crash (systemd, `src/deploy/systemd/`) are prepared but not installed. A person starts the monitor and the dashboard by hand.
- The ready-built firmware in `src/firmware/bin/` must be built again after each change to the firmware code.
- The firmware contains Bosch's BSEC library. Its licence may limit sharing the built firmware files publicly.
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
| [demo/](demo/), [data/](data/) | Screenshots and sample data. The `presentation/` folder is for `slides.pdf` and the slides source (TODO: group). |
