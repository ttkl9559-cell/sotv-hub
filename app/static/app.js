/* sotv-hub 前端：设备 / 模板 / 历史 三个视图 */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

const S = {
  devices: [],
  tpl: { data: {} },
  schema: null,
  fieldMap: {},
  view: 'devices',
};

const STATUS = {
  ok: '完成', partial: '部分完成', failed: '失败', skipped: '跳过',
  changed: '已改', not_effective: '未生效', error: '错误', skip: '跳过',
};
const WEEK_DAYS = ['一', '二', '三', '四', '五', '六', '日'];

/* ------------------------------------------------------------------ 基础 */
async function api(path, opts = {}) {
  const o = { credentials: 'same-origin', ...opts };
  if (o.body && typeof o.body !== 'string') o.body = JSON.stringify(o.body);
  o.headers = { 'Content-Type': 'application/json', ...(o.headers || {}) };
  const r = await fetch(path, o);
  const txt = await r.text();
  let data = null;
  if (txt) {
    try { data = JSON.parse(txt); } catch { data = txt; }
  }
  if (!r.ok) {
    const msg = (data && (data.error || data.detail)) || `HTTP ${r.status}`;
    throw new Error(msg);
  }
  return data;
}

let toastTimer = null;
function toast(msg, ms = 2600) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), ms);
}

function modal(title, html) {
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = html;
  $('#modal').classList.remove('hidden');
}

function closeModal() {
  $('#modal').classList.add('hidden');
  $('#modal-body').innerHTML = '';
}

function ago(ts) {
  if (!ts) return '—';
  const d = Math.floor(Date.now() / 1000) - ts;
  if (d < 60) return '刚刚';
  if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
  if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
  return `${Math.floor(d / 86400)} 天前`;
}

function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

const labelOf = (k) => (S.fieldMap[k] ? S.fieldMap[k].label : k);

function showVal(k, v) {
  if (k === 'weekSlots') {
    if (Array.isArray(v) && v.length === 7) {
      const n = v.reduce((sum, d) => sum + (String(d).split('').filter((c) => c === '1').length), 0);
      return `每周 ${n} 个半小时`;
    }
    return '（时段网格）';
  }
  if (v === undefined || v === null || v === '') return '（空）';
  if (typeof v === 'boolean') return v ? '开' : '关';
  if (Array.isArray(v)) return v.length ? v.join('、') : '（空）';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/* ------------------------------------------------------------------ 启动 */
async function boot() {
  try {
    const me = await api('/api/me');
    $('#net').textContent = me.subnet ? `网段 ${me.subnet}.0/24` : '';
    if (!me.authed) return showLogin();
    showApp(me);
  } catch {
    showLogin();
  }
}

function updatePwdBanner(isDefault) {
  const el = $('#pwd-banner');
  if (!el) return;
  const muted = sessionStorage.getItem('hub-banner-hidden') === '1';
  el.classList.toggle('hidden', !isDefault || muted);
}

function openChangePwd() {
  modal('修改访问口令', `
    <p class="muted" style="margin-top:0">
      改完以后，其它浏览器上的登录会立刻失效，只有当前这个页面继续有效。
    </p>
    <div class="pwd-form">
      <label>当前口令<input type="password" id="pwd-old" autocomplete="current-password"></label>
      <label>新口令<input type="password" id="pwd-new" autocomplete="new-password" placeholder="至少 4 位"></label>
      <label>再输一次<input type="password" id="pwd-new2" autocomplete="new-password"></label>
    </div>
    <div id="pwd-msg" class="err"></div>
    <div style="margin-top:12px;text-align:right">
      <button id="pwd-go" class="primary">确认修改</button>
    </div>`);
  $('#pwd-old').focus();
  $('#pwd-go').onclick = async () => {
    const o = $('#pwd-old').value;
    const n = $('#pwd-new').value;
    const n2 = $('#pwd-new2').value;
    const msg = $('#pwd-msg');
    msg.textContent = '';
    if (n.length < 4) { msg.textContent = '新口令至少 4 位'; return; }
    if (n !== n2) { msg.textContent = '两次输入不一致'; return; }
    if (n === o) { msg.textContent = '新口令与原口令相同'; return; }
    try {
      await api('/api/password', { method: 'POST', body: { old: o, new: n } });
      closeModal();
      toast(n.length >= 6 ? '口令已修改' : '已修改（不足 6 位时无法在设备家长面板手动登录）', 5000);
      updatePwdBanner(false);
    } catch (err) {
      msg.textContent = err.message;
    }
  };
}

function showLogin() {
  $('#login').classList.remove('hidden');
  $('#app').classList.add('hidden');
  $('#login-pwd').focus();
}

function showApp(me) {
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  updatePwdBanner(Boolean(me && me.default_password));
  loadDevices();
  loadTemplate();
  loadAdminStatus();
}

$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#login-msg').textContent = '';
  try {
    const res = await api('/api/login', { method: 'POST', body: { password: $('#login-pwd').value } });
    $('#login-pwd').value = '';
    showApp(res);
  } catch (err) {
    $('#login-msg').textContent = err.message;
  }
});

$('#btn-pwd').addEventListener('click', openChangePwd);
$('#btn-banner-fix').addEventListener('click', openChangePwd);
$('#btn-banner-hide').addEventListener('click', () => {
  sessionStorage.setItem('hub-banner-hidden', '1');
  $('#pwd-banner').classList.add('hidden');
});

$('#btn-logout').addEventListener('click', async () => {
  await api('/api/logout', { method: 'POST' });
  location.reload();
});

$('#modal-close').addEventListener('click', closeModal);
$('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });

$$('nav button').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));

function switchView(v) {
  S.view = v;
  $$('nav button').forEach((b) => b.classList.toggle('active', b.dataset.view === v));
  ['devices', 'template', 'bank', 'history'].forEach((name) => {
    const el = $(`#view-${name}`);
    if (el) el.classList.toggle('hidden', name !== v);
  });
  document.body.classList.toggle('wide', v === 'template');
  if (v === 'template') renderTemplate();
  if (v === 'history') loadAudit();
  if (v === 'devices') { fitStage(); loadAdminStatus(); }
  if (v === 'bank' && window.BankView) window.BankView.mount();
}

/* ------------------------------------------------------------------ 家长界面版本 */
let ADMIN_ST = null;

async function loadAdminStatus() {
  try {
    ADMIN_ST = await api('/api/admin/status');
  } catch {
    return;
  }
  renderAdminBanner();
}

function adminBtn(act, label, cls) {
  return `<button class="small ${cls || 'ghost'}" data-adm="${act}">${esc(label)}</button>`;
}

function renderAdminBanner() {
  const el = $('#admin-banner');
  if (!el) return;
  const st = ADMIN_ST;
  if (!st || !st.has_admin) { el.classList.add('hidden'); return; }
  const cur = st.current || {};
  const prev = st.prev || {};
  const latest = st.latest || {};
  const cv = cur.version || '未知';
  const lv = latest.version || '';
  let html = '';
  let warn = false;

  if (st.update_available && st.devices_ready) {
    html = `<span class="ab-text">家长界面 <b>v${esc(cv)}</b> → 上游新版 <b>v${esc(lv)}</b>${latest.source === 'github' ? '（GitHub）' : ''}</span>`
      + adminBtn('update', '更新界面', 'primary') + adminBtn('ignore', '忽略此版本');
  } else if (st.update_available && !st.devices_ready) {
    warn = true;
    const names = (st.devices_outdated || []).map((d) => `${d.name} ${d.version || '旧版'}`).join('、');
    html = `<span class="ab-text">家长界面 v${esc(cv)} · 设备还没到 v${esc(lv)}（${esc(names)}）—— 先升设备 App，再更新界面</span>`
      + adminBtn('update', '仍然更新', 'warn-solid') + adminBtn('ignore', '忽略此版本');
  } else if ((st.ui_ahead_of_device || []).length) {
    warn = true;
    const names = st.ui_ahead_of_device.map((d) => `${d.name} ${d.version || '旧版'}`).join('、');
    html = `<span class="ab-text">家长界面 v${esc(cv)} 比设备新（${esc(names)}），部分页面可能报错</span>`
      + (st.prev_available ? adminBtn('rollback', '返回上一版') : '');
  } else if (st.prev_available) {
    html = `<span class="ab-text">家长界面 <b>v${esc(cv)}</b> · 上一版 v${esc(prev.version || '?')}</span>`
      + adminBtn('rollback', '返回上一版');
  } else {
    html = `<span class="ab-text">家长界面 <b>v${esc(cv)}</b></span>`;
  }
  html += adminBtn('check', '检查更新');
  el.classList.toggle('warn', warn);
  el.innerHTML = html;
  el.classList.remove('hidden');
}

function reloadDevFrame() {
  const f = $('#dev-frame');
  const id = f && f.dataset.dev;
  if (!f || !id) return;
  f.dataset.dev = '';
  f.src = `/admin/?dev=${encodeURIComponent(id)}&r=${Date.now()}`;
}

$('#admin-banner').addEventListener('click', async (e) => {
  const b = e.target.closest('button[data-adm]');
  if (!b) return;
  const act = b.dataset.adm;
  const st = ADMIN_ST || {};
  try {
    if (act === 'check') {
      b.disabled = true; b.textContent = '检查中…';
      ADMIN_ST = await api('/api/admin/check', { method: 'POST' });
      renderAdminBanner();
      toast((ADMIN_ST.latest && ADMIN_ST.latest.version) ? `上游最新 v${ADMIN_ST.latest.version}` : '没查到上游版本');
    } else if (act === 'ignore') {
      const v = (st.latest || {}).version || '';
      ADMIN_ST = await api('/api/admin/ignore', { method: 'POST', body: { version: v } });
      renderAdminBanner();
      toast(`已忽略 v${v}`);
    } else if (act === 'update') {
      if (!st.devices_ready && !confirm(`设备还没升到 v${(st.latest || {}).version}，这个界面比设备新，部分页面可能报错。\n\n仍然更新？（之后可点「返回上一版」）`)) return;
      b.disabled = true; b.textContent = '下载中…';
      const res = await api('/api/admin/update', { method: 'POST' });
      toast(`家长界面已更新到 v${res.installed.version}`);
      await loadAdminStatus();
      reloadDevFrame();
    } else if (act === 'rollback') {
      if (!confirm('返回到上一版家长界面？')) return;
      ADMIN_ST = await api('/api/admin/rollback', { method: 'POST' });
      toast('已返回上一版');
      renderAdminBanner();
      reloadDevFrame();
    }
  } catch (err) {
    toast('操作失败：' + err.message);
    renderAdminBanner();
  }
});

/* ------------------------------------------------------------------ 设备 */
const DEV = { cur: localStorage.getItem('hub-dev-cur') || '' };

async function loadDevices() {
  const res = await api('/api/devices');
  S.devices = res.items || [];
  if (DEV.cur && !S.devices.some((d) => d.id === DEV.cur)) DEV.cur = '';
  if (!DEV.cur && S.devices.length) DEV.cur = S.devices[0].id;
  renderDevices();
  renderCollectHint();
}

const curDev = () => S.devices.find((d) => d.id === DEV.cur) || null;

function devChip(d) {
  const cls = d.id === DEV.cur ? 'dev-chip active' : 'dev-chip';
  const pwd = d.has_password ? '' : '<span class="tag warn">待密码</span>';
  return `<button class="${cls}" data-dev="${esc(d.id)}">
    <span class="dot ${d.online ? 'on' : ''}"></span>
    <span class="nm">${esc(d.name)}</span>
    <span class="ver">${esc(d.version || '—')}</span>
    ${pwd}
  </button>`;
}

function renderDevices() {
  const chips = $('#dev-chips');
  chips.innerHTML = S.devices.length
    ? S.devices.map(devChip).join('')
    : '<span class="muted">还没有设备，点右边「扫描局域网」自动发现同网段的电视和平板。</span>';
  const d = curDev();
  $('#btn-dev-pwd').disabled = !d;
  $('#btn-dev-reload').disabled = !d || !d.has_password;
  $('#btn-dev-open').disabled = !d || !d.has_password;
  $('#btn-dev-del').disabled = !d;
  $('#btn-dev-pwd').textContent = d && d.has_password ? '改密码' : '补密码';
  showPanel();
}

let panelSeq = 0;

async function showPanel() {
  const seq = ++panelSeq;
  const dev = curDev();
  const frame = $('#dev-frame');
  const ph = $('#dev-placeholder');
  const blank = () => {
    frame.classList.add('hidden');
    frame.dataset.dev = '';
    frame.src = 'about:blank';
  };
  if (!dev) {
    blank();
    ph.classList.remove('hidden');
    ph.innerHTML = S.devices.length
      ? '<p class="muted">上面选一台设备，这里就是它的家长管理后台。</p>'
      : '<p class="muted">还没有设备。<b>扫描局域网</b> 会自动发现同网段的电视和平板。</p>';
    return;
  }
  if (!dev.has_password) {
    blank();
    ph.classList.remove('hidden');
    ph.innerHTML = `<h3>${esc(dev.name)} 还没保存家长密码</h3>
      <p class="muted">hub 要用它登录设备，才能把这台设备的家长后台嵌进来。<br>
      密码只加密保存在 NAS 本地，不会外发。</p>
      <button class="primary" data-act="pwd" data-id="${esc(dev.id)}">现在填写</button>`;
    return;
  }
  // 先探一次，别把 502 的 JSON 直接甩进 iframe
  blank();
  ph.classList.remove('hidden');
  ph.innerHTML = `<p class="muted">正在连接 ${esc(dev.name)}…</p>`;
  let ok = false;
  let err = '';
  try {
    const r = await fetch(`/dapi/${encodeURIComponent(dev.id)}/__session`, { credentials: 'same-origin' });
    ok = r.ok;
    if (!ok) {
      const j = await r.json().catch(() => ({}));
      err = j.error || `HTTP ${r.status}`;
    }
  } catch (e) {
    err = e.message;
  }
  if (seq !== panelSeq) return;   // 期间用户已经切到别的设备了
  if (!ok) {
    ph.innerHTML = `<h3>连不上 ${esc(dev.name)}</h3>
      <p class="muted">${esc(err)}</p>
      <p class="muted" style="font-size:12px">电视/平板可能关机或不在同一网段。</p>
      <button class="primary" data-act="retry">重试</button>`;
    return;
  }
  ph.classList.add('hidden');
  frame.classList.remove('hidden');
  frame.dataset.dev = dev.id;
  frame.src = `/admin/?dev=${encodeURIComponent(dev.id)}`;
  fitStage();
}

function fitStage() {
  const st = $('#dev-stage');
  if (!st || $('#view-devices').classList.contains('hidden')) return;
  const top = st.getBoundingClientRect().top;
  st.style.height = Math.max(360, window.innerHeight - top - 20) + 'px';
}

window.addEventListener('resize', fitStage);
$('#dev-frame').addEventListener('load', () => { loadAdminStatus(); });

$('#dev-chips').addEventListener('click', (e) => {
  const b = e.target.closest('[data-dev]');
  if (!b || b.dataset.dev === DEV.cur) return;
  DEV.cur = b.dataset.dev;
  localStorage.setItem('hub-dev-cur', DEV.cur);
  renderDevices();
});

$('#dev-placeholder').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-act]');
  if (!b) return;
  if (b.dataset.act === 'pwd') return openPassword(b.dataset.id, curDev());
  if (b.dataset.act === 'retry') return showPanel();
});

$('#btn-dev-pwd').addEventListener('click', () => {
  const d = curDev();
  if (d) openPassword(d.id, d);
});

$('#btn-dev-reload').addEventListener('click', () => {
  const f = $('#dev-frame');
  const id = f && f.dataset.dev;
  if (!id) return;
  f.dataset.dev = '';
  f.src = `/admin/?dev=${encodeURIComponent(id)}&r=${Date.now()}`;
});

$('#btn-dev-open').addEventListener('click', () => {
  const d = curDev();
  if (d) window.open(`/admin/?dev=${encodeURIComponent(d.id)}`, '_blank', 'noopener');
});

$('#btn-dev-del').addEventListener('click', async () => {
  const d = curDev();
  if (!d) return;
  if (!confirm(`从 NAS 移除「${d.name}」？\n\n设备本身不受影响，只是不再管理它。`)) return;
  await api(`/api/devices/${encodeURIComponent(d.id)}`, { method: 'DELETE' });
  DEV.cur = '';
  localStorage.removeItem('hub-dev-cur');
  await loadDevices();
  toast('已移除');
});

$('#btn-scan').addEventListener('click', async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.textContent = '扫描中…';
  try {
    const res = await api('/api/scan', { method: 'POST' });
    S.devices = res.items || [];
    if (!DEV.cur || !S.devices.some((d) => d.id === DEV.cur)) {
      DEV.cur = S.devices.length ? S.devices[0].id : '';
    }
    renderDevices();
    renderCollectHint();
    toast(res.found ? `发现 ${res.found} 台设备` : '没有发现新设备，确认电视已开机且同网段');
  } catch (err) {
    toast('扫描失败：' + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '扫描局域网';
  }
});

async function openPassword(id, dev) {
  modal(`设置管理密码 · ${dev ? dev.name : ''}`, `
    <p class="muted" style="margin-top:0">
      填写这台设备在 StudyOnTV「家长面板」里设置的<b>家长密码</b>（不是 hub 的访问口令）。
      密码只会加密保存在 NAS 本地，用来登录设备。
    </p>
    <p class="muted" style="font-size:12px;margin:0 0 8px">
      注意：如果在下方面板里改过这台设备的家长密码，需要回来重新填一次。
    </p>
    <input id="pwd-input" type="password" style="width:100%" placeholder="设备家长密码" autocomplete="off">
    <div id="pwd-msg" class="err"></div>
    <div style="margin-top:8px;text-align:right"><button id="pwd-save" class="primary">验证并保存</button></div>`);
  $('#pwd-input').focus();
  $('#pwd-save').onclick = async () => {
    const pwd = $('#pwd-input').value;
    if (!pwd) return;
    $('#pwd-msg').textContent = '';
    $('#pwd-save').disabled = true;
    try {
      await api(`/api/devices/${encodeURIComponent(id)}/password`, { method: 'POST', body: { password: pwd } });
      closeModal();
      await loadDevices();
      toast('密码已验证并保存');
      setTimeout(fitStage, 60);
    } catch (err) {
      $('#pwd-msg').textContent = err.message;
      $('#pwd-save').disabled = false;
    }
  };
}

/* ------------------------------------------------------------------ 下发 */
function renderCollectHint() {
  const n = S.devices.length;
  const keys = Object.keys(S.tpl.data || {}).filter((k) => k !== 'name');
  if (!keys.length) {
    $('#tpl-hint').textContent = '模板还是空的 · 建议先点「从设备采集模板」，别直接下发';
    return;
  }
  $('#tpl-hint').textContent = n
    ? `模板草稿（${keys.length} 项）· 已管理 ${n} 台设备`
    : `模板草稿（${keys.length} 项）· 还没有设备`;
}

async function runApply(ids, dryRun) {
  // 模板由内嵌的家长界面直接保存，这里只读不写
  modal(dryRun ? '差异预览' : '正在下发', '<p class="muted">处理中…</p>');
  try {
    const res = await api('/api/apply', { method: 'POST', body: { device_ids: ids, dry_run: dryRun } });
    showResult(res);
    if (!dryRun) loadDevices();
  } catch (err) {
    modal(dryRun ? '差异预览' : '下发结果', `<p class="err">${esc(err.message)}</p>`);
  }
}

function showResult(res) {
  const dry = res.dry_run;
  if (!res.results || !res.results.length) {
    modal(dry ? '差异预览' : '下发结果', '<p class="muted">没有可下发的设备。</p>');
    return;
  }
  let html = '';
  for (const d of res.results) {
    const total = d.children.reduce((n, c) => n + c.changed.length, 0);
    const neff = d.children.reduce((n, c) => n + c.not_effective.length, 0);
    const cls = d.status === 'ok' ? 'ok' : d.status === 'partial' ? 'warn' : d.status === 'skipped' ? '' : 'err';
    const tagText = dry && d.status === 'ok' ? '可下发' : (STATUS[d.status] || d.status);
    html += `<div class="res-dev"><h4>${esc(d.name)}
      <span class="tag ${cls}">${esc(tagText)}</span>
      <span class="muted">${dry ? '将改动' : '已改动'} ${total} 项${neff ? `，${neff} 项未生效` : ''}</span></h4>`;
    if (d.error) html += `<div class="res-child" style="color:var(--err)">${esc(d.error)}</div>`;
    for (const c of d.children) {
      const hasSomething = c.changed.length || c.not_effective.length || c.error;
      if (d.children.length === 1 && !hasSomething) {
        html += '<div class="muted" style="margin-left:12px">无差异</div>';
        continue;
      }
      html += `<div class="res-child"><div class="muted">档案：${esc(c.child_name)}</div>`;
      if (c.error) html += `<div class="line bad">${esc(c.error)}</div>`;
      for (const x of c.changed) {
        html += `<div class="line">${esc(labelOf(x.key))}
          <code>${esc(showVal(x.key, x.old))}</code> → <code>${esc(showVal(x.key, x.new))}</code></div>`;
      }
      for (const x of c.not_effective) {
        html += `<div class="line bad">未生效：${esc(labelOf(x.key))}（设备返回 ${esc(showVal(x.key, x.actual))}）</div>`;
      }
      if (!hasSomething) html += '<div class="muted">无差异</div>';
      html += '</div>';
    }
    html += '</div>';
  }
  modal(dry ? '差异预览' : '下发结果', html);
}

$('#btn-preview-all')?.addEventListener('click', () => runApply([], true));
$('#btn-apply-all')?.addEventListener('click', () => {
  const n = S.devices.filter((d) => d.has_password).length;
  if (!n) return toast('还没有设备设置管理密码');
  const keys = Object.keys(S.tpl.data || {}).filter((k) => k !== 'name');
  if (!keys.length) {
    return toast('模板是空的，先「从设备采集模板」或去模板页调好再下发', 4000);
  }
  if (!confirm(`按模板（${keys.length} 项）向 ${n} 台设备下发？\n\n设备上被手动改过的值会被拉回模板。建议先点「预览差异」看一眼。`)) return;
  runApply([], false);
});

/* ------------------------------------------------------------------ 模板 */
async function loadTemplate() {
  const res = await api('/api/template');
  S.tpl = { data: res.data || {} };
  S.schema = res.schema;
  S.fieldMap = {};
  res.schema.groups.forEach((g) => g.fields.forEach((f) => { S.fieldMap[f.key] = f; }));
  renderTemplate();
  renderCollectHint();
}

function renderTemplate() {
  // 模板由内嵌的家长管理界面直接编辑（/admin/），这里的旧表单已废弃。
  const f = $('#admin-frame');
  if (f && !f.getAttribute('src')) f.setAttribute('src', '/admin/#/rules');
}

function reloadAdmin() {
  const f = $('#admin-frame');
  if (!f) return;
  if (!f.getAttribute('src')) { f.setAttribute('src', '/admin/#/rules'); return; }
  try {
    f.contentWindow.location.href = '/admin/#/rules';
    f.contentWindow.location.reload();
  } catch {
    f.setAttribute('src', '/admin/#/rules');
  }
}

$('#btn-reload-admin').addEventListener('click', reloadAdmin);

$('#btn-preview-tpl').addEventListener('click', () => runApply([], true));

$('#btn-collect').addEventListener('click', () => {
  if (!S.devices.length) return toast('先扫描设备');
  const opts = S.devices.map((d) =>
    `<option value="${esc(d.id)}">${esc(d.name)}${d.is_tv ? '（电视）' : '（平板）'} · ${esc(d.version)}</option>`).join('');
  modal('从设备采集模板', `
    <p class="muted" style="margin-top:0">把某台设备当前的学习规则读上来作为草稿。设备本地的外观与凭据字段会自动排除。</p>
    <select id="collect-dev" style="width:100%">${opts}</select>
    <div id="collect-msg" class="err"></div>
    <div style="margin-top:10px;text-align:right"><button id="collect-go" class="primary">采集</button></div>`);
  $('#collect-go').onclick = async () => {
    const id = $('#collect-dev').value;
    $('#collect-msg').textContent = '';
    try {
      const res = await api('/api/template/collect', { method: 'POST', body: { device_id: id } });
      S.tpl.data = res.data;
      closeModal();
      reloadAdmin();
      toast('已采集到模板，可在界面里继续调整后保存');
    } catch (err) {
      $('#collect-msg').textContent = err.message;
    }
  };
});

/* ------------------------------------------------------------------ 历史 */
$('#btn-refresh-audit').addEventListener('click', loadAudit);
$('#audit-only-changes').addEventListener('change', loadAudit);

async function loadAudit() {
  const el = $('#audit');
  el.innerHTML = '<p class="muted">读取中…</p>';
  try {
    const res = await api('/api/audit?limit=400');
    let items = res.items;
    if ($('#audit-only-changes').checked) items = items.filter((x) => x.action === 'changed');
    if (!items.length) {
      el.innerHTML = '<p class="muted empty">还没有记录。下发一次就会出现。</p>';
      return;
    }
    const rows = items.map((x) => {
      const cls = x.action === 'changed' ? 'ok' : x.action === 'not_effective' ? 'warn'
        : x.action === 'error' ? 'err' : '';
      const delta = x.action === 'changed'
        ? `<code>${esc(showVal(x.key, safeJson(x.old_value)))}</code> → <code>${esc(showVal(x.key, safeJson(x.new_value)))}</code>`
        : esc(x.message || '');
      return `<tr>
        <td style="white-space:nowrap">${fmtTime(x.ts)}</td>
        <td>${esc(x.device || '')}</td>
        <td>${esc(x.child || '')}</td>
        <td><span class="tag ${cls}">${esc(STATUS[x.action] || x.action)}</span></td>
        <td>${esc(labelOf(x.key))}</td>
        <td>${delta}</td>
      </tr>`;
    }).join('');
    el.innerHTML = `<table class="grid">
      <thead><tr><th>时间</th><th>设备</th><th>档案</th><th>动作</th><th>字段</th><th>变化 / 说明</th></tr></thead>
      <tbody>${rows}</tbody></table>`;
  } catch (err) {
    el.innerHTML = `<p class="err">${esc(err.message)}</p>`;
  }
}

function safeJson(s) {
  if (!s) return '';
  try { return JSON.parse(s); } catch { return s; }
}

boot();
