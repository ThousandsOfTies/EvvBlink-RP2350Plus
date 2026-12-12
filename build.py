"""Generate Product build inputs and build firmware for the selected board."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from embedded_workbench.wiring import connected_endpoint, read_connections

ROOT = Path(__file__).resolve().parent
PRODUCT_ENTRY = "src/main.cpp"
ESP32_BUILD = ".pio/build/product"


def product_path(relative):
    path = (ROOT / relative).resolve()
    if ROOT not in path.parents:
        raise ValueError(f"Expected a path inside the Product: {relative}")
    return path.relative_to(ROOT).as_posix()


def pin_number(wires, part, pin, signal):
    peer = connected_endpoint(wires, (part, pin), signal)
    if peer is None or peer[0] != "board" or not peer[1].isdecimal():
        return -1
    return int(peer[1])


def wokwi_endpoint(endpoint, profile):
    part, pin = endpoint
    if part == "board" and pin.isdecimal():
        pin = profile["wokwi_gpio_prefix"] + pin
    return f"{part}:{pin}"


def write(relative, content):
    path = ROOT / relative
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8", newline="\n")


def prepare(manifest, profile):
    wires = read_connections(ROOT / product_path(manifest["hardware"]["connections"]),
                             {"board", "button", "led", "r1", "$serialMonitor"})
    button = pin_number(wires, "button", "1.l", "button")
    led = pin_number(wires, "r1", "2", "led")
    check_lines(button, led)
    return wires, button, led


def write_pins(profile, button, led):
    (ROOT / ".evv").mkdir(exist_ok=True)
    gpiochip = ""
    if "gpiochip" in profile:
        gpiochip = f"constexpr char gpiochip[] = {json.dumps(profile['gpiochip'])};\n"
    write(".evv/pins.h", f"""#pragma once
namespace pins {{
constexpr int button = {button};
constexpr int led = {led};
{gpiochip}}}
""")


def prepare_wokwi(profile, wires, firmware, elf):
    parts = [
        {"type": profile["wokwi_part"], "id": "board", "top": 0, "left": 0, "attrs": {}},
        {"type": "wokwi-pushbutton", "id": "button", "top": 65, "left": -125,
         "attrs": {"color": "blue", "key": "b"}},
        {"type": "wokwi-led", "id": "led", "top": 100, "left": 140, "attrs": {"color": "red"}},
        {"type": "wokwi-resistor", "id": "r1", "top": 150, "left": 125, "attrs": {"value": "330"}},
    ]
    colors = {"button": "blue", "led": "red", "ground": "black"}
    diagram = {"version": 1, "editor": "wokwi", "parts": parts, "connections": [
        [wokwi_endpoint(wire.source, profile), wokwi_endpoint(wire.target, profile),
         colors.get(wire.signal, ""), []] for wire in wires
    ], "serialMonitor": {"display": "terminal"}}
    write("diagram.json", json.dumps(diagram, indent=2) + "\n")
    write("wokwi.toml", f"""[wokwi]
version = 1
firmware = "{firmware}"
elf = "{elf}"
""")


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def build_esp32(app, board, profile, wires, args):
    write("platformio.ini", f"""[platformio]
src_dir = .

[env:product]
platform = platformio/espressif32@7.0.1
board = {profile["platformio_board"]}
framework = arduino
monitor_speed = 115200
build_src_filter = -<*> +<{board}/arduino.cpp> +<{PRODUCT_ENTRY}>
build_flags =
    -I"{board}"
    -I"{app}/include"
    -I".evv"
""")
    output = ESP32_BUILD
    prepare_wokwi(profile, wires, f"{output}/firmware.merged.bin", f"{output}/firmware.elf")
    run(sys.executable, "-m", "platformio", "run")
    run(sys.executable, "-m", "esptool", "--chip", profile["chip"], "merge_bin",
        "-o", f"{output}/firmware.merged.bin", profile["bootloader_address"], f"{output}/bootloader.bin",
        "0x8000", f"{output}/partitions.bin", "0x10000", f"{output}/firmware.bin")
    if args.upload_port:
        run(sys.executable, "-m", "platformio", "run", "-t", "upload", "--upload-port", args.upload_port)


def build_pico(app, board, profile, wires, args):
    if not os.environ.get("PICO_SDK_PATH"):
        raise ValueError("Set PICO_SDK_PATH to a Pico SDK 2.2.0 checkout")
    flash_mb = args.flash_mb or 4
    output = f".evv/pico-{flash_mb}mb"
    pico_board = f"{profile['pico_board']}_{flash_mb}mb"
    prepare_wokwi(profile, wires, f"{output}/blink.uf2", f"{output}/blink.elf")
    run("cmake", "-S", board, "-B", output, "-G", "Ninja",
        f"-DPICO_BOARD={pico_board}", "-DPICO_PLATFORM=rp2350-arm-s",
        "-DPRODUCT_TARGET=blink",
        f"-DPRODUCT_SOURCE={(ROOT / PRODUCT_ENTRY).as_posix()}",
        f"-DPRODUCT_INCLUDES={(ROOT / app / 'include').as_posix()};{(ROOT / '.evv').as_posix()}")
    run("cmake", "--build", output)


def build_linux(app, board, profile):
    run(os.environ.get("CXX", profile["cxx"]), "-std=c++17", "-Os", "-pthread", "-static",
        "-I", board, "-I", f"{app}/include", "-I", ".evv",
        f"{board}/linux.cpp", PRODUCT_ENTRY, "-o", ".evv/blink")


def check_lines(button, led):
    if min(button, led) < 0 or button == led:
        raise ValueError("Button and LED require distinct GPIO lines")
    if not (ROOT / "sources/tools/targets/linux-device/runtime/web-bridge/bridge.py").is_file():
        raise ValueError("Initialize sources/tools with git submodule update --init --recursive")


def simulation(button, led):
    import csv
    import hashlib
    import tempfile

    out = ROOT / ".evv/simulation"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as temporary:
        stage = Path(temporary)
        (stage / "pins.h").write_text(
            f"#pragma once\nnamespace pins {{ constexpr int button={button}, led={led}; "
            'constexpr char gpiochip[]="simulation-only"; }\n', encoding="ascii")
        subprocess.run([
            os.environ.get("HOST_CXX", "g++"), "-std=c++17", "-O2", "-pthread",
            "-Wall", "-Wextra", "-Werror", "-Isources/app/include", "-Isources/board",
            "-I", str(stage), "src/main.cpp", "simulation/gpio.cpp",
            "-o", str(stage / "blink")
        ], cwd=ROOT, check=True)
        with (stage / "gpio.csv").open("w", newline="", encoding="ascii") as file:
            rows = csv.writer(file)
            rows.writerow(["name", "chip", "line", "direction", "role", "active", "pull"])
            rows.writerow(["button", "evv-sim", button, "input", "button", "low", "pull-up"])
            rows.writerow(["led", "evv-sim", led, "output", "led", "high", ""])
        hashes = [hashlib.sha256((stage / f).read_bytes()).hexdigest() + "  " + f
                  for f in ("blink", "gpio.csv")]
        (stage / "SHA256SUMS").write_text("\n".join(hashes) + "\n", encoding="ascii")
        for filename in ("blink", "gpio.csv", "SHA256SUMS"):
            (stage / filename).replace(out / filename)
    print(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upload-port", help="Build and also upload to the given serial port")
    parser.add_argument("--flash-mb", type=int, choices=(4, 16), help="RP2350-PLUS flash size (default: 4)")
    parser.add_argument("action", nargs="?", default="build", choices=("build", "validate", "simulation"))
    args = parser.parse_args()
    if args.action != "build" and (args.upload_port or args.flash_mb):
        parser.error("Upload and flash options apply only to target builds")
    try:
        manifest = json.loads((ROOT / "product.json").read_text(encoding="utf-8"))
        app = product_path(manifest["components"]["application"])
        board = product_path(manifest["components"]["board"])
        profile = json.loads((ROOT / board / "board.json").read_text(encoding="utf-8"))
        backend = profile["backend"]
        if args.upload_port and backend != "esp32":
            parser.error("--upload-port is for ESP32 Products")
        if args.flash_mb and backend != "pico-sdk":
            parser.error("--flash-mb is for RP2350-PLUS Products")
        wires, button, led = prepare(manifest, profile)
        if args.action == "validate":
            print(f"{backend}: button={button}, led={led}")
            return
        if args.action == "simulation":
            return simulation(button, led)
        write_pins(profile, button, led)
        if backend == "esp32":
            build_esp32(app, board, profile, wires, args)
        elif backend == "pico-sdk":
            build_pico(app, board, profile, wires, args)
        elif backend == "linux":
            build_linux(app, board, profile)
        else:
            raise ValueError(f"Unknown board backend: {backend}")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Build failed: {error}\n")


if __name__ == "__main__":
    main()
