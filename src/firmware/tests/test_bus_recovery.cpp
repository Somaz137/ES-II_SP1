// Host test for the I2C bus restart rule. Build on Linux with
// g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_bus_recovery.cpp
#include "../bus_recovery.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

int main() {
  assert(ROOM_BUS_RESTART_AFTER_MS == 10000);
  assert(ROOM_BUS_RESTART_INTERVAL_MS == 30000);

  // Never restarted: due 10000 ms after the last good reading, not before.
  assert(!roomBusRestartDue(9999, 0, 0, false));
  assert(roomBusRestartDue(10000, 0, 0, false));
  assert(!roomBusRestartDue(5000 + 9999, 5000, 0, false));
  assert(roomBusRestartDue(5000 + 10000, 5000, 0, false));

  // Restarted and still failing: the next restart waits 30000 ms.
  const uint32_t good = 1000;
  const uint32_t restart = good + 10000;
  assert(!roomBusRestartDue(restart + 20000, good, restart, true));
  assert(!roomBusRestartDue(restart + 29999, good, restart, true));
  assert(roomBusRestartDue(restart + 30000, good, restart, true));

  // A good reading after the restart: not due until 10000 ms after it,
  // even when the restart interval has passed.
  const uint32_t goodAfter = restart + 25000;
  assert(!roomBusRestartDue(restart + 30000, goodAfter, restart, true));
  assert(roomBusRestartDue(goodAfter + 10000, goodAfter, restart, true));

  // millis() wrap-around: decided by the elapsed time.
  const uint32_t nearEnd = UINT32_MAX - 4999;  // 5000 ms before the wrap.
  assert(!roomBusRestartDue(4999, nearEnd, 0, false));  // 9999 ms elapsed.
  assert(roomBusRestartDue(5000, nearEnd, 0, false));   // 10000 ms elapsed.
  const uint32_t restartNearEnd = UINT32_MAX - 9999;   // 10000 ms before the wrap.
  assert(!roomBusRestartDue(19999, nearEnd - 30000, restartNearEnd, true));  // 29999 ms.
  assert(roomBusRestartDue(20000, nearEnd - 30000, restartNearEnd, true));   // 30000 ms.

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
