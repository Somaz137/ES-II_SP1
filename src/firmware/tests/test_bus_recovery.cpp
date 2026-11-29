// Host test for the I2C bus restart line (the restart rule is in src/board_commands.py). Build on Linux with
// g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_bus_recovery.cpp
#include "../bus_recovery.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

int main() {
  // Restart line: SDA level before the reset, then the reset result.
  char line[128];
  assert(formatBusRestartLine(line, sizeof(line), true, ROOM_BUS_RESET_OK));
  assert(std::strcmp(line,
      "{\"type\":\"error\",\"message\":\"i2c_bus_restarted\",\"sda_low\":true,"
      "\"bus_reset\":\"ok\"}") == 0);
  assert(formatBusRestartLine(line, sizeof(line), false, ROOM_BUS_RESET_FAILED));
  assert(std::strstr(line, "\"sda_low\":false,\"bus_reset\":\"failed\"}") != nullptr);
  assert(formatBusRestartLine(line, sizeof(line), false, ROOM_BUS_RESET_NO_BUS));
  assert(std::strstr(line, "\"bus_reset\":\"no_bus\"}") != nullptr);
  // Too small a buffer: false and an empty string.
  assert(!formatBusRestartLine(line, 20, true, ROOM_BUS_RESET_OK));
  assert(line[0] == '\0');
  assert(!formatBusRestartLine(nullptr, 100, true, ROOM_BUS_RESET_OK));

  std::puts("test_bus_recovery: all passed");
  return 0;
}
