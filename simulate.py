"""Evv hooks for the RP2350-PLUS Blink protocol v1 Renode simulator."""
import hashlib, json, os, secrets, subprocess, sys, time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
PORT = int(os.getenv('EVV_PANEL_PORT', '8811'))
URL = f'http://127.0.0.1:{PORT}'
LOG = ROOT / '.evv' / ('renode.log' if PORT == 8811 else f'renode-{PORT}.log')
TOKEN_FILE = ROOT / '.evv' / ('renode.token' if PORT == 8811 else f'renode-{PORT}.token')
MANIFEST = ROOT / '.evv/simulation/manifest.json'
PRODUCT_ID = 'blink-rp2350-plus'


def write_token(token):
    TOKEN_FILE.parent.mkdir(exist_ok=True)
    TOKEN_FILE.write_text(token, encoding='utf-8')
    if os.name != 'nt':
        os.chmod(TOKEN_FILE, 0o600)


def expected_sha():
    if not MANIFEST.is_file():
        raise SystemExit('Missing .evv/simulation/manifest.json. Run python build.py simulation first.')
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    elf = ROOT / '.evv/simulation/firmware.elf'
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    if manifest.get('product') != PRODUCT_ID or manifest['files']['firmware.elf'] != digest:
        raise SystemExit('Simulation artifacts changed. Run python build.py simulation.')
    return digest


def api(path='state', body=None, headers=None):
    hdrs = {'Content-Type': 'application/json'}
    if headers:
        hdrs.update(headers)
    request = Request(
        URL + '/api/' + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers=hdrs,
    )
    with urlopen(request, timeout=3) as response:
        return json.load(response)


def state():
    try:
        data = api()
    except OSError:
        return None
    if data.get('product') != PRODUCT_ID:
        raise SystemExit(f'Port {PORT} in use')
    return data


def start(background):
    digest = expected_sha()
    current = state()
    if current and current.get('sha256') != digest:
        raise SystemExit('Simulation firmware changed. Stop the previous session first.')
    proc = None
    if not current:
        token = secrets.token_hex(32)
        write_token(token)
        cmd = [sys.executable, '-u', '-B', 'simulation/server.py']
        env = dict(os.environ, EVV_SHUTDOWN_TOKEN=token)
        if not background:
            raise SystemExit(subprocess.call(cmd, cwd=ROOT, env=env))
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open('wb') as log:
            proc = subprocess.Popen(
                cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=os.name != 'nt', creationflags=0x08000000 if os.name == 'nt' else 0,
            )
    for _ in range(240):
        current = state()
        if current and current.get('ready') and current.get('interval'):
            print(URL, current['sha256'])
            return
        if current and current.get('error') or proc and proc.poll() is not None:
            break
        time.sleep(.25)
    raise SystemExit((current or {}).get('error') or 'Renode failed to start. See ' + str(LOG))


def settled():
    for _ in range(80):
        s = state()
        if s and s.get('ready') and s.get('interval') and not any(s.get('gpio', {}).get('buttons', {}).values()):
            return s
        time.sleep(.05)
    raise SystemExit('Board did not settle')


def test():
    start(True)
    s = settled()
    if (
        s.get('protocol') != 'v1'
        or s.get('transport') != 'tcp'
        or 'board.gpio' not in s.get('services', {})
        or s.get('product') != PRODUCT_ID
    ):
        raise SystemExit(f'Unexpected state contract: {s}')
    try:
        api('button', {'key': 'reset', 'ms': 180})
    except HTTPError as exc:
        if exc.code != 400:
            raise SystemExit(f'Expected HTTP 400 for invalid key, got {exc.code}')
    else:
        raise SystemExit('Expected HTTP 400 for invalid key')

    initial = s['interval']
    if initial not in (125, 500):
        raise SystemExit(f'Unexpected initial interval: {initial}')
    for expected in (625 - initial, initial):
        api('button', {'key': 'button', 'ms': 200})
        seq = s['sent'] + 1
        time.sleep(.31)
        s = settled()
        if s['sent'] != seq or s['received'] != seq or s['contact'] != 'button up' or s['interval'] != expected:
            raise SystemExit(f'Unexpected state after press: {s}')
        time.sleep(1.15)
        edges = state()['edges'] - s['edges']
        print(expected, 'ms', edges, 'edges')
        if not (5 <= edges <= 11 if expected == 125 else 1 <= edges <= 3):
            raise SystemExit(f'Unexpected LED edge count for {expected} ms: {edges}')
    print('PASS', PRODUCT_ID, 'v1 500 <-> 125 ms')


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'start'
    if cmd in ('start', 'run'):
        start(cmd == 'start')
    elif cmd == 'test':
        test()
    elif cmd == 'status':
        print(json.dumps(state(), ensure_ascii=False))
    elif cmd == 'logs':
        print(LOG.read_text(encoding='utf8', errors='replace')[-3500:])
    elif cmd == 'stop':
        if state():
            headers = {}
            if TOKEN_FILE.is_file():
                headers['Authorization'] = 'Bearer ' + TOKEN_FILE.read_text(encoding='utf-8').strip()
            api('shutdown', {}, headers=headers)
            for _ in range(80):
                if not state():
                    break
                time.sleep(.1)
            else:
                raise SystemExit('Timed out stopping Renode')
        TOKEN_FILE.unlink(missing_ok=True)
        print('Stopped')
    else:
        raise SystemExit('Expected start | run | status | test | stop | logs')
