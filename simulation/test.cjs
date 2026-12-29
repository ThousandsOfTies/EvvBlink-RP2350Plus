const assert = require('node:assert/strict');
const origin = process.argv[2] || 'http://127.0.0.1:8811';
const wait = ms => new Promise(r => setTimeout(r, ms));
const state = async () => (await fetch(origin + '/api/state')).json();
async function settled() {
  for (let i = 0; i < 50; i++) {
    const s = await state();
    if (s.ready && s.interval && !Object.values(s.gpio.buttons)[0]) return s;
    await wait(50);
  }
  throw Error('Board not ready');
}
(async () => {
  let s = await settled();
  assert.equal(s.protocol, 'EVV/2');
  assert.equal(s.transport, 'tcp');
  assert(Number.isInteger(s.adapter_port));
  const invalid = await fetch(origin + '/api/button', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key: 'reset', ms: 180 }),
  });
  assert.equal(invalid.status, 400);
  const start = s.interval;
  assert([125, 500].includes(start));
  for (const expected of [625 - start, start]) {
    const r = await fetch(origin + '/api/button', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: 'button', ms: 200 }),
    });
    assert(r.ok);
    const seq = s.sent + 1;
    await wait(310); s = await settled();
    assert.equal(s.sent, seq);
    assert.equal(s.received, seq);
    assert.equal(s.contact, 'button up');
    assert.equal(s.interval, expected);
    await wait(1150);
    const edges = (await state()).edges - s.edges;
    console.log(expected, 'ms', edges, 'edges');
    assert(expected === 125 ? edges >= 5 && edges <= 11 : edges >= 1 && edges <= 3);
  }
  console.log('PASS Blink');
})();
