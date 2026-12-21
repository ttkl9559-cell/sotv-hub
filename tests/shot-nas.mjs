// 对 NAS 上已部署的实例截图：先在页面里登录拿 Cookie，再依次截图
import { writeFileSync } from 'node:fs';

const PORT = 9224;
const BASE = 'http://192.168.124.8:8098';
const PW = process.argv[2];
const outDir = process.argv[3] || '.';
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
  width: 1280, height: 980, deviceScaleFactor: 2, mobile: false,
});

// 登录：页面上下文里 fetch，浏览器自动存 HttpOnly Cookie
await send('Page.navigate', { url: `${BASE}/` });
await sleep(1500);
const login = await send('Runtime.evaluate', {
  expression: `fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'})
     .then(r=>r.status+' '+r.statusText).catch(e=>'ERR '+e)`,
  awaitPromise: true, returnByValue: true,
});
console.log('login ->', login.result.value);

async function shot(name, prep) {
  await send('Page.navigate', { url: `${BASE}/` });
  await sleep(1800);
  if (prep) {
    await send('Runtime.evaluate', { expression: prep, awaitPromise: true });
    await sleep(1500);
  }
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

await shot('nas-devices');
await shot('nas-template', `(async()=>{
  document.querySelector('nav button[data-view="template"]').click();
  await new Promise(r=>setTimeout(r,700));
  const wk = document.querySelector('.fld[data-type="week"]');
  if (wk) wk.scrollIntoView({block:'center'});
})()`);

ws.close();
process.exit(0);
