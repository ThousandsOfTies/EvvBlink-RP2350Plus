const byId = id => document.getElementById(id);
let buttonLine, locked = false;

async function update() {
  try {
    const state = await (await fetch('/api/state', {cache: 'no-store'})).json();
    if (!state.ready || !state.interval) throw Error();
    buttonLine = state.hardware.gpio.buttons[0].line;
    const ledLine = state.hardware.gpio.leds[0].line;
    const on = Boolean(state.leds?.led?.value ?? state.gpio.leds[ledLine]);
    byId('lamp').dataset.lit = String(on);
    byId('led').textContent = 'LED ' + (on ? '点灯' : '消灯') + ' · GP' + ledLine;
    byId('connection').textContent =
      `Renode RV32IMC (${state.protocol}) · 切替間隔 ${state.interval} ms · ボタン GP${buttonLine}` +
      (state.contact ? ` · ${state.contact}` : '');
    byId('button').disabled = locked || Boolean(state.gpio.buttons[buttonLine]);
  } catch {
    byId('button').disabled = true;
    byId('connection').textContent = 'Renode 接続待ち';
  } finally {
    setTimeout(update, 50);
  }
}

byId('button').onclick = async () => {
  locked = true;
  byId('button').disabled = true;
  try {
    const r = await fetch('/api/button', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key: 'button', ms: 180}),
    });
    if (!r.ok) throw Error();
  } catch {
    byId('connection').textContent = 'ボタン操作に失敗しました';
  } finally {
    locked = false;
  }
};

update();
