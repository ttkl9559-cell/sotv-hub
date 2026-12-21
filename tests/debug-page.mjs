// 抓页面运行时错误
const PORT = process.argv[2] || '9228';
const BASE = process.argv[3] || 'http://127.0.0.1:18098';
const PW = process.argv[4] || '000000';

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let id = 0;
const pending = new Map();
ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result); }
  else if (m.method === 'Runtime.exceptionThrown') {
    const d = m.params.exceptionDetails;
    console.log('[EXC]', d.text, '|', (d.exception && (d.exception.description || d.exception.value)) || '');
    console.log('   at', d.url, d.lineNumber + ':' + d.columnNumber);
  } else if (m.method === 'Log.entryAdded') {
    console.log('[LOG]', m.params.entry.level, m.params.entry.text);
  }
});
function send(method, params = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expression, awaitPromise = true) => {
  const r = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true });
  return r.result && r.result.value;
};

await send('Runtime.enable');
await send('Log.enable');
await send('Page.enable');
await send('Page.navigate', { url: `${BASE}/` });
await sleep(1200);
console.log('login:', await js(`fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'}).then(r=>r.status)`));
await send('Page.reload', {});
await sleep(3000);

console.log('login hidden?', await js(`document.querySelector('#login').className`));
console.log('app hidden?', await js(`document.querySelector('#app').className`));
console.log('chips:', await js(`document.querySelector('#dev-chips').textContent.trim().slice(0,120)`));
console.log('frame cls:', await js(`document.querySelector('#dev-frame').className`));
console.log('frame src:', await js(`document.querySelector('#dev-frame').getAttribute('src')`));
console.log('placeholder:', await js(`document.querySelector('#dev-placeholder').textContent.trim().slice(0,100)`));
console.log('devices:', await js(`fetch('/api/devices').then(r=>r.text()).then(t=>t.slice(0,160))`));
ws.close();
process.exit(0);
