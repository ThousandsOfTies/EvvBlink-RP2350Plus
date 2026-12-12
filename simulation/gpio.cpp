#include "board_io.h"

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <cstdio>
#include <map>
#include <string>
#include <system_error>
#include <thread>
#include <utility>

#include <fcntl.h>
#include <linux/gpio.h>
#include <sys/ioctl.h>
#include <unistd.h>

namespace {

struct Descriptor {
  explicit Descriptor(int fd) : fd(fd) {}
  Descriptor(Descriptor&& other) noexcept : fd(std::exchange(other.fd, -1)) {}
  ~Descriptor() {
    if (fd >= 0) close(fd);
  }

  int fd;
};

using Clock = std::chrono::steady_clock;
auto started_at = Clock::now();
// The host executable must never request a physical GPIO.
std::string gpiochip;
std::map<int, Descriptor> lines;

int checked(int result, const char* operation) {
  if (result < 0) throw std::system_error(errno, std::generic_category(), operation);
  return result;
}

void request_line(int pin, std::uint64_t flags, bool initial_level) {
  const Descriptor chip(checked(open(gpiochip.c_str(), O_RDONLY | O_CLOEXEC), gpiochip.c_str()));
  gpiochip_info info{};
  checked(ioctl(chip.fd, GPIO_GET_CHIPINFO_IOCTL, &info), "get chip info");
  if (std::strcmp(info.label, "evv-sim") != 0) {
    throw std::runtime_error("Expected the isolated evv-sim GPIO bank");
  }
  gpio_v2_line_request request{};
  request.offsets[0] = static_cast<std::uint32_t>(pin);
  request.num_lines = 1;
  request.config.flags = flags;
  std::snprintf(request.consumer, sizeof(request.consumer), "evv");

  if (flags == GPIO_V2_LINE_FLAG_OUTPUT) {
    request.config.num_attrs = 1;
    auto& output = request.config.attrs[0];
    output.attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
    output.attr.values = initial_level;
    output.mask = 1;
  }

  lines.erase(pin);
  checked(ioctl(chip.fd, GPIO_V2_GET_LINE_IOCTL, &request), "request GPIO line");
  lines.try_emplace(pin, Descriptor(request.fd));
}

}

namespace board {

void set_gpiochip(const char* path) {
  gpiochip = path;
  lines.clear();
}

void begin() {
  const char* device = std::getenv("EVV_SIM_CHIP");
  if (!device || !*device) throw std::runtime_error("Use evv product sim start");
  set_gpiochip(device);
  started_at = Clock::now();
}

void input_pullup(int pin) {
  request_line(pin, GPIO_V2_LINE_FLAG_INPUT | GPIO_V2_LINE_FLAG_BIAS_PULL_UP, false);
}

void output(int pin, bool initial_level) {
  request_line(pin, GPIO_V2_LINE_FLAG_OUTPUT, initial_level);
}

bool read(int pin) {
  gpio_v2_line_values input{};
  input.mask = 1;
  checked(ioctl(lines.at(pin).fd, GPIO_V2_LINE_GET_VALUES_IOCTL, &input), "read GPIO line");
  return input.bits != 0;
}

void write(int pin, bool level) {
  gpio_v2_line_values output{};
  output.mask = 1;
  output.bits = level;
  checked(ioctl(lines.at(pin).fd, GPIO_V2_LINE_SET_VALUES_IOCTL, &output), "write GPIO line");
}

std::uint32_t now_ms() {
  const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - started_at);
  return static_cast<std::uint32_t>(elapsed.count());
}

void wait_ms(std::uint32_t duration) {
  std::this_thread::sleep_for(std::chrono::milliseconds(duration));
}

void log_line(const char* text) {
  std::puts(text);
  std::fflush(stdout);
}

}
