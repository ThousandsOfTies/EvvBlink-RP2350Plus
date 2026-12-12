import { JsonTransport } from '/gar-components/json-transport.mjs';

const button = document.querySelector('#button');
const lamp = document.querySelector('#lamp');
const status = document.querySelector('#connection');
const led = document.querySelector('#led');
const ws = new URL('/ws', location.href);
ws.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
const bridge = new JsonTransport({url: ws.href});
let buttonLine;
let ledLine;

function display(on) {
  lamp.dataset.lit = String(on);
  led.textContent = on ? 'LED 点灯' : 'LED 消灯';
}

bridge.addEventListener('connection', ({detail}) => {
  button.disabled = true;
  status.textContent = detail.connected ? 'GPIOの接続を確認中' : '接続が切れました';
});
bridge.addEventListener('message', ({detail}) => {
  if (detail.type === 'init') {
    const {gpio} = detail.state.hardware;
    buttonLine = gpio.buttons.find(({name}) => name === 'button')?.line;
    ledLine = gpio.leds.find(({name}) => name === 'led')?.line;
    if (buttonLine === undefined || ledLine === undefined) return;
    display(Boolean(detail.state.gpio.leds[ledLine]));
    button.disabled = false;
    status.textContent = '仮想GPIOに接続済み';
  } else if (detail.type === 'led' && detail.line === ledLine) {
    display(detail.value);
  }
});
button.addEventListener('click', async () => {
  button.disabled = true;
  try {
    const response = await fetch('/api/button/press', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({line: buttonLine, duration_ms: 150}),
    });
    if (!response.ok) throw new Error(String(response.status));
  } catch {
    status.textContent = 'ボタンを操作できませんでした';
  } finally {
    button.disabled = !bridge.connected;
  }
});
window.addEventListener('pagehide', () => bridge.close(), {once: true});
bridge.connect();
