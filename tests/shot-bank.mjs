// 对本地实例截图：设备页 / 题库页 / 预检弹窗
import { writeFileSync } from 'node:fs';

const PORT = process.argv[2] || 9227;
const BASE = process.argv[3] || 'http://127.0.0.1:18098';
const PW = process.argv[4] || '000000';
const outDir = process.argv[5] || 'shots';

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));

let id = 0;
const pending = new Map();
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
  }
});
function send(method, params = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await send('Page.enable');
await send('Runtime.enable');
await send('Emulation.setDeviceMetricsOverride',
  { width: 1400, height: 980, deviceScaleFactor: 2, mobile: false });

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1500);
const login = await send('Runtime.evaluate', {
  expression: `fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'})
     .then(r=>r.status+' '+r.statusText).catch(e=>'ERR '+e)`,
  awaitPromise: true, returnByValue: true,
});
console.log('login ->', login.result.value);

async function shot(name, prep, wait = 1600) {
  await send('Page.navigate', { url: `${BASE}/` });
  await sleep(1600);
  if (prep) {
    await send('Runtime.evaluate', { expression: prep, awaitPromise: true });
    await sleep(wait);
  }
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

await shot('bank-devices');

await shot('bank-view', `(async()=>{
  document.querySelector('nav button[data-view="bank"]').click();
  await new Promise(r=>setTimeout(r,1500));
})()`, 2200);

await shot('bank-check', `(async()=>{
  document.querySelector('nav button[data-view="bank"]').click();
  await new Promise(r=>setTimeout(r,1200));
  document.querySelector('#btn-bank-check').click();
  await new Promise(r=>setTimeout(r,1200));
})()`, 2600);

ws.close();
process.exit(0);
