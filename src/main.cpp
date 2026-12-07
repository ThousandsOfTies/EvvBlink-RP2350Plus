#include "blink.h"
#include "board_io.h"
#include "pins.h"

int main() {
  Blink app;
  board::begin();
  if (pins::button >= 0) board::input_pullup(pins::button);
  if (pins::led >= 0) board::output(pins::led, app.led_on());
  app.log_interval_if_changed(board::log_line);

  for (;;) {
    const bool pressed = pins::button >= 0 && !board::read(pins::button);
    if (app.update(pressed, board::now_ms()) && pins::led >= 0) {
      board::write(pins::led, app.led_on());
    }
    app.log_interval_if_changed(board::log_line);
    board::wait_ms(1);
  }
}
