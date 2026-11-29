# Room Environment Safety Control - Project 8

## What this is

This project monitors the environment of one occupied room.
An ESP32-S3 board reads a BME680 sensor and a Sharp dust sensor. It sends the readings to a laptop over USB serial.
The laptop runs the monitor, a local Flask dashboard and a SQLite store. A webcam on the laptop gives occupancy.
The monitor commands a local alarm on the board: an LED and a buzzer.
This is a course project. It is not a medical device. The project supplies no patient limits.

The prototype covers up to 3 rooms (`max_rooms` in `src/config/system.yaml`), each with one ESP32-S3 board, one BME680, one Sharp dust sensor and one camera. The laptop does the main logic. The board reads the sensors, drives the local alarm and sends records.
The name does not mean automatic control of fans, heaters or other equipment. The project defines no such control.
The target edge device is the NVIDIA Jetson Orin Nano. It is the central computer. One ESP32-S3 board stays in each room.
The team has no Jetson. The coursework runs on an Ubuntu 22.04 laptop with Python 3.10.12, the same OS as JetPack 6 on the Jetson. The laptop runs the same Linux software in its place.
A Jetson test is a later step, not part of the course submission.
At the move to the Jetson, the Sharp dust sensor is changed to a digital dust sensor (PMS5003 or SPS30, not chosen yet). The old `dust_mv` rows must not feed a baseline for the new sensor.
The repository is https://github.com/Somaz137/ES-II_SP1.

Portability rules for the move to the Jetson:

1. Do not change `requirements.txt` without the owner's permission.
2. Run the programs as `systemd` services.
3. Use fixed device names. Boards: `/dev/serial/by-id/…`. Cameras: `/dev/v4l/by-id/…` or `/dev/v4l/by-path/…`. Do not use `/dev/ttyACM0` or `/dev/video0` in code.
4. Keep the person detector behind one interface.
5. No laptop-only paths or tools. Put all settings in `src/config/`.
6. `cloudflared` has an ARM64 build for the Jetson.

## How it works

```text
BME680 (I2C GPIO8/9)      Sharp dust sensor (Vo GPIO5, LED GPIO4)
          \                    /
     ESP32-S3 firmware (src/firmware/room_environment_safety_control_bme680.ino)
       - one JSON reading line about every 3 s (Bosch BSEC low-power mode)
       - one JSON dust line every 3 s
       - reads ALARM,<0|1|2>, BSEC_STATE, BSEC_SAVE and I2C_RESTART lines from the laptop
       - measures only: the laptop makes the decisions (raw values, CR-5.c)
          |  USB serial, CH343 bridge, /dev/ttyACM0, 115200 baud
          v
serial_transport.py   read lines, retry the port, send alarm and BSEC lines
serial_parser.py      classify each line: reading, error, alarm reply, BSEC line
dust.py               dust lines, the 100 mV floor, baseline and estimate
          v
monitoring_loop.py    poll the port, run the fault check every 5 s, keep running after a cycle error
monitoring_state.py   apply each line to readings, communication and sensor timers
room_session.py       patient and system limits, occupancy gate, events, alarm level
          v
room_store.py         SQLite: status, readings (kept 30 days), events (kept 90 days)
status_output.py      the status record the monitor publishes
          v
dashboard.py          Flask pages on 127.0.0.1:5000 and GET /api/rooms and /api/room/<id>

alarm.py              alarm level 0/1/2, silence, confirmation -> ALARM line to the board
occupancy.py          camera check every 5 s (YOLOX person detector, no frame saved)
person_detector.py    YOLOX person model on OpenCV (cv2.dnn)
occupancy_rule.py     confirmation and hold rule (pure logic)
occupancy_override.py manual occupancy setting (Occupied stays; Not occupied ends after 15 minutes)
bsec_state_store.py   keeps the Bosch calibration state in a file, sends it back at board start
online_tunnel.py      optional Cloudflare quick tunnel to a view-only copy of the dashboard
```

The monitor (`monitor.py`) and the dashboard (`dashboard.py`) are two programs. The dashboard can stop while monitoring continues. Each room has its own data files in `src/`, named by room number. They are shared between the two programs:

- the SQLite file `room-<id>.sqlite3` (for room 1, `room-1.sqlite3`)
- the patient profile `room-<id>.profile.yaml` (for example `room-1.profile.yaml`). The dashboard writes it. The monitor reads it (`room_store.py`). The file lists `temp_c` and `humidity_pct`. Each is `[low, high]` or the word `no_limit`. A missing entry, `null` or a `pressure_hpa` entry is refused, and the monitor stops at start with a message that names the key.

The monitor also keeps the Bosch calibration state in `room-<id>.bsec_state.json` (`bsec_state_store.py`). The dashboard does not open that file. It gets the state facts from the monitor status.

## Repository map

Every entry below exists on this branch, except `src/config/online_secret.yaml`, which git ignores. "Open it when" says when you need the file.

| Path | What it does | Open it when |
|---|---|---|
| `src/monitor.py` | Starts the monitor for all rooms in the room registry (or `--demo`). Adds and lists rooms (`--add-room`, `--list-rooms`). | You run or change the monitor. |
| `src/room_runner.py` | One runner for each room (board, session, camera, alarm, BSEC state, dashboard requests) and the supervisor that starts and stops runners from the registry. | You change what one room does. |
| `src/rooms.py` | The room registry (`src/rooms.sqlite3`): rooms, their board and camera, and one data file for each room. | You add or remove rooms. |
| `src/dashboard.py` | Flask dashboard on 127.0.0.1:5000: All rooms page, five pages for each room (`/room/<id>/`), `/api/rooms`, `/api/room/<id>`, limit form, acknowledge and silence requests, `--online`. | You change the pages or the API. |
| `src/serial_transport.py` | Opens the port, collects complete lines, retries after errors, sends lines with a short write limit. | The serial link fails. |
| `src/serial_parser.py` | Classifies one line: valid reading, sensor error, incomplete reading, alarm reply, BSEC state lines, ignored. | You add a firmware message. |
| `src/measurements.py` | Checks the four BME680 values and keeps the last complete reading. | A reading is rejected. |
| `src/monitoring_state.py` | The combined state. Applies each line to the reading, the communication timer and the sensor timer. | You change what counts as contact. |
| `src/monitoring_loop.py` | The poll loop, the periodic fault check and the cycle error guard (events, systemd notify). | You change loop timing. |
| `src/communication_fault.py` | Communication timeout and acknowledgment (pure logic). | You change the communication alert. |
| `src/sensor_fault.py` | Sensor-error timing and recovery (pure logic). | You change the BME680 alert. |
| `src/gas_readiness.py` | Bosch status fields: warm-up, accuracy, index. | You change gas status labels. |
| `src/air_quality.py` | The air quality index from the dust estimate (EPA table, category word). Decides if the Bosch index is current or calibrating. | You change the air-quality display rule. |
| `src/dust.py` | Dust lines, the not-connected floor, dust status, clean-air baseline and estimate. | You change dust handling. |
| `src/room_session.py` | Patient and system limits, sustained timers, occupancy gate, fault events, alarm level. | You change any alert rule. |
| `src/room_store.py` | SQLite store and the patient profile file. | You change storage. |
| `src/status_output.py` | Builds the published status record. | You add a status field. |
| `src/alarm.py` | Alarm level, silence and board confirmation (pure logic). | You change the local alarm. |
| `src/occupancy.py` | Camera worker: one check every 5 s, one frame at a time. Saves no frame. | You change occupancy. |
| `src/person_detector.py` | YOLOX person detector on `cv2.dnn`. Checks the model file and its SHA-256. | You change the detector. |
| `src/occupancy_rule.py` | The confirmation and hold rule. Pure logic, no clock reads. | You change when the room counts as occupied. |
| `src/occupancy_override.py` | The manual occupancy setting: reads the stored request, applies its expiry, logs changes, starts the camera hold. | You change the override. |
| `src/board_commands.py` | Decides when to send `BSEC_SAVE` and `I2C_RESTART` to the board (the board only measures and obeys). | You change a board rule. |
| `src/bsec_state_store.py` | The Bosch calibration state file `<database name>.bsec_state.json`, replies to the board's requests. | You change the BSEC save or restore. |
| `src/devices.py` | Lists boards and cameras by stable name; camera check and preview for the Rooms page. | You change the Rooms page or add a device type. |
| `src/online_auth.py` | Session key (read only), sign-in rate limit, CSRF tokens. | You change online sign-in. |
| `src/users.py` | Online users: names, roles, PIN hashes (`online_users.yaml`). | You change users or roles. |
| `src/online_tunnel.py` | Starts and watches `cloudflared`. | You change online access. |
| `src/settings.py` | Loads and checks the three YAML files. Holds the defaults and the demo values. | You add a setting. |
| `src/simulated_input.py` | Simulated board records for `--demo`. | You change the demo. |
| `src/config/runtime.yaml` | Host timing: fault check 5 s, serial retry 5 s, poll 0.05 s, reading gap 10 s, dashboard overdue 9 s and refresh 5 s, camera 5 s, occupancy rule, manual setting and camera fault keys, person confidence, readings kept 30 days, events kept 90 days, alarm confirmation 2 s, online access options. | You tune host timing. |
| `src/config/alerts.yaml` | Communication timeout and sensor-error timeout (both 120 s), and `sensor_clear_readings` (3 good readings end a sensor alert). | You change the fault timeouts. |
| `src/config/system.yaml` | The dust limit (`no_limit` as shipped), the limit-alert end rule (`limit_clear`: margins 0.3 °C, 2 % RH, 10 % of the dust limit, and 6 s), the EPA index table (`dust_index.breakpoints`), dust sensitivity, baseline rule, the 100 mV dust floor. | You set system limits. |
| `src/config/online_secret.yaml` | Not in git. Holds the session key (`secret_key`). The code never writes it. | Never edit it by hand. |
| `src/config/online_users.yaml` | Not in git. Written by `dashboard.py --add-user` and the Users page. Holds names, roles and PIN hashes. | Never edit it by hand. |
| `src/templates/` | Dashboard HTML: shared layout `room.html`, pages `overview`, `trends`, `events`, `limits`, `system`, the sign-in page and the online footer. | You change page markup. |
| `src/static/` | `room.js` (page logic), `chart.js` (the project's own SVG line charts), `room.css`. | You change page behaviour or style. |
| `src/firmware/` | The ESP32-S3 sketch, its headers and host tests. See the [firmware guide](src/firmware/README.md). | You change or flash the board. |
| `src/firmware/*.ino` | The sketch: BSEC set-up, readings, errors, dust report, alarm outputs, BSEC state, I2C bus restart. | You change board behaviour. |
| `src/firmware/*.h` | `bsec_board_config.h` (pins, polarity, intervals, the 3.3 V supply `ROOM_BME680_SUPPLY_MV`, the chip check that rejects any chip but the ESP32-S3), `bus_recovery.h` (the restart line with `sda_low`; the host decides when to restart), `alarm_command.h` (command parsing, bounded serial read, LED and buzzer mapping, reply), `host_command.h` (host lines `ALARM`, `BSEC_STATE`, `BSEC_SAVE` and `I2C_RESTART` in a fixed buffer), `bsec_serial_format.h`, `sharp_dust.h`, `sharp_dust_limits.h` (dust per-sample rule shared with a host test). | You change one board rule. |
| `src/firmware/tests/` | Five C++ host tests, built with g++ on Linux (no board). | You change a header. |
| `src/tools/sensor_check.py` | Read-only bench check of the board's serial lines: readings, gas change, dust input. | You test the board. |
| `src/tools/read_sensor.py` | Prints the board's records from a serial port. | You want raw lines. |
| `src/tools/check_setup.py` | Prints platform, Python, package and port facts. | You check a new laptop. |
| `tests/` | The Python test suite (pytest) and `tests/fixtures/`. | You change Python code. |
| `report/design_notes/SHARP_DUST_INTEGRATION.md` | Dust wiring, acquisition, estimate and baseline. | You touch the dust sensor. |
| `report/design_notes/superpowers/specs/` | Designs, one file per feature, with dates. | You need the reason for a rule. |
| `report/design_notes/superpowers/plans/` | Implementation plans for those designs. | You continue a feature. |
| `report/reference_files/` | Verification records per date, the Python file guide, the course reference, the implementation plan and the VIGIL comparison. | You need evidence or history. |
| `DESIGN.md`, `.impeccable/design.json` | The dashboard design system. | You change the page look. |
| `requirements.txt` | Pinned Python packages. | You set up the environment. |
| `pytest.ini` | Test settings: `testpaths = tests`, `pythonpath = src`. | You run the tests. |
| `report/figures/` | Figures for the report (placeholder). | You write the report. |
| `data/` | Small sample or synthetic data only. No patient data. | You add sample data. |
| `demo/` | Screenshots and the 2 to 3 minute demo video or link. | You prepare the demo. |
| `presentation/` | `slides.pdf` and the editable source. | You prepare the slides. |

The [Python file guide](report/reference_files/PYTHON_FILE_GUIDE.md) describes every Python file and test file.

## Readings

| Source | Fields | How often |
|---|---|---|
| BME680 through Bosch BSEC2 | `temp_c`, `humidity_pct`, `pressure_hpa`, `gas_ohms`, and `bsec`: `stabilization_status`, `run_in_status`, `iaq_accuracy` (0 to 3), `iaq` (Bosch index, 0 to 500) | About every 3 s. BSEC low-power mode sets the time. |
| Sharp GP2Y1010AU0F | `adc_sum_mv`: the sum of the accepted ADC readings, with `samples`, `rejected_samples` and `zero_rejected_samples`. The host decides if the window is good and works out the sensor-side mean (`sensor_mv`, with the 2:1 divider undone). Old lines with `sensor_mv` or a `dust_error` still parse. | Every 3 s. One LED pulse every 10 ms. |

The host stores temperature, humidity, pressure, gas resistance, the dust voltage and the dust estimate. The air quality index is not stored. The page works it out from the dust series.
The dust estimate is `max(0, sensor_mv - baseline_mv) * 1000 / 5000` µg/m³. The baseline is the lowest one-minute mean of the fresh voltage in the last 24 hours. Only minutes with at least 5 readings count, so one low reading cannot set the baseline. At start, the monitor reads the stored `dust_mv` values of the last 24 hours and feeds them through the same rules. So a restart keeps the baseline, and the estimate shows at once if the stored values hold a 10-minute unbroken run. The time that the restart takes does not clear it. If the stored values are too few, the estimate appears after 10 minutes of unbroken fresh dust records. There is no reset button: when the Sharp sensor is changed or moved, the old `dust_mv` rows can give a false estimate for up to 24 hours, so clear them (see the Jetson move above). A gap between dust records longer than `baseline_gap_s` (60 s) starts the baseline again. A shorter gap, such as one lost record, does not.
Raw gas resistance is not a calibrated concentration. The dust estimate is not PM2.5.

The host accepts a BME680 reading only when `temp_c`, `humidity_pct`, `pressure_hpa` and `gas_ohms` are all finite numbers. It rejects missing values, numeric text, Boolean values and nonfinite numbers. This check proves the record structure. It does not prove patient safety or measurement accuracy.
The firmware sends each new BSEC measurement once. A failure gives an error line. The firmware never repeats an old measurement. The BSEC wrapper converts pressure to hPa before its callback, and the sketch uses that value without a second division. Check this again if the wrapper changes. The firmware sets no custom temperature compensation.
The dust estimate uses Sharp's typical sensitivity, 0.5 V per 0.1 mg/m³. The words of the Dust and Air quality tiles are the EPA category names from the index table in `src/config/system.yaml`. They are not project health advice. Dust lines count as communication but do not replace BME680 readings.

Freshness rules (from `src/config/runtime.yaml`, `src/config/alerts.yaml` and the code):

| Rule | Value | Effect |
|---|---|---|
| Reading gap (`reading_gap_limit_s`) | 10 s | A BME680 reading older than 10 s is not current. A gap of more than 10 s between readings restarts the sustained timers of breaches that have not yet raised an alert. A running limit alert stays, and its clear count restarts. The same rule applies to dust records. |
| Sensor timeout (`sensor_error_timeout_s`) | 120 s | 120 s of BME680 errors raises the BME680 alert. 120 s with no dust reading at or above the floor raises the dust alert. |
| Communication timeout (`communication_timeout_s`) | 120 s | 120 s with no reading, sensor error or dust line raises the communication alert. |
| Fault check (`fault_check_interval_s`) | 5 s | Timers, dashboard requests and the alarm resend run at this interval. |
| Camera (`camera_interval_s`) | 5 s | One camera check every 5 s. The camera counts as working while a check other than "failed" is at most 15 s old (3 intervals). |
| Occupancy confirmation (`occupancy_confirm_s`, `occupancy_confirm_fraction`) | 120 s, 0.75 | The room becomes occupied when 75 % of the checks in the last 120 s saw a person (18 of 24 at a 5 s interval). The window must be full. |
| Occupancy hold (`occupancy_hold_s`) | 900 s | Occupied stays until no check has seen a person for 900 s. |
| Not-occupied override (`not_occupied_override_s`) | 900 s | A manual "Not occupied" applies for 900 s, then the camera decides again. A manual "Occupied" has no end. The old key `occupancy_override_s` is refused at start. |
| Occupied reminder (`occupied_reminder_s`) | 28800 s (8 h) | The page shows a reminder while a manual "Occupied" has lasted this long. One event is logged. |
| Camera fault (`camera_fault_after_s`, `camera_clear_checks`) | 120 s, 3 | No good camera check (not "failed") for 120 s raises the camera fault alert. It ends after 3 good checks in a row. |
| Person confidence (`person_confidence`) | 0.5 | The lowest person score that counts as a sighting. It must be more than 0 and less than 1. |
| Dashboard refresh (`dashboard_refresh_s`) | 5 s | The page reloads its data every 5 s. |
| Trend cache (`trends_cache_s`) | 60 s | The 7-day and 30-day trend answers are kept for 60 s, because the 30-day query takes about 3.6 s on the laptop. The 24-hour answer is not kept. |
| Monitor overdue (`status_stale_after_s`) | 9 s | A monitor status older than 9 s shows as "Monitor overdue". |
| Alarm confirmation (`alarm_confirm_timeout_s`) | 2 s | With no board reply in 2 s the alarm shows as unreachable. |
| Reading retention (`readings_retention_days`) | 30 days | The monitor deletes older readings every hour. The value must be 1 to 30. |
| Event retention (`events_retention_days`) | 90 days | The monitor deletes older events every hour. The value must be 1 to 90. The dashboard never deletes. |

The laptop settings do not change the board's acquisition timing. A future option is to read an acquisition interval from the laptop YAML and send it to the board at start-up. No command format or firmware part is chosen for it. Do not add a YAML field that seems to set the board's sampling without that path, because changing the host poll delay does not change the sensor's sampling.
A fault check detects a timeout up to about 5 s after the duration ends. Processing delays add more. Camera checks and dashboard refreshes have their own intervals. A camera fault or an unconfirmed entry can delay a limit alert. Entry needs at least about 110 s of sightings at the defaults.
The camera interval does not set a capture frame rate or a buffering policy. Those stay open.

## Alerts and states

Three alert families stay separate: communication, sensor and limit alerts.
A fault that ends leaves an amber restored row on the dashboard, with how long it lasted and when it ended. One Acknowledge button clears all restored rows. The rows are kept in the monitor's memory, so a monitor restart removes them.
Only limit alerts sound the buzzer. Communication, BME680, dust and camera faults light the LED (not in an empty room) and show on the dashboard without sound. A patient-profile fault does not light the LED (`room_session.update_alarm`).

| Alert | Starts when | Ends when | Local alarm |
|---|---|---|---|
| Communication | No reading, sensor error or dust line for 120 s. The first wait starts when the monitor starts. Alarm replies and BSEC state lines do not count as contact. | Contact returns. The LED goes off at once, and a restored row stays on the dashboard until a person acknowledges it (for example "No contact for 6 min · restored 14:32"). The dashboard cannot acknowledge during an outage. | Level 1 (LED) while contact is lost. |
| BME680 | 120 s of sensor errors or incomplete readings with no valid reading. Repeated errors do not restart the wait, and one good reading between errors does not stop it. The wait pauses while communication is timed out. Also: no BME680 reading for 120 s while dust lines still arrive. | 3 good readings in a row (`sensor_clear_readings`). An error or an incomplete reading sets the count to zero. | Level 1 (LED). |
| Dust | 120 s with no dust reading at or above the floor. A voltage below `dust.disconnected_below_mv` (100 mV), a 0 mV record and a window that the host judges "input at zero" (more than half of the board's samples read 0 mV; the old board's `dust_input_at_zero` line too) are not readings. When the last record was below the floor, the page says "Dust sensor not connected". During a communication timeout the dust alert stays off: the communication alert covers it. | 3 dust readings at or above the floor in a row. A record below the floor or an error sets the count to zero. | Level 1 (LED). |
| Camera | No good camera check for 120 s (also during the hold, and with a manual setting). | 3 good checks in a row. | Level 1 (LED). |
| Patient profile | The profile file is invalid. Monitoring continues on the last valid profile. | A valid file. | None. Dashboard and event only. |
| Patient limit (temperature, humidity) | A value stays below the lower limit or above the upper limit for the sustained duration. The room must be occupied and the reading current. | The value is a margin inside the limit (`limit_clear.margin`: 0.3 °C, 2 % RH) and stays there for 6 s (`limit_clear.clear_s`), counted from the first to the latest reading inside the margin. A value between the margin and the limit sets the count to zero. The buzzer continues during the clear time, and "Silence alarm" still works. The page shows "Back in range · alert ends in N s". The alert also ends when the value crosses to the other limit, when the room is not occupied, or when the profile changes. A stale reading or a gap over 10 s does not end it: it waits for fresh readings. | Level 2 (LED and buzzer). Level 1 after "Silence alarm". |
| System limit: dust estimate | The estimate stays above `dust.upper_limit` for `hold_s`. The baseline must exist and the room must be occupied. Off as shipped. | As for patient limits, with a margin of 10 % of the dust limit. A missing baseline also ends it. | Level 2. Level 1 after silence. |

Local alarm levels (`alarm.py`, `src/firmware/alarm_command.h`):

| Level | When | LED | Buzzer |
|---|---|---|---|
| 0 | No alert. The board also starts at 0. | Off | Off |
| 1 | A silenced limit alert, or an active communication, BME680, dust or camera alert. Fault alerts do not count in an empty room. | On | Off |
| 2 | At least one limit alert that is not silenced. | On | On |

- The host sends `ALARM,<level>` on each change and again at each fault check (every 5 s), so a board reset is corrected.
- "Silence alarm" on the dashboard stops the buzzer for the limit alerts shown. The LED stays on. A new limit alert sounds again. The silence is logged.
- The dashboard shows the alarm as confirmed, pending or unreachable. Unreachable means the port is not connected, the write failed, or no reply came in 2 s.
- No link-lost watch on the board (CR-17). It keeps the last commanded level with no time limit. The host sends the level every 5 s.
- The buzzer is an HW-508 module on GPIO13 (29 November 2026). The board drives it with a 1700 Hz PWM tone.

Occupancy:

The camera worker (`occupancy.py`) opens the camera, reads one frame, releases it and runs the YOLOX person detector every 5 s. It keeps no frame. The rule (`occupancy_rule.py`) turns the check results into a state. A manual setting (`occupancy_override.py`) can replace that state.

| State | When | Effect |
|---|---|---|
| Occupied | A person was seen in at least 75 % of the checks in the last 120 s (the window must be full), or a manual "Occupied" applies. It stays occupied until no check has seen a person for 900 s (the hold). In `--demo` the room is always occupied. | Limit checks run. |
| No person seen | The camera works, but the room is not confirmed as occupied. The page shows the progress, for example "person seen in 7 of 12 checks". | Patient-limit, air-quality and dust-limit checks pause. Running breaches end with an event. Faults do not depend on occupancy. |
| Camera fault | No good camera check for 120 s (`camera_fault_after_s`) and no hold applies. One item: the tile word, a red alert row ("Sensor alert · camera checks are failing"), level 1 for the LED and an event pair. | The same pause as "No person seen". The room does not count as empty, so the LED turns on. |
| Camera starting | The camera is configured, and no good check has been made yet (for the first 120 s). | The same pause. |
| No camera configured | There is no `--camera` option and no manual setting. | The same pause. |
| Not occupied | Only a manual setting gives this state. The page says "Manual: Not occupied since HH:MM". | The same pause. The reason text says "Set to not occupied by hand". |

The page says "No monitor status" when the dashboard has no current monitor status. That is a monitor fault, not a camera fault.

An empty room is "No person seen" (the camera works) or a manual "Not occupied". In an empty room a fault alert (communication, BME680, dust, camera) shows on the dashboard only, and the LED stays off. When the room is occupied, or in a camera fault, the LED turns on for an active fault.

- **Camera failure.** A failed check (no frame, a detector error or a missing model) counts as "not seen". The monitor prints the reason once on stderr. While the room is occupied, a camera failure does not end occupancy. The room stays occupied until 900 s after the last sighting. The page says that the camera is not working and shows the time of the last sighting. The camera fault alert shows during the hold too, and when occupancy is set by hand. After 120 s with no good check and no hold, the state is "Camera fault". The alert ends after 3 good checks in a row and leaves a restored row. A missing model file at start is a start-up error, not an alert.
- **Manual override.** The Overview page has three buttons: Automatic (camera), Occupied and Not occupied. A manual "Occupied" stays until a person presses Automatic or the other button. A manual "Not occupied" applies for 900 s (`not_occupied_override_s`), then the camera decides again, and the event log records the return. The page says "Manual", who set it ("on this computer" or "online") and when, and that the camera does not decide. After 8 h of manual "Occupied" the page adds "Occupied set by hand N h ago. Press Automatic to return to the camera." with the age updated, and logs one event. A stored setting that has not ended applies again after a monitor restart. Online, the sign-in and CSRF rules apply.
- **A manual "Occupied" starts the camera hold.** The rule treats it as a sighting at the time of the setting. This does not add a check to the 120 s window. After a manual "Not occupied" returns to the camera (or Automatic is pressed), the room stays occupied while the camera has seen the person once in the last 900 s. Without a sighting, the hold ends when the setting ends. A caregiver who sees a patient under a blanket sets "Occupied" once. After that, the camera needs one sighting per 15 minutes.
- **Visitors.** The detector finds people. It cannot tell the patient from a visitor.
- **Detector.** YOLOX from the OpenCV zoo (`object_detection_yolox_2022nov.onnx`, COCO class 0 "person"), licence Apache 2.0. `src/tools/get_person_model.py` downloads it to `src/models/` (git-ignored) and checks the pinned SHA-256. Run it once before the first camera run: `env/bin/python src/tools/get_person_model.py`. Without the model file, every check fails. The monitor prints the reason once on stderr, and the System page shows the last check as failed.
- **System page.** The Camera row shows the model, the result of the last check (seen, no person seen or failed) and the time of the last sighting.

Bench results (laptop webcam, threshold 0.5, 12 frames each, no frame stored):

| Run | YOLOX | HOG (old detector) |
|---|---|---|
| Standing (20 November 2026) | 12/12 | 2/12 |
| Sitting (20 November) | 9/12 | 3/12 |
| Lying (20 November) | 11/12 | 0/12 |
| Lying under a blanket (20 November) | 4/12, gate fail (frames near overexposed, mean brightness about 235) | 0/12 |
| Empty room (20 November) | 0/12 | 0/12 |
| Lying under a blanket, run 1 (27 November) | 0/12, top score 0.040 to 0.263 | 0/12 |
| Lying under a blanket, run 2 (27 November) | 0/12, top score 0.028 to 0.201 | 0/12 |
| Lying without a blanket (27 November) | 12/12, top score 0.589 to 0.765 | 0/12 |
| Empty room (27 November) | 0/12, highest top score 0.054 | 0/12 |

- **Threshold.** The 27 November session tried thresholds from 0.50 down to 0.25. None passes the rule (at least 9 of 12 blanket frames, and an empty-room maximum 0.10 below the threshold). At 0.25 at most 1 of 12 blanket frames passed. `person_confidence` therefore stays at 0.5.
- **MediaPipe comparison (bench only, not in production).** MediaPipe found the person under the blanket in 0/12 and 1/12 frames and lying in 12/12. On the empty room it gave 5/12 false sightings (top score up to 1.000). The project does not switch to it. A frame takes about 140 to 150 ms with YOLOX and about 12 ms with MediaPipe.
- **Result.** YOLOX finds a standing or lying person in clear view. It can miss a person under a blanket or in a near-overexposed frame, and it found a seated person in 9 of 12 frames. The manual "Occupied" setting covers the blanket case. The 20 November numbers come from the [design](report/design_notes/superpowers/specs/2026-11-20-occupancy-detector-override-design.md). The 27 November raw output is not in git.

Communication details:

- A recognized error line proves communication but gives no fresh measurement.
- Unreadable or unknown input is ignored. Timeout checks continue.
- The dashboard shows the acknowledge button only while a restored row exists and the monitor status is current. The monitor applies the acknowledgment at its next fault check. The event history records the cleared alert (when contact returns) and the acknowledgment as two entries. The same button clears the restored rows of the BME680 and dust alerts.
- The communication tracker also supports an acknowledgment during an outage. It dismisses the alert and starts another 120 s wait. The dashboard does not offer this. An acknowledgment never changes the real last-contact time.
- Before the first complete reading, the state has no values and no measurement time. The status is "waiting for the first measurement". Recognized errors change the input status even then. The 120 s communication wait still runs from the start of the monitor.
- An incomplete reading counts as communication and as a sensor error. The sensor alert still waits the full error time. The dashboard shows the previous values with the time of the last BME680 reading and labels the latest input status. When the monitor status is older than 9 s, it labels the values as retained. It must not show retained values as fresh.
- Expected Bosch warm-up does not start a sensor-error wait. Real communication loss or measurement errors follow the normal fault rules.

Other states on the dashboard:

- **Calibrating** (Bosch index, System page): Bosch accuracy is 0 or 1. The page shows no Bosch value.
- **Establishing baseline** (dust): fewer than 10 minutes of unbroken fresh dust records. The page shows no estimate. The dust check pauses. A dust fault or a gap over 60 s (`baseline_gap_s`) starts the baseline again. A monitor restart does not: the baseline is rebuilt from the stored values (not in the demo).
- **Limit monitoring off or paused**: no profile, no limits, a reading that is not current, or occupancy that is not confirmed (no person seen, camera fault, camera starting, no camera, or set to not occupied by hand). The page says which.

Bosch status labels (`gas_readiness.py`):

- BSEC reports `stabilization_status` and `run_in_status`. 0 means it continues. Both must be 1 for `warmup_complete`. This status does not prove that calibration finished or that the room is safe.
- `iaq_accuracy` gives the calibration labels `stabilizing`, `calibration_required`, `calibrating` and `calibrated`. They describe the Bosch report. They do not certify accuracy.
- Missing or invalid status gives "unknown". A complete reading stays usable when its gas status is unknown. Firmware that sends no BSEC status gives "unknown" too.
- Gas status is unavailable when communication times out or the latest input has measurement errors.
- Bosch describes accuracy 0 as run-in ongoing and 1 as low accuracy. The Bosch index shows on the System page only. It has no word band.
- Bosch's datasheet (revision 1.9) lists 1 Hz continuous mode for short tests only. Low-power mode updates every 3 s. The user chose low-power mode. See the [BSEC status design](report/design_notes/superpowers/specs/2026-11-08-bsec-status-design.md).

## Set up the laptop

Use the existing project environment (`env/bin/python`). Do not recreate, rename or upgrade it. Do not recreate the removed setup installer. Ask before you add a dependency that `requirements.txt` does not list.
The pinned packages are numpy 1.26.4, opencv-python 4.11.0.86, pyserial 3.5, Flask 3.0.3, PyYAML 6.0.1 and pytest 8.2.0. Python is 3.10.12.

```text
python src/tools/check_setup.py
python -m pytest
```

`check_setup.py` prints platform, Python, package and device facts. Read each CHECK and NOT INSTALLED line. The script does not fail its exit code on a version mismatch, and package metadata does not prove an import works. A missing USB device or camera does not block the tests. Check that pytest reports 8.2.0 before you call a run pinned-environment verification. If a version differs, report it and ask before you reinstall or upgrade.

## Run it

Use the project environment (`env/bin/python`). Run the monitor and the dashboard in separate terminals.

### Rooms

One monitor runs all rooms (`max_rooms: 3` in `src/config/system.yaml`). Each room has its own board, its own camera and its own data. The rooms are in the registry `src/rooms.sqlite3`. The monitor reads the registry every 5 s. A new room starts, and a removed room stops, with no restart. An error in one room (a board unplugged, a camera unplugged, a locked database) does not stop the other rooms. The monitor records it as a `monitor_error` event of that room.

A room has a name, a board and a camera:

- The board is a fixed name from `ls /dev/serial/by-id/` (`/dev/ttyACM0` can change after a restart), or `simulated`.
- The camera is a fixed name from `ls /dev/v4l/by-id/` (or `/dev/v4l/by-path/` if two cameras of one model have the same number). Use the name that ends in `video-index0`. Or no camera: the room then uses simulated occupancy.
- A board or camera that a room uses cannot be given to a second room.
- A new room has no limits. Its limits are set on its Patient limits page.

Add and list rooms (or use the Rooms page, below):

```text
python src/monitor.py --add-room "Room 1" --board /dev/serial/by-id/usb-Espressif_ESP32-S3-... --camera /dev/v4l/by-id/usb-Generic_Integrated_Camera_0001-video-index0
python src/monitor.py --add-room "Room 2" --board simulated
python src/monitor.py --add-room "Room 3" --board simulated
python src/monitor.py --list-rooms
```

For the course set-up, room 1 is real. Rooms 2 and 3 are simulated until more boards exist. Every page of a simulated room shows "SIMULATED". The first room that is added (room 1) takes a copy of the old single-room data (`room.sqlite3`, `room.profile.yaml`, `room.bsec_state.json`). The old files stay where they are.

Demo, no hardware:

```text
python src/monitor.py --demo
python src/dashboard.py --demo
```

Open http://127.0.0.1:5000. The demo uses its own registry (`rooms-demo.sqlite3`) with three simulated rooms and their own data files (`room-demo-<id>.sqlite3`). Each simulates an occupied room, BME680 readings and dust voltage every 3 s. On a fresh demo database the temperature crosses the example limit at 18 s, raises an alert at about 27 s, and returns to range at about 60 s. The demo also uses demonstration system limits (dust 100 µg/m³ for 30 s). These are not recommendations.

With the board:

```text
python src/monitor.py
python src/dashboard.py
```

The monitor takes the boards and cameras from the rooms. It keeps one state for each room across connection failures and retries the same port every 5 s. A retry does not reset the 120 s communication timer. Opening a port can reset some ESP32 boards. On this board, opening the CH343 port does not reset it (checked 20 November 2026). Fault checks continue during silence, also when the port cannot open.
The serial reader is non-blocking and keeps partial lines. Overlong or invalid UTF-8 input does not reset communication. After a missed periodic check, the monitor uses the current monotonic time and does not replay old times. The OS, the port or the output can delay checks. This is not a real-time guarantee.

For one board with no registry (a development aid): `python src/monitor.py --port /dev/serial/by-id/... [--camera PATH_OR_NUMBER] [--db FILE]` runs one room on `--db` (default `room.sqlite3`) and prints one JSON record at each status. The record has the last complete reading, its age and its receipt time. The calendar time is an estimate from the computer clock at start. It is not the time the board measured the room. An old reading keeps its original receipt time. Start the dashboard with the same `--db`.

A room without a camera says "No camera configured", so limit alerts start only while a manual "Occupied" setting applies (a simulated room counts as occupied). Before the first camera run, download the person model with `python src/tools/get_person_model.py`.

**Run the host from a checkout that matches the firmware.** On 25 November 2026 a "Dust alert cleared" event at 01:42 was false. The monitor ran from a folder on branch `feature/occupancy`. That host code has no 100 mV floor, so it accepted 7 to 18 mV records as dust readings. On `feature/bsec-state` and later, a value below 100 mV is "no reading".

Online access (opt-in, view-only): see [Online access](#online-access-opt-in-view-only).

### Start at boot and restart after a fault (systemd)

An error in one monitor cycle (for example a locked database) does not stop the monitor. It records one `monitor_error` event, keeps the last good state and goes on. While the error lasts, it records "still failing (N)" at most every `monitor_error_report_s` (600 s) and one event when it ends. If the event store also fails, the line goes to the terminal (the journal). A wrong setting at start still stops the start with a message.

For a crash or a hang, the unit files in `src/deploy/systemd/` start the programs at boot and restart them (`Restart=on-failure`). The monitor tells systemd "alive" at each good cycle, and `WatchdogSec=30` restarts it if this stops. After 3 failed starts in 5 minutes (`StartLimitBurst=3`) systemd stops trying. The status then stays old, and after `not_watched_after_s` (60 s) every open page shows a red "not watched" cover. The files were checked with `systemd-analyze verify`; this repository never installs them by itself.

The files use the user `bridge` and the folder `/home/bridge/ES-II_SP1/ES-II_SP1`. Change these two lines in each file if yours differ. `room-monitor.service` has no board or camera in it: the monitor takes them from the rooms (add the rooms first, see [Rooms](#rooms)). Stop any monitor or dashboard you started by hand. Then you run these commands (they need `sudo`):

```text
sudo cp src/deploy/systemd/room-monitor.service src/deploy/systemd/room-dashboard.service src/deploy/systemd/room-online.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now room-monitor.service room-dashboard.service
```

For online access use `room-online.service` in place of `room-dashboard.service` (it also serves the local page; make an admin user first). Look at a service with `systemctl status room-monitor` and `journalctl -u room-monitor`.

Sensor check (stop the monitor first):

```text
python src/tools/sensor_check.py --port /dev/ttyACM0 [--seconds 120] [--breath] [--log FILE]
```

It only reads. It prints PASS, FAIL, NOT SEEN or INFO for readings, gas change, dust input, Bosch accuracy and BSEC state lines. See the [firmware guide](src/firmware/README.md#sensor-check).

## Hardware and status (25 and 28 November 2026)

The board is an ESP32-S3 (QFN56, revision v0.2) with 16 MB flash and 8 MB embedded PSRAM, an N16R8-type module (read by esptool, 17 November 2026). The USB port goes through a CH343 bridge (USB 1a86:55d3), `/dev/ttyACM0` on Linux. The exact development board model is not identified.

| Function | Pin | Note |
|---|---|---|
| BME680 I2C SDA / SCL | GPIO9 / GPIO8 | BME680 at address 0x76, chip id 0x61, variant 0 (diagnostic, 25 November 2026). 3.3 V supply. Pins changed on 29 November 2026 to match the wiring (I2C scan). |
| Dust Vo (through a 2:1 divider) | GPIO5 | ADC1 channel 4. |
| Dust LED (sensor pin 3) | GPIO4 | Wired directly. LOW turns the LED on (measured 25 November 2026). `ROOM_DUST_LED_ACTIVE_LOW = true`. Push-pull output. |
| Alarm LED | Red 5 mm LED on GPIO10 through 220 ohm, active high (29 November 2026) | Not yet checked on the bench. The onboard RGB LED stays off. |
| Buzzer module (HW-508) | GPIO13 | 1700 Hz PWM tone at alarm level 2. |

Build options: `esp32:esp32:esp32s3:FlashSize=16M,PartitionScheme=app3M_fat9M_16MB,PSRAM=disabled,CDCOnBoot=default`. ESP32 core 3.3.12, BSEC2 1.10.2610 (algorithm 2.6.1.0), BME68x 1.3.40408, arduino-cli 1.5.1. The sketch compiles for `CDCOnBoot=default` and `CDCOnBoot=cdc`. The sensor supply is 3.3 V (`ROOM_BME680_SUPPLY_MV 3300`). Check the supply again if the breakout changes. See the [ESP32-S3 port design](report/design_notes/superpowers/specs/2026-11-15-esp32-s3-port-design.md).
The board runs the firmware in `src/firmware/` from 29 November 2026: the I2C pins SDA GPIO9 and SCL GPIO8, and the buzzer on GPIO13 with a 1700 Hz tone.

| Item | Result on the board | Date |
|---|---|---|
| Serial link, alarm replies (`ALARM,0/1/2` in about 10 ms, `ALARM,9` no reply) | Pass | 17 and 20 Nov |
| Onboard RGB LED off or white as commanded; link-lost blink after 30 s (both removed on 29 Nov: CR-9, CR-17) | Pass | 20 Nov |
| Monitor dust fault at 120 s with level 1 confirmed; five dashboard pages and `/api/room` HTTP 200 | Pass | 20 Nov |
| BME680 temperature, humidity and pressure every 3.0 s | Pass (58 readings in 180 s) | 25 Nov |
| Dust input after the LED polarity fix | Pass: 60 of 60 records, 892.7 to 1135.0 mV sensor side, mean 1018.9 mV | 25 Nov |
| Dust estimate in the monitor status | Current after the 10-minute baseline: baseline 921.5 mV, estimate about 4 µg/m³, "low" (monitor output at 02:40) | 25 Nov |
| BME680 gas resistance | Fail: 55 of 58 readings stuck at 12917166.00 ohm (raw gas ADC 0). Cause confirmed on 28 November: a fault in the gas element. See [BME680 gas: decision](#bme680-gas-decision). | 25 Nov |
| Bosch index (IAQ) | Accuracy 2 at 02:40:50 and 3 at 02:41:50. The dashboard then shows the index as current (about 50). It had no meaning: the gas reading stayed stuck (552 of 556 stored readings, 02:28 to 02:56). Since 28 November (commit `f1d34d5`) the monitor detects the stuck value and shows the index as "Not available: gas sensor fault". | 25 and 28 Nov |
| BSEC state save on the board | Pass: event `bsec_state_saved` "accuracy 3, BSEC 2.6.1.0" at 02:41:50. The state is from a stuck gas reading. | 25 Nov |
| I2C bus restart (`i2c_bus_restarted`) | Worked once: the BME680 stopped at 02:49:20, two restarts, start succeeded, `bsec_state_restored` from the RAM copy, readings again at 02:50:03 (gap 43 s). Failed the second time: the BME680 stopped at 02:56:48, and each restart (about every 30 s) gave `bsec_initialization_failed`. BME680 alert at 02:58:50 (status at 02:59). | 25 Nov |
| BME680 temperature, humidity and pressure response test (bench log `tphtest2.txt`, outside the repository) | Pass for response. Baseline T 24.68 ± 0.03 °C, RH 60.2 ± 0.1 %, P 997.33 ± 0.02 hPa. A fingertip gave +6.0 °C. A breath gave +14.5 %RH in 9 s. A 1.8 m lift gave −0.212 hPa (about 1.77 m). Absolute accuracy is not checked: there is no reference instrument. | 28 Nov |
| Note on the row above | The response test ran on a sketch that the user flashed, not on the product firmware. The product firmware was flashed back at 12:45 on 28 November and matches `src/firmware/`. | 28 Nov |
| BME680 contact on the jumper wires | On 27 November the sensor gave no ACK on two boards. Reseating the jumper wires fixed it (user). On 28 November readings paused for up to 11 s when the module was touched, so the contact is still sensitive. | 27 and 28 Nov |
| BSEC state restore from the laptop file after a board start | Not checked | — |
| Buzzer, GPIO7, buzzer polarity | Not checked: no buzzer connected | — |
| Camera and occupancy detector (YOLOX) | Bench check with the laptop webcam: lying 12/12, empty room 0/12, lying under a blanket 0/12 (see the bench table). In the long run on 28 November (row below) the camera worked with the board for about 34 minutes. A seated or occluded patient in a real room is not checked. | 20 and 27 Nov, 28 Nov |
| Dust LED timing on an oscilloscope; GPIO4 voltage and current with a meter | Not checked | — |
| Signed-in control request through a real tunnel | Pass: save limits, silence alarm and acknowledge got HTTP 403 without sign-in and HTTP 303 after sign-in with the CSRF token. The test used a scratch database and a temporary password. | 20 Nov |
| Long system run, real config, camera 0, 18:05:53 to 18:39:36 (bench log `longrun-monitor.out`, outside the repository) | No communication alerts. The dashboard's five pages and `/api/room` returned HTTP 200. Occupancy became Occupied at 18:12:14 and the hold kept it for about 10 minutes with no person seen. The hold end (Occupied at 14 minutes after the last sighting, not seen at 15 minutes) was checked with the real `OccupancyRule` and a simulated clock, and by `tests/test_occupancy_rule.py`. The BME680 dropped off the I2C bus from 18:08:05 to 18:16:44 (loose jumper wires; reseating fixed it). Alarm level 1 during that sensor alert. Level 2 for temperature above 25 °C (18:18) and humidity above 60 % (from 18:24; room about 60.3 %; example patient profile 50 to 60 % RH). The camera gave 63 failed checks and OpenCV warnings; occupancy still worked. Pass, with the BME680 contact fault (see item 3 of Remaining work). | 28 Nov |
| Baseline check after the dust fix, 19:01:24 to 19:12:59, no camera (bench log `baselinecheck-monitor.out`, outside the repository) | Baseline appeared at 19:11:28 (10 minutes): 779.6 mV. The lowest single reading, 715.8 mV, was not used. Band "clean" in all 82 estimates (0 to 27 µg/m³). BME680 current throughout. Gas fault shown. Pass. | 28 Nov |

Sharp dust note from 17 November 2026: with no dust sensor attached, the floating input read about 870 to 930 mV. The firmware sent these as normal dust records. A disconnected sensor then looked like a working one. The 100 mV floor rule does not catch a floating input at that level. Candidate fixes (not decided): a pull-down resistor on the dust input, or a firmware check that compares the signal with the sensor LED on and off. See the [dust integration](report/design_notes/SHARP_DUST_INTEGRATION.md).

Read the [25 November verification record](report/reference_files/LINUX_VERIFICATION_2026-11-25.md) for the numbers, commands and flash sizes.

## BME680 gas: decision

Decision (user, 28 November 2026): the gas element of this BME680 is faulty and software cannot fix it. No new module and no BME280 is available. The monitor detects the fault and shows the air quality index as "Not available: gas sensor fault" (commit `f1d34d5`). Since 29 November 2026 the Air quality tile shows an index from the dust sensor, and the Bosch index is on the System page.

Heater tests on 28 November 2026 (bench logs `gasdiag.log` and `gassweep.log`, outside the repository): in forced mode at 320 °C the gas reading is real only while `heat_stab` is 0 (heater time 150 ms). From 200 ms, with `heat_stab` 1, it reads 12917166 Ω (raw ADC 0, range 0). The chip ID, the calibration data and the register readbacks are correct. Conclusion: a fault in the gas element of this chip.

History, 25 November 2026: a heater sweep (forced mode, no BSEC) gave real gas values at 200, 240 and 260 °C (18.4 to 46.5 kΩ). At 280 °C, 19 of 20 readings failed. At 300 °C, 17 of 20 failed. At 320 °C, 60 of 60 failed (all 12917166 ohm). The heater time (50, 100 or 150 ms) made no difference at 320 °C. A failure did not carry over to the next cooler step. There were no I2C errors. The BSEC configuration in use heats to about 320 °C (inference), so the Bosch index cannot work with this module.
The 25 November options were: B, hardware (a capacitor at the power pins, a stronger supply or a new module), and C, software (the heater at or below 260 °C without BSEC). The 28 November tests show that the fault is in the chip. Option B does not apply. Option C stays possible future work: a real gas resistance at 260 °C or less, without BSEC and without an index. It is not planned.

Temperature, humidity and pressure work while the sensor answers. See the [decision record](report/design_notes/superpowers/specs/2026-11-25-bme680-gas-heater-decision.md) (written 25 November, before the 28 November tests).

## Current status

The room software is complete in software: SQLite storage, patient limits, sustained-breach alerts, camera occupancy, the five-page dashboard, the dust path, the local alarm, the BSEC state on the laptop, online access and the sensor check tool.
Automated tests and the simulator verify it. The board checks are in the table above.

Verification records:

- [25 November 2026](report/reference_files/LINUX_VERIFICATION_2026-11-25.md): sensor check runs, dust LED and BME680 diagnostic, heater sweep, flashes.
- [17 November 2026](report/reference_files/LINUX_VERIFICATION_2026-11-17.md): first flash and serial link check, no sensors.
- [15 November 2026](report/reference_files/LINUX_VERIFICATION_2026-11-15.md): software results.
- [8 November 2026](report/reference_files/LINUX_VERIFICATION_2026-11-08.md): virtual serial and compilation.
- The 20 November bench results are in the [firmware hardware checklist](src/firmware/README.md#hardware-checklist).

| Check | Recorded result |
|---|---|
| Python test suite, `main` at `6ffe9c3` | 914 passed (28 November). |
| Python test suite, `fix/dust-led-i2c-restart` | 798 passed (25 November). |
| Python test suite, `feature/bsec-state` | 798 passed after the sensor check tool merge (25 November). 752 passed on 23 November. |
| Firmware host tests | Five programs (`test_alarm_command`, `test_bsec_serial_format`, `test_bus_recovery`, `test_host_command`, `test_sharp_dust_limits`) built with `g++ -std=c++11 -Wall -Wextra -pedantic`, no warnings, all passed (25 November). |
| Firmware `49029f2` | Compiled, no warnings, 397546 bytes flash, 30448 bytes globals. Uploaded with all four hashes verified (25 November). |
| Sensor check, firmware `49029f2` | Readings PASS (58, 3.0 s), dust PASS (60 records, 892.7 to 1135.0 mV), gas FAIL (55 of 58 stuck) (25 November). |
| Sensor check, old firmware (believed `1c74995`) | Readings NOT SEEN (40 × `bsec_measurement_unavailable`, sensor_code -2), dust FAIL (41 × `dust_input_at_zero`) (25 November). |
| Bench check, firmware `1c74995` | Pass: alarm replies, LED, link-lost blink, dust fault through the monitor, dashboard pages, BME680 temperature, humidity and pressure. Dust and gas failed then (20 November). |
| Local alarm demo | With `--demo`, the simulated board confirmed level 2 during the limit alert, level 1 after "Silence alarm", and level 0 after the alert ended (15 November). |
| Online access, real tunnel | Pages loaded. Control requests without sign-in were refused (19 November). Through a real quick tunnel, save limits, silence alarm and acknowledge got HTTP 403 without sign-in and HTTP 303 after sign-in with the CSRF token. The profile file changed, and the event log recorded the profile change, the silence and the acknowledgment. The test used a scratch database and a temporary password (20 November). |
| Communication and sensor faults | Virtual serial checks of missing communication, recovery, repeated sensor errors and sensor-error recovery (8 November). |

These checks do not establish physical sensor accuracy, calibration, camera detection or room safety.

## Start here

- [BSEC status design](report/design_notes/superpowers/specs/2026-11-08-bsec-status-design.md): the Bosch status protocol and manufacturer sources.
- [Room software design](report/design_notes/superpowers/specs/2026-11-15-room-software-design.md): storage, rules, occupancy and dashboard as built.
- [Local alarm design](report/design_notes/superpowers/specs/2026-11-15-local-alarm-design.md): alarm levels, serial command, silence and reachability.
- [Dashboard data contract](report/design_notes/superpowers/specs/2026-11-15-dashboard-data-contract-design.md): the dashboard response, alert text, events, timing and retention.
- [Sensor check design](report/design_notes/superpowers/specs/2026-11-25-sensor-check-design.md): the bench check tool.
- [Sharp dust integration](report/design_notes/SHARP_DUST_INTEGRATION.md): dust wiring, calibration and checks.
- [Firmware guide](src/firmware/README.md): sketch structure, build commands and hardware checks.
- [25 November verification record](report/reference_files/LINUX_VERIFICATION_2026-11-25.md): the current board results.
- [BME680 gas heater decision](report/design_notes/superpowers/specs/2026-11-25-bme680-gas-heater-decision.md): the open hardware or software choice.
- [Manual reference](report/reference_files/ROOM_ENVIRONMENT_SAFETY_CONTROL_MANUAL_REFERENCE.md): course requirements and source pointers.
- [Python requirements](requirements.txt): package versions.

History only (15 to 19 November 2026, not current guidance): the [implementation plan](report/reference_files/ROOM_ENVIRONMENT_SAFETY_CONTROL_PROJECT8_IMPLEMENTATION_PLAN.md). The former human guide and Linux handoff were folded into this file and removed on 27 November 2026.
Older preparation notes and component checklists describe the state before the recorded Linux sessions.
Do not repeat completed checks without a change, failure or specific open concern.

## Online access (opt-in, sign-in needed)

Monitoring, alerts and the local alarm never depend on the internet. Online access starts only on request. Install `cloudflared` separately. Then make the first admin user. The command asks for an 8-digit PIN. The PIN is stored as a hash in the git-ignored `src/config/online_users.yaml` (file mode 600):

```text
python src/dashboard.py --add-user NAME --role admin
python src/dashboard.py --online
```

`--online` also serves the online origin on 127.0.0.1:5001 and starts a Cloudflare quick tunnel to it. The random `trycloudflare.com` link changes on each start and appears on the System page (with Copy link) on this computer. Everyone who opens the link must sign in with a user name and an 8-digit PIN. Without sign-in, pages go to the sign-in page and data calls answer 401. An open page then says "Signed out · sign in again". A sign-in lasts 8 h (`online_session_hours`). The sign-in is limited for each client, for each user name and in total.

Roles: **viewer** sees the pages. **nurse** also uses Silence, Acknowledge, occupancy and the patient limits (change, Remove limit). **admin** also manages users and rooms. Each control checks the role on the server. On this computer there is no sign-in: it counts as admin, and events say "by local". Events name the user, for example "Alarm silenced by anna (online)".

Users page (`/users`, admin only, also online): add a user, remove a user, reset a PIN. Online, the admin enters their own PIN again before each change. Each change is an event. The last admin cannot be removed. Terminal commands for the same (the first admin, or a dashboard that does not work): `--add-user NAME --role ROLE`, `--remove-user NAME`, `--reset-pin NAME`, `--list-users`. The session key stays in `src/config/online_secret.yaml`; the code only reads `secret_key` from it and ignores an old `password_hash` (the shared password is gone). Without the file, the session key lives until `dashboard.py` stops. Without an admin user or without `cloudflared`, the local dashboard still runs and the System page says why online access is off or failed. Stop online access by stopping `dashboard.py`. Port, program path and sign-in lifetime are in `src/config/runtime.yaml`. Design: [online access](report/design_notes/superpowers/specs/2026-11-19-online-access-design.md).

### Remove limit and Add limit

On the Patient limits page each measurement is a range (lower and upper field, with a **Remove limit** button) or "No limit" (with an **Add limit** button). The buttons only change the row on the page. The change applies only when you press **Save limits**. A save that takes away a limit that is in force asks first ("Remove the humidity limit? No humidity alerts will be raised."). Each removed limit is one event, for example "Humidity limit removed (was 50-60 %) by anna (online)". Only nurse, admin and the local dashboard may do this; a viewer cannot. Without JavaScript, blank fields still switch a limit off.

### Rooms page

`/rooms` (admin; on this computer, and online for admins) lists the rooms, the boards and the cameras that are plugged in (by their stable `/dev/serial/by-id/...` and `/dev/v4l/...` names, `video-index0` only). A device that a room uses shows "In use by <room>" and cannot be chosen. Add a room (name, board or simulated, camera or none) and Remove a room there. The limit is `max_rooms` (`src/config/system.yaml`). Online, an admin enters their own PIN again for each change. **Check camera** takes one picture and says if a person is in it. **Preview** shows the live picture for `camera_preview_s` seconds (`runtime.yaml`, 60). It is only on this computer, it is refused online and for a camera that a room uses, and the pictures are never saved. Adding, removing and each preview are events. The monitor starts or stops the room at its next fault check (5 s).

## Dashboard

The dashboard has an All rooms page (`/`) and, for each room, five pages (`/room/<id>/`): Overview, Trends, Events, Patient limits and System. The All rooms page shows one card for each room in alarm order (red, amber, calm), with the name, state, temperature, humidity, dust and occupancy. One click opens the pages of that room. Every page of a simulated room shows "SIMULATED". Silence, Acknowledge, occupancy and limits act on the room whose page you use, and on no other room. A room that does not exist (or was removed) gives "not found". `GET /api/rooms` returns the cards. `GET /api/room/<id>` returns the data of one room. Each room page refreshes every 5 s. It shows the last monitor update, readings, occupancy, trends for 24 hours, 7 days and 30 days, caregiver alerts with limit, value and duration, pending breaches, the latest 50 events (with paging), a patient limits form, the communication acknowledgment control and the local alarm state with a "Silence alarm" button. Trend points are averages with minimum and maximum (1 minute, 10 minutes or 1 hour). Pressure, gas resistance and dust voltage are charted as system details and have no limit. Pressure is shown on the System page, not on the Overview. Air quality (an index from the dust sensor) and the dust estimate are shown with a word and an "estimate" label. The Trends page has a chart for each. Pressure and the Bosch index are on the System page. `GET /api/room/<id>` returns all of this in one response. The dashboard accepts requests only for `localhost` and `127.0.0.1` and rejects cross-site form posts. Patient limits are saved beside the room's database in its `.profile.yaml` file (`room-<id>.profile.yaml`). Valid changes take effect at the next monitor update. If the file is invalid, the monitor keeps its last valid profile and shows a profile error. The dashboard is checked with the simulator and screenshots, and on 20 November 2026 with the board (pages and the room API HTTP 200, one room at that time).

**Not watched.** If the monitor status is older than `not_watched_after_s` (60 s, `runtime.yaml`), every open page shows a full red cover: "Monitor not recovered since HH:MM · the patient is not watched · check the room". It has no close button and makes no sound. The browser tab title starts with "⚠ NOT WATCHED". The cover goes away when a new status arrives. It also shows for an old status that is valid. It cannot show on a frozen computer's own screen after the freeze, so a second device with the online page is the only watch for that case.

## Sharp dust sensor

The GP2Y1010AU0F path gives an independent dust voltage and status. The host converts the voltage to an estimated concentration in µg/m³ with Sharp's typical sensitivity and an automatic clean-air baseline. See [wiring, plan, calibration and verification](report/design_notes/SHARP_DUST_INTEGRATION.md).
The dust pins are GPIO5 (analog input) and GPIO4 (LED drive). GPIO4 drives the sensor LED directly, and LOW turns it on (measured 25 November 2026). With this polarity in the firmware, the sensor read 892.7 to 1135.0 mV on the board on 25 November 2026. The LED pulse timing is not checked on an oscilloscope.

## Local alarm

The host commands a local alarm on the ESP32 over the serial link: `ALARM,0` (off), `ALARM,1` (LED only) or `ALARM,2` (LED and buzzer). The board replies `{"type":"alarm","state":<n>}` after it applies a command, and once at start-up. The levels are in [Alerts and states](#alerts-and-states).

The sketch reads commands without blocking, at most 64 bytes per loop pass. It drives a red LED on GPIO10 (active high) and the buzzer module on GPIO13 (a 1700 Hz tone). The onboard RGB LED stays off. Alarm failures never delay readings, fault checks or the status. In the demo the simulated board echoes each command.

## Bosch calibration state

Bosch's BSEC library learns the room's normal air over hours. Its IAQ accuracy goes from 0 to 3. The board keeps this learned state only in RAM, so a reset or a power cut loses it. The laptop keeps a copy in a file (user decision, 20 November 2026). See the [design](report/design_notes/superpowers/specs/2026-11-20-bsec-state-on-laptop-design.md).

- Save: the board sends its state only at IAQ accuracy 3. It sends the first time accuracy reaches 3 after start, then every 6 hours while accuracy is 3. Six hours is Bosch's standard interval, from Bosch's example sketch `basic_config_state.ino` (`STATE_SAVE_PERIOD`, 360 minutes).
- File: the monitor writes `<database name>.bsec_state.json` next to the database, for example `room.bsec_state.json` or `room-demo.bsec_state.json`. It writes a temporary file and renames it, so a crash never leaves a half-written file.
- Restore: at start the board asks for the state after `setConfig` and before it subscribes to outputs (Bosch's example order). It waits up to 10 s and still applies `ALARM` commands. The monitor replies `BSEC_STATE,<hex>` when the file exists and its BSEC version matches the board's. Otherwise it replies `BSEC_STATE,NONE` and logs the reason: no saved state, version mismatch, or file damaged. With no reply in 10 s the board starts without a state.
- I2C bus restart (25 November 2026): before a bus restart, a running sensor copies its state to RAM. The board puts it back after the restart, without the laptop. When it has no RAM copy, it asks the laptop as at start.
- If the board cannot read its state to save it, it prints the error `bsec_state_save_failed` and tries again after 60 seconds. The monitor logs it as a `bsec_state_save_failed` event, not as a sensor error. The monitor also logs this event when the laptop cannot write the state file. The event message tells the two causes apart.
- Events: `bsec_state_saved`, `bsec_state_sent`, `bsec_state_not_sent`, `bsec_state_restored`, `bsec_state_restore_failed` and `bsec_state_save_failed`. The Events page shows them under "Bosch calibration".
- The System page has a "Bosch calibration" row: "Bosch calibration saved: <time>, accuracy 3" or "Bosch calibration not saved yet", with the result of the last board request.
- In `--demo` the simulated board asks for the state at start and sends one stand-in state (not a real Bosch state) after 60 s.

Status: compiled and host-tested. The firmware with this feature has run on the board since 25 November 2026. On 25 November the board reached accuracy 3 and saved its state at 02:41:50 (`room.bsec_state.json` in the `wt-sensor-fixes` checkout, git-ignored). That state comes from a stuck gas reading, so it has no meaning for air quality. After the I2C bus restart at 02:50:00 the board restored the state from its RAM copy, with no laptop request. A restore from the laptop file after a board start is not checked. Opening the CH343 port does not reset the board (20 November 2026), so starting `monitor.py` does not cause a restore. The board asks only when it starts.

## Behavior to preserve

The monitor loads technical settings at startup.
The initial communication wait begins when the monitor starts.
Recognized readings, sensor errors and dust lines count as communication.
Incomplete readings retain the previous complete measurements and their original receipt time.
Ignored input does not reset communication timing.
Alarm replies do not count as communication. The host asks for them, so they must not hide a stopped measurement stream.
The BSEC state lines (`bsec_state`, `bsec_state_request`, `bsec_state_restored` and the `bsec_state_save_failed` error) do not count as communication either.
The board's `i2c_bus_restarted` line is an error line. The host treats it as a BME680 sensor error, so it starts the sensor-error wait. Three good readings in a row clear it.

Missing communication raises a communication alert.
Communication recovery ends the alert: the LED goes off, and the dashboard keeps a restored row.
A person must acknowledge that row on the dashboard.
The dashboard cannot acknowledge during an outage.
The monitor applies the acknowledgment at its next fault check. The event history records the cleared alert when contact returns, and the acknowledgment later.
Restarting the program is not a recorded acknowledgment.

Repeated sensor errors do not restart the sensor-error waiting period.
Three valid readings in a row clear the sensor alert automatically (`sensor_clear_readings`). An error or an incomplete reading in between sets the count to zero.
Sensor-error time pauses when communication times out.
The program retains separate communication and sensor alert states.

Bosch controls the selected three-second low-power acquisition interval.
Python does not use a fixed warm-up countdown.
Warm-up and calibration labels describe Bosch reports.
They do not establish certified calibration or room safety.
Gas status becomes unavailable during communication loss or invalid current measurements.
Raw gas resistance is not a calibrated pollution concentration or air-quality index.

## Air quality, dust estimate and system limits

Decision of 15 November 2026. It replaces the earlier rule that gas resistance and dust voltage are raw signals only. Raw gas resistance and dust voltage stay stored and shown as system details.

- The Air quality tile shows an index (a whole number) and an EPA category word, worked out from the dust estimate. It carries the note "from dust sensor". It follows the dust state: it shows "establishing baseline", with no value, until the baseline exists. The index table is the US EPA PM2.5 table in `src/config/system.yaml` (`dust_index.breakpoints`, with its source and date). The dust value is cut to 1 decimal and the index uses the EPA equation. Above 325.4 µg/m³ the top slope goes on. The Dust tile uses the same table for its word, so the two tiles never disagree. The Sharp sensor is not a true PM2.5 sensor, so the index is a rough estimate.
- The Bosch index (0 to 500, accuracy 0 to 3) is on the System page, with "Not available: gas sensor fault" while the gas fault lasts. It has no tile, no chart and no alert.
- Dust is an estimated concentration in µg/m³ with a word level, labelled "estimate". It shows "establishing baseline", with no value, until the baseline exists.
- `dust.disconnected_below_mv` (default 100 mV) is a required key in `src/config/system.yaml`. A dust voltage below it, a 0 mV reading, or the board's `dust_input_at_zero` report all count as "no reading". After 120 s (the sensor timeout) with no reading at or above it, the page says not connected.
- The dust limit is system setup in `src/config/system.yaml`, not dashboard controls. It has an upper limit and a hold time. The shipped file writes `no_limit` for both (`upper_limit` and `hold_s`). `null` is refused. The project supplies no values. The Sharp sensitivity is not checked against a datasheet on this machine.
- The dust alert is the only air quality alert. It follows the patient-limit rule (sustained, occupied, current reading), sounds the buzzer and can be silenced. A missing baseline pauses that check, with a stated reason. The Trends page has two charts: Air quality (index, worked out from the stored dust series when the page asks, nothing extra is stored) and Dust (µg/m³).
- `monitor.py --demo` uses a demonstration dust limit (100 µg/m³ for 30 s) so the simulator shows the alert. They are not recommendations.
- The patient profile has an optional short label, for example "Bed 3", set in the limits form. It has at most 40 characters and no line breaks. No patient name is stored.
- Only temperature and humidity can have patient limits. Pressure, gas resistance and dust voltage cannot. Pressure depends on the height of the place and on the weather, so no value is "correct". Each enabled measurement has a lower and upper limit. One sustained duration applies to all, and no value is selected for real use.
- Alert text states the measurement, direction, configured limit, value and duration. A breach that has not yet lasted the sustained duration shows as pending. An alert that stops for another reason logs that reason: changed limits, occupancy that is not confirmed or readings that are no longer current.
- Frames of the camera stay in memory and are never saved.
- With the BME680 on the bench, the index reached accuracy 3 on 25 November 2026 and shows as current, but it had no meaning while the gas reading was stuck. Since 28 November 2026 the monitor shows it as "Not available: gas sensor fault". See [BME680 gas: decision](#bme680-gas-decision).

See the [design](report/design_notes/superpowers/specs/2026-11-15-air-quality-dust-label-design.md).

Patient limits apply to temperature and humidity. Each enabled measurement has a lower and upper limit. One sustained duration applies to all.
The project supplies no patient limits. The demo example limit applies only to the simulator.
A patient-limit alert starts when a breach lasts the sustained duration. It ends only when the value is a margin inside the limit for the clear time (see the alerts table). A new alert needs the full sustained duration again.
Patient-limit alerts require occupied status and a fresh BME680 reading at most ten seconds old (`reading_gap_limit_s`).
Occupancy that is not "occupied" (including a camera fault) restarts the timer. A stale reading or a gap of more than ten seconds restarts the timer of a breach that has no alert yet. A running alert stays until fresh readings pass the clear rule.
A changed profile restarts all timers. An invalid profile file keeps the last valid profile and shows a profile fault.
Communication, BME680, dust, camera and profile fault alerts do not depend on occupancy for their start. In an empty room (no person seen, or a manual "Not occupied") they show on the dashboard and do not light the LED.

Technical settings load once at monitor start. Patient profiles apply while the monitor runs. The settings loader checks these rules: `status_stale_after_s` must exceed `fault_check_interval_s` plus the poll interval, `dashboard_refresh_s` must not exceed `status_stale_after_s`, `alarm_confirm_timeout_s` must exceed the poll interval, `readings_retention_days` must be 1 to 30, and `events_retention_days` must be 1 to 90. The two board constants `ROOM_BSEC_STATE_SAVE_MS` (6 h) and `ROOM_BSEC_STATE_WAIT_MS` (10 s) are fixed in the firmware.

The timing values are optional keys in `src/config/runtime.yaml`. An older three-key file still loads with the defaults. Demo mode uses the same defaults. The dashboard reads the effective values from the monitor status.
Laptop YAML does not control ESP32 acquisition timing.
Firmware configuration commands remain future work.

## Known limitations

- BME680 gas element fault (bench tests 27 and 28 November 2026). On this module the gas element reads open-circuit when the heater is at temperature. `gas_ohms` is then 12917166 Ω (the raw gas ADC is 0). The monitor marks the Bosch index as unavailable after 3 fresh readings within ±2 Ω of that value. The dashboard shows "Not available: gas sensor fault", the Bosch index on the System page shows the fault, and the System page shows the gas sensor as faulty. The fault clears only after 20 fresh readings in a row outside that window. A reading inside the window during that run restarts the count. Temperature, humidity and pressure are valid. The constants are in `air_quality.py`.
- Dust and index words follow the EPA table (Good up to 9.0 µg/m³, then Moderate, Unhealthy for Sensitive Groups, Unhealthy, Very unhealthy, Hazardous). The Sharp sensor is not a true PM2.5 sensor. Treat the value as a rough dust estimate.
- The BME680 gas element of this module is faulty (confirmed 28 November 2026). The Bosch index is therefore not usable with this module. See [BME680 gas: decision](#bme680-gas-decision).
- The Bosch index reaches accuracy 3, but it has no meaning while the gas reading is stuck. The monitor now detects the stuck value (see the gas element fault above) and shows the Bosch index on the System page as "Not available: gas sensor fault". The gas sensor decision is made: the fault stays and the index stays unavailable (28 November 2026). `src/tools/sensor_check.py` still reports the stuck gas.
- Open issue: the BME680 loses contact on the I2C bus when the wires or module are touched. On 25 November 2026 it dropped off the bus twice (the firmware restart recovered it once). On 27 November the sensor gave no ACK on two boards, and reseating the jumper wires fixed it (user). On 28 November readings paused for up to 11 s when the module was touched. In the long run on 28 November the sensor was off the bus from 18:08:05 to 18:16:44 (8 min 39 s). Inference: a poor contact. The next step is soldering or fixing the wires (a person).
- A patient fully under a blanket is not detected automatically. YOLOX missed a person under a blanket in every frame on 27 November 2026 (0/12 twice) and found 4/12 on 20 November. The user accepted this limitation on 27 November 2026 and chose no hardware change. The caregiver sets "Occupied" by hand. That setting starts the camera hold. A missed patient gives "No person seen", and limit alerts then pause. YOLOX found a seated person in 9/12 frames.
- The detector cannot tell the patient from a visitor. Any person in view counts.
- The occupancy feature is merged to `main` and pushed (27 November 2026, commit `7c362f0`). A 34-minute run with the real board and camera was done on 28 November 2026 (see the hardware table). Seated and partly covered people in a real room are not checked.
- In a room without a camera, Automatic occupancy stays "No camera configured". Limit alerts can start only while a manual "Occupied" setting applies.
- Readings older than 30 days and events older than 90 days are deleted hourly. The event list shows the latest 50 events and pages to older ones.
- The independent notification path is a local LED and buzzer on the ESP32, commanded by the host over USB. The LED lit as commanded on 20 November 2026. No buzzer is connected now. GPIO7 and the buzzer polarity are not checked on hardware.
- When the USB link is down the host cannot command the LED or buzzer. The dashboard then shows the alarm as unreachable. The board keeps the last level with no time limit and does not blink.
- With the direct dust LED wiring, GPIO4 is not yet an output during reset and boot, before `beginDust()` runs. The GPIO4 voltage and current are not measured.
- The dust estimate uses a typical sensitivity and an automatic baseline. It is not PM2.5, an official index or a calibrated concentration. It is not checked against a reference instrument.
- The air quality index comes from the dust estimate with the EPA PM2.5 table. The dust sensor is not a true PM2.5 sensor, and the estimate is not checked against a reference.
- The monitor does not lock the serial port. Two programs on one port each get only part of the lines. `src/tools/sensor_check.py` refuses to run when another program holds the port.

## Decisions (15 November 2026)

- Board: ESP32-S3 with an N8R2 module. Correction, 17 November 2026: esptool shows the connected board is an N16R8-type module (16 MB flash, 8 MB embedded PSRAM), not an N8R2. Pins: I2C SDA GPIO8, I2C SCL GPIO9, dust analog input GPIO4, dust LED drive GPIO5, alarm LED GPIO6, and buzzer module GPIO7. Correction, 20 November 2026: the dust pins were swapped to match the wiring: dust analog input GPIO5, dust LED drive GPIO4. Correction, 20 November 2026: the alarm LED is now the onboard RGB LED (GPIO48 by default), not GPIO6. Correction, 25 November 2026: the dust LED drive GPIO4 is wired directly to sensor pin 3, so LOW turns the LED on (measured). The firmware had assumed an NPN driver (HIGH on). `ROOM_DUST_LED_ACTIVE_LOW` in `src/firmware/bsec_board_config.h` now sets the polarity. It is `true` for the wiring in use. Correction, 29 November 2026: an I2C scan found the BME680 only with SDA on GPIO9 and SCL on GPIO8, so the firmware now uses those pins. The buzzer is an HW-508 module on GPIO13 with a 1700 Hz PWM tone.
- Completion work builds on this branch. The dust sensor stays.
- Primary dashboard viewer: a caregiver at a desk screen.
- Notification: a local ESP32 buzzer and LED. The buzzer sounds for limit alerts only (patient limits and the dust system limit). System faults light the LED and show on the dashboard without sound.
- A dashboard "Silence alarm" button stops the buzzer for that alert. The LED stays on until the condition clears. The silence is logged. A new alert sounds again.
- Buzzer part: a 3-pin buzzer module driven from one GPIO (GPIO7 on the ESP32-S3). Correction, 20 November 2026: no external alarm LED and no buzzer are connected. The alarm LED is the onboard RGB LED. GPIO7 drives nothing for now.
- Raw readings are kept for 30 days and events for 90 days (changed 29 November 2026; before, 7 days and no limit).
- The dashboard is redesigned as five pages (Overview, Trends, Events, Patient limits, System).
- Air quality was shown as Bosch's index and dust as an estimated concentration, both with words (since 29 November 2026 the Air quality tile is an index from the dust sensor). The dust limit is system setup. The profile has a short label. Implemented on 15 November. This replaces the earlier raw-signals-only rule.

Later decisions are in the dated designs under `report/design_notes/superpowers/specs/`: dust disconnect and alarm link (20 November), BSEC state on the laptop (20 November), occupancy detector and override (20 and 23 November, implemented and merged to `main` 27 November), sensor check (25 November) and the BME680 gas heater (25 November, decided 28 November: see [BME680 gas: decision](#bme680-gas-decision)).

Decision 27 November 2026: no hardware change for occupancy. A patient fully under a blanket is not detected automatically. The caregiver sets "Occupied" by hand.

## Submission to-do (do at the end)

Source: the course "Case-Study Submission & Presentation Guide". Do these after the last project change, before the zip.

Missing:

- `report/report.md`: write the report, 6 to 10 pages, with the 9 sections (problem, background, how it works, hardware and software, decision logic, setup, testing and results, limitations and ethics, what we learned) and references.
- `report/figures/`: add an architecture diagram and at least one results figure.
- `demo/`: add screenshots (dashboard, an alert, the alarm) and a 2 to 3 minute screen recording, or a link to it.
- `presentation/`: add `slides.pdf` and the editable source.
- `data/`: add a short recorded sample of serial lines (no patient data).
- README: put these sections in this order: title and one-liner, what it does, hardware needed, software and setup, how to run, how to run the demo, how to run the tests, configuration, limitations and safety, credits (group members, case-study number). The guide wants a stranger to run the demo from the README alone.
- `config.example.yaml`: the guide asks for one. The config files hold no secrets, so add the file or a one-line note that says so.
- Name: the zip and its top folder must be `GroupXX_<CaseStudyName>` (group number not yet known).
- `tests/test_output.txt`: run the tests again after the last change and save the output.
- Peer test: another group runs the demo from the README alone. Fix the README where they get stuck.

Too much (remove from the submission or move to the report):

- `report/design_notes/superpowers/`: 36 plan and spec files written for the AI assistant. Remove, or keep only the specs this README links to.
- `report/reference_files/`: remove the manual reference, the implementation plan and the VIGIL comparison. Keep the `LINUX_VERIFICATION_*` records as test evidence.
- `DESIGN.md` and `.impeccable/`: design-tool files. Leave them out of the zip.
- `handoff.md` and `PRODUCT.md`: session notes, not in git. Leave them out of the zip.
- README sections "Decisions", "Remaining work" and "Behavior to preserve": development history. Move them to the report or delete them.

## Remaining work

1. Done 28 November 2026 (decided): BME680 gas. The gas element is faulty. No hardware option is open and no software fix is planned. See [BME680 gas: decision](#bme680-gas-decision). Only a new module would change this; then run `src/tools/sensor_check.py` again.
2. Done 28 November 2026 (decided): the dashboard shows the Bosch index as "Not available: gas sensor fault" while the gas is stuck (commit `f1d34d5`). The confirmation of a BSEC restore from the laptop file after a power cycle is not planned: the index has no meaning on this module. The save and the RAM restore happened on 25 November.
3. BME680 contact on the I2C bus: a person solders or fixes the jumper wires (27 and 28 November: reseating the wires fixed a missing ACK, but readings still paused up to 11 s when the module was touched). In the long run on 28 November the sensor was off the bus from 18:08:05 to 18:16:44. Then check a long run without gaps.
4. Identify the ESP32-S3 board model. Run the rest of the hardware checklist in the [firmware guide](src/firmware/README.md#hardware-checklist).
5. Dust hardware follow-ups (also the floating-input note above): check the LED pulse width (0.32 ms), the sample point (0.28 ms) and the 10 ms period on an oscilloscope. Measure the GPIO4 voltage and current with a meter, also in the boot window before `beginDust()`. Check a real dust disconnect: with the divider wired and no sensor, the input reads below 100 mV.
6. Done 28 November 2026: the long run with the real board and camera, 18:05:53 to 18:39:36, with no communication alerts and occupancy working (see the long-run row in the [hardware and status table](#hardware-and-status-25-and-28-november-2026)). Occupancy is merged to `main` and pushed (27 November 2026, commit `7c362f0`). Remaining: check seated and partly covered people in a real room. A patient fully under a blanket is an accepted limitation (27 November 2026). No other detector or sensor is planned.
7. Agree on real patient limits for any demonstration.
8. Check the local alarm buzzer when one is connected: GPIO7 free, buzzer polarity, and whether it needs a tone.
9. Check the five-page dashboard with the real board and sensors over a longer run.
10. Check the Sharp sensitivity against the datasheets.
11. Done 20 November 2026: online access with a signed-in control request through a real tunnel. Save limits, silence alarm and acknowledge were refused without sign-in (HTTP 403) and accepted after sign-in (HTTP 303).
12. Demonstrate the complete system with actual hardware.
13. Small follow-up in a code comment (dated text, no behaviour change): `src/firmware/bsec_board_config.h` line 10 still says "Not yet checked against the physical board". No check against the board is recorded. (The `GAS_NEXT_STEP` text in `src/tools/sensor_check.py` was changed on 28 November 2026.)
14. Done 28 November 2026: dust response test with real dust (bench log `dusttest2-monitor.out`, outside the repository; test config baseline_min_s 120). Before the dust cloud the band was clean (1 to 36 µg/m³, baseline 800.6 mV). A small dust cloud at 13:17:03 gave 1659 mV, 172 µg/m³ (very high) for one 3 s record, then raised for about 15 s, and clean again from 13:17:18. The baseline stayed at 800.6 mV for the whole run. An earlier run at 12:57 lost the band because one lost dust record reset the baseline; fixed in commit 23a5280 (`baseline_gap_s`, 60 s).

Steps that need a person (a meter, an oscilloscope, new parts, a person in front of the camera) are reported here. They are not scheduled.

Follow the course requirements and approved project decisions.
Preserve the existing environment and required dependencies.
Do not recreate the removed setup installer.
Ask before adding unspecified dependencies, algorithms, services or hardware procedures.
Use the [VIGIL comparison](report/reference_files/VIGIL_COMPARISON.md) for verified reference behaviour.
The original course PDFs and VIGIL archive are not included in this repository.

## How this project differs from VIGIL

VIGIL is the reference program for camera-based bed posture and fall monitoring. This project monitors room conditions and uses the camera only for occupancy.

| Topic | VIGIL reference | This project |
|---|---|---|
| Main input | Camera posture classifications | BME680 and dust measurements, plus camera occupancy |
| Uncertain input | Occlusion keeps the last committed state | An incomplete reading keeps the last complete values and time |
| Configuration | Loads settings at start | Technical settings load at start. Patient profiles change during monitoring. |
| Gas warm-up | No equivalent | Python reads Bosch status reports. |
| Communication acknowledgment | Recorded in the database | The dashboard writes a request to SQLite. The monitor applies it. |
| Monitoring and dashboard | Separate components | The same split. The monitor writes SQLite and the dashboard reads it. |

Do not copy VIGIL's posture thresholds, Jetson wiring, installer, security issue or alarm lifecycle. The original VIGIL source is not in this repository.
