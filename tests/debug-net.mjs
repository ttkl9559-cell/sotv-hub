// 监听 iframe 里的网络请求，找出卡住的原因
const PORT = process.argv[2] || '9228';
const BASE = process.argv[3] || 'http://127.0.0.1:18098';
const PW = process.argv[4] || '000000';
const SECONDS = Number(process.argv[5] || 12);

const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let id = 0;
const pending = new Map();
const reqs = new Map();
ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result); return; }
  if (m.method === 'Network.requestWillBeSent') {
    const u = m.params.request.url;
    if (u.includes('/dapi/') || u.includes('/api/')) reqs.set(m.params.requestId, { url: u, method: m.params.request.method, status: '...' });
  } else if (m.method === 'Network.responseReceived') {
    const r = reqs.get(m.params.requestId);
    if (r) r.status = m.params.response.status;
  } else if (m.method === 'Network.loadingFailed') {
    const r = reqs.get(m.params.requestId);
    if (r) r.status = 'FAIL ' + (m.params.errorText || '');
  } else if (m.method === 'Runtime.exceptionThrown') {
    const d = m.params.exceptionDetails;
    console.log('[EXC]', d.text, (d.exception && d.exception.description) || '');
  }
});
function send(method, params = {}) {
  const mid = ++id; ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (e, ap = true) => (await send('Runtime.evaluate', { expression: e, awaitPromise: ap, returnByValue: true })).result?.value;

await send('Network.enable'); await send('Runtime.enable'); await send('Page.enable');
await send('Network.setCacheDisabled', { cacheDisabled: true });
await send('Page.navigate', { url: `${BASE}/` });
await sleep(1000);
await js(`fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:${JSON.stringify(PW)}}),credentials:'include'}).then(r=>r.status)`);
await send('Page.reload', {});
await sleep(2500);
await js(`(async()=>{const b=[...document.querySelectorAll('.dev-chip')].find(x=>x.textContent.includes('模拟电视'));if(b&&!b.classList.contains('active'))b.click();await new Promise(r=>setTimeout(r,500));})()`);
await sleep(SECONDS * 1000);

console.log('--- 请求 ---');
for (const r of reqs.values()) console.log(r.status, r.method, r.url.replace(BASE, ''));
console.log('--- iframe 正文 ---');
console.log(await js(`(()=>{const f=document.querySelector('#dev-frame');try{return f.contentDocument.body.innerText.replace(/\\s+/g,' ').slice(0,300);}catch(e){return 'ERR '+e}})()`));
ws.close(); process.exit(0);
