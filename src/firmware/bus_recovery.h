#pragma once

// I2C bus restart line for the BME680. Pure C++11: no Arduino dependency.
// src/firmware/tests/test_bus_recovery.cpp checks it.
//
// Measured 25 November 2026: the bus stopped answering after the first
// bme68x_init (rc -2 for about 27 s), and Wire.end() + Wire.begin() restored
// it at once. The host decides when to restart (src/board_commands.py) and
// sends I2C_RESTART; the board only does it, because only the board can reach the bus.

#include <cstddef>
#include <cstdint>
#include <cstdio>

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
