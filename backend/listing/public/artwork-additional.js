(function (root) {
  'use strict';
  const scope = document.currentScript?.dataset.scope || 'operations';
  const base = '/artwork-additional';
  const statuses = { pending: '待分配', assigned: '待上传', uploading: '上传处理中', review: '待验图 / 待核定', rejected: '已退回', done: '已完成', cancelled: '已取消' };
  const lines = { puhuo: '铺货', jingpu: '精铺' };
  const types = { standard: '普通套图', aplus: '普通 A+', premium_aplus: '高级 A+' };
  const languages = { en: '英语', de: '德语', fr: '法语', it: '意大利语', es: '西班牙语', ja: '日语' };
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
  const date = value => value ? String(value).replace('T', ' ').slice(0, 19) : '未记录';
  const amount = value => value == null ? '待核定' : `${Number(value)} 套`;
  let dialog, preview, state, epoch = 0, focusBefore, pendingMemory = new Map();
  const board = scope === 'artwork' ? document.getElementById('awAdditionalBoard') : null;
  const boardState = { identity: '', items: [], total: null, summary: null, accounting: null, accountingMonth: '', page: 1, filters: { businessLine: '', status: '', search: '' }, busy: false, error: '' };
  let boardActive = false;
  let previousSearchPlaceholder = null;
  const tabbed = Boolean(board && document.getElementById('awFilterPills'));
  let boardEpoch = 0, boardAbort;
  let artworkScope = scope === 'artwork' && document.getElementById('awDesigner') ? { designer: '', allowed: false } : null;
  function viewLabel() { return artworkScope ? (artworkScope.allowed ? artworkScope.designer || '负责人看板' : '尚未选择美工身份') : '当前登录账号可见'; }
  function listQuery(filters, page) {
    return new URLSearchParams({ scope, ...filters,
      ...(artworkScope ? { designer: artworkScope.designer, view: artworkScope.manager ? 'management' : 'assigned' } : {}),
      ...(artworkScope?.businessLine ? { businessLine: artworkScope.businessLine } : {}), page, pageSize: 20 });
  }
  function syncScope({ designer = '', businessLine = '', manager = false, allowed = false } = {}) {
    if (scope !== 'artwork') return;
    const next = { designer: String(designer).trim(), businessLine, manager: Boolean(manager), allowed: Boolean(allowed && (manager || String(designer).trim())) };
    if (JSON.stringify(artworkScope) === JSON.stringify(next)) return;
    artworkScope = next;
    boardState.filters = { businessLine: '', status: '', search: '' };
    invalidate();
    loadBoard();
  }
  function syncTabs() {
    if (!tabbed) return;
    board.hidden = !boardActive;
    document.body.classList.toggle('aw-additional-active', boardActive);
    const tab = document.querySelector('[data-aw-additional-tab]'), s = boardState.summary;
    if (!tab) return;
    tab.classList.toggle('active', boardActive);
    tab.setAttribute('aria-pressed', String(boardActive));
    tab.innerHTML = `已追加需求<span class="aw-pill-count">${s ? s.total : '…'}</span>${s ? `<span class="aw-pill-sets">· 工作量 ${s.sets} 套${s.unestimated ? ` + ${s.unestimated} 条待核定` : ''}</span>` : ''}`;
    tab.title = '当前美工与业务线的全部追加需求；已完成按核定套数，其余按预估套数，取消不计套数';
    if (boardActive) document.querySelectorAll('#awFilterPills .aw-pill:not([data-aw-additional-tab])').forEach(el => el.classList.remove('active'));
  }
  function closeBoard() {
    boardActive = false;
    if (previousSearchPlaceholder !== null) {
      document.getElementById('awSearch').placeholder = previousSearchPlaceholder;
      previousSearchPlaceholder = null;
    }
    syncTabs();
  }
  function showBoard() {
    if (!board || artworkScope && !artworkScope.allowed) return;
    root.ArtworkRevised?.close();
    root.beginArtworkRevisedView?.();
    boardActive = true;
    const search = document.getElementById('awSearch');
    if (search) { previousSearchPlaceholder = search.placeholder; search.placeholder = '搜索追加 SKU / 提交人 / 美工'; }
    syncTabs();
    searchBoard(document.getElementById('awSearch')?.value || '');
  }
  function searchBoard(search) { boardState.filters.search = String(search).trim(); boardState.page = 1; return loadBoard(); }
  function uuid() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  function identity() {
    const token = typeof root._getMainPortalJwt === 'function' ? root._getMainPortalJwt() : '';
    if (!token) return '';
    try {
      const raw = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      const payload = JSON.parse(atob(raw));
      return String(payload.sub || payload.user_id || token);
    } catch (_) { return token; }
  }
  function active(ticket) { return Boolean(state && ticket === epoch && state.identity === identity() && dialog?.open); }
  function invalidate(message) {
    epoch++;
    state = null;
    clearBoard(message || '登录状态已变化，请重新读取追加需求');
    if (preview?.open) preview.close();
    if (preview) preview.innerHTML = '';
    if (message && dialog?.open) {
      state = { identity: identity(), context: null, pending: null, busy: false, error: message, view: 'blocked' };
      frame('<p>已清除当前需求资料。请关闭后重新打开。</p>');
      return;
    }
    if (dialog?.open) dialog.close();
    if (dialog) dialog.innerHTML = '';
  }
  function markerKey() { return `artwork-additional-pending:${state.context.userId}`; }
  function readMarker() {
    try { return JSON.parse(sessionStorage.getItem(markerKey()) || 'null') || pendingMemory.get(markerKey()) || null; }
    catch (_) { return pendingMemory.get(markerKey()) || null; }
  }
  function saveMarker(value) {
    const key = markerKey();
    if (value) pendingMemory.set(key, value); else pendingMemory.delete(key);
    try { if (value) sessionStorage.setItem(key, JSON.stringify(value)); else sessionStorage.removeItem(key); } catch (_) { /* In-memory recovery still prevents repeats while this page is open. */ }
    state.pending = value;
  }
  function messageOf(data, status) {
    const value = data?.detail || data?.error;
    if (typeof value === 'string') return value;
    if (value?.message) return value.message;
    if (Array.isArray(value)) return value.map(item => item.msg || '').filter(Boolean).join('；');
    return `请求失败（${status}）`;
  }
  async function request(path, init = {}, ticket = epoch) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), init.body instanceof FormData ? 120000 : 20000);
    try {
      const response = await root._apiFetch(base + path, { ...init, signal: controller.signal });
      if (!active(ticket)) throw Object.assign(new Error('页面或账号已切换'), { stale: true });
      // Creation can be rejected for one SKU before anything is saved; keep its draft editable.
      const createDenied = response.status === 403 && path === '' && init.method === 'POST';
      if (response.status === 401 || response.status === 403 && !createDenied) {
        invalidate('登录状态或访问权限已变化，请重新打开页面');
        throw Object.assign(new Error('登录状态或访问权限已变化，请重新打开页面'), { stale: true, status: response.status });
      }
      const data = await response.json().catch(() => ({}));
      if (!active(ticket)) throw Object.assign(new Error('页面或账号已切换'), { stale: true });
      if (!response.ok) throw Object.assign(new Error(messageOf(data, response.status)), { status: response.status });
      return data;
    } catch (error) {
      if (error.message === '未登录') invalidate('登录已过期，请重新登录');
      if (!active(ticket)) error.stale = true;
      throw error;
    } finally { clearTimeout(timer); }
  }
  function imageUrl(value) {
    const url = typeof value === 'string' ? value : value?.url || value?.imageUrl || '';
    return /^(https?:\/\/|\/(?!\/))/i.test(url) && !/[\s<>"'\\]/.test(url) ? url : '';
  }
  function gallery(images, label) {
    const urls = (images || []).map(imageUrl).filter(Boolean);
    return urls.length ? `<div class="aa-images">${urls.map((url, i) => `<button type="button" data-aa-image="${esc(url)}" aria-label="查看${esc(label)}第 ${i + 1} 张"><img src="${esc((root.localProductImage?.(url, true) || url))}" alt="${esc(label)}第 ${i + 1} 张" loading="lazy"><span>${i + 1} / ${urls.length}</span></button>`).join('')}</div>` : '<p class="aa-muted">暂无已上传图片</p>';
  }
  function options(values, selected, empty) {
    return `${empty ? `<option value="">${esc(empty)}</option>` : ''}${Object.entries(values).map(([value, label]) => `<option value="${esc(value)}" ${value === selected ? 'selected' : ''}>${esc(label)}</option>`).join('')}`;
  }
  function status(item) { return `<span class="aa-status" data-status="${esc(item.status)}">${esc(item.status === 'review' ? item.reviewStage === 'sets' ? '待主管核定套数' : '待运营验图' : statuses[item.status] || '状态待核实')}</span>`; }
  function actionLabel(item) { return item.canReviewImages ? '审核图片' : item.canReview ? '核定套数' : item.canUpload ? '上传图片' : item.canAssign ? '分配美工' : '查看需求'; }
  function factorNote(item) { return `核定填写最终计入绩效的套数，填 8 就计 8，不再乘作图类型倍率（${lines[item.businessLine]} · ${types[item.deliverableType]}）。预估实际套数仅供参考，共用交付不按 SKU 重复计套。`; }
  function reviewNote(item) {
    if (item.operationsReview) return `运营 ${item.operationsReview.actorName || item.creatorName} 已于 ${date(item.operationsReview.at)} 验图通过。`;
    return item.status === 'done' ? '旧流程记录：未记录运营验图；如需重新验图，请由主管退回运营复核。' : `由提交需求的运营 ${item.creatorName || ''} 先审核图片，通过后再由美工主管核定最终绩效套数。`;
  }
  function taskCard(item) {
    const product = item.products?.[0] || { sku: item.memberSkus?.[0] };
    const photo = imageUrl(product.imageUrl);
    const action = actionLabel(item);
    const facts = [['开发人', [...new Set((item.products || []).map(p => p.developer).filter(Boolean))].join(' / ') || '未记录'],
      ['提交人', item.creatorName || '未记录'], ['美工', item.designerName || '待分配'], ['图片语言', languages[item.imageLanguage] || item.imageLanguage || '未指定'],
      ['提交时间', date(item.createdAt)], ['分配时间', date(item.assignedAt)], ['交付时间', date(item.submittedAt)], ['运营验图', item.operationsReview ? date(item.operationsReview.at) : '未验图'], ['核定时间', date(item.approvedAt)],
      ['预估实际套数', amount(item.requiredSets)], ['核定绩效套数', amount(item.performanceSets)]];
    return `<article class="aa-task-card" data-aa-task="${esc(item.id)}">
      <div class="aa-task-photo">${photo ? `<img src="${esc((root.localProductImage?.(photo, true) || photo))}" alt="${esc(product.name || product.sku)}" loading="lazy">` : '<span>暂无商品图</span>'}</div>
      <div class="aa-task-content"><div class="aa-row"><strong class="aa-task-sku">${esc((item.memberSkus || []).join(' · '))}</strong>${status(item)}</div>
        <p>${esc(product.name || '品名未记录')}${item.products?.length > 1 ? ` 等 ${item.products.length} 个商品` : ''}</p>
        <div class="aa-chips"><span class="aa-chip">${esc(lines[item.businessLine] || item.businessLine)}</span><span class="aa-chip">${esc(types[item.deliverableType] || item.deliverableType)}</span></div>
        <dl class="aa-task-facts">${facts.map(([label, value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
        <p class="aa-muted">${esc(reviewNote(item))}</p><p class="aa-muted">${esc(factorNote(item))}</p>
        ${item.products?.length > 1 ? `<details class="aa-task-members"><summary>关联商品 · ${item.products.length} 个 SKU</summary><div class="aa-products">${item.products.map(p => `<div class="aa-product">${imageUrl(p.imageUrl) ? `<img src="${esc((root.localProductImage?.(imageUrl(p.imageUrl), true) || imageUrl(p.imageUrl)))}" alt="${esc(p.sku)}" loading="lazy">` : ''}<div><strong>${esc(p.sku)}</strong><div>${esc(p.name || '品名未记录')}</div></div></div>`).join('')}</div></details>` : ''}
        <div class="aa-task-note"><div class="aa-actions"><strong>追加要求</strong><span class="aa-original-designer">原作图美工：<strong>${esc(item.originalDesignerName || '运营未填写')}</strong></span></div><p>${esc(item.note || '未填写')}</p></div>
        ${item.reviewReason ? `<div class="aa-task-note"><strong>审核说明</strong><p>${esc(item.reviewReason)}</p></div>` : ''}
      </div><div class="aa-task-delivery"><div class="aa-row"><strong>本次交付图片</strong><span>${(item.currentImages || []).length} 张</span></div>
        <div class="aa-actions"><button type="button" class="${action === '查看需求' ? '' : 'aa-primary'}" data-aa-board-detail="${esc(item.id)}">${action}</button><span class="aa-muted">追加需求 #${esc(item.id)}</span></div>
        ${gallery(item.currentImages, '本次交付')}
      </div></article>`;
  }
  function renderBoard() {
    if (!board) return;
    const s = boardState, f = s.filters;
    board.setAttribute('aria-busy', String(s.busy));
    board.innerHTML = `<div class="aa-row aa-board-heading"><h2 id="aa-board-title">追加作图需求 <span>${s.total == null ? '' : `${s.total} 条`}</span></h2><span class="aa-muted">${esc(viewLabel())} · 独立计套</span></div>
      <section class="aa-accounting" aria-label="追加需求月度对账">
        <form class="aa-row" data-aa-accounting><strong>追加需求月度对账</strong><label>交付月份 <input type="month" name="accountingMonth" required value="${esc(s.accountingMonth)}"></label><button type="submit">核对</button></form>
        <dl class="aa-accounting-totals">${[['已核定需求', s.accounting?.approvedCount, '条'], ['核定实际套数', s.accounting?.actualSets, '套'], ['已计绩效', s.accounting?.performanceSets, '套'], ['待审核 · 未计绩效', s.accounting?.pendingReviewCount, '条']].map(([label, value, unit]) => `<div><dt>${label}</dt><dd>${value == null ? '—' : `${esc(value)} ${unit}`}</dd></div>`).join('')}</dl>
      </section>
      <form class="aa-filters" data-aa-board-filters>${artworkScope?.businessLine ? `<strong>${esc(lines[artworkScope.businessLine])}</strong>` : `<label>业务线<select name="businessLine">${options(lines, f.businessLine, '全部')}</select></label>`}
        <label>状态<select name="status">${options(statuses, f.status, '全部')}</select></label>${tabbed ? '' : `<label>SKU / 提交人 / 美工<input name="search" maxlength="160" value="${esc(f.search)}" placeholder="输入 SKU 或姓名"></label>`}
        <button type="submit">查询</button><button type="button" data-aa-board-refresh>刷新</button></form>
      ${s.error ? `<p class="aa-error" role="alert">${esc(s.error)}</p>` : ''}
      ${s.busy ? '<p class="aa-empty" role="status">正在读取追加需求…</p>' : s.error ? '' : s.items.length ? `<div class="aa-task-grid">${s.items.map(taskCard).join('')}</div>` : '<p class="aa-empty">没有符合条件的追加需求</p>'}
      <div class="aa-row aa-board-pager"><span>第 ${s.page} 页${s.total == null ? '' : ` · 共 ${s.total} 条`}</span><div class="aa-actions"><button type="button" data-aa-board-page="-1" ${s.busy || s.page <= 1 ? 'disabled' : ''}>上一页</button><button type="button" data-aa-board-page="1" ${s.busy || s.total == null || s.page * 20 >= s.total ? 'disabled' : ''}>下一页</button></div></div>`;
    board.querySelectorAll('[data-aa-board-filters] button, [data-aa-accounting] button, [data-aa-accounting] input').forEach(button => { button.disabled = s.busy; });
    syncTabs();
  }
  function clearBoard(message) {
    if (!board) return;
    ++boardEpoch; boardAbort?.abort();
    Object.assign(boardState, { identity: identity(), items: [], total: null, summary: null, accounting: null, page: 1, busy: false, error: message });
    renderBoard();
  }
  async function loadBoard() {
    if (!board) return;
    if (artworkScope && !artworkScope.allowed) { clearBoard('请先选择有效的美工身份'); return; }
    boardAbort?.abort();
    const ticket = ++boardEpoch, account = identity(), controller = new AbortController();
    boardAbort = controller;
    if (boardState.identity !== account) { boardState.page = 1; boardState.filters = { businessLine: '', status: '', search: '' }; }
    Object.assign(boardState, { identity: account, busy: true, items: [], total: null, accounting: null, error: '' });
    renderBoard();
    const current = () => ticket === boardEpoch && account === identity();
    const timer = setTimeout(() => controller.abort(), 20000);
    try {
      const query = listQuery(boardState.filters, boardState.page);
      query.set('accountingMonth', boardState.accountingMonth);
      const response = await root._apiFetch(`${base}?${query}`, { signal: controller.signal });
      if (!current()) return;
      if (response.status === 401 || response.status === 403) { invalidate('登录状态或访问权限已变化，请重新打开页面'); return; }
      const data = await response.json();
      if (!current()) return;
      if (!response.ok) throw new Error(messageOf(data, response.status));
      if (!Array.isArray(data.items) || !Number.isFinite(Number(data.total))) throw new Error('需求列表返回不完整，请重新查询');
      boardState.items = data.items; boardState.total = Number(data.total);
      boardState.summary = data.summary || null;
      boardState.accounting = data.accounting || null;
      if (data.accounting?.month) boardState.accountingMonth = data.accounting.month;
    } catch (error) {
      if (current()) { boardState.summary = null; boardState.error = error.name === 'AbortError' ? '读取超时，请刷新重试' : error.message; }
    } finally {
      clearTimeout(timer);
      if (current()) { boardState.busy = false; renderBoard(); }
    }
  }
  function mountBoard() {
    if (!board) return;
    board.addEventListener('submit', event => {
      if (event.target.matches('[data-aa-accounting]')) {
        event.preventDefault();
        if (!boardState.busy) { boardState.accountingMonth = event.target.elements.accountingMonth.value; loadBoard(); }
        return;
      }
      if (!event.target.matches('[data-aa-board-filters]')) return;
      event.preventDefault();
      if (boardState.busy) return;
      const values = new FormData(event.target);
      ['businessLine', 'status', 'search'].forEach(key => { if (values.has(key)) boardState.filters[key] = String(values.get(key) || '').trim(); });
      boardState.page = 1; loadBoard();
    });
    board.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || boardState.busy) return;
      if (button.hasAttribute('data-aa-board-detail')) open('', Number(button.dataset.aaBoardDetail));
      else if (button.hasAttribute('data-aa-image')) showImage(button.dataset.aaImage);
      else if (button.hasAttribute('data-aa-board-refresh')) loadBoard();
      else if (button.hasAttribute('data-aa-board-page')) { boardState.page += Number(button.dataset.aaBoardPage); loadBoard(); }
    });
    loadBoard();
  }
  function record(data) {
    if (!data || !Number.isSafeInteger(data.id) || data.id < 1 || !Number.isSafeInteger(data.version) || data.version < 1 || !statuses[data.status]) throw new Error('返回结果不完整，请查询服务器状态');
    return data;
  }
  function recoveryPanel() {
    const marker = state.pending;
    if (!marker) return '';
    const createRetry = marker.retryable && marker.kind === 'create' && marker.payload;
    const uploadRetry = marker.retryable && marker.kind === 'upload' && state.detail?.canUpload;
    const versionedRetry = marker.retryable && marker.payload && ['assign', 'approve', 'reject', 'image-approve', 'image-reject', 'reopen', 'adjust-sets', 'cancel'].includes(marker.kind);
    return `<div class="aa-notice" role="status"><p>上次提交的结果尚未确认，请先查询结果。</p><div class="aa-actions"><button type="button" data-aa-recover>查询提交结果</button>
      ${createRetry || versionedRetry ? '<button type="button" data-aa-retry>重试原提交</button>' : ''}</div>
      ${createRetry ? `<p>尚未查到已保存记录。重试保留原提交编号及以下资料：</p><p>${esc(marker.payload.skus.join(' · '))} · ${esc(lines[marker.payload.businessLine])} · ${esc(types[marker.payload.deliverableType])} · ${esc(languages[marker.payload.imageLanguage] || marker.payload.imageLanguage)}</p><p class="aa-note">${esc(marker.payload.note)}</p>` : ''}
      ${versionedRetry ? `<p>需求版本仍未变化，将按原资料重试${esc(({ assign: '分配', approve: '核定套数', reject: '退回修改', 'image-approve': '验图通过', 'image-reject': '图片退回修改', reopen: '退回运营复核', 'adjust-sets': '修改核定套数', cancel: '取消需求' })[marker.kind])}，不会采用表单中后续的改动。</p>` : ''}
      ${uploadRetry ? '<form class="aa-form" data-aa-retry-upload><label>重新选择上次同一批原图<input name="files" type="file" accept="image/jpeg,image/png,image/webp" multiple required></label><p>未查到原上传记录且需求版本未变。保留原上传编号，不新建重复交付。</p><div class="aa-actions"><button type="submit">重试原上传</button></div></form>' : ''}</div>`;
  }
  function frame(body) {
    dialog.innerHTML = `<header><h2 id="aa-title">追加作图需求</h2><button type="button" data-aa-close aria-label="关闭追加作图需求">关闭</button></header>
      <div class="aa-body"><p class="aa-muted">美工交图 → 运营验图 → 美工主管填写最终绩效套数 → 按填写值计入绩效。</p>
      ${state.error ? `<p class="aa-error" role="alert">${esc(state.error)}</p>` : ''}
      ${state.message ? `<p class="aa-notice" role="status">${esc(state.message)}</p>` : ''}
      ${recoveryPanel()}
      ${body}</div>`;
    syncBusy();
  }
  function syncBusy() {
    if (!state) return;
    dialog.setAttribute('aria-busy', String(state.busy));
    dialog.querySelectorAll('button, input, select, textarea').forEach(el => {
      if (el.hasAttribute('data-aa-close')) return;
      if (!el.hasAttribute('data-aa-disabled')) el.disabled = state.busy;
    });
    dialog.querySelectorAll('[data-aa-mutate]').forEach(el => { el.disabled = state.busy || Boolean(state.pending); });
    const submit = dialog.querySelector('[data-aa-create-submit]');
    if (submit) submit.disabled = state.busy || Boolean(state.pending) || !state.draft.skus.length;
  }
  function renderList() {
    const f = state.filters;
    frame(`<div class="aa-row"><strong>${scope === 'operations' ? '我的追加需求' : `追加需求任务 · ${esc(viewLabel())}`} · ${state.total} 条</strong>
      ${state.context.canCreate && scope === 'operations' ? '<button type="button" class="aa-primary" data-aa-new data-aa-mutate>新建追加需求</button>' : ''}</div>
      <form class="aa-filters" data-aa-filter-form><label>业务线<select name="businessLine">${options(lines, f.businessLine, '全部')}</select></label>
      <label>状态<select name="status">${options(statuses, f.status, '全部')}</select></label>
      <label>SKU / 提交人 / 美工<input name="search" maxlength="160" value="${esc(f.search)}" placeholder="输入 SKU 或姓名"></label><button type="submit">查询</button><button type="button" data-aa-refresh>刷新</button></form>
      <div>${state.items.length ? state.items.map(item => `<article class="aa-entry"><div class="aa-row"><strong>${esc((item.memberSkus || []).join(' · '))}</strong>${status(item)}</div>
        <p class="aa-note">${esc((item.products || []).map(product => product.name || '品名未记录').join(' · ') || '品名未记录')}</p>
        <p>${esc(lines[item.businessLine] || item.businessLine)} · ${esc(types[item.deliverableType] || item.deliverableType)} · ${esc(item.designerName || '美工待分配')}</p>
        <p class="aa-original-designer">原作图美工：${esc(item.originalDesignerName || '运营未填写')}</p>
        <p class="aa-muted">#${esc(item.id)} · ${esc(item.creatorName || '提交人未记录')} · ${esc(date(item.createdAt))} · ${item.status === 'done' ? `核定绩效 ${esc(amount(item.performanceSets))}` : `预估实际 ${esc(amount(item.requiredSets))}`}</p>
        <div class="aa-actions"><button type="button" data-aa-detail="${esc(item.id)}">${actionLabel(item)}</button></div>
        ${(item.currentImages || []).length ? `<details class="aa-section" data-aa-delivery="${esc(item.id)}" ${item.status === 'review' ? 'open' : ''}><summary>本次交付图片 · ${item.currentImages.length} 张 <button type="button" data-aa-download="${esc(item.id)}">下载全部（ZIP）</button></summary>${gallery(item.currentImages, '本次交付')}</details>` : ''}</article>`).join('') : '<div class="aa-empty">没有符合条件的追加需求</div>'}</div>
      <div class="aa-row"><span>第 ${state.page} 页</span><div class="aa-actions"><button type="button" data-aa-page="-1" ${state.page <= 1 ? 'disabled data-aa-disabled' : ''}>上一页</button><button type="button" data-aa-page="1" ${state.page * 20 >= state.total ? 'disabled data-aa-disabled' : ''}>下一页</button></div></div>`);
  }
  function renderCreate() {
    const draft = state.draft;
    const allowed = state.context.businessLines || Object.keys(lines);
    frame(`<div class="aa-row"><strong>新建追加需求</strong><button type="button" data-aa-list>查看历史需求</button></div>
      <form class="aa-form" data-aa-create-form>
        <label>本次商品 SKU<div class="aa-actions"><input name="skuInput" aria-label="添加商品 SKU" placeholder="粘贴 SKU，用空格、逗号或换行分隔"><button type="button" data-aa-add-skus>添加</button></div></label>
        <div class="aa-chips">${draft.skus.map(sku => `<span class="aa-chip">${esc(sku)}<button type="button" data-aa-remove="${esc(sku)}" aria-label="移出 ${esc(sku)}">×</button></span>`).join('') || '<span class="aa-muted">尚未添加商品</span>'}</div>
        <p class="aa-muted">仅包含上方列出的 ${draft.skus.length} 个 SKU；组合父品和其他子件不会自动加入。</p>
        <div class="aa-fields"><label>本次业务线<select name="businessLine" required>${options(Object.fromEntries(Object.entries(lines).filter(([key]) => allowed.includes(key))), draft.businessLine, '请选择')}</select></label>
          <label>作图类型<select name="deliverableType">${options(types, draft.deliverableType)}</select></label>
          <label>作图语言<select name="imageLanguage">${options(languages, draft.imageLanguage)}</select></label></div>
        <p class="aa-notice">本次商品共用交付。美工上传后，由你先看图并验收，再由美工主管核定最终绩效套数。</p>
        <label>原作图美工<input name="originalDesignerName" maxlength="160" value="${esc(draft.originalDesignerName || '')}" placeholder="填写之前为这款商品作图的美工姓名"><span class="aa-muted">运营填写，供主管分配时参考。</span></label>
        <label>需求说明<textarea name="note" rows="3" maxlength="2000" placeholder="说明共用内容、颜色差异及图片要求">${esc(draft.note)}</textarea></label>
        <div class="aa-actions"><button type="submit" class="aa-primary" data-aa-create-submit data-aa-mutate>提交追加需求</button></div>
      </form>`);
  }
  function currentImages(item) {
    return item.currentImages || (item.deliveries || []).find(delivery => delivery.id === item.currentDeliveryId)?.imageUrls || [];
  }
  function renderDetail() {
    const item = state.detail;
    const photos = currentImages(item);
    const corrections = (item.audit || []).filter(event => event.event === 'performance_sets_correction');
    const unfinishedUpload = (item.deliveries || []).find(d => d.id === item.currentDeliveryId && ['uploading', 'failed'].includes(d.status));
    const designers = (state.context.designers || []).filter(d => !d.businessLine || d.businessLine === item.businessLine);
    frame(`<div class="aa-row"><strong>追加需求 #${esc(item.id)}</strong><div class="aa-actions">${status(item)}<button type="button" data-aa-refresh>刷新状态</button><button type="button" data-aa-list>返回列表</button></div></div>
      <div class="aa-products">${(item.products?.length ? item.products : (item.memberSkus || []).map(sku => ({ sku }))).map(product => `<div class="aa-product">${imageUrl(product.imageUrl) ? `<img src="${esc((root.localProductImage?.(imageUrl(product.imageUrl), true) || imageUrl(product.imageUrl)))}" alt="${esc(product.name || product.sku)}" loading="lazy">` : ''}<div><strong>${esc(product.sku)}</strong><div>${esc(product.name || '')}</div></div></div>`).join('')}</div>
      <dl class="aa-facts"><div><dt>本次需求</dt><dd>${esc(lines[item.businessLine])} · ${esc(types[item.deliverableType])}</dd></div><div><dt>语言</dt><dd>${esc(languages[item.imageLanguage] || item.imageLanguage)}</dd></div>
        <div><dt>提交人 / 美工</dt><dd>${esc(item.creatorName || '未记录')} / ${esc(item.designerName || '待分配')}</dd></div><div><dt>预估实际套数</dt><dd>${esc(amount(item.requiredSets))}</dd></div><div><dt>核定绩效套数</dt><dd>${esc(amount(item.performanceSets))}</dd></div></dl>
      <p class="aa-notice">${esc(reviewNote(item))}</p><p class="aa-muted">${esc(factorNote(item))}</p>
      ${item.deliveryNotice?.warning ? `<p class="aa-notice" role="status">${esc(item.deliveryNotice.warning)}</p>` : ''}
      <section class="aa-section"><div class="aa-actions"><h3>追加要求</h3><span class="aa-original-designer">原作图美工：<strong>${esc(item.originalDesignerName || '运营未填写')}</strong></span></div><p class="aa-note">${esc(item.note || '未填写')}</p>
        ${item.canEditOriginalDesigner ? `<form class="aa-form" data-aa-action="original-designer"><label>原作图美工<input name="originalDesignerName" maxlength="160" required value="${esc(item.originalDesignerName || '')}" placeholder="填写之前为这款商品作图的美工姓名"></label><div class="aa-actions"><button type="submit" data-aa-mutate>保存美工姓名</button><span class="aa-muted">供主管分配时参考，修改保留记录。</span></div></form>` : ''}</section>
      ${item.reviewReason ? `<p class="aa-notice">审核说明：${esc(item.reviewReason)}</p>` : ''}
      ${item.canAssign ? `<section class="aa-section"><h3>分配美工</h3><form class="aa-form" data-aa-action="assign"><div class="aa-fields"><label>美工<select name="designerUid" required><option value="">请选择</option>${designers.map(d => `<option value="${esc(d.id)}" ${d.id === item.designerUid ? 'selected' : ''}>${esc(d.name)}</option>`).join('')}</select></label><label>本次预估实际套数<input name="requiredSets" type="number" min="0" max="99" step="0.25" required value="${esc(item.requiredSets ?? 1)}"></label></div><p class="aa-muted">预估可填 0；这里只填实际图片套数，不填折算后的绩效套数。</p><div class="aa-actions"><button type="submit" class="aa-primary" data-aa-mutate>确认分配</button></div></form></section>` : ''}
      <section class="aa-section"><div class="aa-row"><h3>本次交付图片 · ${photos.filter(imageUrl).length} 张</h3>${photos.filter(imageUrl).length ? `<button type="button" data-aa-download="${esc(item.id)}">下载全部（ZIP）</button>` : ''}</div>${gallery(photos, '本次交付')}</section>
      ${item.canUpload ? `<section class="aa-section"><h3>${unfinishedUpload ? '恢复上次上传' : item.status === 'rejected' ? '重新上传本次交付' : '上传本次交付'}</h3><form class="aa-form" data-aa-action="upload"><label>选择完成图片<input name="files" type="file" accept="image/jpeg,image/png,image/webp" multiple required></label><p class="aa-muted">一次选择本次全部完成图：1–30 张 JPG、PNG 或 WebP，每张不超过 10 MB、合计不超过 100 MB。实际套数由主管核定。</p>${unfinishedUpload ? '<p class="aa-notice">重新选择上次同一批原图，按原顺序续传。正在上传时请先刷新查看；失败或超过 15 分钟未结束后可手动续传。</p>' : ''}<div class="aa-actions"><button type="submit" class="aa-primary" data-aa-mutate>${unfinishedUpload ? '使用原图继续上传' : '上传并提交审核'}</button></div></form></section>` : ''}
      ${item.canReviewImages ? `<section class="aa-section"><h3>运营审核图片</h3><form class="aa-form" data-aa-action="image-approve"><label class="aa-consent"><input name="confirmed" type="checkbox" required>已查看本次全部 ${photos.filter(imageUrl).length} 张图片，确认符合需求</label><div class="aa-actions"><button type="submit" class="aa-primary" data-aa-mutate>图片通过，交主管核定套数</button></div></form><details><summary>图片需要修改</summary><form class="aa-form" data-aa-action="image-reject"><label>退回原因<textarea name="reason" required maxlength="2000" rows="2"></textarea></label><div class="aa-actions"><button type="submit" data-aa-mutate>退回美工修改</button></div></form></details></section>` : ''}
      ${item.canReview ? `<section class="aa-section"><h3>主管核定绩效套数</h3><form class="aa-form" data-aa-action="approve"><div class="aa-fields"><label>最终计入绩效的套数<input name="finalSets" type="number" min="0" max="99" step="0.25" required placeholder="请填写最终绩效套数" value=""></label></div><p class="aa-notice" data-aa-calculation aria-live="polite">填 8 就计 8；请填写最终绩效套数，不再乘倍率。</p><label class="aa-consent"><input name="confirmed" type="checkbox" required>确认最终绩效套数；0 套表示本次不计绩效</label><div class="aa-actions"><button type="submit" class="aa-primary" data-aa-mutate>确认套数并计入绩效</button></div></form>
        <details><summary>图片需要修改</summary><form class="aa-form" data-aa-action="reject"><label>退回原因<textarea name="reason" required maxlength="2000" rows="2"></textarea></label><div class="aa-actions"><button type="submit" data-aa-mutate>退回修改</button></div></form></details></section>` : ''}
      ${item.canAdjustSets && item.status === 'done' ? `<details class="aa-section"><summary>修改核定套数</summary><form class="aa-form" data-aa-action="adjust-sets"><p class="aa-notice">当前核定绩效 ${esc(amount(item.performanceSets))}。修改后仍计入原交付月份，保留已完成状态、图片和原核定时间。</p><label>修改后的核定绩效套数<input name="finalSets" type="number" min="0" max="99" step="0.25" required value="${esc(item.performanceSets ?? '')}"></label><p class="aa-muted" data-aa-calculation aria-live="polite">填写最终绩效套数，填 8 就计 8；0 套表示本单不计绩效。</p><label>修改原因<textarea name="reason" required maxlength="2000" rows="3" placeholder="说明本次调整依据"></textarea></label><label class="aa-consent"><input name="confirmed" type="checkbox" required>已核对修改后的绩效套数和原因，确认更新原交付月份的绩效</label><div class="aa-actions"><button type="submit" class="aa-primary" data-aa-mutate>确认修改核定套数</button></div></form></details>` : ''}
      ${corrections.length ? `<details class="aa-section" data-aa-sets-history><summary>核定套数修改记录 · ${corrections.length} 次</summary>${corrections.map(event => `<div class="aa-entry"><p>${esc(date(event.at))} · ${esc(event.actorName || '修改人未记录')}</p><p>核定绩效：${esc(amount(event.previousPerformanceSets))} → ${esc(amount(event.performanceSets))}</p><p class="aa-note">修改原因：${esc(event.reason || '未记录')}</p></div>`).join('')}</details>` : ''}
      ${item.canReopen ? '<details class="aa-section"><summary>退回运营复核</summary><form class="aa-form" data-aa-action="reopen"><p class="aa-notice">退回后暂停本单绩效，保留全部图片和原核定审计；运营重新验图后，再由主管填写最终绩效套数。</p><label>重新复核原因<textarea name="reason" required maxlength="2000" rows="2"></textarea></label><div class="aa-actions"><button type="submit" data-aa-mutate>确认退回运营复核</button></div></form></details>' : ''}
      ${(item.deliveries || []).length ? `<details class="aa-section"><summary>历次交付记录 · ${item.deliveries.length} 次</summary>${item.deliveries.map(delivery => `<div class="aa-entry"><p>${esc(date(delivery.createdAt))} · ${esc(delivery.uploaderName || '提交人未记录')} · ${esc(({ ready: '上传完成', uploading: '上传处理中', failed: '上传失败' })[delivery.status] || delivery.status)}</p>${delivery.error ? `<p class="aa-error">${esc(delivery.error)}</p>` : ''}${gallery(delivery.imageUrls, '历史交付')}</div>`).join('')}</details>` : ''}
      ${item.canCancel ? '<details class="aa-section"><summary>取消本次追加需求</summary><form class="aa-form" data-aa-action="cancel"><label>取消原因<textarea name="reason" rows="2" maxlength="2000" required></textarea></label><div class="aa-actions"><button type="submit" data-aa-mutate>确认取消本次需求</button></div></form></details>' : ''}`);
  }
  function render() {
    if (!state) return;
    if (state.view === 'create') renderCreate();
    else if (state.view === 'detail' && state.detail) renderDetail();
    else renderList();
  }
  async function loadList() {
    const ticket = epoch;
    state.busy = true; state.error = ''; state.message = ''; syncBusy();
    try {
      const query = listQuery(state.filters, state.page);
      const data = await request(`?${query}`, {}, ticket);
      if (!Array.isArray(data.items) || !Number.isFinite(Number(data.total))) throw new Error('需求列表返回不完整，请重新查询');
      state.view = 'list'; state.items = data.items; state.total = data.total;
      render();
    } catch (error) { if (!error.stale && active(ticket)) { state.error = error.message; render(); } }
    finally { if (active(ticket)) { state.busy = false; syncBusy(); } }
  }
  async function loadDetail(id) {
    const ticket = epoch;
    state.busy = true; state.error = ''; state.message = ''; syncBusy();
    try { state.detail = record(await request(`/${encodeURIComponent(id)}`, {}, ticket)); state.view = 'detail'; render(); }
    catch (error) { if (!error.stale && active(ticket)) { state.error = error.message; render(); } }
    finally { if (active(ticket)) { state.busy = false; syncBusy(); } }
  }
  function newDraft(sku) {
    state.view = 'create'; state.message = ''; state.error = '';
    state.draft = { skus: sku ? [sku] : [], businessLine: '', deliverableType: 'aplus', imageLanguage: 'en', note: '', originalDesignerName: '' };
    render();
  }
  function collectDraft() {
    const form = dialog.querySelector('[data-aa-create-form]');
    if (!form) return;
    ['businessLine', 'deliverableType', 'imageLanguage', 'note', 'originalDesignerName'].forEach(key => { state.draft[key] = form.elements[key].value; });
  }
  function addSkus() {
    collectDraft();
    const field = dialog.querySelector('[name="skuInput"]');
    const skus = [...new Set([...state.draft.skus, ...field.value.split(/[\s,，;；]+/).filter(Boolean)])];
    if (skus.length > 50 || skus.some(sku => sku.length > 160)) { state.error = '一次最多 50 个 SKU，单个 SKU 不超过 160 字，请检查输入'; render(); return; }
    state.draft.skus = skus; state.error = ''; render();
    dialog.querySelector('[name="skuInput"]')?.focus();
  }
  async function recover() {
    const ticket = epoch, marker = state.pending;
    if (!marker || state.busy) return;
    saveMarker({ ...marker, retryable: false });
    state.busy = true; state.error = ''; syncBusy();
    try {
      let item;
      if (marker.kind === 'create') {
        const data = await request(`?${new URLSearchParams({ scope, requestKey: marker.key, pageSize: 20 })}`, {}, ticket);
        if (!Array.isArray(data.items)) throw new Error('查询返回不完整');
        item = (data.items || []).find(row => row.requestKey === marker.key);
      } else item = record(await request(`/${marker.id}`, {}, ticket));
      const delivery = marker.kind === 'upload' && item?.deliveries?.find(row => row.uploadKey === marker.key);
      const resolved = item && (marker.kind === 'create' || marker.kind === 'upload' ? marker.kind === 'create' || ['ready', 'failed', 'uploading'].includes(delivery?.status) || item.version > marker.version : item.version > marker.version);
      if (item) { state.detail = item; state.view = 'detail'; }
      if (resolved) {
        saveMarker(null);
        state.message = marker.kind === 'create' ? '已查到提交成功的追加需求。' : marker.kind === 'upload' && delivery?.status === 'uploading' ? '已查到本次上传记录，仍在处理中，请刷新查看结果。' : marker.kind === 'upload' && delivery?.status === 'failed' ? '本次上传失败，请检查交付记录后用原图续传。' : '已读取服务器最新结果，请核对下方状态。';
      } else {
        saveMarker({ ...marker, retryable: marker.kind === 'create' && !item || marker.kind !== 'create' && !delivery && item?.version === marker.version });
        state.message = state.pending.retryable ? '尚未查到原提交结果。可以继续查询，或手动重试原提交。' : '暂未确认提交结果。请稍后点击“查询提交结果”，不要重复提交。';
      }
      render();
    } catch (error) { if (!error.stale && active(ticket)) { state.error = `结果仍未确认：${error.message}`; render(); } }
    finally { if (active(ticket)) { state.busy = false; syncBusy(); } }
  }
  async function mutate(kind, path, payload, marker, retry = false) {
    if (state.busy || state.pending && !retry) return;
    const ticket = epoch;
    saveMarker(marker); state.busy = true; state.error = ''; state.message = '正在提交，请勿重复操作…'; syncBusy();
    try {
      const data = await request(path, payload instanceof FormData ? { method: 'POST', body: payload } : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }, ticket);
      state.detail = record(data); saveMarker(null); state.view = 'detail';
      state.message = kind === 'create' ? '追加需求已提交，等待美工主管分配。' : kind === 'upload' ? '图片已提交，请以当前状态确认审核进度。' : kind === 'adjust-sets' ? '核定绩效套数已修改，仍计入原交付月份。' : '已保存，请核对当前状态。';
      render();
    } catch (error) {
      if (error.stale || !active(ticket)) return;
      if (error.status >= 400 && error.status < 500 && ![408, 409].includes(error.status)) {
        saveMarker(null); state.error = error.message; state.message = ''; render();
      } else {
        state.message = error.status === 409 ? '资料状态已变化，正在核对最新结果…' : '提交未收到明确结果，正在查询…';
        state.busy = false; await recover();
        if (active(ticket) && error.status === 409 && state.pending && state.detail?.version === marker.version) {
          saveMarker(null); state.error = error.message; state.message = ''; render();
        }
      }
    } finally { if (active(ticket)) { state.busy = false; syncBusy(); } }
  }
  function validateFiles(files) {
    return files.length >= 1 && files.length <= 30 && files.every(file => ['image/jpeg', 'image/png', 'image/webp'].includes(file.type) && file.size <= 10 * 1024 * 1024) && files.reduce((sum, file) => sum + file.size, 0) <= 100 * 1024 * 1024;
  }
  function uploadPayload(files, version, key) {
    const data = new FormData(); data.set('expectedVersion', version); data.set('uploadKey', key);
    files.forEach(file => data.append('files', file)); return data;
  }
  async function retryOriginal(files) {
    if (!state?.pending?.retryable || state.busy) return;
    const ticket = epoch, marker = state.pending;
    await recover();
    if (!active(ticket) || !state.pending?.retryable || state.pending.key !== marker.key) return;
    if (marker.kind === 'create' && marker.payload) {
      state.draft = { ...marker.payload, skus: [...marker.payload.skus] }; state.view = 'create';
      await mutate('create', '', marker.payload, { ...marker, retryable: false }, true);
    } else if (marker.kind === 'upload' && state.detail?.canUpload) {
      if (!validateFiles(files) || marker.files && JSON.stringify(marker.files) !== JSON.stringify(files.map(file => ({ name: file.name, size: file.size })))) {
        state.error = '请按原顺序选择上次同一批原图（名称与大小须一致）'; render(); return;
      }
      await mutate('upload', `/${marker.id}/upload`, uploadPayload(files, marker.version, marker.key), { ...marker, retryable: false }, true);
    } else if (marker.payload && marker.path) {
      await mutate(marker.kind, marker.path, marker.payload, { ...marker, retryable: false }, true);
    }
  }
  async function submit(event) {
    event.preventDefault();
    if (!state || state.busy || !event.target.reportValidity()) return;
    const form = event.target;
    if (form.hasAttribute('data-aa-filter-form')) {
      state.filters = Object.fromEntries(new FormData(form)); state.page = 1; await loadList(); return;
    }
    if (form.hasAttribute('data-aa-retry-upload')) { await retryOriginal([...form.elements.files.files]); return; }
    if (state.pending) return;
    if (form.hasAttribute('data-aa-create-form')) {
      collectDraft();
      if (!state.context.canCreate || !state.draft.skus.length) return;
      const key = uuid();
      const payload = { ...state.draft, requestKey: key };
      await mutate('create', '', payload, { kind: 'create', key, payload }); return;
    }
    const item = state.detail, action = form.dataset.aaAction;
    if (!item || !action) return;
    const values = new FormData(form), payload = { expectedVersion: item.version };
    const marker = { kind: action, id: item.id, version: item.version };
    let path = `/${item.id}/${action}`;
    if (action === 'original-designer' && item.canEditOriginalDesigner) {
      payload.originalDesignerName = String(values.get('originalDesignerName') || '').trim();
      if (!payload.originalDesignerName) { form.elements.originalDesignerName.setCustomValidity('请填写原作图美工姓名'); form.elements.originalDesignerName.reportValidity(); return; }
    } else if (action === 'assign' && item.canAssign) {
      payload.designerUid = Number(values.get('designerUid')); payload.requiredSets = Number(values.get('requiredSets'));
    } else if (action === 'upload' && item.canUpload) {
      const files = [...form.elements.files.files];
      if (!validateFiles(files)) {
        state.error = '请选择 1–30 张 JPG、PNG 或 WebP，每张不超过 10 MB、合计不超过 100 MB'; render(); return;
      }
      const unfinished = (item.deliveries || []).find(d => d.id === item.currentDeliveryId && ['uploading', 'failed'].includes(d.status));
      const key = unfinished?.uploadKey || uuid();
      await mutate('upload', path, uploadPayload(files, item.version, key), { ...marker, key, files: files.map(file => ({ name: file.name, size: file.size })) }); return;
    } else if (['approve', 'reject'].includes(action) && item.canReview) {
      path = `/${item.id}/review`; payload.decision = action;
      if (action === 'approve') { payload.finalSets = Number(values.get('finalSets')); payload.setsUnit = 'performance'; payload.reason = ''; }
      else { payload.reason = String(values.get('reason') || '').trim(); if (!payload.reason) return; }
    } else if (['image-approve', 'image-reject'].includes(action) && item.canReviewImages) {
      path = `/${item.id}/image-review`; payload.decision = action === 'image-approve' ? 'approve' : 'reject';
      payload.reason = String(values.get('reason') || '').trim();
      if (action === 'image-reject' && !payload.reason) return;
    } else if (action === 'adjust-sets' && item.canAdjustSets && item.status === 'done') {
      payload.finalSets = Number(values.get('finalSets')); payload.setsUnit = 'performance';
      payload.reason = String(values.get('reason') || '').trim();
      if (!payload.reason) { form.elements.reason.setCustomValidity('请填写修改原因'); form.elements.reason.reportValidity(); return; }
    } else if (action === 'reopen' && item.canReopen) {
      payload.reason = String(values.get('reason') || '').trim(); if (!payload.reason) return;
    } else if (action === 'cancel' && item.canCancel) {
      payload.reason = String(values.get('reason') || '').trim(); if (!payload.reason) return;
    } else return;
    await mutate(action, path, payload, { ...marker, path, payload });
  }
  async function downloadImages(button) {
    const requestId = Number(button.dataset.aaDownload), ticket = epoch;
    const item = state.view === 'list' ? state.items.find(row => Number(row.id) === requestId) : state.detail;
    if (!item || Number(item.id) !== requestId) return;
    const expanded = [...dialog.querySelectorAll('details[data-aa-delivery][open]')].map(el => el.dataset.aaDelivery);
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 120000);
    state.busy = true; state.error = ''; state.message = ''; syncBusy();
    button.textContent = '正在打包…';
    try {
      const response = await root._apiFetch(`${base}/${item.id}/images.zip?deliveryId=${item.currentDeliveryId}`, { signal: controller.signal });
      if (!active(ticket)) return;
      if (response.status === 401 || response.status === 403) { invalidate('登录状态或访问权限已变化，请重新打开页面'); return; }
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(messageOf(data, response.status));
      }
      const blob = await response.blob();
      if (!active(ticket)) return;
      const url = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = url;
      const sku = item.memberSkus[0].replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').slice(0, 50);
      link.download = `${sku}-追加作图-${item.id}.zip`;
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      state.message = '图片包已开始下载';
    } catch (error) {
      if (active(ticket)) {
        if (error.message === '未登录') { invalidate('登录已过期，请重新登录'); return; }
        state.error = error.name === 'AbortError' ? '图片打包超时，请重试' : error.message;
      }
    } finally {
      clearTimeout(timer);
      if (active(ticket)) {
        state.busy = false; render();
        dialog.querySelectorAll('details[data-aa-delivery]').forEach(el => { el.open = expanded.includes(el.dataset.aaDelivery); });
      }
    }
  }
  function showImage(url) {
    if (!imageUrl(url)) return;
    if (!preview) { preview = document.createElement('dialog'); preview.className = 'artwork-additional-dialog aa-preview'; document.body.appendChild(preview); preview.addEventListener('click', e => { if (e.target.closest('button')) preview.close(); }); }
    preview.innerHTML = `<header><h2>交付图片预览</h2><button type="button" aria-label="关闭图片预览">关闭</button></header><div class="aa-body"><img src="${esc((root.localProductImage?.(url) || url))}" alt="交付图片大图"></div>`;
    preview.showModal();
  }
  function mount() {
    if (dialog) return;
    dialog = document.createElement('dialog'); dialog.className = 'artwork-additional-dialog'; dialog.setAttribute('aria-labelledby', 'aa-title'); document.body.appendChild(dialog);
    dialog.addEventListener('close', () => {
      epoch++; state = null; dialog.innerHTML = ''; focusBefore?.focus?.();
      const id = focusBefore?.dataset?.aaBoardDetail;
      loadBoard().then(() => {
        if (id && document.activeElement === document.body) (board?.querySelector(`[data-aa-board-detail="${id}"]`) || board)?.focus({ preventScroll: true });
      });
    });
    dialog.addEventListener('submit', submit);
    dialog.addEventListener('input', event => {
      const form = event.target.closest('form');
      if (event.target.name === 'originalDesignerName') event.target.setCustomValidity('');
      if (form?.dataset.aaAction === 'adjust-sets' && event.target.name === 'reason') {
        event.target.setCustomValidity(''); form.elements.confirmed.checked = false;
      }
      if (event.target.name !== 'finalSets' || !state?.detail) return;
      const input = event.target;
      const output = form?.querySelector('[data-aa-calculation]');
      if (output) output.textContent = input.value !== '' && input.validity.valid
        ? `本次计入绩效：${Number(input.value)} 套（按填写值计入）`
        : '填 8 就计 8；请填写最终绩效套数，不再乘倍率。';
      const consent = form?.querySelector('[name="confirmed"]');
      if (consent) consent.checked = false;
    });
    dialog.addEventListener('keydown', event => { if (event.key === 'Enter' && event.target.name === 'skuInput') { event.preventDefault(); if (!state.busy) addSkus(); } });
    dialog.addEventListener('click', async event => {
      const button = event.target.closest('button'); if (!button || !state) return;
      if (button.hasAttribute('data-aa-close')) { dialog.close(); return; }
      if (state.busy) return;
      if (button.hasAttribute('data-aa-new')) { if (!state.pending) newDraft(state.sourceSku); }
      else if (button.hasAttribute('data-aa-add-skus')) addSkus();
      else if (button.hasAttribute('data-aa-remove')) { collectDraft(); state.draft.skus = state.draft.skus.filter(sku => sku !== button.dataset.aaRemove); render(); }
      else if (button.hasAttribute('data-aa-list')) { if (tabbed) dialog.close(); else await loadList(); }
      else if (button.hasAttribute('data-aa-detail')) await loadDetail(button.dataset.aaDetail);
      else if (button.hasAttribute('data-aa-page')) { state.page += Number(button.dataset.aaPage); await loadList(); }
      else if (button.hasAttribute('data-aa-recover')) await recover();
      else if (button.hasAttribute('data-aa-retry')) await retryOriginal();
      else if (button.hasAttribute('data-aa-refresh')) { if (state.view === 'detail') await loadDetail(state.detail.id); else await loadList(); }
      else if (button.hasAttribute('data-aa-download')) await downloadImages(button);
      else if (button.hasAttribute('data-aa-image')) showImage(button.dataset.aaImage);
    });
  }
  async function open(sku, requestId = null, showExisting = false) {
    if (artworkScope && !artworkScope.allowed) return;
    mount();
    if (dialog.open) return;
    focusBefore = document.activeElement;
    state = { identity: identity(), context: null, view: 'list', items: [], total: 0, page: 1, sourceSku: sku || '', filters: { businessLine: '', status: '', search: sku || '' }, busy: true, error: '', message: '', pending: null };
    const ticket = ++epoch;
    dialog.innerHTML = '<header><h2 id="aa-title">追加作图需求</h2><button type="button" data-aa-close>关闭</button></header><div class="aa-body" role="status">正在读取权限与需求…</div>';
    dialog.showModal();
    try {
      state.context = await request('/context', {}, ticket);
      state.pending = readMarker(); state.busy = false;
      if (state.pending) { render(); await recover(); }
      else if (requestId) await loadDetail(requestId);
      else if (!showExisting && sku && state.context.canCreate && scope === 'operations') newDraft(sku);
      else await loadList();
    } catch (error) { if (!error.stale && active(ticket)) { state.error = error.message; state.busy = false; frame('<p>请关闭后重新打开。</p>'); } }
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-artwork-additional-open], [data-artwork-additional-create], [data-artwork-additional-sku]');
    if (button?.hasAttribute('data-artwork-additional-open') && board) { showBoard(); board.scrollIntoView({ block: 'start' }); board.focus({ preventScroll: true }); }
    else if (button?.hasAttribute('data-artwork-additional-sku')) open(button.dataset.artworkAdditionalSku, null, true);
    else if (button) open(button.dataset.artworkAdditionalCreate || '');
  });
  function checkIdentity() { if (state && state.identity !== identity() || board && boardState.identity !== identity()) invalidate(); }
  root.addEventListener('storage', checkIdentity);
  root.addEventListener('focus', checkIdentity);
  root.addEventListener('pagehide', () => invalidate());
  root.ArtworkAdditional = { open, syncScope, syncTabs, show: showBoard, close: closeBoard, active: () => boardActive, load: loadBoard, search: searchBoard };
  mountBoard();
  if (scope === 'operations') {
    const params = new URLSearchParams(root.location.search);
    const requestId = params.get('artworkAdditionalId');
    if (/^[1-9]\d*$/.test(requestId || '') && Number.isSafeInteger(Number(requestId))) {
      open('', Number(requestId));
    }
  }
})(window);
