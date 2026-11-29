# Room Environment Safety Control: report

Course: NVIDIA Edge Computing Bootcamp, Intelligent Healthcare case studies.
Group: TODO (group). Case study number: TODO (group). Members: TODO (group).
Date of this draft: 29 November 2026.

This is a teaching prototype. It is not a medical device. It must not be used to care for a real patient.

## 1. Problem and who it helps

A patient who is ill or weak can be harmed by a room that is too hot, too humid or too dusty. A nurse looks after many rooms. The nurse cannot watch every room all the time. A late alert is a risk. A false alert that comes too often is also a risk, because people stop to trust it.

This project watches the air in up to 3 rooms. It tells a caregiver when a value stays outside a limit for too long. It also tells the caregiver when the system itself cannot be trusted: a sensor has stopped, a cable is loose, or the monitor program has stopped.

Who benefits:

- A caregiver at a desk screen sees all rooms on one page, with the rooms that have alerts first.
- A patient in the room hears a local buzzer and sees an LED when a limit is broken. This works even if the screen is not watched.
- A teacher or student can run the whole system with no hardware, and read how each rule works.

The project does not give any patient limits. A nurse sets them for each room. The limits in the demo are made up.

## 2. Real-world background

The system measures five things and one yes or no answer.

| What | Sensor | Why it matters |
|---|---|---|
| Temperature (C) | BME680 | A room that is too hot or too cold stresses a patient. |
| Relative humidity (%) | BME680 | A room that is too humid or too dry causes comfort and infection problems. |
| Air pressure (hPa) | BME680 | A system detail. It depends on height and weather, so it has no limit. |
| Gas resistance (ohm) | BME680 | A raw signal that Bosch's software turns into an air quality index. See section 9: the gas element of our sensor is faulty. |
| Dust voltage (mV) | Sharp GP2Y1010AU0F | An optical dust sensor. The software turns the voltage into a rough dust estimate (micrograms per cubic metre). |
| Is a person in the room? | USB camera and a person detector | Limits only make sense when someone is in the room. An empty room should not raise a limit alert. |

Two ideas from the domain are worth one sentence each:

- **A sustained breach.** A value that crosses a limit for one second is usually noise. An alert starts only when the value stays outside the limit for a set time. It ends only when the value is a small margin inside the limit for a few seconds. This stops an alert from flickering on and off.
- **Three families of alert.** A communication alert means the board is silent. A sensor alert means a sensor reports errors. A limit alert means a value is outside a limit. They are kept apart, because they need different actions. Only limit alerts sound the buzzer.

The air quality index shown on the dashboard is computed from the dust sensor reading with the US EPA PM2.5 table. The table is in `src/config/system.yaml` with its source. The words (Good, Moderate, and so on) are the EPA category names. They are not project health advice.

## 3. How the system works

![Architecture of the system](figures/architecture.svg)

*Figure 1. One ESP32-S3 board in each room. One central computer runs the monitor and the dashboard.*

The path of one reading:

1. The ESP32-S3 board reads the BME680 (through Bosch's BSEC library, in low-power mode) and the Sharp dust sensor. It sends one JSON line for each reading, about every 3 s, over USB serial. The board only measures. It makes no decision about limits.
2. The monitor (`monitor.py`) reads the lines. `serial_parser.py` sorts each line. `dust.py` works out the dust estimate and a clean-air baseline.
3. One runner for each room applies the rules (section 5): sustained timers, occupancy, fault checks. It decides the alarm level and sends `ALARM,<level>` back to the board.
4. The monitor writes the status and the readings to SQLite. The dashboard reads the same files and shows them. The two programs are separate. The dashboard can stop while monitoring continues.
5. The camera worker takes one picture every 5 s and asks a person detector (YOLOX) if a person is in view. It keeps no picture. It keeps only yes or no.

**The key idea: a thin board and a decision core with a fake clock.** The firmware sends raw values and obeys alarm commands. All rules are in plain Python functions that take the time as an argument. The tests give them a fake clock and made-up readings, so a two-minute timeout is tested in milliseconds. A simulated board (`src/simulated_input.py`) sits behind the same transport interface as the real serial port. So the demo and the real system run the same code.

**Edge and privacy.** All processing is on the central computer in the building. No camera frame leaves the process. The optional online view needs a sign-in, and is off unless started on request. Monitoring and alarms never depend on the internet.

**Target device.** The target is an NVIDIA Jetson Orin Nano as the central computer, with one ESP32-S3 board in each room. The team has no Jetson. The coursework runs on an Ubuntu 22.04 laptop, the same OS as JetPack 6. A Jetson test is a later step, not part of this submission. The code keeps the move easy: settings are in `src/config/`, boards and cameras use stable `/dev/serial/by-id/` and `/dev/v4l/` names, the person detector is behind one interface, and the programs can run as systemd services.

## 4. Hardware and software

**Hardware (room 1, real).**

| Part | Why this part |
|---|---|
| ESP32-S3 board, N16R8-type module, USB through a CH343 bridge | A cheap board with enough memory for the BSEC library. The CH343 bridge gives a stable USB serial link. |
| BME680 on I2C (SDA GPIO9, SCL GPIO8, 3.3 V) | One chip for temperature, humidity, pressure and gas. |
| Sharp GP2Y1010AU0F on GPIO5 (analog, through a 2:1 divider) and GPIO4 (LED drive) | A low-cost optical dust sensor. |
| Red LED on GPIO10 with 220 ohm, HW-508 buzzer module on GPIO13 (1700 Hz tone) | A local alarm that does not need the network. |
| Laptop webcam | Room occupancy. |
| Laptop, Ubuntu 22.04, Python 3.10.12 | The central computer in place of the Jetson. |

Rooms 2 and 3 are simulated boards. Every page of a simulated room shows "SIMULATED".

**Software.** Python 3.10 with Flask (dashboard), PyYAML (settings), numpy and OpenCV (`cv2.dnn` runs the YOLOX person model), pyserial and pytest, all pinned in `requirements.txt`. SQLite stores the data. The board runs an Arduino sketch with Bosch BSEC2 and the BME68x library. `cloudflared` is optional, for online access. The programs can run as systemd services (unit files in `src/deploy/systemd/`, with a watchdog).

**Wiring notes.** The BME680 was found at I2C address 0x76 only with SDA on GPIO9 and SCL on GPIO8, so the firmware uses those pins. The Sharp LED is wired directly to GPIO4, so LOW turns it on. Both facts were measured on the bench, not assumed.

## 5. The decision logic

All rules are in plain language below. The numbers are defaults in `src/config/`.

**Limits.** A nurse sets a lower and upper limit for temperature and humidity for each room, or "no limit". A limit alert starts when a value stays outside the limit for the sustained time. It needs two conditions: the room is occupied, and the reading is current (at most 10 s old). It ends when the value is a margin inside the limit (0.3 C, 2 % RH) for 6 s, or when the room is no longer occupied, or when the limits change. A dust system limit exists in `system.yaml`. It is off as shipped.

**Occupancy.** The camera is checked every 5 s. The room becomes occupied when 75 % of the checks in the last 120 s saw a person. It stays occupied until no check has seen a person for 900 s. A caregiver can set "Occupied" or "Not occupied" by hand. A manual "Occupied" stays until changed. A manual "Not occupied" lasts 15 minutes. If the camera cannot give a good check for 120 s, a camera fault alert starts.

**Faults.** A fault alert starts when no line arrives for 120 s (communication), when the BME680 reports errors for 120 s (sensor), when the dust sensor gives no reading above a 100 mV floor for 120 s (dust), or when the camera fails for 120 s. A fault ends after contact returns, or after 3 good readings in a row. The monitor keeps a "restored" row on the dashboard until a person presses Acknowledge. A fault in an empty room shows on the dashboard but does not light the LED.

**Alarm levels.**

| Level | When | LED | Buzzer |
|---|---|---|---|
| 0 | No alert | off | off |
| 1 | A silenced limit alert, or a fault alert | on | off |
| 2 | A limit alert that is not silenced | on | on |

The host sends the level at each change and again every 5 s, so a board reset is corrected within 5 s. "Silence alarm" stops the buzzer for the alerts shown. A new alert sounds again.

**Dust estimate.** `max(0, sensor_mv - baseline_mv) * 1000 / 5000` micrograms per cubic metre, with Sharp's typical sensitivity. The baseline is the lowest one-minute mean in the last 24 hours. The estimate shows after 10 minutes of unbroken records. The air quality index comes from this estimate with the US EPA PM2.5 table.

**Watching the watcher.** If the monitor stops, no alert can come. So the dashboard shows a full red cover "Monitor not recovered since HH:MM, the patient is not watched" when the monitor status is older than 60 s. Under systemd, the monitor tells the system manager "alive" at each good cycle, and the manager restarts it if this stops (`WatchdogSec=30`).

## 6. Setup and how to run

The [README](../README.md) is the exact recipe: clone, install, run the demo, run the tests, run with the board. Two points a reader must know first:

- The demo and the tests need no board, no camera and no network.
- Three hardware steps are still open on 29 November 2026 and are not claimed as done: the firmware with the alarm LED (GPIO10), the I2C bus reset and the thin-firmware changes is compiled and host-tested but not yet flashed or bench-tested. The systemd install is not yet done on the laptop. The first admin user for online access is not yet created.

## 7. Testing and results

**Without hardware.** The Python test suite (pytest) has 1187 tests. They need no board and no camera. They use a fake clock and made-up serial lines, for example: a 120 s silence gives a communication alert, three good readings end a sensor alert, a limit alert needs the sustained time and an occupied room. Five C++ host tests check the firmware headers (command parsing, serial format, dust sample rule, bus restart line) with `g++` on the laptop. The sample serial lines in `data/` are checked by a test. The saved run is `tests/test_output.txt`.

**Demo.** `monitor.py --demo` and `dashboard.py --demo` run three simulated rooms. Screenshots are in `demo/`:

| Screenshot | Shows |
|---|---|
| ![All rooms](../demo/01_all_rooms.png) | All rooms page, three calm rooms |
| ![Room alert](../demo/03_room_alert.png) | One room with a limit alert and the Silence alarm button |
| ![Trends](../demo/04_trends.png) | The Trends page (history made up for the picture) |
| ![Not watched](../demo/05_not_watched.png) | The red "not watched" cover after the monitor stopped |

**Timing and load (laptop, 29 November 2026).**

![Timing results](figures/results_stress.svg)

*Figure 2. Timing results of the long runs.*

- Three rooms at once (the real monitor in `--demo` with 3 simulated rooms, cleanup every 60 s): each room data file got 1 337 status writes. The largest gap between writes was 3.08 s, and no gap was over 5.5 s. The largest status write took 82.4 ms. So 3 rooms do not slow the status.

- One room, 30 minutes with the real code: the largest gap between status writes was 3.05 s, and no gap was over 5.5 s. The largest status write took 78 ms. The cleanup of old rows ran 87 times in the test and deleted 308 464 old rows. The largest cleanup took 29 ms. These numbers show that cleaning old data does not delay the status.
- Camera check, 20 in a row: median 0.43 s, slowest 0.66 s. That is 13 % of the 5 s interval.
- Source: `report/reference_files/LINUX_VERIFICATION_2026-11-29.md` and the earlier verification records in the same folder.

**On the real board (bench, November 2026).** The serial link, the alarm replies (about 10 ms) and the LED work. Temperature, humidity and pressure arrive every 3.0 s (58 readings in 180 s). The sensors respond: a fingertip gave +6.0 C, a breath gave +14.5 % RH in 9 s, a lift of 1.8 m gave -0.212 hPa (about 1.77 m). Absolute accuracy was not checked, because there is no reference instrument. A 34-minute run with the real board and camera gave no communication alerts, and occupancy worked. A dust cloud gave one very high record and a short alert, then clean air.

**Camera (bench, laptop webcam, 12 frames each, threshold 0.5).** A standing person 12/12, lying 11/12 or 12/12, sitting 9/12, empty room 0/12. A person lying under a blanket was missed (0/12 twice, 4/12 once). The old detector (HOG) did much worse. A MediaPipe test gave false sightings in an empty room, so it was not used.

## 8. Limitations and ethics

**Not a medical device.** This is a teaching prototype. It has no approval, no clinical test and no proof of accuracy. It must not be used for real care. The project supplies no patient limits.

**What it cannot do.**

- The BME680 gas element of our test board is faulty (tests on 25 and 28 November). The Bosch air quality index is therefore not used. The dashboard index comes from the dust sensor with the US EPA PM2.5 table. The Sharp sensor is not a true PM2.5 sensor. The dust value and the index are rough estimates, not checked against a reference instrument.
- A patient fully under a blanket is not seen by the camera. A caregiver must set "Occupied" by hand. The detector cannot tell a patient from a visitor.
- The BME680 loses contact on the I2C jumper wires when they are touched. A person must solder or fix them.
- The real Sharp sensor reads about 870 to 930 mV when it is not connected (a floating input), which looks like a working sensor. The 100 mV floor rule does not catch this case.
- The local alarm needs the USB link. With the link down, the dashboard shows the alarm as unreachable and the board keeps the last level.
- If the central computer freezes, its own screen cannot show an alert. A second device with the online page is the only watch for that case.
- Room 1 only is real. Rooms 2 and 3 are simulated. There is no Jetson test yet. The buzzer sound and the new alarm LED are not yet checked on the bench.

**Privacy by design.**

- The camera frame stays in memory for one check and is never saved. The system stores only yes or no.
- The monitor stores no patient name. The only label is an optional short text like "Bed 3".
- The camera preview on the Rooms page runs only on the local computer, is refused online, and saves nothing.
- Online access is off by default. It needs a user name and an 8-digit PIN (stored as a hash). It has three roles: viewer, nurse and admin. Each control checks the role on the server.
- No secret is in git. The session key and the user file are git-ignored.

**Safety choices.** Faults are never hidden: a silent board is itself an alert. An alarm that was silenced still shows the LED. A reading that is stale is never shown as fresh.

## 9. What we learned

- **Hardware fails in quiet ways.** The gas element returned a plausible but stuck value (12 917 166 ohm) and the Bosch index still reached "accuracy 3". Only a check of the raw value found it. We added a detector for the stuck value. We now show "Not available: gas sensor fault" and base the air quality index on the dust sensor.
- **A loose wire looks like a software bug.** The BME680 dropped off the I2C bus several times. We first tried a software bus restart. It worked once and failed once. The honest result is that the contact needs a soldered fix.
- **Run the right code.** On 25 November a false "Dust alert cleared" event came from running the host from an old branch that lacked the 100 mV floor. We now say in the README to run the host from a checkout that matches the firmware.
- **Decisions belong on the host.** Our first firmware did dust checks, link-lost blinking and timers. Each one was hard to test on the board. We moved them to the host in Python, where a fake clock tests them in milliseconds. The board is now thin.
- **Measure before you design.** A 30-day trend query takes about 3.6 s, so the dashboard caches it for 60 s. A cleanup of old rows could have stalled the status, so we measured it (largest 29 ms).
- **What failed and stays open.** The camera cannot see under a blanket. The BME680 gas sensor is dead. The newest firmware is not yet on the board.
- **Next steps.** Flash and bench-test the newest firmware. Fix the I2C wires. Check the buzzer and LED. Test seated and partly covered people. Move to the Jetson, with a digital dust sensor.

## References

1. Bosch Sensortec. BSEC2 library and BME680 data sheet (revision 1.9). https://www.bosch-sensortec.com
2. Sharp. GP2Y1010AU0F optical dust sensor data sheet. Notes in `report/design_notes/SHARP_DUST_INTEGRATION.md`.
3. U.S. EPA. Technical Assistance Document for the Reporting of Daily Air Quality, the Air Quality Index (AQI), EPA-403/B-26-003, May 2026, Table 6 (PM2.5 breakpoints). https://document.airnow.gov/technical-assistance-document-for-the-reporting-of-daily-air-quailty.pdf
4. Z. Ge, S. Liu, F. Wang, Z. Li, J. Sun. YOLOX: Exceeding YOLO Series in 2021. arXiv:2107.08430.
5. OpenCV Zoo. YOLOX person detection model `object_detection_yolox_2022nov.onnx` (Apache 2.0). https://github.com/opencv/opencv_zoo
6. Espressif. ESP32-S3 Arduino core 3.3.12 and ESP32-S3 datasheet.
7. Flask 3.0.3, OpenCV 4.11, PyYAML, pyserial, numpy, pytest: the pinned packages in `requirements.txt`.
8. NVIDIA. Jetson Orin Nano and JetPack 6 (the target device). https://developer.nvidia.com/embedded/jetson-orin
9. Cloudflare. `cloudflared` quick tunnels (optional online access).
10. NVIDIA Edge Computing Bootcamp. Case Study Submission and Presentation Guide, 2026.

## Appendices

These sections come from the project README. They record the decisions, the rules to keep, and the work that remains.
The full technical description is in the [system reference](reference_files/SYSTEM_REFERENCE.md).

### A. Decisions (15 November 2026)

- Board: ESP32-S3 with an N8R2 module. Correction, 17 November 2026: esptool shows the connected board is an N16R8-type module (16 MB flash, 8 MB embedded PSRAM), not an N8R2. Pins: I2C SDA GPIO8, I2C SCL GPIO9, dust analog input GPIO4, dust LED drive GPIO5, alarm LED GPIO6, and buzzer module GPIO7. Correction, 20 November 2026: the dust pins were swapped to match the wiring: dust analog input GPIO5, dust LED drive GPIO4. Correction, 20 November 2026: the alarm LED is now the onboard RGB LED (GPIO48 by default), not GPIO6. Correction, 25 November 2026: the dust LED drive GPIO4 is wired directly to sensor pin 3, so LOW turns the LED on (measured). The firmware had assumed an NPN driver (HIGH on). `ROOM_DUST_LED_ACTIVE_LOW` in `src/firmware/bsec_board_config.h` now sets the polarity. It is `true` for the wiring in use. Correction, 29 November 2026: an I2C scan found the BME680 only with SDA on GPIO9 and SCL on GPIO8, so the firmware now uses those pins. The buzzer is an HW-508 module on GPIO13 with a 1700 Hz PWM tone.
- Completion work builds on this branch. The dust sensor stays.
- Primary dashboard viewer: a caregiver at a desk screen.
- Notification: a local ESP32 buzzer and LED. The buzzer sounds for limit alerts only (patient limits and the dust system limit). System faults light the LED and show on the dashboard without sound.
- A dashboard "Silence alarm" button stops the buzzer for that alert. The LED stays on until the condition clears. The silence is logged. A new alert sounds again.
- Buzzer part: a 3-pin buzzer module driven from one GPIO (GPIO7 on the ESP32-S3). Correction, 20 November 2026: no external alarm LED and no buzzer are connected. The alarm LED is the onboard RGB LED. GPIO7 drives nothing for now.
- Raw readings are kept for 30 days and events for 90 days (changed 29 November 2026; before, 7 days and no limit).
- The dashboard is redesigned as five pages (Overview, Trends, Events, Patient limits, System).
- Air quality was shown as Bosch's index and dust as an estimated concentration, both with words (since 29 November 2026 the Air quality tile is an index from the dust sensor). The dust limit is system setup. The profile has a short label. Implemented on 15 November. This replaces the earlier raw-signals-only rule.

Later decisions are in the dated designs under `report/design_notes/superpowers/specs/`: dust disconnect and alarm link (20 November), BSEC state on the laptop (20 November), occupancy detector and override (20 and 23 November, implemented and merged to `main` 27 November), sensor check (25 November) and the BME680 gas heater (25 November, decided 28 November: see [BME680 gas: decision](reference_files/SYSTEM_REFERENCE.md#bme680-gas-decision)).

Decision 27 November 2026: no hardware change for occupancy. A patient fully under a blanket is not detected automatically. The caregiver sets "Occupied" by hand.

### B. Behavior to preserve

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

### C. Remaining work

1. Done 28 November 2026 (decided): BME680 gas. The gas element is faulty. No hardware option is open and no software fix is planned. See [BME680 gas: decision](reference_files/SYSTEM_REFERENCE.md#bme680-gas-decision). Only a new module would change this; then run `src/tools/sensor_check.py` again.
2. Done 28 November 2026 (decided): the dashboard shows the Bosch index as "Not available: gas sensor fault" while the gas is stuck (commit `f1d34d5`). The confirmation of a BSEC restore from the laptop file after a power cycle is not planned: the index has no meaning on this module. The save and the RAM restore happened on 25 November.
3. BME680 contact on the I2C bus: a person solders or fixes the jumper wires (27 and 28 November: reseating the wires fixed a missing ACK, but readings still paused up to 11 s when the module was touched). In the long run on 28 November the sensor was off the bus from 18:08:05 to 18:16:44. Then check a long run without gaps.
4. Identify the ESP32-S3 board model. Run the rest of the hardware checklist in the [firmware guide](../src/firmware/README.md#hardware-checklist).
5. Dust hardware follow-ups (also the floating-input note above): check the LED pulse width (0.32 ms), the sample point (0.28 ms) and the 10 ms period on an oscilloscope. Measure the GPIO4 voltage and current with a meter, also in the boot window before `beginDust()`. Check a real dust disconnect: with the divider wired and no sensor, the input reads below 100 mV.
6. Done 28 November 2026: the long run with the real board and camera, 18:05:53 to 18:39:36, with no communication alerts and occupancy working (see the long-run row in the [hardware and status table](reference_files/SYSTEM_REFERENCE.md#hardware-and-status-25-and-28-november-2026)). Occupancy is merged to `main` and pushed (27 November 2026, commit `7c362f0`). Remaining: check seated and partly covered people in a real room. A patient fully under a blanket is an accepted limitation (27 November 2026). No other detector or sensor is planned.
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
Use the [VIGIL comparison](reference_files/VIGIL_COMPARISON.md) for verified reference behaviour.
The original course PDFs and VIGIL archive are not included in this repository.

