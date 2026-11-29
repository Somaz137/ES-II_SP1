// Room Environment Safety Control: experimental BSEC LP acquisition.
// Target: ESP32-S3 with 16 MB flash and 8 MB PSRAM (N16R8-type module). Local LED and buzzer alarm.
// Compiled with ESP32 core 3.3.12, BSEC2 1.10.2610 and BME68x 1.3.40408.
// Hardware operation remains unverified.
// Board pins, serial speed and confirmed supply: bsec_board_config.h.
//
// Only the loop task writes Serial (loop(), reportDust(), reportRoomError()
// and the BSEC callback, which runs inside roomSensor.run()). The dust task
// never writes it. Output lines therefore never interleave. Keep it so.
#include <Wire.h>
#include "i2c_retry.h"
#include <driver/i2c_master.h>
#include "bsec_board_config.h"
#include <bsec2.h>
#include "bsec_serial_format.h"
#include "sharp_dust.h"
#include "alarm_command.h"
#include "bus_recovery.h"

const uint8_t roomBsecConfig[] = {
#if ROOM_BME680_SUPPLY_MV == 3300
#include "config/bme680/bme680_iaq_33v_3s_4d/bsec_iaq.txt"
#elif ROOM_BME680_SUPPLY_MV == 1800
#include "config/bme680/bme680_iaq_18v_3s_4d/bsec_iaq.txt"
#else
  0 // The board-config header reports the required configuration error.
#endif
};

Bsec2 roomSensor;
bool roomConfigured = false;
bool roomErrorSent = false;
unsigned long roomLastErrorAt = 0;
const char* roomStartupError = "bsec_initialization_failed";
// Last IAQ accuracy from the BSEC callback, 0 to 3. Only reported in the
// bsec_state line; the host decides when to ask for the state.
uint8_t roomIaqAccuracy = 0;
// I2C bus restart: the host sends I2C_RESTART when it sees no good reading
// (src/board_commands.py). The board only does the restart.
// RAM copy of the BSEC state, taken by getState just before a restart and
// given to setState in the next successful start. Held until that start.
static uint8_t roomHeldState[BSEC_MAX_STATE_BLOB_SIZE];
bool roomStateHeld = false;

// All call sites use constant protocol-safe diagnostics, not arbitrary text.
void reportRoomError(const char* message) {
  const unsigned long now = millis();
  if (roomErrorSent && now - roomLastErrorAt < ROOM_LP_INTERVAL_MS) return;
  Serial.print("{\"type\":\"error\",\"message\":\"");
  Serial.print(message);
  Serial.print("\",\"bsec_code\":");
  Serial.print(static_cast<int>(roomSensor.status));
  Serial.print(",\"sensor_code\":");
  Serial.print(static_cast<int>(roomSensor.sensor.status));
  Serial.println("}");
  roomLastErrorAt = now;
  roomErrorSent = true;
}

void receiveRoomSample(const bme68xData data, const bsecOutputs outputs,
                       const Bsec2 bsec) {
  if (bsec.status != BSEC_OK || bsec.sensor.status < BME68X_OK) {
    reportRoomError("bsec_output_error");
    return;
  }
  const uint8_t required = BME68X_GASM_VALID_MSK | BME68X_HEAT_STAB_MSK;
  if ((data.status & required) != required) {
    reportRoomError("gas_conversion_invalid");
    return;
  }

  RoomSample sample;
#ifdef BME68X_USE_FPU
  sample.temp_c = data.temperature;
  sample.humidity_pct = data.humidity;
#else
  sample.temp_c = data.temperature / 100.0;
  sample.humidity_pct = data.humidity / 1000.0;
#endif
  // Wrapper run() already converts callback pressure to hPa.
  // Recheck this contract if the approved wrapper version differs.
  sample.pressure_hpa = data.pressure;
  sample.gas_ohms = data.gas_resistance;
  // Raw BSEC values. The host decides if they are usable (CR-5.c).
  sample.stabilization = NAN;
  sample.run_in = NAN;
  sample.accuracy = -1;
  sample.iaq = NAN;
  if (outputs.nOutputs > 0) {
    const int64_t cycleTime = outputs.output[0].time_stamp;
    for (uint8_t i = 0; i < outputs.nOutputs; ++i) {
      const bsecData& value = outputs.output[i];
      if (value.time_stamp != cycleTime) continue;
      switch (value.sensor_id) {
        case BSEC_OUTPUT_STABILIZATION_STATUS:
          sample.stabilization = value.signal;
          break;
        case BSEC_OUTPUT_RUN_IN_STATUS:
          sample.run_in = value.signal;
          break;
        case BSEC_OUTPUT_IAQ:
          sample.accuracy = value.accuracy;
          roomIaqAccuracy = value.accuracy <= 3 ? value.accuracy : 0;
          sample.iaq = value.signal;
          break;
        default: break;
      }
    }
  }

  char record[320];
  if (!formatRoomReading(record, sizeof(record), sample)) {
    reportRoomError("measurement_serialization_failed");
    return;
  }
  Serial.println(record);
  roomErrorSent = false;
}

AlarmLineReader roomAlarmReader;
int roomAlarmLevel = 0;
AlarmOutputs roomWrittenOutputs = {false, false};
bool roomOutputsWritten = false;  // False until the first pin write.
bool roomBuzzerReady = false;     // True after ledcAttach succeeds in setup().

// The only place the alarm pins are written. Writes only when the outputs
// change, and always on the first call.
void refreshAlarmOutputs() {
  const AlarmOutputs outputs = alarmOutputs(roomAlarmLevel);
  if (roomOutputsWritten && outputs.led == roomWrittenOutputs.led &&
      outputs.buzzer == roomWrittenOutputs.buzzer) return;
  digitalWrite(ROOM_ALARM_LED_PIN, alarmDriveLevel(outputs.led, ROOM_ALARM_LED_ACTIVE_HIGH) ? HIGH : LOW);
  if (roomBuzzerReady) ledcWrite(ROOM_BUZZER_PIN, outputs.buzzer ? ROOM_BUZZER_ON_DUTY : 0);
  roomWrittenOutputs = outputs;
  roomOutputsWritten = true;
}

void sendAlarmReply(int level) {
  char reply[32];
  if (formatAlarmReply(reply, sizeof(reply), level)) Serial.println(reply);
}

// Called only for a valid command. The level stays until the next valid command.
void applyAlarmLevel(int level) {
  roomAlarmLevel = level;
  refreshAlarmOutputs();
  sendAlarmReply(level);
}

// Prints the BSEC library version as major.minor.major_bugfix.minor_bugfix.
// roomSensor.version is set by roomSensor.begin().
void printBsecVersion() {
  Serial.print(static_cast<unsigned>(roomSensor.version.major));
  Serial.print('.');
  Serial.print(static_cast<unsigned>(roomSensor.version.minor));
  Serial.print('.');
  Serial.print(static_cast<unsigned>(roomSensor.version.major_bugfix));
  Serial.print('.');
  Serial.print(static_cast<unsigned>(roomSensor.version.minor_bugfix));
}

void printStateRestored(bool ok) {
  Serial.print("{\"type\":\"bsec_state_restored\",\"ok\":");
  Serial.print(ok ? "true" : "false");
  Serial.println("}");
}

// Asks the host for the saved BSEC state and waits up to
// ROOM_BSEC_STATE_WAIT_MS for one BSEC_STATE line. ALARM lines are applied
// during the wait. Call after setConfig and before updateSubscription, the
// order of Bosch's example basic_config_state.ino. The wait reads through the
// alarm reader's HostLineReader, so a line cut by the end of the wait goes on
// in loop().
void restoreBsecState() {
  Serial.print("{\"type\":\"bsec_state_request\",\"bsec_version\":\"");
  printBsecVersion();
  Serial.println("\"}");
  const uint32_t start = millis();
  while (static_cast<uint32_t>(millis() - start) < ROOM_BSEC_STATE_WAIT_MS) {
    unsigned used = 0;
    while (used < ROOM_ALARM_MAX_BYTES_PER_PASS && Serial.available() > 0) {
      const int c = Serial.read();
      if (c < 0) break;
      ++used;
      const HostCommand command = roomAlarmReader.host.feed(static_cast<char>(c));
      if (command.kind == ROOM_HOST_ALARM) {
        applyAlarmLevel(command.level);
      } else if (command.kind == ROOM_HOST_BSEC_NONE) {
        return;
      } else if (command.kind == ROOM_HOST_BSEC_STATE) {
        // Bsec2::setState passes BSEC_MAX_STATE_BLOB_SIZE bytes to BSEC, so
        // the bytes after the received state are zero.
        static_assert(ROOM_HOST_STATE_MAX <= BSEC_MAX_STATE_BLOB_SIZE,
                      "A received BSEC state must fit in the setState buffer");
        static uint8_t state[BSEC_MAX_STATE_BLOB_SIZE];
        memset(state, 0, sizeof(state));
        memcpy(state, command.state, command.stateLength);
        printStateRestored(roomSensor.setState(state));
        return;
      }
    }
    refreshAlarmOutputs();
    delay(1);
  }
}

// Sends the BSEC state to the host. Called from loop() after a BSEC_SAVE
// command (the host decides when), outside the BSEC callback. Bsec2::getState
// does not report the state length, so all BSEC_MAX_STATE_BLOB_SIZE bytes are sent.
void saveBsecState() {
  static uint8_t state[BSEC_MAX_STATE_BLOB_SIZE];
  static char hex[2 * BSEC_MAX_STATE_BLOB_SIZE + 1];
  if (!roomSensor.getState(state) ||
      !formatStateHex(state, sizeof(state), hex, sizeof(hex))) {
    // The host asks again after its retry time.
    reportRoomError("bsec_state_save_failed");
    return;
  }
  Serial.print("{\"type\":\"bsec_state\",\"accuracy\":");
  Serial.print(static_cast<unsigned>(roomIaqAccuracy));
  Serial.print(",\"bsec_version\":\"");
  printBsecVersion();
  Serial.print("\",\"state\":\"");
  Serial.print(hex);
  Serial.println("\"}");
}

// Starts the I2C bus and the BME680 with BSEC: begin at 0x76 then 0x77,
// setConfig, state restore, updateSubscription, callback. The state comes
// from the RAM copy when one is held (a restart), else from the host
// (restoreBsecState, which waits up to ROOM_BSEC_STATE_WAIT_MS and services
// ALARM lines). Returns false and reports the error when a step fails.
// Bsec2::begin may be called again on the same object: it reuses its BSEC
// instance and calls bsec_init, which clears the algorithm state; the state
// restore after setConfig puts it back.
// The BME680 I2C read and write for Bosch's driver, with a retry per transfer
// (i2c_retry.h). Unlike the library's own read, a short read is an error.
RoomI2cTarget roomI2cTarget = {&Wire, BME68X_I2C_ADDR_LOW};

int8_t roomI2cReadOnce(uint8_t reg, uint8_t *data, uint32_t length, RoomI2cTarget *target) {
  target->wire->beginTransmission(target->address);
  target->wire->write(reg);
  if (target->wire->endTransmission() != 0) return BME68X_E_COM_FAIL;
  if (target->wire->requestFrom(static_cast<uint16_t>(target->address), static_cast<size_t>(length), true) != length) {
    return BME68X_E_COM_FAIL;
  }
  for (uint32_t i = 0; i < length; i++) data[i] = target->wire->read();
  return BME68X_OK;
}

int8_t roomI2cWriteOnce(uint8_t reg, const uint8_t *data, uint32_t length, RoomI2cTarget *target) {
  target->wire->beginTransmission(target->address);
  target->wire->write(reg);
  for (uint32_t i = 0; i < length; i++) target->wire->write(data[i]);
  return target->wire->endTransmission() == 0 ? BME68X_OK : BME68X_E_COM_FAIL;
}

BME68X_INTF_RET_TYPE roomI2cRead(uint8_t reg, uint8_t *data, uint32_t length, void *intf) {
  RoomI2cTarget *target = static_cast<RoomI2cTarget *>(intf);
  return roomRetryTransfer(ROOM_I2C_TRANSFER_TRIES,
                           [&]() { return roomI2cReadOnce(reg, data, length, target); });
}

BME68X_INTF_RET_TYPE roomI2cWrite(uint8_t reg, const uint8_t *data, uint32_t length, void *intf) {
  RoomI2cTarget *target = static_cast<RoomI2cTarget *>(intf);
  return roomRetryTransfer(ROOM_I2C_TRANSFER_TRIES,
                           [&]() { return roomI2cWriteOnce(reg, data, length, target); });
}

bool beginRoomSensorAt(uint8_t address) {
  roomI2cTarget.address = address;
  return roomSensor.begin(BME68X_I2C_INTF, roomI2cRead, roomI2cWrite, bme68xDelayUs, &roomI2cTarget);
}

bool startRoomSensor() {
  roomConfigured = false;
  Wire.begin(ROOM_I2C_SDA_PIN, ROOM_I2C_SCL_PIN);
  if (!beginRoomSensorAt(BME68X_I2C_ADDR_LOW) && !beginRoomSensorAt(BME68X_I2C_ADDR_HIGH)) {
    roomStartupError = "bsec_initialization_failed";
    reportRoomError(roomStartupError);
    return false;
  }
  if (!roomSensor.setConfig(roomBsecConfig)) {
    roomStartupError = "bsec_configuration_failed";
    reportRoomError(roomStartupError);
    return false;
  }
  if (roomStateHeld) {
    printStateRestored(roomSensor.setState(roomHeldState));
  } else {
    restoreBsecState();
  }
  bsecSensor requested[] = {
    BSEC_OUTPUT_RAW_TEMPERATURE, BSEC_OUTPUT_RAW_PRESSURE,
    BSEC_OUTPUT_RAW_HUMIDITY, BSEC_OUTPUT_RAW_GAS,
    BSEC_OUTPUT_IAQ, BSEC_OUTPUT_STABILIZATION_STATUS,
    BSEC_OUTPUT_RUN_IN_STATUS
  };
  if (!roomSensor.updateSubscription(requested, ARRAY_LEN(requested),
                                     BSEC_SAMPLE_RATE_LP)) {
    roomStartupError = "bsec_subscription_failed";
    reportRoomError(roomStartupError);
    return false;
  }
  roomSensor.attachCallback(receiveRoomSample);
  roomStateHeld = false;
  roomConfigured = true;
  return true;
}

// Restarts the I2C bus and the sensor. A running sensor first copies its
// BSEC state to RAM (a failure only means the host path is used instead).
// When the sensor is not running, an earlier copy stays held.
void restartRoomBus() {
  if (roomConfigured) roomStateHeld = roomSensor.getState(roomHeldState);
  // Core 3.3.12: Wire.begin() does no bus clear. Read SDA, then reset the bus
  // with the ESP-IDF master driver before the restart (CR-6).
  const bool sdaLow = digitalRead(ROOM_I2C_SDA_PIN) == LOW;
  RoomBusResetResult reset = ROOM_BUS_RESET_NO_BUS;
  i2c_master_bus_handle_t handle = static_cast<i2c_master_bus_handle_t>(i2cBusHandle(0));
  if (handle != nullptr) {
    reset = i2c_master_bus_reset(handle) == ESP_OK ? ROOM_BUS_RESET_OK : ROOM_BUS_RESET_FAILED;
  }
  char line[128];
  if (formatBusRestartLine(line, sizeof(line), sdaLow, reset)) Serial.println(line);
  Wire.end();
  startRoomSensor();
}

void setup() {
  // Alarm outputs off before anything slow runs.
  pinMode(ROOM_ALARM_LED_PIN, OUTPUT);
  // The onboard RGB LED can keep a colour from power-on; command it off (CR-9: it is not used).
  rgbLedWrite(ROOM_ONBOARD_RGB_PIN, 0, 0, 0);
  // The buzzer tone runs on LEDC. If the attach fails, the pin stays LOW (silent).
  pinMode(ROOM_BUZZER_PIN, OUTPUT);
  digitalWrite(ROOM_BUZZER_PIN, LOW);
  roomBuzzerReady = ledcAttach(ROOM_BUZZER_PIN, ROOM_BUZZER_TONE_HZ, ROOM_BUZZER_PWM_BITS);
  refreshAlarmOutputs();
  Serial.begin(ROOM_SERIAL_BAUD);
  // Tell the host the board restarted at level 0.
  sendAlarmReply(0);
  beginDust();
  startRoomSensor();
}

void loop() {
  // Bounded and non-blocking. Runs even when the BME680 failed to start.
  pumpAlarmInput(Serial, roomAlarmReader, ROOM_ALARM_MAX_BYTES_PER_PASS, applyAlarmLevel);
  refreshAlarmOutputs();
  reportDust();
  delay(1);
  // The host decides (no good reading for a while) and asks; the board restarts the bus.
  if (roomAlarmReader.restartRequested) {
    roomAlarmReader.restartRequested = false;
    restartRoomBus();
  }
  if (!roomConfigured) {
    roomAlarmReader.saveRequested = false;  // No running sensor, no state to send.
    reportRoomError(roomStartupError);
    return;
  }
  // BSEC decides when to acquire. Do not add a three-second delay here.
  if (!roomSensor.run()) {
    reportRoomError("bsec_measurement_failed");
  }
  if (roomAlarmReader.saveRequested) {
    roomAlarmReader.saveRequested = false;
    saveBsecState();
  }
}
