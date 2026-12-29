# Blink's five-byte command is only used inside the RV32 virtual board.
import System
from System.Diagnostics import Stopwatch
from System.Threading import Thread


def run(receive, send, execute):
    clock = Stopwatch.StartNew()
    ticket = seq = deadline = 0
    pressed = False
    previous = None
    while True:
        now = int(clock.ElapsedMilliseconds)
        if pressed and now >= deadline:
            pressed = False
            send("gpio", seq=seq, key="button", edge="up")
        msg = receive(False)
        if msg is not None:
            if (msg["type"] != "button" or msg["key"] != "button" or pressed or
                    msg["seq"] != seq + 1 or not 120 <= msg["ms"] <= 2000):
                raise Exception("Invalid button")
            seq += 1
            deadline = now + int(msg["ms"])
            pressed = True
            send("gpio", seq=seq, key="button", edge="down")
        ticket = ticket % 2147483647 + 1
        data = System.Array[System.Byte]([(now >> i) & 255 for i in (0, 8, 16, 24)] + [int(pressed)])
        state, led, interval = execute(ticket, 1, data, False)
        if state != 2:
            raise Exception("Blink firmware error")
        if previous != (led, interval):
            send("led", key="led", value=bool(led), interval=interval)
            previous = (led, interval)
        Thread.Sleep(max(1, 25 - int(clock.ElapsedMilliseconds - now)))
