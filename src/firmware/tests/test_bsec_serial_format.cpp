// Host test for the reading line. Build on Linux with
// g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_bsec_serial_format.cpp
// The board sends raw values; src/gas_readiness.py and tests/test_thin_firmware.py decide.
#include "../bsec_serial_format.h"
#include <cassert>
#include <cstring>
#include <limits>

int main() {
  const double nan = std::numeric_limits<double>::quiet_NaN();
  const double inf = std::numeric_limits<double>::infinity();
  RoomSample sample = {24.0, 45.0, 1005.0, 12000.0, 1, 0, 2, 57.254};
  char output[320];
  assert(formatRoomReading(output, sizeof(output), sample));
  assert(std::strcmp(output,
      "{\"type\":\"reading\",\"temp_c\":24.00,\"humidity_pct\":45.00,"
      "\"pressure_hpa\":1005.00,\"gas_ohms\":12000.00,\"bsec\":{"
      "\"stabilization_status\":1,\"run_in_status\":0,\"iaq_accuracy\":2,"
      "\"iaq\":57.25}}") == 0);

  // Raw: values off the usable range are sent as they are; the host decides.
  sample.iaq = 600.0;
  sample.stabilization = 2;
  sample.run_in = 0.5;
  sample.accuracy = 4;
  assert(formatRoomReading(output, sizeof(output), sample));
  assert(std::strstr(output, "\"stabilization_status\":2,\"run_in_status\":0.5,"
                             "\"iaq_accuracy\":4,\"iaq\":600.00}}") != nullptr);
  sample.iaq = -0.5;
  assert(formatRoomReading(output, sizeof(output), sample));
  assert(std::strstr(output, "\"iaq\":-0.50}}") != nullptr);

  // Only a value that is not a finite number is null (NaN is not valid JSON).
  const double notNumbers[] = {nan, inf, -inf};
  for (double value : notNumbers) {
    RoomSample odd = {24.0, 45.0, 1005.0, 12000.0, 1, 0, 2, 50.0};
    odd.iaq = value;
    odd.stabilization = value;
    odd.run_in = value;
    assert(formatRoomReading(output, sizeof(output), odd));
    assert(std::strstr(output, "\"stabilization_status\":null,\"run_in_status\":null,"
                               "\"iaq_accuracy\":2,\"iaq\":null}}") != nullptr);
  }
  sample.accuracy = -1;  // No IAQ output.
  assert(formatRoomReading(output, sizeof(output), sample));
  assert(std::strstr(output, "\"iaq_accuracy\":null") != nullptr);

  // A measurement that is not a number is sent as null; the host rejects the reading.
  for (int field = 0; field < 4; ++field) {
    for (double bad : notNumbers) {
      RoomSample invalid = {24.0, 45.0, 1005.0, 12000.0, 1, 0, 2, 50.0};
      double* values[] = {&invalid.temp_c, &invalid.humidity_pct,
                          &invalid.pressure_hpa, &invalid.gas_ohms};
      *values[field] = bad;
      assert(formatRoomReading(output, sizeof(output), invalid));
      assert(std::strstr(output, "null") != nullptr);
      assert(std::strstr(output, "nan") == nullptr && std::strstr(output, "inf") == nullptr);
    }
  }

  char shortBuffer[12];
  assert(!formatRoomReading(shortBuffer, sizeof(shortBuffer), sample));
  assert(shortBuffer[0] == '\0');
  assert(!formatRoomReading(nullptr, 0, sample));
  return 0;
}
