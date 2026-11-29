#pragma once

// I2C bus restart rule for the BME680. Pure C++11: no Arduino dependency.
// src/firmware/tests/test_bus_recovery.cpp checks it.
//
// Measured 25 November 2026: the bus stopped answering after the first
// bme68x_init (rc -2 for about 27 s), and Wire.end() + Wire.begin() restored
// it at once. The sketch restarts the bus by elapsed time with this rule.
// The constants are here, not in bsec_board_config.h, so the host test can
// include them (that header requires an ESP32-S3 build).

#include <cstddef>
#include <cstdint>
#include <cstdio>

// No valid reading for this long starts a restart: more than three LP
// intervals of 3 s.
constexpr uint32_t ROOM_BUS_RESTART_AFTER_MS = 10000;
// While the readings stay missing, at most one restart in this time.
constexpr uint32_t ROOM_BUS_RESTART_INTERVAL_MS = 30000;

// True when a bus restart is due. lastGoodMs is the time of the last valid
// reading (or of the last sensor start), lastRestartMs the time of the last
// restart, restartedOnce false until the first restart. Unsigned subtraction
// keeps the rule right across the millis() wrap.
inline bool roomBusRestartDue(uint32_t now, uint32_t lastGoodMs, uint32_t lastRestartMs,
                              bool restartedOnce) {
  if (static_cast<uint32_t>(now - lastGoodMs) < ROOM_BUS_RESTART_AFTER_MS) return false;
  return !restartedOnce ||
         static_cast<uint32_t>(now - lastRestartMs) >= ROOM_BUS_RESTART_INTERVAL_MS;
}

// Result of the ESP-IDF bus reset (i2c_master_bus_reset) before a restart.
// NO_BUS: the core had no master bus handle, so no reset was tried.
enum RoomBusResetResult { ROOM_BUS_RESET_OK, ROOM_BUS_RESET_FAILED, ROOM_BUS_RESET_NO_BUS };

inline const char* busResetName(RoomBusResetResult result) {
  return result == ROOM_BUS_RESET_OK ? "ok" : result == ROOM_BUS_RESET_FAILED ? "failed" : "no_bus";
}

// The restart line. sda_low is the SDA level read before the reset: true means
// the BME680 held the data wire LOW. Returns false (empty string) if it does not fit.
inline bool formatBusRestartLine(char* output, std::size_t capacity, bool sdaLow,
                                 RoomBusResetResult result) {
  if (output == nullptr || capacity == 0) return false;
  output[0] = '\0';
  const int length = std::snprintf(
      output, capacity,
      "{\"type\":\"error\",\"message\":\"i2c_bus_restarted\",\"sda_low\":%s,\"bus_reset\":\"%s\"}",
      sdaLow ? "true" : "false", busResetName(result));
  if (length < 0 || static_cast<std::size_t>(length) >= capacity) {
    output[0] = '\0';
    return false;
  }
  return true;
}
