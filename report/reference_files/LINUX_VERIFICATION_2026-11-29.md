# Linux verification — 29 November 2026

Board: ESP32-S3 (N16R8-type) on `/dev/ttyACM0` (CH343). Build options as in the [firmware guide](../../src/firmware/README.md#build-commands). The dust sensor fault (GPIO5 reads 0 V) is out of scope for this record.

## 1. Buzzer: HW-508 module on GPIO13, 1700 Hz PWM

- User fact: the buzzer is an HW-508 module on GPIO13. It needs a 1700 Hz PWM signal.
- Code: `ROOM_BUZZER_PIN = 13`, `ROOM_BUZZER_TONE_HZ = 1700`, 10-bit LEDC duty, 50 % duty while on, 0 % (pin LOW) while off (`src/firmware/bsec_board_config.h`). `refreshAlarmOutputs()` uses `ledcWrite`. `setup()` attaches the pin with `ledcAttach`. If the attach fails, the buzzer stays silent. `ROOM_BUZZER_ACTIVE_HIGH` is removed.
- Five firmware host tests: PASS (g++, `-Wall -Wextra -pedantic`, no warnings). Sketch compile with `--warnings all`: no warnings, 405353 bytes flash, 30600 bytes globals. Upload: all hashes verified.
- Bench: `ALARM,2` for 3 s, then `ALARM,0`. Each command got the matching reply. Not checked: the sound itself. A person must hear the tone at level 2 and silence at levels 0 and 1.

## 2. BME680: I2C pins and a link that is not reliable

Symptom: the product firmware gave only `bsec_initialization_failed` (`sensor_code` -2, communication failure) and `i2c_bus_restarted`. No reading.

Diagnostic sketches (no BSEC), in order:

1. GPIO8 and GPIO9 read HIGH with the internal pull-down on. So the module's pull-ups reach both pins.
2. I2C scan with SDA GPIO8, SCL GPIO9: no device. With SDA GPIO9, SCL GPIO8: 0x76. The same in all five scans, before and after the user swapped the wires.
3. Chip id register 0xD0 at 0x76 with SDA GPIO9, SCL GPIO8: 0x61 (BME680). No answer at 0x77.
4. Chip id read success rate, SDA GPIO9, SCL GPIO8, Wire restarted before each set: 10 kHz 19/20, 100 kHz 20/20, 400 kHz 20/20, steady over 14 passes.
5. In the next tests, a few minutes later, almost every read failed (`requestFrom` returned 0, or `endTransmission` returned 4), before and after a soft reset (0xB6 to 0xE0). One read passed at t = 0 s, then all reads failed for 48 s.

Decisions and results:

- The firmware now uses SDA GPIO9 and SCL GPIO8 (`ROOM_I2C_SDA_PIN = 9`, `ROOM_I2C_SCL_PIN = 8`), to match the wiring. The sensor check message and its test changed to match. Python tests: 914 passed.
- After the flash, the 45 s sensor check still gave no reading (15 × `bsec_initialization_failed`).
- Inference, not proven: a loose or poor contact on the I2C wires. The same read passed in one test and failed in the next, with no code change. The soft reset is not the cause, because reads also failed before it. On 27 and 28 November, loose BME680 wires caused drop-outs, and reseating fixed them.

Next step: reseat or replace the four BME680 wires (3.3 V, GND, SDA to GPIO9, SCL to GPIO8), and keep them short. Then run `src/tools/sensor_check.py --port /dev/ttyACM0 --seconds 180`.

## CR-13: camera check time with a 5 s interval

- Setup: laptop camera by its stable name `/dev/v4l/by-id/usb-Generic_Integrated_Camera_0001-video-index0`, YOLOX person model, confidence 0.5. No monitor running. Other work (a pytest run) used the CPU at the same time.
- Method: 20 full checks in a row, each the same steps as `CameraOccupancy.check_once`: open the camera, read one frame, run the person check, release the camera.
- Result: 20 of 20 frames read. Median 0.43 s, slowest 0.66 s, fastest 0.42 s.
- Verdict: PASS. The slowest check uses 13 % of the 5 s `camera_interval_s`.
