#include "blink.h"
#include "mailbox.h"

int main() {
  Blink app;
  evv::serve([&](unsigned cmd, const char* input, unsigned length) {
    if (cmd != 1 || length != 5) return false;
    uint32_t now;
    std::memcpy(&now, input, 4);
    app.update(input[4] != 0, now);
    evv::output(app.led_on());
    evv::detail(app.interval_ms());
    return true;
  });
}
