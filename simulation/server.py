"""Local RP2350-PLUS Blink WebPanel using protocol v1 GPIO TCP and RV32IMC Renode."""
import csv
import hashlib
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Lock, Thread

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = json.loads((ROOT / 'product.json').read_text(encoding='utf-8'))
COMPONENTS = PRODUCT['components']
sys.path.insert(0, str(ROOT / COMPONENTS['tools'] / 'simulation'))
from evv_http import serve
from evv_bridge import AdapterUnavailableError, DeviceBusyError


def _ensure_workbench_on_path():
    try:
        import embedded_workbench.vbus.devices  # noqa: F401
        return
    except ImportError:
        pass
    for cand in (
        os.getenv('EVV_WORKBENCH_DIR'),
        '/workbench',
        str(ROOT.parent / 'EmbeddedWorkbench'),
    ):
        if not cand:
            continue
        p = Path(cand)
        if (p / 'embedded_workbench' / 'vbus' / 'devices.py').is_file():
            sys.path.insert(0, str(p))
            return
    raise ImportError('Could not locate embedded_workbench.vbus package')


_ensure_workbench_on_path()
from embedded_workbench.services import Services
from embedded_workbench.vbus.devices import GpioBridgeClient, connect_service

PORT = int(os.getenv('EVV_PANEL_PORT', '8811'))
OUT = ROOT / '.evv/simulation'
PRODUCT_ID = PRODUCT['id']


def wired_pins():
    with (ROOT / PRODUCT['hardware']['connections']).open(encoding='utf-8', newline='') as f:
        rows = list(csv.reader(f))[1:]

    def find_pin(signal):
        matches = [r for r in rows if len(r) >= 5 and r[4] == signal and (r[0] == 'board' or r[2] == 'board')]
        if len(matches) != 1:
            raise ValueError(f'Invalid wiring for {signal}')
        row = matches[0]
        value = int(row[1] if row[0] == 'board' else row[3])
        if not 0 <= value <= 33:
            raise ValueError(f'Invalid GPIO pin: {value}')
        return value

    button, led = find_pin('button'), find_pin('led')
    if button == led:
        raise ValueError('GPIO collision between button and led')
    return button, led


def resolve_renode():
    for key in ('RENODE_EXE', 'RENODE'):
        if os.getenv(key):
            return os.environ[key]
    if os.name == 'nt':
        cached = Path.home() / '.cache/evv-renode/windows-x64/renode/renode.exe'
        if cached.is_file():
            return str(cached)
        if os.getenv('EVV_WORKBENCH_DIR'):
            portable = Path(os.environ['EVV_WORKBENCH_DIR']) / 'renode/renode_1.17.1-portable/renode.exe'
            if portable.is_file():
                return str(portable)
    else:
        cached = Path.home() / '.cache/evv-renode/s3-lab/renode/renode'
        if cached.is_file():
            return str(cached)
    return 'renode'


def verify_manifest():
    manifest_path = OUT / 'manifest.json'
    if not manifest_path.is_file():
        raise FileNotFoundError('Missing .evv/simulation/manifest.json. Run python build.py simulation first.')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('product') != PRODUCT_ID:
        raise ValueError('Simulation manifest product mismatch. Run python build.py simulation.')
    for name, expected in manifest['files'].items():
        actual = hashlib.sha256((OUT / name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f'Simulation artifact changed ({name}). Run python build.py simulation.')
    return manifest['files']['firmware.elf']


class BlinkSession:
    def __init__(self, button_pin, led_pin, digest, renode_exe=None):
        self.button_pin = int(button_pin)
        self.led_pin = int(led_pin)
        self.digest = digest
        self.lock = Lock()
        self.closed = False
        self.last_client = time.monotonic()
        self.error = ''
        self.loops = 0
        self.interval = 0
        self.edges = 0
        self.led_value = None
        self.pressed = False
        self.contact = ''
        self.sent = 0
        self.received = 0
        self.audio = bytearray()
        self.offset = 0
        self.sequence = 0
        self.lcd = None
        self.services_map = {}
        self.gpio = None
        self._btn_queue = queue.Queue()
        self._btn_thread = None
        self._discovered = {}
        self._tmpdir = tempfile.TemporaryDirectory(prefix='evv-rv32-')
        self.services_path = Path(self._tmpdir.name) / 'services.json'
        self.proc = None
        self.reader = None

        if renode_exe is not None:
            cfg = json.loads((ROOT / 'simulation/renode.json').read_text(encoding='utf-8'))
            exe = shutil.which(renode_exe) or (renode_exe if Path(renode_exe).is_file() else None)
            if not exe:
                raise FileNotFoundError(f'Renode not found: {renode_exe}')
            env = dict(
                os.environ,
                EVV_STEP_US=str(cfg.get('stepUs', 10)),
                EVV_LIVE_SCRIPT=str(ROOT / 'simulation/vbus_renode.py'),
                EVV_BUTTON_PIN=str(self.button_pin),
                EVV_LED_PIN=str(self.led_pin),
            )
            self.proc = subprocess.Popen(
                [str(Path(exe).resolve()), '--console', '--disable-xwt', '--plain', '-e', 'include @run.resc'],
                cwd=OUT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )
            self.reader = Thread(target=self._read_logs, daemon=True)
            self.reader.start()

    def connect_services(self, services_source):
        services = services_source if isinstance(services_source, Services) else Services.load(Path(services_source))
        with self.lock:
            self.services_map = dict(services._entries)
        wiring = {
            'button': {'line': self.button_pin, 'direction': 'in', 'active_low': True},
            'led': {'line': self.led_pin, 'direction': 'out', 'active_low': False},
        }
        self.gpio = GpioBridgeClient(
            connect_service(services, 'board.gpio'),
            wiring,
            on_output_change=self._on_led,
        ).start()
        self._btn_thread = Thread(target=self._button_worker, daemon=True)
        self._btn_thread.start()

    def _on_led(self, name, line, value):
        if name != 'led':
            return
        with self.lock:
            prior = self.led_value
            self.led_value = bool(value)
            if prior is not None and self.led_value != prior:
                self.edges += 1

    def _button_worker(self):
        while not self.closed:
            try:
                item = self._btn_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                return
            seq, ms = item
            try:
                self.gpio.press('button')
                with self.lock:
                    self.pressed = True
                    self.contact = 'button down'
                time.sleep(ms / 1000.0)
                if self.closed:
                    return
                self.gpio.release('button')
                with self.lock:
                    self.pressed = False
                    self.contact = 'button up'
                    self.received = seq
            except Exception as exc:
                if not self.closed:
                    with self.lock:
                        self.error = self.error or str(exc)
                return

    def _read_logs(self):
        try:
            for raw in self.proc.stdout:
                line = raw.decode(errors='replace').strip()
                if not line:
                    continue
                if line.startswith('EVV LISTEN '):
                    rest = line[len('EVV LISTEN '):].strip()
                    if rest == 'DONE':
                        services = Services(self._discovered)
                        services.publish(self.services_path)
                        env_services = os.getenv('EVV_SERVICES')
                        if env_services:
                            services.publish(Path(env_services))
                        self.connect_services(services)
                    else:
                        bus_name, endpoint = rest.split(None, 1)
                        if bus_name == 'gpio':
                            self._discovered['board.gpio'] = endpoint
                elif line == 'EVV READY':
                    with self.lock:
                        self.loops += 1
                elif line.startswith('EVV INTERVAL '):
                    with self.lock:
                        self.interval = int(line[len('EVV INTERVAL '):].strip())
                elif any(s in line for s in ('[ERROR]', 'There was an error', 'CPU abort', 'EVV INVALID')):
                    print(line[:400], flush=True)
                    raise RuntimeError(line[:200])
                elif not line.startswith('EVV '):
                    print(line[:400], flush=True)
            if not self.closed:
                raise RuntimeError(f'Renode stopped ({self.proc.wait()})')
        except Exception as exc:
            if not self.closed:
                with self.lock:
                    self.error = self.error or str(exc)
                print('ERROR', self.error, flush=True)
                if self.proc.poll() is None:
                    self.proc.terminate()

    def idle(self):
        pass

    def resume(self):
        pass

    def press(self, key, duration):
        if key != 'button' or type(duration) is not int or not 0 <= duration <= 60000:
            raise ValueError('Invalid button')
        with self.lock:
            if self.error or self.closed or self.loops < 1 or self.gpio is None:
                raise AdapterUnavailableError('Adapter unavailable')
            if self.sent != self.received:
                raise DeviceBusyError('Device busy')
            self.sent += 1
            seq = self.sent
        self._btn_queue.put((seq, max(120, min(2000, duration))))

    def send(self, text):
        raise ValueError('Serial input not wired on this board')

    def frame_bytes(self):
        return b''

    def state(self):
        with self.lock:
            self.last_client = time.monotonic()
            led_on = bool(self.led_value)
            ready = not self.error and self.loops >= 1 and self.gpio is not None
            return dict(
                transport='tcp',
                protocol='v1',
                services=dict(self.services_map),
                audio=0,
                message='',
                sequence=0,
                pwm=0,
                sha256=self.digest,
                hits=[],
                loops=self.loops,
                error=self.error,
                frame=0,
                transfers=0,
                windows=0,
                pixels=0,
                leds={'led': {'value': led_on, 'interval': self.interval}},
                contact=self.contact,
                sent=self.sent,
                received=self.received,
                ready=ready,
                interval=self.interval,
                edges=self.edges,
                hardware={
                    'gpio': {
                        'buttons': [{'name': 'button', 'line': self.button_pin}],
                        'leds': [{'name': 'led', 'line': self.led_pin}],
                    }
                },
                gpio={
                    'leds': {str(self.led_pin): led_on},
                    'buttons': {str(self.button_pin): self.pressed},
                },
            )

    def close(self):
        self.closed = True
        self._btn_queue.put(None)
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
        if self.reader is not None:
            self.reader.join(timeout=3)
        if self.proc is not None and self.proc.stdout:
            self.proc.stdout.close()
        if self._btn_thread is not None:
            self._btn_thread.join(timeout=2)
        if self.gpio is not None:
            self.gpio.close()
            self.gpio = None
        self._tmpdir.cleanup()


assets = {
    '/': ('panel/index.html', 'text/html; charset=utf-8'),
    '/index.html': ('panel/index.html', 'text/html; charset=utf-8'),
    '/blink.mjs': ('panel/blink.mjs', 'text/javascript; charset=utf-8'),
}


def create_session():
    button_pin, led_pin = wired_pins()
    digest = verify_manifest()
    if os.getenv('EVV_SERVICES'):
        session = BlinkSession(button_pin, led_pin, digest, renode_exe=None)
        session.connect_services(os.environ['EVV_SERVICES'])
        return session
    exe = resolve_renode()
    print(f'Renode RV32IMC executable {exe}', flush=True)
    return BlinkSession(button_pin, led_pin, digest, exe)


if __name__ == '__main__':
    token = os.getenv('EVV_SHUTDOWN_TOKEN')
    if not token:
        token = secrets.token_hex(32)
        token_file = ROOT / '.evv' / ('renode.token' if PORT == 8811 else f'renode-{PORT}.token')
        try:
            token_file.parent.mkdir(exist_ok=True)
            token_file.write_text(token, encoding='utf-8')
            if os.name != 'nt':
                os.chmod(token_file, 0o600)
        except OSError:
            pass
    serve(
        PORT,
        create_session,
        ROOT,
        assets,
        serial_paths=('/api/serial',),
        bind=os.getenv('EVV_PANEL_BIND', '127.0.0.1'),
        shutdown_token=token,
        product=PRODUCT_ID,
        host='win-x64' if os.name == 'nt' else sys.platform,
    )
