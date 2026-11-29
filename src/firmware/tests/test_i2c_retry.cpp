// Host test for roomRetryTransfer (i2c_retry.h): a failed I2C transfer is tried again.
#include <cstdio>
#include <cstdint>
#include "i2c_retry.h"

static int failures = 0;
static void check(bool ok, const char *what) {
  if (!ok) { std::printf("FAIL: %s\n", what); failures++; }
}

int main() {
  int calls = 0;
  int8_t rc = roomRetryTransfer(4, [&]() -> int8_t { calls++; return calls <= 2 ? -2 : 0; });
  check(rc == 0 && calls == 3, "two misses, then success on the third try");

  calls = 0;
  rc = roomRetryTransfer(4, [&]() -> int8_t { calls++; return -2; });
  check(rc == -2 && calls == 4, "all tries fail: the last error is returned after 4 tries");

  calls = 0;
  rc = roomRetryTransfer(4, [&]() -> int8_t { calls++; return 0; });
  check(rc == 0 && calls == 1, "a good first transfer is not repeated");

  calls = 0;
  rc = roomRetryTransfer(0, [&]() -> int8_t { calls++; return 0; });
  check(calls == 1, "tries below 1 still make one transfer");

  if (failures == 0) std::printf("test_i2c_retry: all passed\n");
  return failures == 0 ? 0 : 1;
}
