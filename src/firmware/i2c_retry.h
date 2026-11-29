// Retry rule for one I2C transfer to the BME680 (no Arduino code, so the host tests can use it).
#pragma once
#include <stdint.h>

class TwoWire;

// The bus and address that the BME680 read and write callbacks use. In this header
// because the Arduino build puts function prototypes above the sketch's own types.
struct RoomI2cTarget {
  TwoWire *wire;
  uint8_t address;
};

// On the bench (29 November 2026) the BME680 missed the first one or two transfers
// after each bus start and after each soft reset; from the third transfer on it
// answered every time. bme68x_init does a soft reset and reads the chip ID at once,
// so without a retry the sensor never starts. The likely cause is the module's CS
// wiring (not proven); this retry hides the fault but does not remove it.
// Returns 0 on the first good transfer, else the last error after `tries` tries.
template <typename Transfer>
int8_t roomRetryTransfer(int tries, Transfer transfer) {
  int8_t rc = transfer();
  for (int i = 1; i < tries && rc != 0; i++) rc = transfer();
  return rc;
}
