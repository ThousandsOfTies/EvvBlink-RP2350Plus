const fs = require('node:fs');
module.exports = (link, product) => {
  const lines = fs.readFileSync(product.hardware.connections, 'utf8').trim().split(/\r?\n/).map(l => l.split(','));
  function pin(signal) {
    const rows = lines.filter(r => r[4] === signal && (r[0] === 'board' || r[2] === 'board'));
    if (rows.length !== 1) throw Error('Invalid wiring for ' + signal);
    const r = rows[0], n = Number(r[0] === 'board' ? r[1] : r[3]);
    if (!Number.isInteger(n) || n < 0 || n > 33) throw Error('Invalid GPIO');
    return n;
  }
  const button = pin('button'), led = pin('led');
  if (button === led) throw Error('GPIO collision');
  let sent = 0, received = 0, pressed = false, contact = '', interval = 0, edges = 0, value = false;
  let timeout;
  link.onEvent(m => {
    if (m.type === 'led' && m.key === 'led' && typeof m.value === 'boolean' && Number.isInteger(m.interval)) {
      if (value !== m.value) edges++;
      value = m.value; interval = m.interval; return;
    }
    if (m.type !== 'gpio' || m.seq !== received + 1 || m.seq > sent || m.key !== 'button' || m.edge !== (pressed ? 'up' : 'down'))
      throw Error('Invalid contact');
    pressed = m.edge === 'down';
    contact = m.key + ' ' + m.edge;
    if (!pressed) { received = m.seq; clearTimeout(timeout); }
  });
  return {
    state: () => ({
      leds: { led: { value, interval } }, interval, edges, sent, received, contact,
      hardware: { gpio: { buttons: [{ name: 'button', line: button }], leds: [{ name: 'led', line: led }] } },
      gpio: { leds: { [led]: value }, buttons: { [button]: pressed } },
    }),
    post(route, input, res, fail) {
      if (route !== '/api/button') return fail(404);
      const { key, ms = 140 } = input;
      if (key !== 'button' || !Number.isInteger(ms) || ms < 0 || ms > 60000) return fail(400, 'Invalid button');
      if (sent !== received) return fail(409, 'Device busy');
      link.send({ type: 'button', key, seq: ++sent, ms: Math.max(120, Math.min(2000, ms)) });
      timeout = setTimeout(() => link.fatal ? link.fatal('Firmware timeout') : process.exit(1), 30000);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ audio: 0, sequence: 0 }));
    },
  };
};
