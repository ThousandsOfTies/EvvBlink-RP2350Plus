# EvvBlink-RP2350Plus

An Embedded Workbench Product for the Waveshare RP2350-PLUS.
The LED blinks at 500 ms intervals. Each button press switches between
500 ms and 125 ms.

| Component | Source |
| --- | --- |
| Application | [evv-app-blink](https://github.com/ThousandsOfTies/evv-app-blink), pinned in `sources/app/` |
| Board | `evv-board-waveshare-rp2350-plus`, pinned in `sources/board/` |
| Product | `main`, with the component paths in `product.json` and wiring in `hardware/connections.csv` |

The App headers define Blink behavior and interval log messages. This Product's
`src/main.cpp` implements the Pico SDK firmware entry point, uses the pins
generated in `.evv/pins.h`, and passes the active-low button's pressed state to
the App.

## Build

Clone the repository with submodules.

~~~sh
git clone --recurse-submodules https://github.com/ThousandsOfTies/EvvBlink-RP2350Plus.git
~~~

Use Linux or WSL with Python 3.11+, the Embedded Workbench Python package,
CMake, Ninja, the Arm GNU `arm-none-eabi` toolchain, and Pico SDK 2.2.0.
Set `PICO_SDK_PATH` to the Pico SDK checkout and run from the Product folder.

~~~sh
python build.py --flash-mb 4
~~~

Choose `--flash-mb 16` for the 16 MB board. The UF2 is generated at
`.evv/pico-4mb/blink.uf2` or `.evv/pico-16mb/blink.uf2`.

## Wiring and simulation

Connect a button between GP14 and GND. Connect GP15 to the LED anode
through a 330 Ω resistor, and the cathode to GND. The build also generates
a Wokwi circuit from the same wiring CSV. Wokwi uses its Pico 2 model
for this circuit and shows the UART log from GP0.

For a physical test, start the RP2350-PLUS in BOOTSEL mode and copy the
matching UF2 to the mounted drive.
