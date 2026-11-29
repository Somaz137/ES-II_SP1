// Host test for the Sharp dust per-sample rule (the window decisions are in tests/test_thin_firmware.py). Build on Linux with
// g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_sharp_dust_limits.cpp
#include "../sharp_dust_limits.h"
#include <cassert>

int main() {
  // The largest accepted ADC value maps to the host's largest accepted value.
  assert(ROOM_DUST_MAX_ADC_MV * ROOM_DUST_DIVIDER_RATIO == ROOM_DUST_MAX_SENSOR_MV);
  assert(ROOM_DUST_MAX_SENSOR_MV == 5500);

  assert(dustSampleAccepted(280, 320, 1));
  assert(dustSampleAccepted(300, 340, ROOM_DUST_MAX_ADC_MV));
  assert(!dustSampleAccepted(280, 320, 0));
  assert(!dustSampleAccepted(280, 320, ROOM_DUST_MAX_ADC_MV + 1));
  assert(!dustSampleAccepted(280, 320, 2999));  // Accepted before this step.
  assert(!dustSampleAccepted(301, 320, 1000));
  assert(!dustSampleAccepted(280, 341, 1000));

  // Timing alone, so the task can tell a zero reading from a timing overrun.
  assert(dustTimingAccepted(300, 340));
  assert(!dustTimingAccepted(301, 320));
  assert(!dustTimingAccepted(280, 341));

  // LED logic level (true = HIGH). Active low: on is LOW, off is HIGH.
  static_assert(!dustLedLevel(true, true), "on, active low: LOW");
  assert(!dustLedLevel(true, true));
  assert(dustLedLevel(false, true));
  // Active high (NPN low-side driver): on is HIGH, off is LOW.
  assert(dustLedLevel(true, false));
  assert(!dustLedLevel(false, false));
  return 0;
}
