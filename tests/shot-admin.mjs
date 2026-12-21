// 打开内嵌家长界面（/admin/#/rules）截图
import { writeFileSync } from 'node:fs';

const PORT = 9225;
const BASE = 'http://127.0.0.1:18098';
const PW = process.argv[2] || 'test123';
const outDir = process.argv[3] || '.';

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
  width: 1400, height: 1100, deviceScaleFactor: 2, mobile: false,
});

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1200);
const r = await send('Runtime.evaluate', {
  expression: `fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'})
    .then(x=>x.status).catch(e=>'ERR '+e)`,
  awaitPromise: true, returnByValue: true,
});
console.log('login ->', r.result.value);

await send('Page.navigate', { url: `${BASE}/admin/#/rules` });
await sleep(3500);

const probe = await send('Runtime.evaluate', {
  expression: `JSON.stringify({
    hash: location.hash,
    hasRoot: !!document.querySelector('#root')?.children.length,
    title: document.title,
    h1: document.querySelector('h1')?.textContent || '',
    tabs: [...document.querySelectorAll('[role=tab]')].map(t=>t.textContent.trim()),
    fields: document.querySelectorAll('[data-slot=field]').length,
    bodyText: (document.body.innerText||'').slice(0,300)
  })`,
  returnByValue: true,
});
console.log('probe ->', probe.result.value);

const { data } = await send('Page.captureScreenshot', { format: 'png' });
writeFileSync(`${outDir}/admin-rules.png`, Buffer.from(data, 'base64'));
console.log('saved admin-rules.png');

ws.close();
process.exit(0);
