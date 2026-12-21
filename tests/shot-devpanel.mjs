// 设备页截图：上方设备 chip + 下方内嵌家长后台
import { writeFileSync } from 'node:fs';

const PORT = process.argv[3] || '9228';
const BASE = process.argv[4] || 'http://127.0.0.1:18098';
const PW = process.argv[2];
const outDir = process.argv[5] || 'shots';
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
const evalJs = async (expression, awaitPromise = true) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true });
  return r.result ? r.result.value : undefined;
};

await send('Page.enable');
await send('Runtime.enable');
await send('Network.enable');
await send('Network.setCacheDisabled', { cacheDisabled: true });
await send('Emulation.setDeviceMetricsOverride', {
  width: 1480, height: 1000, deviceScaleFactor: 1.5, mobile: false,
});

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1500);
console.log('login ->', await evalJs(`fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'})
  .then(r=>r.status).catch(e=>'ERR '+e)`));

await send('Page.navigate', { url: `${BASE}/` });
await sleep(2200);

// 先选中「模拟电视」（它是唯一存了密码的那台）
await evalJs(`(async()=>{
  const b=[...document.querySelectorAll('.dev-chip')].find(x=>x.textContent.includes('模拟电视'));
  if(b && !b.classList.contains('active')) b.click();
  await new Promise(r=>setTimeout(r,400));
})()`);
await sleep(800);

// 等 iframe 里的家长后台真正渲染出来（纯文本长度作为信号）
for (let i = 0; i < 30; i += 1) {
  const len = await evalJs(`(()=>{
    const f=document.querySelector('#dev-frame');
    if(!f || f.classList.contains('hidden')) return -1;
    try{ return (f.contentDocument.body.innerText||'').length; }catch(e){ return -2; }
  })()`);
  console.log('iframe text len =', len);
  if (len > 200) break;
  await sleep(700);
}

async function shot(name) {
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(data, 'base64'));
  console.log('saved', name);
}

await shot('dev-panel');

// 切到没密码的那台，应该出现占位提示
await evalJs(`(async()=>{
  const b=[...document.querySelectorAll('.dev-chip')].find(x=>x.textContent.includes('客厅平板'));
  if(b) b.click();
  await new Promise(r=>setTimeout(r,600));
})()`);
await sleep(900);
await shot('dev-needpwd');

// 切回第一台
await evalJs(`(async()=>{
  const b=[...document.querySelectorAll('.dev-chip')].find(x=>x.textContent.includes('模拟电视'));
  if(b) b.click();
  await new Promise(r=>setTimeout(r,1500));
})()`);
await sleep(2000);

// 点一下家长后台里的「学习规则」，看是不是真的在操作这台设备
console.log('after switch:', await evalJs(`(()=>{
  const f=document.querySelector('#dev-frame');
  try{ return (f.contentDocument.body.innerText||'').slice(0,80).replace(/\\s+/g,' '); }catch(e){ return 'ERR'; }
})()`));
await shot('dev-panel2');

// 手机窄屏
await send('Emulation.setDeviceMetricsOverride', {
  width: 390, height: 844, deviceScaleFactor: 2, mobile: true,
});
await sleep(1200);
await shot('dev-mobile');

ws.close();
process.exit(0);
