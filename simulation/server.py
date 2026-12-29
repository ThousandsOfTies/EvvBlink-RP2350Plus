"""Local RP2350-PLUS Blink WebPanel using the shared EVV/2 TCP Bridge and RV32IMC Renode."""
import csv
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = json.loads((ROOT / 'product.json').read_text(encoding='utf-8'))
COMPONENTS = PRODUCT['components']
sys.path.insert(0, str(ROOT / COMPONENTS['tools'] / 'simulation'))
from evv_bridge import Bridge, DeviceBusyError
from evv_http import serve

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
        if os.getenv('EVV_WORK_DIR'):
            portable = Path(os.environ['EVV_WORK_DIR']) / 'renode/renode_1.17.1-portable/renode.exe'
            if portable.is_file():
                return str(portable)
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


class BlinkSession(Bridge):
    def __init__(self, button_pin, led_pin, digest, renode_exe):
        super().__init__(buttons={'button'}, lcd=None, byte_rate=0, digest=digest)
        self.button_pin = button_pin
        self.led_pin = led_pin
        self.edges = 0
        self.pressed = False
        self.token = secrets.token_hex(24)
        self.cfg = json.loads((ROOT / 'simulation/renode.json').read_text(encoding='utf-8'))
        exe = shutil.which(renode_exe) or (renode_exe if Path(renode_exe).is_file() else None)
        if not exe:
            raise FileNotFoundError(f'Renode not found: {renode_exe}')
        env = dict(
            os.environ,
            EVV_STEP_US=str(self.cfg.get('stepUs', 10)),
            EVV_LIVE_SCRIPT=str(OUT / 'bridge.py'),
            EVV_LIVE_KEY=self.token,
            EVV_DEVICE_SCRIPT=str(ROOT / self.cfg['device']),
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

    def _read_logs(self):
        try:
            for raw in self.proc.stdout:
                line = raw.decode(errors='replace').strip()
                if not line:
                    continue
                if line.startswith('EVV LISTEN '):
                    self.connect(int(line.split()[-1]), token=self.token)
                elif any(s in line for s in ('[ERROR]', 'There was an error', 'CPU abort', 'EVV INVALID')):
                    print(line[:400], flush=True)
                    raise RuntimeError(line[:200])
                elif not line.startswith('EVV '):
                    print(line[:400], flush=True)
            if not self.closed:
                raise RuntimeError(f'Renode stopped ({self.proc.wait()})')
        except Exception as exc:
            if not self.closed:
                self.error = self.error or str(exc)
                print('ERROR', self.error, flush=True)
                if self.proc.poll() is None:
                    self.proc.terminate()

    def dispatch(self, message):
        prior = self.leds.get('led', {}).get('value')
        super().dispatch(message)
        if message.get('type') == 'led' and message.get('key') == 'led':
            current = self.leds['led']['value']
            if prior is not None and current != prior:
                self.edges += 1
        elif message.get('type') == 'gpio':
            self.pressed = message.get('edge') == 'down'

    def press(self, key, duration):
        if key != 'button':
            raise ValueError('Invalid button')
        with self.lock:
            if self.sent != self.received:
                raise DeviceBusyError('Device busy')
        super().press(key, duration)

    def state(self):
        base = super().state()
        led = base['leds'].get('led', {'value': False, 'interval': 0})
        base.update(
            interval=led.get('interval') or 0,
            edges=self.edges,
            hardware={
                'gpio': {
                    'buttons': [{'name': 'button', 'line': self.button_pin}],
                    'leds': [{'name': 'led', 'line': self.led_pin}],
                }
            },
            gpio={
                'leds': {str(self.led_pin): bool(led.get('value'))},
                'buttons': {str(self.button_pin): self.pressed},
            },
        )
        return base

    def close(self):
        self.closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.reader.join(timeout=3)
        if self.proc.stdout:
            self.proc.stdout.close()
        super().close()


assets = {
    '/': ('panel/index.html', 'text/html; charset=utf-8'),
    '/index.html': ('panel/index.html', 'text/html; charset=utf-8'),
    '/blink.mjs': ('panel/blink.mjs', 'text/javascript; charset=utf-8'),
}


def create_session():
    button_pin, led_pin = wired_pins()
    digest = verify_manifest()
    if os.getenv('EVV_ADAPTER_PORT'):
        bridge = Bridge(buttons={'button'}, lcd=None, byte_rate=0, digest=digest)
        bridge.connect(int(os.environ['EVV_ADAPTER_PORT']))
        return bridge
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
