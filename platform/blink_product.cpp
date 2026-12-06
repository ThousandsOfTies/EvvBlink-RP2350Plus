#include <cstdio>

#include "blink.h"
#include "board_io.h"
#include "pins.h"

namespace {

Blink app;

void log_interval() {
  char line[40];
  std::snprintf(line, sizeof(line), "Blink interval: %lu ms",
                static_cast<unsigned long>(app.interval_ms()));
  board::log_line(line);
}

void start() {
  board::begin();
  if (pins::button >= 0) board::input_pullup(pins::button);
  if (pins::led >= 0) board::output(pins::led, app.led_on());
  log_interval();
}

void tick() {
  const bool pressed = pins::button >= 0 && !board::read(pins::button);
  const auto previous_interval = app.interval_ms();
  if (app.update(pressed, board::now_ms()) && pins::led >= 0) {
    board::write(pins::led, app.led_on());
  }
  if (app.interval_ms() != previous_interval) log_interval();
  board::wait_ms(1);
}

}

#ifdef ARDUINO
void setup() { start(); }
void loop() { tick(); }
#else
int main() {
  start();
  for (;;) tick();
}
#endif
