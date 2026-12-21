// 用 CDP 截图：注入会话 Cookie → 打开页面 → 切视图 → 截图
import { readFileSync, writeFileSync } from 'node:fs';

const PORT = 9223;
const BASE = 'http://127.0.0.1:18098';
const cookie = readFileSync('.shot-cookie.txt', 'utf8').trim();
const outDir = process.argv[2] || '.';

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
await send('Network.enable');
await send('Emulation.setDeviceMetricsOverride', {
  width: 1280, height: 1000, deviceScaleFactor: 2, mobile: false,
});

await send('Network.setCookie', {
  name: 'hub_session', value: cookie, domain: '127.0.0.1', path: '/',
});

async function shot(name, prep) {
  await send('Page.navigate', { url: `${BASE}/` });
  await sleep(1600);
  if (prep) {
    await send('Runtime.evaluate', { expression: prep, awaitPromise: true });
    await sleep(1400);
  }
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

// 1. 设备列表
await shot('hub-devices');

// 2. 模板页（滚动到时段网格）
await shot('hub-template', `(async()=>{
  document.querySelector('nav button[data-view="template"]').click();
  await new Promise(r=>setTimeout(r,600));
  const wk = document.querySelector('.fld[data-type="week"]');
  if (wk) wk.scrollIntoView({block:'center'});
})()`);

// 3. 下发结果弹窗
await shot('hub-result', `(async()=>{
  document.querySelector('nav button[data-view="devices"]').click();
  await new Promise(r=>setTimeout(r,400));
  const r = await fetch('/api/apply',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({device_ids:['mock-tv-0001'],dry_run:true})});
  const d = await r.json();
  showResult(d);
})()`);

// 4. 历史
await shot('hub-history', `(async()=>{
  document.querySelector('#modal-close').click();
  document.querySelector('nav button[data-view="history"]').click();
})()`);

ws.close();
process.exit(0);
