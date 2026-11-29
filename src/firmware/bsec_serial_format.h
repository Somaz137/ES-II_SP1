#pragma once

#include <cmath>
#include <cstddef>
#include <cstdio>

// Raw values only: the host decides what is usable (CR-5.c). A value that is not a finite
// number is printed as null, because NaN is not valid JSON.
struct RoomSample {
  double temp_c;
  double humidity_pct;
  double pressure_hpa;
  double gas_ohms;
  // BSEC_OUTPUT_STABILIZATION_STATUS, BSEC_OUTPUT_RUN_IN_STATUS: as BSEC reported them.
  double stabilization;
  double run_in;
  // BSEC_OUTPUT_IAQ accuracy as reported, or -1 when the board got no IAQ output.
  int accuracy;
  // BSEC_OUTPUT_IAQ signal. NaN when not reported.
  double iaq;
};

// A finite value with the given printf format, else null.
inline void roomRawText(char* output, std::size_t capacity, double value, const char* format) {
  if (std::isfinite(value)) {
    std::snprintf(output, capacity, format, value);
  } else {
    std::snprintf(output, capacity, "null");
  }
}

inline bool formatRoomReading(char* output, std::size_t capacity,
                              const RoomSample& sample) {
  if (output == nullptr || capacity == 0) return false;
  output[0] = '\0';
  char temp[32], humidity[32], pressure[32], gas[32], stabilization[32], runIn[32], index[32];
  char accuracy[16];
  roomRawText(temp, sizeof(temp), sample.temp_c, "%.2f");
  roomRawText(humidity, sizeof(humidity), sample.humidity_pct, "%.2f");
  roomRawText(pressure, sizeof(pressure), sample.pressure_hpa, "%.2f");
  roomRawText(gas, sizeof(gas), sample.gas_ohms, "%.2f");
  roomRawText(stabilization, sizeof(stabilization), sample.stabilization, "%.9g");
  roomRawText(runIn, sizeof(runIn), sample.run_in, "%.9g");
  roomRawText(index, sizeof(index), sample.iaq, "%.2f");
  if (sample.accuracy < 0) {
    std::snprintf(accuracy, sizeof(accuracy), "null");
  } else {
    std::snprintf(accuracy, sizeof(accuracy), "%d", sample.accuracy);
  }
  const int length = std::snprintf(
      output, capacity,
      "{\"type\":\"reading\",\"temp_c\":%s,\"humidity_pct\":%s,"
      "\"pressure_hpa\":%s,\"gas_ohms\":%s,\"bsec\":{"
      "\"stabilization_status\":%s,\"run_in_status\":%s,\"iaq_accuracy\":%s,\"iaq\":%s}}",
      temp, humidity, pressure, gas, stabilization, runIn, accuracy, index);
  if (length < 0 || static_cast<std::size_t>(length) >= capacity) {
    output[0] = '\0';
    return false;
  }
  return true;
}
