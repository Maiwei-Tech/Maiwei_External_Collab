(function (root) {
  'use strict';
  const base = '/artwork-tracking';
  const types = { standard: '主副图', aplus: '普通 A+', premium_aplus: '高级 A+', unknown: '类型待核实' };
  const statuses = { pending: '待分配', assigned: '进行中', uploading: '上传中', review: '待审核', rejected: '退回修改', done: '已完成', delivered: '已交付待核实', cancelled: '已取消', historical: '历史完成', archived: '历史已作废' };
  const sources = { task: '系统任务', group: '关联组', additional: '追加需求', history: '历史补登记' };
  const samples = { unknown: '待确认', yes: '是', no: '否' };
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const time = v => v ? String(v).replace('T', ' ').slice(0, 16) : '未记录';
  const sets = v => v == null ? '未记录' : `${Number(v)} 套`;
  const safeUrl = v => /^https?:\/\//i.test(v || '') && !/[\s<>"'\\]/.test(v) ? v : '';
  let panel, editor, state, epoch = 0, detailEpoch = 0, previousFocus, viewScope = null;
  function identity() {
    const token = root._getMainPortalJwt?.() || '';
    try { return String(JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sub || token); }
    catch (_) { return token; }
  }
  function active(ticket) { return state && panel.open && ticket === epoch && state.identity === identity(); }
  function invalidate() {
    epoch++; detailEpoch++; state = null;
    if (editor?.open) editor.close();
    if (editor) editor.innerHTML = '';
    if (panel?.open) panel.close();
    if (panel) panel.innerHTML = '';
  }
  function message(data, status) {
    if (Array.isArray(data.detail)) return data.detail.map(row => row.msg).join('；');
    return typeof data.detail === 'string' ? data.detail : `请求失败（${status}）`;
  }
  function scopedPath(path) {
    if (!path.startsWith(base) || !state?.scope?.designer) return path;
    return `${path}${path.includes('?') ? '&' : '?'}${new URLSearchParams({ viewDesigner: state.scope.designer })}`;
  }
  async function request(path, options = {}, ticket = epoch) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 60000);
    try {
      const response = await root._apiFetch(scopedPath(path), { ...options, signal: controller.signal });
      if (!active(ticket)) throw Object.assign(new Error('页面或账号已切换'), { stale: true });
      if ([401, 403].includes(response.status)) { invalidate(); throw Object.assign(new Error('访问权限已变化'), { stale: true }); }
      const data = await response.json();
      if (!active(ticket)) throw Object.assign(new Error('页面或账号已切换'), { stale: true });
      if (!response.ok) throw Object.assign(new Error(message(data, response.status)), { status: response.status });
      return data;
    } finally { clearTimeout(timer); }
  }
  const options = (values, chosen, empty = '全部') => `<option value="">${esc(empty)}</option>${Object.entries(values).map(([value, label]) => `<option value="${esc(value)}" ${value === chosen ? 'selected' : ''}>${esc(label)}</option>`).join('')}`;
  const dictionary = values => Object.fromEntries((values || []).map(v => [v, v]));
  const input = (name, label, value = '', type = 'text', extra = '') => `<label>${esc(label)}<input name="${name}" type="${type}" value="${esc(value)}" ${extra}></label>`;
  const selector = (name, label, values, chosen, empty) => `<label>${esc(label)}<select name="${name}" aria-label="${esc(label)}">${options(values, chosen, empty)}</select></label>`;
  function errorTo(error, element) { if (!error.stale && element) element.textContent = error.name === 'AbortError' ? '请求超时，请刷新核对结果后重试' : error.message; }
  const today = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
  const sheetLink = (url, label) => safeUrl(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label} ↗</a>` : '<span class="at-muted">未登记</span>';
  function completionCell(item) {
    if (!item.canComplete) return `<strong>${esc(item.completionDate || '未填写')}</strong>`;
    return `<form data-at-completion="${esc(item.key)}" class="at-completion-form">
      <div><input type="date" name="completionDate" aria-label="${esc(item.skus[0])} 完成日期" max="${today()}" value="${esc(item.completionDate || '')}">
      <button type="submit" aria-label="保存 ${esc(item.skus[0])} 完成日期" disabled>保存</button></div>
      <p role="status" class="at-date-message"></p><button type="button" data-at-completion-reload hidden>核对保存结果</button></form>`;
  }
  function sheetRows(item) {
    const products = item.skus.map(sku => item.products.find(p => p.sku === sku) || { sku, name: item.productName });
    const cell = (html, cls = '') => `<td rowspan="${products.length}" class="${cls}">${html}</td>`;
    return products.map((product, index) => `<tr data-at-key="${esc(item.key)}" class="${index ? '' : 'at-group-start'}">
      <td class="at-sku">${esc(product.sku)}</td><td>${esc(product.name || item.productName)}</td>${index ? '' : `
      ${cell(esc(item.developer || '未记录'))}${cell(esc(item.imageLanguage || '未指定'))}${cell(esc(samples[item.sample]))}
      ${cell(item.deliverableType === 'standard' ? '主副图' : '—')}
      ${cell(['aplus', 'premium_aplus'].includes(item.deliverableType) ? esc(types[item.deliverableType]) : item.deliverableType === 'unknown' ? '待核实' : '—')}
      ${cell(esc(item.designer || '待分配'))}${cell(esc(item.contact || '未登记'))}${cell(esc(item.team || (item.source === 'history' ? '未登记' : '待核实')))}
      ${cell(completionCell(item), 'at-completion-cell')}${cell(sets(item.completedSets))}
      ${cell(sheetLink(item.teamUrl, '团队总表'))}${cell(sheetLink(item.requirementUrl, '需求表'))}
      ${cell(`<span class="at-state" data-state="${esc(item.status)}">${esc(item.statusLabel)}</span><p class="at-muted">${esc(sources[item.source])}</p>`)}
      ${cell(`<button type="button" data-at-detail="${esc(item.key)}" ${state.loading ? 'disabled' : ''}>${item.canManage ? '管理' : '详情'}</button>`)}
      `}</tr>`).join('');
  }
  function render() {
    if (!state) return;
    const data = state.data || {}, opt = data.options || {}, f = state.filters, sum = data.summary || {};
    panel.innerHTML = `<header><img src="/listing-app/logo.svg" alt="迈为科技"><h2 id="at-title">精铺任务跟进</h2>
      ${state.context.canManage ? '<button data-at-new type="button">补登记历史</button><button data-at-export type="button">导出 Excel</button>' : ''}
      <button data-at-refresh type="button" class="at-icon" title="刷新跟进表" aria-label="刷新跟进表">↻</button><button type="button" data-at-close class="at-icon" aria-label="关闭跟进表">×</button></header>
      <div class="at-body"><form class="at-filters" data-at-filters>
        <label class="at-search">搜索<input name="search" value="${esc(f.search || '')}" placeholder="SKU / 产品 / 开发人" maxlength="160"></label>
        ${input('completionMonth', '完成月份', f.completionMonth, 'month')}
        <button type="submit" class="at-primary" ${state.loading ? 'disabled' : ''}>查询</button><button type="button" data-at-reset>清空筛选</button>
        <details class="at-secondary-filters"><summary>更多筛选</summary><div>
        ${selector('designer', '图片责任人', dictionary(opt.designers), f.designer)}
        ${selector('developer', '开发人', dictionary(opt.developers), f.developer)}
        ${selector('team', '团队', dictionary(opt.teams), f.team)}
        ${selector('status', '状态', statuses, f.status)}${selector('deliverableType', '作图类型', types, f.deliverableType)}
        ${selector('source', '来源', sources, f.source)}
        ${input('month', '系统交付月份', f.month, 'month')}
        <label class="at-check"><input type="checkbox" name="overdue" ${f.overdue === 'true' ? 'checked' : ''}>仅逾期</label>
        </div></details></form>
      <div class="at-metrics">${[['total', '组任务'], ['pending', '待分配'], ['working', '进行中'], ['review', '待审核'], ['overdue', '逾期']].map(([key, text]) => `<span><strong>${esc(sum[key] ?? '—')}</strong>${text}</span>`).join('')}</div>
      <p class="at-muted">筛选范围：系统已交付 ${esc(sum.deliveredSets ?? '—')} 套 · 历史补登记 ${esc(sum.historySets ?? '—')} 套（不计绩效） · 套数未记录 ${esc(sum.unknownSets ?? '—')} 组</p>
      <p class="at-muted">产出和绩效优先按手填完成日期归期；未填写时沿用原上传日期。</p>
      <p class="at-error" role="alert">${esc(state.error || '')}</p><p class="at-message" role="status">${state.loading ? '正在读取跟进记录…' : esc(state.message || '')}</p>
      <div class="at-table-scroll" tabindex="0" role="region" aria-label="精铺图片任务跟进表"><table class="at-table"><colgroup>${['sku','product','person','language','sample','type','type','person','person','team','completion','sets','link','link','status','action'].map(c => `<col class="at-col-${c}">`).join('')}</colgroup><thead><tr>${['SKU', '产品名称', '开发员', '文案语言', '是否有样品', '主副图图片', 'A+ 图片', '图片责任人', '图片对接人', '团队', '完成日期（手填）', '图片套数', '团队总表', '单个需求表', '状态 / 来源', '操作'].map((h, i) => `<th scope="col" class="${i === 10 ? 'at-completion-heading' : ''}">${h}</th>`).join('')}</tr></thead><tbody>
      ${(data.items || []).map(sheetRows).join('')}
      </tbody></table></div>${!state.loading && !(data.items || []).length ? '<div class="at-empty">没有符合条件的跟进记录</div>' : ''}</div>
      <footer><div class="at-footer-summary" aria-label="筛选数量汇总">
        <strong>筛选合计</strong><span><b>${esc(sum.total ?? '—')}</b> 组任务</span><span><b>${esc(sum.skuCount ?? '—')}</b> 个 SKU（去重）</span>
        <span>系统已交付 <b>${esc(sum.deliveredSets ?? '—')}</b> 套</span><span>历史补登记 <b>${esc(sum.historySets ?? '—')}</b> 套</span>
        <span>套数未记录 <b>${esc(sum.unknownSets ?? '—')}</b> 组</span></div>
        <span>共 ${esc(data.total || 0)} 组 · 第 ${state.page} 页</span><button type="button" data-at-page="-1" ${state.page <= 1 || state.loading ? 'disabled' : ''} aria-label="上一页">←</button><button type="button" data-at-page="1" ${state.page * 30 >= (data.total || 0) || state.loading ? 'disabled' : ''} aria-label="下一页">→</button></footer>`;
  }
  async function load() {
    const scrollLeft = panel.querySelector('.at-table-scroll')?.scrollLeft || 0;
    const ticket = ++epoch;
    state.loading = true; state.error = ''; render();
    try {
      const data = await request(`${base}?${new URLSearchParams({ ...state.filters, page: state.page, pageSize: 30 })}`, {}, ticket);
      if (!active(ticket)) return;
      state.data = data;
      if (state.page > 1 && !data.items.length) { state.page = 1; return load(); }
    } catch (error) { if (active(ticket)) { state.error = error.message; state.data = null; } }
    finally { if (active(ticket)) { state.loading = false; render(); panel.querySelector('.at-table-scroll').scrollLeft = scrollLeft; } }
  }
  async function saveCompletion(event) {
    event.preventDefault();
    if (state.completionSaving) return;
    const form = event.target, item = state.data.items.find(i => i.key === form.dataset.atCompletion);
    if (!item?.canComplete || !form.reportValidity()) return;
    const completionDate = form.elements.completionDate.value || null;
    if (!completionDate && item.completionDate && !root.confirm('确认清除此任务的完成日期？产出及绩效将恢复按原上传日期归期，修改会保留记录。')) return;
    const ticket = epoch, button = form.querySelector('button[type=submit]');
    state.completionSaving = true;
    form.elements.completionDate.disabled = true; button.disabled = true;
    form.querySelector('[role=status]').textContent = '正在保存…';
    try {
      await request(`${base}/completion?${new URLSearchParams({ key: item.key })}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ completionDate, expectedVersion: item.version })
      }, ticket);
      const latest = await request(`${base}/record?${new URLSearchParams({ key: item.key })}`, {}, ticket);
      state.message = latest.completionDate === completionDate ? '完成日期已保存，产出与绩效按此日期归期；未填写时沿用上传日期' : '记录已有新修改，请核对最新完成日期';
      await root.refreshArtworkAssignmentView?.();
      await load();
    } catch (error) {
      if (!active(ticket) || error.stale) return;
      errorTo(error, form.querySelector('[role=status]'));
      if ([400, 422].includes(error.status)) { form.elements.completionDate.disabled = false; button.disabled = false; }
      else form.querySelector('[data-at-completion-reload]').hidden = false;
    } finally { if (state) state.completionSaving = false; }
  }
  async function recoverCompletion(form) {
    if (state.completionSaving) return;
    const item = state.data.items.find(i => i.key === form.dataset.atCompletion), ticket = epoch;
    state.completionSaving = true;
    try {
      const latest = await request(`${base}/record?${new URLSearchParams({ key: item.key })}`, {}, ticket);
      if (latest.version !== item.version || !latest.canComplete) {
        state.message = '已读取最新完成日期，请核对保存结果'; await load();
      } else {
        form.elements.completionDate.disabled = false;
        form.querySelector('button[type=submit]').disabled = false;
        form.querySelector('[data-at-completion-reload]').hidden = true;
        form.querySelector('[role=status]').textContent = '服务器未变化，填写内容已保留，可重新保存';
      }
    } catch (error) { if (active(ticket)) errorTo(error, form.querySelector('[role=status]')); }
    finally { if (state) state.completionSaving = false; }
  }
  function trackingFields(item) {
    return `${selector('sample', '是否有样品', samples, item.sample || 'unknown', '请选择')}${input('contact', '图片对接人', item.contact, 'text', 'maxlength="160"')}
      ${state.history ? input('team', '团队', item.team, 'text', 'maxlength="160"') : `<label>运营所属团队<span>${esc(item.team || '未查到运营团队，请核对开发人及通讯录')}</span></label>`}${input('dueDate', '计划完成日期', item.dueDate, 'date')}
      ${input('teamUrl', '团队总表链接', item.teamUrl, 'url', 'maxlength="2000"')}${input('requirementUrl', '单个需求表链接', item.requirementUrl, 'url', 'maxlength="2000"')}
      <label class="at-wide">跟进备注<textarea name="note" maxlength="5000">${esc(item.note)}</textarea></label>`;
  }
  function historyFields(item) {
    return `<label class="at-wide">关联 SKU<textarea name="skus" required>${esc((item.skus || []).join('\n'))}</textarea></label>
      ${input('productName', '产品名称', item.productName, 'text', 'required maxlength="500"')}
      ${input('developer', '开发人', item.developer, 'text', 'maxlength="160"')}
      ${input('designer', '图片责任人（历史姓名）', item.designer, 'text', 'required maxlength="160"')}
      ${input('imageLanguage', '图片语言', item.imageLanguage, 'text', 'maxlength="32"')}
      ${selector('deliverableType', '作图类型', { standard: '主副图', aplus: '普通 A+', premium_aplus: '高级 A+' }, item.deliverableType, '请选择')}
      ${input('completedDate', '实际完成日期', item.completedDate, 'date', 'required')}
      ${input('completedSets', '整组图片套数（未知留空）', item.completedSets ?? '', 'number', 'min="0.25" max="999" step="0.25"')}
      ${input('sourceReference', '来源凭据（原表名 / 工作表 / 行号）', item.sourceReference, 'text', 'required maxlength="500"')}
      ${item.key ? `<label class="at-check"><input type="checkbox" name="archived" ${item.archived ? 'checked' : ''}>作废此历史登记（保留记录）</label>` : ''}`;
  }
  function detailFrame(item, history = false) {
    state.detail = item; state.history = history; state.pending = null;
    const editable = state.context.canManage;
    editor.innerHTML = `<header><h2 id="at-detail-title">${history ? (item.key ? '编辑历史登记' : '补登记历史') : esc(item.productName || item.skus[0])}</h2><button type="button" data-at-detail-close class="at-icon" aria-label="关闭详情">×</button></header>
      <div class="at-body">${history ? '<p class="at-muted">历史补登记不产生派单，也不计入绩效。套数填写整组数量，主副图和 A+ 分开登记。</p>' : `<div class="at-details-list"><span>${esc(sources[item.source])}</span><span>${esc(types[item.deliverableType])}</span><span>${esc(item.statusLabel)}</span><span>责任人：${esc(item.designer || '待分配')}</span></div>
        <ul>${item.products.map(p => `<li>${esc(p.sku)} · ${esc(p.name)}</li>`).join('')}</ul>
        <div class="at-details-list"><span>完成日期（手填）：${esc(item.completionDate || '未填写')}</span><span>提交：${esc(time(item.createdAt))}</span><span>系统交付：${esc(time(item.completedAt))}</span><span>审核：${esc(time(item.approvedAt))}</span><span>预估：${sets(item.requiredSets)} · 已交付：${sets(item.completedSets)}</span></div>
        <pre>${esc(item.requirementNote)}</pre><div class="at-actions">${item.source === 'additional' ? '<button type="button" data-at-original>处理追加需求 / 查看交付</button>' : `${editable && item.status === 'pending' ? '<button type="button" data-at-assign>分配美工</button>' : ''}${editable && item.designer ? '<button type="button" data-at-reassign>转派美工</button><button type="button" data-at-estimate>修改预估套数</button>' : ''}${item.reviewSku && item.completedAt ? '<button type="button" data-at-review>查看交付审核</button>' : ''}`}</div>`}
        <div class="at-links">${[['teamUrl', '团队总表'], ['requirementUrl', '需求表']].map(([key, name]) => safeUrl(item[key]) ? `<a href="${esc(item[key])}" target="_blank" rel="noopener noreferrer">${name} ↗</a>` : '').join('')}</div>
        <form class="at-form" data-at-edit><fieldset ${editable ? '' : 'disabled'}>${history ? historyFields(item) : ''}${trackingFields(item)}
          ${editable ? '<label class="at-wide">修改 / 登记原因<input name="reason" required maxlength="500"></label>' : ''}</fieldset>
          <p class="at-error at-wide" id="at-edit-error" role="alert"></p>
          ${editable ? '<div class="at-actions at-wide"><button type="submit" class="at-primary">保存记录</button><button type="button" data-at-reload>重新读取记录</button></div>' : ''}</form>
        ${editable && item.audit?.length ? `<details class="at-audit"><summary>修改记录 (${item.audit.length})</summary>${[...item.audit].reverse().map(a => `<div class="at-audit"><strong>${esc(a.actorName)}</strong> · ${esc(time(a.at))}<p>${esc(a.reason)}</p><details><summary>修改前后</summary><pre>${esc(JSON.stringify({ before: a.before, after: a.after }, null, 2))}</pre></details></div>`).join('')}</details>` : ''}</div>`;
  }
  async function openDetail(key) {
    const ticket = ++detailEpoch;
    editor.innerHTML = '<header><h2 id="at-detail-title">任务详情</h2><button type="button" data-at-detail-close aria-label="关闭详情">×</button></header><div class="at-body"><p role="status">正在读取…</p><p id="at-edit-error" role="alert"></p></div>';
    if (!editor.open) editor.showModal();
    try {
      const item = await request(`${base}/record?${new URLSearchParams({ key })}`);
      if (ticket === detailEpoch && editor.open) detailFrame(item, item.source === 'history');
    } catch (error) { if (ticket === detailEpoch) errorTo(error, editor.querySelector('#at-edit-error')); }
  }
  function newHistory() {
    if (!state.context.canManage) return;
    detailEpoch++;
    const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = bytes[6] & 15 | 64; bytes[8] = bytes[8] & 63 | 128;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    const requestKey = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    detailFrame({ requestKey, version: 0, skus: [], sample: 'unknown', deliverableType: 'standard' }, true);
    editor.showModal();
  }
  async function save(event) {
    event.preventDefault();
    if (state.saving || !state.context.canManage) return;
    const form = event.target, original = state.detail;
    if (!form.reportValidity()) return;
    const fields = Object.fromEntries(new FormData(form));
    fields.dueDate ||= null; fields.expectedVersion = original.version;
    if (state.history) {
      fields.skus = fields.skus.split(/[\s,，;；]+/).filter(Boolean);
      fields.completedSets = fields.completedSets === '' ? null : Number(fields.completedSets);
      fields.archived = Boolean(fields.archived);
      fields.requestKey = original.requestKey || original.key.slice('history:'.length);
    }
    const key = state.history ? `history:${fields.requestKey}` : original.key;
    const path = state.history ? `${base}/history` : `${base}/record?${new URLSearchParams({ key })}`;
    state.pending = { key, expectedVersion: original.version };
    state.saving = true;
    form.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try {
      await request(path, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fields) });
      state.saving = false; state.pending = null; editor.close(); state.message = '跟进记录已保存'; await load();
    } catch (error) {
      if (error.stale) return;
      // The stable history key and expected version prevent a lost response becoming a second entry.
      errorTo(error, form.querySelector('#at-edit-error'));
      const verify = form.querySelector('[data-at-reload]');
      if (verify) { verify.disabled = false; verify.dataset.atReload = key; }
      if ([400, 404, 422].includes(error.status)) form.querySelector('button[type=submit]').disabled = false;
    } finally { if (state) state.saving = false; }
  }
  async function recover(key) {
    const form = editor.querySelector('form'), pending = state.pending;
    if (!pending) return openDetail(key);
    try {
      const item = await request(`${base}/record?${new URLSearchParams({ key: pending.key })}`);
      if (item.version !== pending.expectedVersion) {
        detailFrame(item, item.source === 'history');
        editor.querySelector('#at-edit-error').textContent = '已读取服务器最新记录，请核对保存结果及修改记录。';
      } else {
        state.pending = null;
        form.querySelectorAll('button').forEach(b => { b.disabled = false; });
        form.querySelector('#at-edit-error').textContent = '服务器版本未变化，已保留填写内容，可以重试原提交。';
      }
    } catch (error) {
      if (error.status === 404 && pending.key.startsWith('history:')) {
        state.pending = null;
        form.querySelectorAll('button').forEach(b => { b.disabled = false; });
        form.querySelector('#at-edit-error').textContent = '服务器尚无此登记，已保留原编号和填写内容，可以重试。';
      } else errorTo(error, form.querySelector('#at-edit-error'));
    }
  }
  async function assign() {
    const item = state.detail;
    const task = { sku: item.skus[0], groupId: item.source === 'group' ? item.sourceId : null, groupType: item.groupType, members: item.members, requiredSets: item.requiredSets };
    const draft = root.ArtworkEstimate.initial(task);
    editor.innerHTML = `<header><h2 id="at-detail-title">分配美工</h2><button data-at-detail-close aria-label="关闭详情">×</button></header><div class="at-body"><p>${esc(item.skus.join('、'))}</p><form data-at-assignment class="at-form">${selector('designer', '精铺美工', dictionary(state.context.designers.map(d => d.name)), '', '请选择')}${root.ArtworkEstimate.fields(task, draft, true)}<p id="at-edit-error" role="alert" class="at-error at-wide"></p><button type="submit" class="at-primary">确认分配</button></form></div>`;
    editor.querySelector('form').onsubmit = async event => {
      event.preventDefault(); event.stopPropagation();
      if (state.saving) return;
      const form = event.target, button = form.querySelector('button[type=submit]');
      try {
        const designer = form.querySelector('[name=designer]').value;
        if (!designer) throw new Error('请选择精铺美工');
        form.querySelectorAll('[data-estimate-task]').forEach(input => { if (input.dataset.estimateMember) draft.memberSets[input.dataset.estimateMember] = input.value; else draft.sets = input.value; });
        const estimate = root.ArtworkEstimate.read(task, draft);
        state.saving = true; button.disabled = true;
        await request('/artwork-assign', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...(task.groupId ? { groupId: task.groupId } : { sku: task.sku }), designer, ...estimate }) });
        editor.close(); state.message = '已分配；刷新后可核对责任人'; await load();
      } catch (error) { errorTo(error, form.querySelector('#at-edit-error')); if ([400, 404, 422].includes(error.status)) button.disabled = false; }
      finally { if (state) state.saving = false; }
    };
  }
  async function exportSheet() {
    const ticket = epoch, button = panel.querySelector('[data-at-export]'); button.disabled = true;
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 60000);
    try {
      const response = await root._apiFetch(scopedPath(`${base}/export?${new URLSearchParams(state.filters)}`), { signal: controller.signal });
      if (!active(ticket)) return;
      if ([401, 403].includes(response.status)) { invalidate(); return; }
      if (!response.ok) throw new Error(message(await response.json(), response.status));
      const blob = await response.blob();
      if (!active(ticket)) return;
      const url = URL.createObjectURL(blob), a = document.createElement('a'); a.href = url; a.download = '精铺美工任务跟进表.xlsx'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { if (active(ticket)) { state.error = error.message; render(); } }
    finally { clearTimeout(timer); button.disabled = false; }
  }
  function mount() {
    if (panel) return;
    const host = document.getElementById('awTrackingBoard');
    panel = document.createElement('dialog'); panel.className = `artwork-tracking${host ? ' at-inline' : ''}`; panel.setAttribute('aria-labelledby', 'at-title'); (host || document.body).appendChild(panel);
    editor = document.createElement('dialog'); editor.className = 'artwork-tracking at-detail'; editor.setAttribute('aria-labelledby', 'at-detail-title'); document.body.appendChild(editor);
    panel.addEventListener('close', () => { if (!panel.open) { invalidate(); previousFocus?.focus?.(); } });
    editor.addEventListener('close', () => { if (!editor.open) { detailEpoch++; editor.innerHTML = ''; } });
    editor.addEventListener('cancel', event => { if (state?.saving) event.preventDefault(); });
    panel.addEventListener('cancel', event => { if (state?.completionSaving) event.preventDefault(); });
    panel.addEventListener('focusin', event => {
      const cell = event.target.closest('.at-completion-cell');
      if (!cell) return;
      const scroll = cell.closest('.at-table-scroll'), rect = cell.getBoundingClientRect();
      const left = scroll.querySelector('.at-sku').getBoundingClientRect().right;
      if (rect.left < left) scroll.scrollLeft -= left - rect.left;
      else if (rect.right > scroll.getBoundingClientRect().right) scroll.scrollLeft += rect.right - scroll.getBoundingClientRect().right;
    });
    panel.addEventListener('input', event => {
      const form = event.target.closest('[data-at-completion]');
      if (!form || !state || state.completionSaving) return;
      const item = state.data.items.find(i => i.key === form.dataset.atCompletion);
      form.querySelector('button[type=submit]').disabled = (form.elements.completionDate.value || null) === (item.completionDate || null);
      form.querySelector('[role=status]').textContent = '';
    });
    panel.addEventListener('submit', event => {
      event.preventDefault(); if (state.completionSaving) return;
      if (event.target.hasAttribute('data-at-completion')) { saveCompletion(event); return; }
      state.filters = Object.fromEntries(new FormData(event.target)); state.filters.overdue = event.target.overdue.checked ? 'true' : 'false'; state.page = 1; load();
    });
    editor.addEventListener('submit', event => { if (event.target.hasAttribute('data-at-edit')) save(event); });
    panel.addEventListener('click', event => {
      const b = event.target.closest('button'); if (!b || !state || state.completionSaving) return;
      if (b.hasAttribute('data-at-close')) panel.close();
      else if (b.hasAttribute('data-at-completion-reload')) recoverCompletion(b.closest('form'));
      else if (b.hasAttribute('data-at-refresh')) load();
      else if (b.hasAttribute('data-at-new')) newHistory();
      else if (b.hasAttribute('data-at-export')) exportSheet();
      else if (b.hasAttribute('data-at-reset')) { state.filters = {}; state.page = 1; load(); }
      else if (b.dataset.atDetail) openDetail(b.dataset.atDetail);
      else if (b.dataset.atPage) { state.page += Number(b.dataset.atPage); load(); }
    });
    editor.addEventListener('click', event => {
      const b = event.target.closest('button'); if (!b || !state || state.saving) return;
      if (b.hasAttribute('data-at-detail-close')) { editor.close(); return; }
      const item = state.detail;
      if (b.hasAttribute('data-at-reload')) { const key = b.dataset.atReload || item.key || `history:${item.requestKey}`; recover(key); }
      else if (b.hasAttribute('data-at-assign')) assign();
      else if (['data-at-original', 'data-at-reassign', 'data-at-estimate', 'data-at-review'].some(attr => b.hasAttribute(attr))) {
        editor.close(); panel.close();
        if (b.hasAttribute('data-at-original')) root.ArtworkAdditional.open('', item.sourceId);
        else if (b.hasAttribute('data-at-reassign')) root.openArtworkAssignment(item.skus[0], item.source === 'group' ? item.sourceId : 0);
        else if (b.hasAttribute('data-at-estimate')) root.ArtworkEstimate.open(item.skus[0], item.source === 'group' ? item.sourceId : 0);
        else root.openReportCorrection(item.reviewSku);
      }
    });
  }
  async function open(scroll = true) {
    if (document.getElementById('awTrackingBoard') && !scopeAllowed()) return;
    mount(); if (panel.open) { if (scroll && panel.classList.contains('at-inline')) scrollToSheet(); return; }
    previousFocus = document.activeElement;
    state = { identity: identity(), scope: viewScope, context: {}, filters: {}, page: 1, saving: false, loading: true };
    const ticket = ++epoch; render();
    if (panel.classList.contains('at-inline')) { panel.show(); if (scroll) scrollToSheet(); }
    else panel.showModal();
    try {
      const context = await request(`${base}/context`, {}, ticket);
      if (!active(ticket)) return;
      state.context = context; await load();
    }
    catch (error) { if (active(ticket)) { state.error = error.message; state.loading = false; render(); } }
  }
  function scrollToSheet() {
    const toolbar = document.querySelector('.aw-toolbar');
    const offset = toolbar ? toolbar.getBoundingClientRect().bottom : 140;
    root.scrollTo({ top: root.scrollY + panel.getBoundingClientRect().top - offset - 12 });
  }
  function scopeAllowed() {
    return viewScope?.allowed && viewScope.businessLine === 'jingpu' && (viewScope.manager || viewScope.designer);
  }
  function syncScope(scope) {
    if (!document.getElementById('awTrackingBoard')) return;
    const next = { businessLine: scope.businessLine, allowed: Boolean(scope.allowed),
      manager: Boolean(scope.manager), designer: scope.manager ? '' : String(scope.designer || '') };
    const changed = JSON.stringify(viewScope) !== JSON.stringify(next);
    viewScope = next;
    document.querySelectorAll('[data-artwork-tracking-open]').forEach(button => { button.hidden = !scopeAllowed(); });
    if (changed || (state && state.identity !== identity()) || !scopeAllowed()) invalidate();
    if (scopeAllowed()) open(false);
  }
  document.addEventListener('click', event => { if (event.target.closest('[data-artwork-tracking-open]')) open(); });
  root.addEventListener('focus', () => { if (state && state.identity !== identity()) invalidate(); });
  root.addEventListener('storage', () => { if (state && state.identity !== identity()) invalidate(); });
  root.addEventListener('pagehide', invalidate);
  root.ArtworkTracking = { open, syncScope };
  if (root.artworkRevisedScope && root.allowedArtworkBusinessLines) {
    const scope = root.artworkRevisedScope();
    syncScope({ designer: scope.designer, manager: root.isManagerMode(),
      businessLine: scope.businessLine, allowed: root.allowedArtworkBusinessLines().includes(scope.businessLine) });
  }
})(window);
