// 验证：在 hub 内嵌的家长界面里改一个值，只改模板草稿，不碰真实设备。
// 用法：node tests/verify-admin-save.mjs <口令> [CDP端口] [BASE]
const PW = process.argv[2] || '000000';
const PORT = Number(process.argv[3] || 9226);
const BASE = process.argv[4] || 'http://127.0.0.1:18098';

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
const send = (method, params = {}) => {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalx = async (expression) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  return r.result.value;
};

await send('Page.enable');
await send('Runtime.enable');
await send('Page.navigate', { url: `${BASE}/` });
await sleep(1500);
console.log('login ->', await evalx(`fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'}).then(r=>r.status)`));

await send('Page.navigate', { url: `${BASE}/` });
await sleep(1800);
await evalx(`document.querySelector('nav button[data-view="template"]').click()`);
await sleep(5000);

const before = await evalx(`fetch('/api/template').then(r=>r.json()).then(d=>JSON.stringify({
  daily: d.data.dailyMinutes, rounds: d.data.roundsPerDay }))`);
console.log('改之前 ->', before);

const click = await evalx(`(()=>{
  const doc = document.querySelector('#admin-frame').contentDocument;
  const rows = [...doc.querySelectorAll('[data-slot=field]')];
  const row = rows.find(r => r.textContent.includes('每天最多看多久'));
  if (!row) return 'row not found, fields=' + rows.length;
  const btns = [...row.querySelectorAll('button')];
  btns[btns.length - 1].click();
  return 'clicked, buttons=' + btns.length;
})()`);
console.log('点击 ->', click);

await sleep(3500);

const after = await evalx(`fetch('/api/template').then(r=>r.json()).then(d=>JSON.stringify({
  daily: d.data.dailyMinutes, rounds: d.data.roundsPerDay }))`);
console.log('改之后 ->', after);

ws.close();
process.exit(0);
