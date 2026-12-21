// 对本地实例截图：登录 → 设备视图 / 改口令弹窗 / 内嵌家长界面
import { writeFileSync } from 'node:fs';

const PORT = process.argv[4] || 9226;
const BASE = process.argv[5] || 'http://127.0.0.1:18098';
const PW = process.argv[2];
const outDir = process.argv[3] || 'shots';
if (!PW) { console.error('缺少口令参数'); process.exit(1); }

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
await send('Emulation.setDeviceMetricsOverride', {
  width: 1400, height: 1000, deviceScaleFactor: 2, mobile: false,
});

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1500);
const login = await send('Runtime.evaluate', {
  expression: `fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'})
     .then(r=>r.status+' '+r.statusText).catch(e=>'ERR '+e)`,
  awaitPromise: true, returnByValue: true,
});
console.log('login ->', login.result.value);

async function shot(name, prep, wait = 1800) {
  await send('Page.navigate', { url: `${BASE}/` });
  await sleep(1800);
  if (prep) {
    await send('Runtime.evaluate', { expression: prep, awaitPromise: true });
    await sleep(wait);
  }
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

await shot('hub-devices', `(async()=>{
  await new Promise(r=>setTimeout(r,600));
})()`);

await shot('hub-pwd', `(async()=>{
  document.querySelector('#btn-pwd').click();
  await new Promise(r=>setTimeout(r,400));
})()`, 900);

await shot('hub-template', `(async()=>{
  document.querySelector('nav button[data-view="template"]').click();
  await new Promise(r=>setTimeout(r,3000));
})()`, 4500);

ws.close();
process.exit(0);
