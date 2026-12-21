/* 题库视图：NAS 总库 → 发布 JSON → 各设备自拉快照 */
(function () {
  const state = { items: [], total: 0, facets: { subjects: [], levels: [] }, filter: { q: '', subject: '', level: '' }, busy: false };

  const el = (id) => document.getElementById(id);

  function setHint(text) { const h = el('bank-hint'); if (h) h.textContent = text || ''; }

  function busy(on, label) {
    state.busy = on;
    ['btn-bank-publish', 'btn-bank-sync', 'btn-bank-pull', 'btn-bank-import', 'btn-bank-check']
      .forEach((id) => { const b = el(id); if (b) b.disabled = on; });
    setHint(on ? (label || '处理中…') : '');
  }

  function kindLabel(t) {
    return ({ single: '单选', multiple: '多选', boolean: '判断', text: '填空', subjective: '主观' })[t] || t || '单选';
  }

  function fmtSize(n) {
    if (!n) return '—';
    if (n < 1024) return n + ' B';
    return n > 1024 * 1024 ? (n / 1048576).toFixed(2) + ' MB' : Math.round(n / 1024) + ' KB';
  }

  async function load() {
    const p = new URLSearchParams({ limit: '200' });
    if (state.filter.q) p.set('query', state.filter.q);
    if (state.filter.subject) p.set('subject', state.filter.subject);
    if (state.filter.level) p.set('level', state.filter.level);
    const data = await api('/api/bank?' + p.toString());
    state.items = data.items || [];
    state.total = data.total || 0;
    state.facets = { subjects: data.subjects || [], levels: data.levels || [] };
    renderStats(data);
    renderFilters();
    renderTable();
  }

  function renderStats(d) {
    const pub = d.publish || {};
    const url = d.url || '';
    el('bank-stats').innerHTML = `
      <div class="stat"><span class="k">总题库</span><span class="v">${d.count || 0}<small> 题</small></span></div>
      <div class="stat"><span class="k">最近发布</span><span class="v">${pub.at ? fmtTime(pub.at) : '未发布'}</span></div>
      <div class="stat"><span class="k">发布文件</span><span class="v">${pub.size ? fmtSize(pub.size) : '—'}<small>${pub.count ? ' · ' + pub.count + ' 题' : ''}</small></span></div>
      <div class="stat wide"><span class="k">设备拉取地址</span><span class="v mono">${url ? esc(url) : '拿不到局域网地址'}</span>
        ${url ? `<button class="small ghost" id="btn-copy-url">复制</button>` : ''}</div>`;
    const copy = el('btn-copy-url');
    if (copy) copy.onclick = async () => {
      try { await navigator.clipboard.writeText(url); toast('地址已复制'); }
      catch { toast('复制失败，请手动选中'); }
    };
  }

  function renderFilters() {
    const s = el('bank-subject'), l = el('bank-level');
    if (s && s.dataset.built !== '1') {
      s.dataset.built = '1';
      s.onchange = () => { state.filter.subject = s.value; load(); };
      l.onchange = () => { state.filter.level = l.value; load(); };
    }
    s.innerHTML = '<option value="">全部科目</option>' +
      state.facets.subjects.map((v) => `<option ${v === state.filter.subject ? 'selected' : ''}>${esc(v)}</option>`).join('');
    l.innerHTML = '<option value="">全部年级</option>' +
      state.facets.levels.map((v) => `<option ${v === state.filter.level ? 'selected' : ''}>${esc(v)}</option>`).join('');
  }

  function renderTable() {
    el('bank-count').textContent = state.total ? `共 ${state.total} 题，显示 ${state.items.length} 题` : '';
    if (!state.items.length) {
      el('bank-table').innerHTML = '<p class="muted empty">总题库是空的。点「从设备导入」把某台设备的题库收上来，或「导入 JSON」。</p>';
      return;
    }
    const rows = state.items.map((q) => `<tr>
      <td class="q">${esc(q.q)}</td>
      <td><span class="tag">${esc(q.subject || '常识')}</span></td>
      <td>${esc(q.level || '—')}</td>
      <td>${'★'.repeat(Number(q.difficulty) || 2)}</td>
      <td>${kindLabel(q.type)}</td>
      <td class="actions"><button class="small ghost" data-del="${esc(q.id)}">删除</button></td>
    </tr>`).join('');
    el('bank-table').innerHTML = `<table class="grid">
      <thead><tr><th>题干</th><th>科目</th><th>年级</th><th>难度</th><th>题型</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table>`;
  }

  async function loadStatus() {
    const box = el('bank-status');
    try {
      const data = await api('/api/bank/status');
      const items = data.items || [];
      const sourceId = data.source_device || '';
      if (!items.length) {
        box.innerHTML = '<p class="muted empty">还没有设备，先去「设备」页扫描。</p>';
        return;
      }
      box.innerHTML = items.map((d) => {
        const isSource = d.id === sourceId;
        const res = d.result === 'ok'
          ? '<span class="tag ok">已同步</span>'
          : d.result === 'fail'
            ? '<span class="tag err">失败</span>'
            : '<span class="tag">未同步</span>';
        const srcTag = isSource ? '<span class="tag warn">总库来源</span>' : '';
        const btn = isSource
          ? '<span class="muted small" title="总库就是从这台机收上来的，再推远程源会出现两份同样的题">跳过</span>'
          : `<button class="small" data-sync="${esc(d.id)}" ${d.has_password ? '' : 'disabled title="先在设备页补密码"'}>同步</button>`;
        const msg = d.message ? `<div class="msg">${esc(d.message)}</div>` : '';
        return `<div class="dev-row">
          <div class="dev-head">
            <span class="dot ${d.online ? 'on' : ''}"></span>
            <b>${esc(d.name)}</b>
            ${srcTag}${res}
            <span class="spacer"></span>
            ${btn}
          </div>
          <div class="dev-meta">${d.at ? ago(d.at) : '从未同步'}${d.has_password ? '' : ' · 缺家长密码'}</div>
          ${msg}
        </div>`;
      }).join('');
    } catch (e) {
      box.innerHTML = `<p class="err">${esc(e.message)}</p>`;
    }
  }

  function showCheck(check) {
    const errs = (check.errors || []).map((x, i) =>
      `<li>第 ${(x.index || 0) + 1} 题${x.q ? '「' + esc(x.q) + '」' : ''}：${esc(x.message)}</li>`).join('');
    const warns = (check.warnings || []).slice(0, 8).map((x) =>
      `<li>第 ${(x.index || 0) + 1} 题：${esc(x.message)}</li>`).join('');
    modal('预检结果', `
      <p>${check.ok ? '<span class="tag ok">通过</span>' : '<span class="tag err">未通过</span>'}
         ${check.count} 题 · ${fmtSize(check.bytes)}</p>
      ${errs ? `<h4>必须修掉（${(check.errors || []).length}）</h4><ul class="checklist err">${errs}</ul>` : ''}
      ${warns ? `<h4>提醒</h4><ul class="checklist">${warns}</ul>` : ''}
      ${!errs && !warns ? '<p class="muted">没有发现问题。</p>' : ''}`);
  }

  async function doPublish(silent) {
    try {
      const res = await api('/api/bank/publish', { method: 'POST', body: { note: '' } });
      if (!silent) toast(`已发布 ${res.count} 题`);
      return res;
    } catch (e) {
      const check = await api('/api/bank/check', { method: 'POST' }).catch(() => null);
      if (check) showCheck(check); else toast(e.message);
      return null;
    }
  }

  async function doSync(ids) {
    const res = await api('/api/bank/sync', { method: 'POST', body: { device_ids: ids || [] } });
    const items = res.items || [];
    const skipped = res.skipped || [];
    if (!items.length && skipped.length) {
      toast('已跳过：' + skipped.map((x) => x.reason).join('；'), 4000);
      loadStatus();
      return;
    }
    const ok = items.filter((x) => x.ok).length;
    const fail = items.filter((x) => !x.ok);
    if (fail.length) {
      modal('同步结果', `<p>${ok} 台成功，${fail.length} 台失败。</p>
        <ul class="checklist err">${fail.map((x) => `<li><b>${esc(x.device)}</b>：${esc(x.message || '失败')}</li>`).join('')}</ul>
        ${skipped.length ? `<p class="muted">另有 ${skipped.length} 台被跳过（总库来源设备）。</p>` : ''}`);
    } else {
      toast(`${ok} 台设备已同步`);
    }
    loadStatus();
  }

  /* ---------- 事件 ---------- */
  document.addEventListener('click', async (e) => {
    const del = e.target.closest('button[data-del]');
    if (del) {
      if (!confirm('从总题库删除这道题？下次发布后设备上也会删掉。')) return;
      await api('/api/bank/questions/' + encodeURIComponent(del.dataset.del), { method: 'DELETE' });
      toast('已删除');
      return load();
    }
    const one = e.target.closest('button[data-sync]');
    if (one) {
      busy(true, '同步中，最多等 20 秒…');
      try { await doSync([one.dataset.sync]); } finally { busy(false); }
    }
  });

  el('bank-search').addEventListener('input', (() => {
    let t = null;
    return (e) => {
      clearTimeout(t);
      t = setTimeout(() => { state.filter.q = e.target.value.trim(); load(); }, 300);
    };
  })());

  el('btn-bank-check').addEventListener('click', async () => {
    busy(true);
    try { showCheck(await api('/api/bank/check', { method: 'POST' })); }
    catch (err) { toast(err.message); }
    finally { busy(false); }
  });

  el('btn-bank-publish').addEventListener('click', async () => {
    busy(true);
    try { await doPublish(false); await load(); }
    finally { busy(false); }
  });

  el('btn-bank-sync').addEventListener('click', async () => {
    busy(true, '发布并同步中…');
    try {
      const pub = await doPublish(true);
      if (!pub) return;
      toast(`已发布 ${pub.count} 题，正在下发…`);
      await doSync([]);
      await load();
    } catch (err) { toast(err.message); }
    finally { busy(false); loadStatus(); }
  });

  el('btn-bank-pull').addEventListener('click', async () => {
    busy(true);
    try {
      const { items } = await api('/api/devices');
      if (!items.length) { toast('还没有设备'); return; }
      modal('从设备导入题库', `<p class="muted">选一台把它的题库收进总库（题干重复的会自动跳过）。</p>
        <ul class="checklist">${items.map((d) => `<li><button class="small" data-pull="${esc(d.id)}">${esc(d.name)}</button>
          <span class="muted">${esc(d.ip)} · ${d.questions} 题</span></li>`).join('')}</ul>`);
    } catch (err) { toast(err.message); }
    finally { busy(false); }
  });

  document.addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-pull]');
    if (!b) return;
    closeModal();
    busy(true, '正在从设备读取题库…');
    try {
      const r = await api('/api/bank/pull', { method: 'POST', body: { device_id: b.dataset.pull } });
      toast(`回收 ${r.pulled || 0} 题：新增 ${r.added}，更新 ${r.updated}，重复跳过 ${r.duplicated}`);
      await load();
    } catch (err) { toast(err.message); }
    finally { busy(false); }
  });

  el('btn-bank-import').addEventListener('click', () => el('bank-file').click());
  el('bank-file').addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file) return;
    busy(true, '正在导入…');
    try {
      const text = await file.text();
      const raw = JSON.parse(text);
      const items = Array.isArray(raw) ? raw : (raw.items || []);
      if (!items.length) throw new Error('JSON 里没有 items');
      const r = await api('/api/bank/import', { method: 'POST', body: { items, note: file.name } });
      toast(`导入完成：新增 ${r.added}，更新 ${r.updated}，重复跳过 ${r.duplicated}`);
      await load();
    } catch (err) { toast('导入失败：' + err.message); }
    finally { busy(false); }
  });

  window.BankView = {
    mount() {
      load().catch((e) => toast(e.message));
      loadStatus();
    },
  };
})();
