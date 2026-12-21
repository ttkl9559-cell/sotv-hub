// 截「家长界面版本条」：场景 A（设备未就绪）/ 场景 B（可更新）
import { writeFileSync } from 'node:fs';

const PORT = process.argv[2] || '9229';
const BASE = process.argv[3] || 'http://192.168.124.8:18092';
const outDir = process.argv[4] || 'shots';

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let id = 0; const pending = new Map();
ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result); }
});
const send = (method, params = {}) => { const mid = ++id; ws.send(JSON.stringify({ id: mid, method, params })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (e, ap = true) => (await send('Runtime.evaluate', { expression: e, awaitPromise: ap, returnByValue: true })).result?.value;

await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
await send('Network.setCacheDisabled', { cacheDisabled: true });
await send('Emulation.setDeviceMetricsOverride', { width: 1480, height: 950, deviceScaleFactor: 1.5, mobile: false });

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1200);
// 登录：直接用页面上的表单
await js(`(()=>{const p=document.querySelector('#login-pwd'); if(p){p.value='000000'; document.querySelector('#login-form').requestSubmit();} return !!p;})()`);
await sleep(2500);

async function shot(name) {
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

console.log('banner(场景A):', await js(`document.querySelector('#admin-banner')?.innerText.slice(0,120)`));
await shot('admin-banner-a');

// 绕过页面：在页面上下文里调后端接口不太好——由外部 ssh 改状态后再 reload 截场景 B
ws.close();
process.exit(0);
