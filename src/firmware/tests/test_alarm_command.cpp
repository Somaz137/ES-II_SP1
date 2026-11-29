// Host test for the alarm command core. Build on Linux with
// g++ -std=c++11 -Wall -Wextra -pedantic -Isrc/firmware src/firmware/tests/test_alarm_command.cpp
#include "../alarm_command.h"
#include <cassert>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
// The board config checks for an ESP32-S3 build; fake it for the host.
#define ARDUINO_ARCH_ESP32 1
#define CONFIG_IDF_TARGET_ESP32S3 1
#include "../bsec_board_config.h"

// Minimal stand-in for Arduino Serial: available() and read().
struct FakeSerial {
  std::string data;
  std::size_t position;
  explicit FakeSerial(const char* text) : data(text), position(0) {}
  void load(const char* text) { data = text; position = 0; }
  std::size_t remaining() const { return data.size() - position; }
  int available() { return static_cast<int>(remaining()); }
  int read() { return position < data.size() ? static_cast<unsigned char>(data[position++]) : -1; }
};

struct BrokenSerial {
  int available() { return 1; }
  int read() { return -1; }
};

static int applied[8];
static int appliedCount = 0;
static void recordLevel(int level) {
  if (appliedCount < 8) applied[appliedCount] = level;
  ++appliedCount;
}

static int feedLine(AlarmLineReader& reader, const char* text) {
  int result = ROOM_ALARM_NO_LINE;
  for (const char* c = text; *c != '\0'; ++c) {
    result = reader.feed(*c);
    if (*(c + 1) != '\0') assert(result == ROOM_ALARM_NO_LINE);
  }
  return result;
}

int main() {
  assert(parseAlarmCommand("ALARM,0", 7) == 0);
  assert(parseAlarmCommand("ALARM,1", 7) == 1);
  assert(parseAlarmCommand("ALARM,2", 7) == 2);
  const char* invalid[] = {"", "ALARM", "ALARM,", "ALARM,3", "ALARM,-1", "ALARM,22",
                           "alarm,2", " ALARM,2", "ALARM,2 ", "ALARM;2", "XALARM,2"};
  for (const char* line : invalid) {
    assert(parseAlarmCommand(line, std::strlen(line)) == ROOM_ALARM_INVALID);
  }
  assert(parseAlarmCommand(nullptr, 0) == ROOM_ALARM_INVALID);

  AlarmLineReader reader;
  assert(feedLine(reader, "ALARM,2\n") == 2);
  assert(feedLine(reader, "ALARM,1\r\n") == 1);
  assert(feedLine(reader, "ALARM,9\n") == ROOM_ALARM_INVALID);
  assert(feedLine(reader, "\n") == ROOM_ALARM_NO_LINE);
  // A fragment left by a failed host write, ended by the host's resync newline.
  assert(feedLine(reader, "ALA\n") == ROOM_ALARM_INVALID);
  assert(feedLine(reader, "ALARM,0\n") == 0);
  // Over-long lines are discarded up to the newline; the next line works.
  for (int i = 0; i < ROOM_ALARM_LINE_MAX + 100; ++i) assert(reader.feed('A') == ROOM_ALARM_NO_LINE);
  assert(feedLine(reader, "ALARM,2\n") == ROOM_ALARM_INVALID);
  assert(feedLine(reader, "ALARM,2\n") == 2);
  // A line at the buffer limit is rejected and the reader recovers.
  char longLine[ROOM_ALARM_LINE_MAX + 2];
  std::memset(longLine, 'A', ROOM_ALARM_LINE_MAX);
  longLine[ROOM_ALARM_LINE_MAX] = '\n';
  longLine[ROOM_ALARM_LINE_MAX + 1] = '\0';
  assert(feedLine(reader, longLine) == ROOM_ALARM_INVALID);
  assert(feedLine(reader, "ALARM,1\n") == 1);

  AlarmOutputs off = alarmOutputs(0), led = alarmOutputs(1), both = alarmOutputs(2);
  assert(!off.led && !off.buzzer);
  assert(led.led && !led.buzzer);
  assert(both.led && both.buzzer);
  for (int level = -3; level < 6; ++level) {
    AlarmOutputs outputs = alarmOutputs(level);
    assert(!outputs.buzzer || outputs.led);
  }
  assert(!alarmOutputs(3).led && !alarmOutputs(ROOM_ALARM_INVALID).led);

  char reply[32];
  assert(formatAlarmReply(reply, sizeof(reply), 2));
  assert(std::strcmp(reply, "{\"type\":\"alarm\",\"state\":2}") == 0);
  assert(formatAlarmReply(reply, sizeof(reply), 0));
  assert(std::strcmp(reply, "{\"type\":\"alarm\",\"state\":0}") == 0);
  assert(!formatAlarmReply(reply, sizeof(reply), 3));
  assert(reply[0] == '\0');
  char shortBuffer[10];
  assert(!formatAlarmReply(shortBuffer, sizeof(shortBuffer), 1));
  assert(shortBuffer[0] == '\0');
  assert(!formatAlarmReply(nullptr, 0, 1));

  // Polarity: an active-low module is driven LOW to sound.
  assert(alarmDriveLevel(true, true) && !alarmDriveLevel(false, true));
  assert(!alarmDriveLevel(true, false) && alarmDriveLevel(false, false));

  // The pump reads at most maxBytes per pass and applies every valid line.
  FakeSerial serial("ALARM,1\nALARM,9\nALARM,2\r\nALA");
  AlarmLineReader pumpReader;
  appliedCount = 0;
  assert(pumpAlarmInput(serial, pumpReader, 5, recordLevel) == 5);
  assert(appliedCount == 0 && serial.remaining() > 0);
  assert(pumpAlarmInput(serial, pumpReader, 64, recordLevel) == 23);
  assert(appliedCount == 2 && applied[0] == 1 && applied[1] == 2);
  assert(serial.remaining() == 0);
  // An empty source returns at once; the partial "ALA" is kept for later.
  assert(pumpAlarmInput(serial, pumpReader, 64, recordLevel) == 0);
  serial.load("RM,0\n");
  assert(pumpAlarmInput(serial, pumpReader, 64, recordLevel) == 5);
  assert(appliedCount == 3 && applied[2] == 0);
  // A flood is bounded per pass.
  std::string flood(1000, 'X');
  serial.load(flood.c_str());
  assert(pumpAlarmInput(serial, pumpReader, 64, recordLevel) == 64);
  assert(serial.remaining() == 1000 - 64);
  // A source that reports data but returns -1 ends the pass.
  BrokenSerial broken;
  assert(pumpAlarmInput(broken, pumpReader, 64, recordLevel) == 0);

  // CR-17: no link-lost watch. The outputs depend on the level only.
  for (int level = 0; level <= 2; ++level) {
    const AlarmOutputs first = alarmOutputs(level);
    for (uint32_t t = 0; t < 400000u; t += 997u) {
      (void)t;
      const AlarmOutputs again = alarmOutputs(level);
      assert(again.led == first.led && again.buzzer == first.buzzer);
    }
  }
  assert(!alarmOutputs(0).led && !alarmOutputs(0).buzzer);
  assert(alarmOutputs(1).led && !alarmOutputs(1).buzzer);
  assert(alarmOutputs(2).led && alarmOutputs(2).buzzer);
  // The board config has the external red LED on GPIO10, active high, and no
  // link-lost constants. The sketch and the core have no link-lost code.
  assert(ROOM_ALARM_LED_PIN == 10);
  assert(ROOM_ALARM_LED_ACTIVE_HIGH);
  const char* files[] = {"src/firmware/alarm_command.h", "src/firmware/bsec_board_config.h",
                         "src/firmware/room_environment_safety_control_bme680.ino"};
  for (std::size_t i = 0; i < 3; ++i) {
    std::ifstream in(files[i]);
    assert(in.good());  // Run from the repository root.
    std::stringstream text;
    text << in.rdbuf();
    const std::string body = text.str();
    assert(body.find("LinkLost") == std::string::npos);
    assert(body.find("LINK_TIMEOUT") == std::string::npos);
    assert(body.find("BLINK_HALF_PERIOD") == std::string::npos);
    assert(body.find("LED_BUILTIN") == std::string::npos);  // The onboard RGB LED stays off.
  }

  // BSEC_SAVE and I2C_RESTART set a flag and never reach the alarm callback.
  AlarmLineReader flagReader;
  assert(!flagReader.saveRequested && !flagReader.restartRequested);
  assert(feedLine(flagReader, "BSEC_SAVE\n") == ROOM_ALARM_INVALID);
  assert(flagReader.saveRequested && !flagReader.restartRequested);
  assert(feedLine(flagReader, "I2C_RESTART\n") == ROOM_ALARM_INVALID);
  assert(flagReader.restartRequested);
  flagReader.saveRequested = flagReader.restartRequested = false;
  assert(feedLine(flagReader, "ALARM,1\n") == 1);
  assert(!flagReader.saveRequested && !flagReader.restartRequested);

  // Only valid commands reach the apply callback, which resets the link
  // timer in the sketch. Malformed and overflowed lines never reach it.
  AlarmLineReader linkReader;
  assert(feedLine(linkReader, "ALARM,7\n") == ROOM_ALARM_INVALID);
  assert(feedLine(linkReader, "HELLO\n") == ROOM_ALARM_INVALID);
  FakeSerial noise("ALARM,7\nHELLO\nALARM,\r\n");
  appliedCount = 0;
  assert(pumpAlarmInput(noise, linkReader, 64, recordLevel) == 22);
  assert(appliedCount == 0);
  std::string overflowed(ROOM_ALARM_LINE_MAX + 5, 'A');
  overflowed += "ALARM,2\n";
  noise.load(overflowed.c_str());
  // Each pass reads at most 64 bytes; no pass applies anything.
  std::size_t pumped = 0;
  while (noise.remaining() > 0) {
    const std::size_t used = pumpAlarmInput(noise, linkReader, 64, recordLevel);
    assert(used > 0 && used <= 64);
    pumped += used;
    assert(appliedCount == 0);
  }
  assert(pumped == overflowed.size());
  noise.load("ALARM,1\n");
  assert(pumpAlarmInput(noise, linkReader, 64, recordLevel) == 8);
  assert(appliedCount == 1 && applied[0] == 1);
  return 0;
}
