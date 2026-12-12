"""Run the EvvBlink-RP2350Plus Blink artifact with the shared Web Bridge."""

import json
import sys
import time
from urllib.request import Request, urlopen

import csv
import hashlib
from build import ROOT
from embedded_workbench.linux_sim import local_devices

OUTPUT = ROOT / ".evv/simulation"
PORT = 8811
URL = f"http://127.0.0.1:{PORT}"


def verify():
    hashes = [hashlib.sha256((OUTPUT / f).read_bytes()).hexdigest() + "  " + f
              for f in ("blink", "gpio.csv")]
    if (OUTPUT / "SHA256SUMS").read_text(encoding="ascii").splitlines() != hashes:
        raise ValueError("Rebuild with evv product build --for simulation")
    return hashes[0]


def request(path, data=None):
    req = URL + path
    if data is not None:
        req = Request(req, json.dumps(data).encode(), {"Content-Type": "application/json"})
    with urlopen(req, timeout=2) as response:
        return json.load(response)


def edge_count(line, seconds):
    end = time.monotonic() + seconds
    prior = request("/api/state")["gpio"]["leds"][str(line)]
    edges = 0
    while time.monotonic() < end:
        current = request("/api/state")["gpio"]["leds"][str(line)]
        edges += int(current != prior)
        prior = current
        time.sleep(0.02)
    return edges


def test():
    verify()
    with (OUTPUT / "gpio.csv").open(newline="", encoding="ascii") as csv_file:
        lines = {row["name"]: int(row["line"]) for row in csv.DictReader(csv_file)}
    gpio = request("/api/state")["hardware"]["gpio"]
    if [entry["line"] for entry in gpio["buttons"]] != [lines["button"]]:
        raise ValueError("The running panel does not match this Product")
    button, led = lines["button"], lines["led"]

    def set_button(value):
        request("/api/button", {"line": button, "value": value})

    set_button(False)
    try:
        idle_edges = edge_count(led, 1.15)
        set_button(True)
        first_press = edge_count(led, 0.75)
        held = edge_count(led, 0.75)
        set_button(False)
        time.sleep(0.08)
        set_button(True)
        time.sleep(0.08)
        set_button(False)
        second_press = edge_count(led, 1.15)
    finally:
        set_button(False)
    if not (1 <= idle_edges <= 3 and first_press >= 4 and held >= 4 and 1 <= second_press <= 3):
        raise ValueError(f"Unexpected LED edges: {idle_edges}, {first_press}, {held}, {second_press}")
    print(f"PASS: GPIO/WebPanel edges {idle_edges}, {first_press}, {held}, {second_press}; hold counted once")
    print(verify())


def run():
    manifest = json.loads((ROOT / "product.json").read_text(encoding="utf-8"))
    runtime = ROOT / manifest["components"]["tools"] / "targets/linux-device/runtime"
    print(verify(), flush=True)
    with local_devices(runtime=runtime, hardware=OUTPUT, binaries=OUTPUT, port=PORT) as sim:
        sim.start_bridge(ROOT / "panel")
        sim.launch([str(OUTPUT / "blink")], env={"EVV_SIM_CHIP": str(sim.chip)})
        sim.wait()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["test"]:
            test()
        elif not sys.argv[1:]:
            run()
        else:
            raise ValueError("Usage: simulate.py [test]")
    except KeyboardInterrupt:
        pass
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        raise SystemExit(f"Blink simulation: {error}")
