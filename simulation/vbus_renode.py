# IronPython inside Renode (RV32IMC Blink). Speaks protocol v1 GPIO TCP JSON Lines.
import clr
clr.AddReference('System.Net.Sockets')
clr.AddReference('System.Net.Primitives')
clr.AddReference('Newtonsoft.Json')
import System
from System.Collections.Generic import Dictionary
from System.Diagnostics import Stopwatch
from System.Net.Sockets import TcpListener
from System.Threading import Thread
from System import String, Object, Convert
from Newtonsoft.Json import JsonConvert, JsonSerializerSettings


def run_vbus():
    env = System.Environment.GetEnvironmentVariable
    bus = self.Machine["sysbus"]
    emu = emulationManager.CurrentEmulation
    step = int(env("EVV_STEP_US") or "0")
    button_pin = int(env("EVV_BUTTON_PIN"))
    led_pin = int(env("EVV_LED_PIN"))
    utf8 = System.Text.UTF8Encoding(False, True)

    def read_word(i):
        return int(bus.ReadDoubleWord(0x1000000 + i * 4))

    def write_word(i, value):
        bus.WriteDoubleWord(0x1000000 + i * 4, System.UInt32(value))

    if read_word(1) != 1:
        raise Exception("Firmware boot failed")

    listener = TcpListener(System.Net.IPAddress.Loopback, 0)
    listener.Start(1)
    try:
        port = listener.LocalEndpoint.Port
        System.Console.WriteLine("EVV LISTEN gpio tcp://127.0.0.1:" + str(port))
        System.Console.WriteLine("EVV LISTEN DONE")
        System.Console.Out.Flush()
        peer = listener.AcceptTcpClient()
    finally:
        listener.Stop()

    peer.NoDelay = True
    peer.SendTimeout = 5000
    peer.ReceiveTimeout = 5000
    net = peer.GetStream()
    pending = System.Collections.Generic.List[System.Byte]()

    def recv_json(block):
        while block or net.DataAvailable:
            b = net.ReadByte()
            if b < 0:
                raise Exception("GPIO client disconnected")
            if b == 10:
                if pending.Count == 0:
                    raise Exception("Empty JSON line")
                text = utf8.GetString(pending.ToArray())
                pending.Clear()
                return JsonConvert.DeserializeObject[Dictionary[String, Object]](
                    text, JsonSerializerSettings()
                )
            if pending.Count >= 65536:
                raise Exception("Oversized JSON line")
            pending.Add(System.Byte(b))
        return None

    def send_raw(text):
        raw = utf8.GetBytes(text + "\n")
        net.Write(raw, 0, raw.Length)

    def execute(ticket, cmd, data):
        bus.WriteBytes(data, 0x1048000)
        write_word(9, data.Length)
        write_word(7, 0)
        write_word(5, ticket)
        write_word(0, cmd)
        if not step:
            emu.StartAll()
        try:
            while True:
                if step:
                    emu.RunFor(Renode.Time.TimeInterval.FromMicroseconds(step))
                if read_word(8) == ticket and read_word(6) == ticket:
                    return read_word(1), read_word(2), read_word(4)
                Thread.Sleep(2)
        finally:
            if not step:
                emu.PauseAll()

    try:
        reg = recv_json(True)
        keys = set(str(k) for k in reg.Keys)
        if keys != set(["drive", "watch"]):
            send_raw('{"error":"INVALID"}')
            raise Exception("Invalid GPIO registration keys")
        drive = [int(x) for x in reg["drive"]]
        watch = [int(x) for x in reg["watch"]]
        if drive != [button_pin] or watch != [led_pin]:
            send_raw('{"error":"DENIED"}')
            raise Exception("Unexpected GPIO drive/watch pins")
        send_raw('{"levels":{"%d":1,"%d":0}}' % (button_pin, led_pin))
        peer.ReceiveTimeout = 0

        clock = Stopwatch.StartNew()
        ticket = 0
        pressed = False
        ready_sent = False
        prev_led = None
        prev_interval = None

        while True:
            now = int(clock.ElapsedMilliseconds)
            while net.DataAvailable:
                msg = recv_json(False)
                if msg is None:
                    break
                mkeys = set(str(k) for k in msg.Keys)
                if mkeys != set(["line", "value"]):
                    raise Exception("Invalid GPIO update keys")
                line = int(msg["line"])
                val = int(msg["value"])
                if line != button_pin or val not in (0, 1):
                    raise Exception("Invalid GPIO update value")
                pressed = (val == 0)

            ticket = ticket % 2147483647 + 1
            data = System.Array[System.Byte](
                [(now >> i) & 255 for i in (0, 8, 16, 24)] + [int(pressed)]
            )
            state, led, interval = execute(ticket, 1, data)
            if state != 2:
                raise Exception("Blink firmware error")

            if not ready_sent:
                ready_sent = True
                System.Console.WriteLine("EVV READY")
                System.Console.Out.Flush()

            if interval != prev_interval:
                prev_interval = interval
                System.Console.WriteLine("EVV INTERVAL " + str(interval))
                System.Console.Out.Flush()

            led_on = 1 if led else 0
            if led_on != prev_led:
                prev_led = led_on
                send_raw('{"line":%d,"value":%d}' % (led_pin, led_on))

            elapsed = int(clock.ElapsedMilliseconds - now)
            Thread.Sleep(max(1, 25 - elapsed))
    except Exception as e:
        System.Console.WriteLine("EVV INVALID " + str(e))
        System.Console.Out.Flush()
        raise
    finally:
        peer.Close()


run_vbus()
