(function (root) {
  'use strict';

  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);
  const scopeKey = scope => JSON.stringify([scope.identity, scope.designer, scope.businessLine,
    scope.month, scope.search, scope.page]);
  function query(scope) {
    if (!scope.identity || !['puhuo', 'jingpu'].includes(scope.businessLine)
        || !/^\d{4}-(0[1-9]|1[0-2])$/.test(scope.month)) throw new Error('请选择身份、业务线和改图月份');
    return new URLSearchParams({ designer: scope.designer, businessLine: scope.businessLine,
      month: scope.month, search: scope.search || '', page: scope.page || 1, pageSize: 20 }).toString();
  }
  function quantity(value) {
    if (String(value ?? '').trim() === '') throw new Error('请填写本次改图的实际套数，未核定不能留作 0');
    const sets = Number(value);
    if (!Number.isFinite(sets) || sets < 0 || sets > 99 || !Number.isInteger(sets * 4)) {
      throw new Error('实际套数须为 0–99，支持 0.25 步长');
    }
    return sets;
  }
  function canEdit(item, canManage) {
    return canManage === true && item.canSetQuantity === true
      && (item.source === 'legacy' || (item.source === 'delivery' && ['approved', 'completed'].includes(item.reviewStatus)));
  }
  const numberText = value => value == null ? '待核定' : String(Number(value));
  const dateText = value => value ? String(value).replace('T', ' ').replace(/\.\d+$/, '') : '未记录';
  function imageUrl(value) {
    const url = typeof value === 'string' ? value.trim() : '';
    return /^(https?:\/\/|\/(?!\/))/i.test(url) && !/[\s<>"'\\]/.test(url) ? url : '';
  }
  function rowsHtml(items, canManage, esc = escapeHtml, helpers = {}) {
    if (!items.length) return '<div class="aw-revised-empty">本月没有符合条件的已改图记录</div>';
    const image = (url, label) => {
      const source = imageUrl(url);
      const src = source && imageUrl(helpers.displayUrl ? helpers.displayUrl(source) : source);
      return src ? `<img src="${esc(root.localProductImage?.(src, true) || src)}" alt="${esc(label)}" loading="lazy" decoding="async">` : '';
    };
    return items.map(item => {
      const legacy = item.source === 'legacy';
      const editable = canEdit(item, canManage);
      const legacyPending = legacy && item.canSetQuantity === true && item.sets == null;
      const review = ({ pending: '待主管确认图片', rejected: '图片已退回', approved: '图片已确认', completed: '图片已完成' })[item.reviewStatus] || '图片确认待核实';
      const members = Array.isArray(item.memberSkus) ? item.memberSkus.filter(sku => sku !== item.sku) : [];
      const photos = item.imageEvidence === 'snapshot' && Array.isArray(item.revisionImages)
        ? item.revisionImages.filter(url => imageUrl(url)) : [];
      const currentPhotos = !photos.length && Array.isArray(item.currentArtworkImages)
        ? item.currentArtworkImages.filter(url => imageUrl(url)) : [];
      const gallery = (urls, label) => `<div class="aw-artwork-strip">${urls.map((url, index) => `<button type="button" class="aw-art-thumb" data-revised-image aria-label="查看 ${esc(item.sku)} ${esc(label)} ${index + 1}">${image(url, `${item.sku} ${label} ${index + 1}`)}</button>`).join('')}</div>`;
      const cover = image(item.mainImage, `${item.sku} 商品主图`);
      const count = item.revisionImageCount == null ? photos.length || null : item.revisionImageCount;
      const confirmation = legacy ? (legacyPending ? '历史未计绩效，待主管补核' : item.sets != null
        ? '历史补核已计绩效' : '历史只读，不重复计绩效')
        : `${review} · ${item.sets == null ? '数量待核定' : '数量已核定'}`;
      return `<article class="aw-card aw-revised-card" data-revised-row="${esc(item.id)}">
        <div class="aw-card-img">${cover ? `<button type="button" class="aw-revised-cover" data-revised-image aria-label="查看 ${esc(item.sku)} 商品主图">${cover}</button>` : '<div class="aw-card-empty">暂无商品主图</div>'}</div>
        <div class="aw-card-body">
          <div class="aw-card-sku">${esc(item.sku)}</div>
          <div class="aw-card-meta">
            <span class="aw-card-meta-pill designer">${esc(item.designer || '美工未记录')}</span>
            <span class="aw-card-meta-pill">已改图</span>
            ${item.developer ? `<span class="aw-card-meta-pill">开发人 ${esc(item.developer)}</span>` : ''}
          </div>
          <div class="aw-card-name">${esc(item.productName || '品名未记录')}</div>
          ${members.length ? `<div class="aw-revised-muted">关联 SKU：${members.map(esc).join(' / ')}</div>` : ''}
          <dl class="aw-revised-facts">
            <div><dt>实际改图</dt><dd>${esc(dateText(item.uploadedAt))}</dd></div>
            <div><dt>首次出图</dt><dd>${esc(dateText(item.firstCompletedAt))}</dd></div>
            <div><dt>本次实际套数</dt><dd>${legacy && !legacyPending && item.sets == null ? '历史记录' : `${esc(numberText(item.sets))}${item.sets == null ? '' : ' 套'}`}</dd></div>
            <div><dt>新增折算绩效</dt><dd>${legacy && !legacyPending && item.sets == null ? `沿用原台账${item.legacyCreditedSets == null ? '' : `：${esc(numberText(item.legacyCreditedSets))} 套`}` : `${esc(numberText(item.performanceSets))}${item.performanceSets == null ? '' : ' 套'}`}</dd></div>
          </dl>
          ${item.note ? `<div class="aw-revised-note-box"><strong>改图说明</strong><div>${esc(item.note)}</div></div>` : ''}
          ${item.productBrief && helpers.brief ? helpers.brief(item.productBrief) : ''}
        </div>
        <div class="aw-card-artwork">
          <div class="aw-artwork-panel">
            <div class="aw-artwork-head"><span class="aw-artwork-title">本次改图</span><span class="aw-artwork-count">${count == null ? '张数未记录' : `${esc(count)} 张`}</span></div>
            ${photos.length ? gallery(photos, '本次改图')
              : '<div class="aw-art-empty">此记录未保存本次图片快照</div>'}
            ${currentPhotos.length ? `<details class="aw-revised-current" open><summary>当前完成图 · 仅供对照（${currentPhotos.length} 张）</summary><p class="aw-revised-muted">以下为商品当前图片，不代表这次改图时的图片。</p>${gallery(currentPhotos, '当前完成图')}</details>` : ''}
          </div>
          <div class="aw-revised-decision"><div>${esc(confirmation)}</div>
          ${item.quantityBlockReason ? `<div class="aw-revised-muted">${esc(item.quantityBlockReason)}</div>` : ''}
          <div class="aw-revised-actions">
          ${!legacy && item.reviewId ? `<button type="button" data-revised-review="${esc(item.id)}">${canManage && item.reviewStatus === 'completed' ? '查看交付 / 退回' : '查看交付记录'}</button>` : ''}
          ${editable ? `<details class="aw-revised-editor"><summary>${item.sets == null ? '核定套数' : '调整核定'}</summary><form data-revised-form="${esc(item.id)}"><label>本次实际套数<input name="sets" type="number" min="0" max="99" step="0.25" required value="${item.sets == null ? '' : esc(item.sets)}" placeholder="待核定"></label>
            <label>核定备注<input name="note" maxlength="500" value="${esc(item.quantityNote || '')}" ${legacy ? 'required placeholder="填写历史补核依据"' : 'placeholder="选填"'}></label>
            <button type="submit">${item.sets == null ? '确认核定' : '更新核定'}</button><p class="aw-revised-error" role="alert" data-revised-error></p></form></details>` : ''}
          </div></div>
        </div>
      </article>`;
    }).join('');
  }

  // Request ownership also checks the live page scope, including identity and business line.
  function createController({ getScope, request, render, saved = () => {} }) {
    let active = false, ticket = 0, aborter = null, data = null, dataScope = '', loading = false;
    const saving = new Set();
    function invalidate() {
      ticket++;
      if (aborter) aborter.abort();
      aborter = null;
      data = null;
      dataScope = '';
      loading = false;
    }
    async function response(path, options) {
      const res = await request(path, options);
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        const message = body.detail || body.error || `请求失败（${res.status}）`;
        throw new Error(res.status === 409 ? `${message}。请刷新记录后重新核定` : message);
      }
      return body;
    }
    async function load() {
      if (!active) return;
      invalidate();
      const current = ticket, scope = { ...getScope() };
      const isCurrent = () => active && ticket === current && scopeKey(getScope()) === scopeKey(scope);
      const controller = new AbortController();
      aborter = controller;
      loading = true;
      render({ loading: true });
      const timeout = setTimeout(() => controller.abort(), 60000);
      try {
        const body = await response('/artwork-revised?' + query(scope), { signal: controller.signal });
        if (!isCurrent()) return;
        if (body.businessLine !== scope.businessLine || body.month !== scope.month) throw new Error('改图记录范围不一致，请刷新重试');
        data = body;
        render({ data });
        dataScope = scopeKey(getScope());
      } catch (error) {
        if (isCurrent()) render({ error: error.name === 'AbortError' ? '改图记录加载超时，请重试' : error.message });
      } finally {
        clearTimeout(timeout);
        if (ticket === current) { loading = false; aborter = null; }
      }
    }
    async function save(id, value, note = '') {
      const rowKey = String(id);
      if (saving.has(rowKey)) return false;
      if (!active || loading || !data || dataScope !== scopeKey(getScope())) throw new Error('查看范围已变化，请刷新记录后核定');
      const item = (data.items || []).find(row => String(row.id) === rowKey);
      if (!item || !canEdit(item, data.canManage)) throw new Error('仅主管可核定已确认图片或有明确补核依据的改图记录');
      if (item.version == null) throw new Error('记录版本缺失，请刷新后重试');
      if (item.source === 'legacy' && !String(note).trim()) throw new Error('请填写历史改图补核依据');
      const sets = quantity(value), scope = { ...getScope() }, current = ticket;
      saving.add(rowKey);
      try {
        const result = await response(`/artwork-revised/${encodeURIComponent(id)}/quantity`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sets, expectedVersion: item.version, note: String(note).trim() })
        });
        if (!active || ticket !== current || scopeKey(getScope()) !== scopeKey(scope)) return false;
        if (result.item?.businessLine !== scope.businessLine) throw new Error('核定回执范围不一致，请刷新核对结果');
        saved();
        await load();
        return true;
      } finally { saving.delete(rowKey); }
    }
    return { active: () => active, data: () => active && dataScope === scopeKey(getScope()) ? data : null, load, save,
      open() { active = true; return load(); },
      close() { active = false; invalidate(); } };
  }

  const api = { query, quantity, canEdit, rowsHtml, imageUrl, createController };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; return; }
  root.ArtworkRevised = api;
  let month = root.monthKey(), page = 1, previousSearchPlaceholder = null;
  const section = document.getElementById('awRevised');
  const monthInput = document.getElementById('awRevisedMonth');
  monthInput.value = month;
  const feed = createController({
    getScope: () => ({ ...root.artworkRevisedScope(), month, page }),
    request: (url, init) => root._apiFetch(url, init),
    saved: () => {
      root.showToast('已核定，绩效计入实际改图月份');
      document.dispatchEvent(new CustomEvent('artwork-revised-changed'));
    },
    render({ data, loading, error }) {
      const summary = document.getElementById('awRevisedSummary');
      const body = document.getElementById('awRevisedBody');
      document.getElementById('awRevisedError').textContent = error || '';
      section.setAttribute('aria-busy', String(!!loading));
      if (!data) {
        summary.textContent = loading ? '正在读取改图记录…' : '本次未能读取统计';
        body.innerHTML = '';
        document.getElementById('awRevisedPageInfo').textContent = '';
      } else {
        const stats = data.summary || {}, esc = root.esc;
        summary.innerHTML = [['改图 SKU', stats.skuCount], ['改图次数', stats.revisionCount],
          ['已核定实际套数', stats.confirmedSets], ['新增折算绩效', stats.performanceSets], ['数量待核定', stats.pendingCount]]
          .map(([label, value]) => `<span>${esc(label)} <strong>${value == null ? '待核实' : esc(value)}</strong></span>`).join('');
        body.innerHTML = rowsHtml(data.items || [], data.canManage, esc, {
          displayUrl: root.displayUrl, brief: root.renderBriefExpandable
        });
        page = Number(data.page) || page;
        document.getElementById('awRevisedPageInfo').textContent = `共 ${data.total ?? 0} 次 · 第 ${page} / ${data.totalPages || 1} 页`;
      }
      document.getElementById('awRevisedPrev').disabled = !data || page <= 1;
      document.getElementById('awRevisedNext').disabled = !data || page >= Number(data.totalPages || 1);
    }
  });
  function sync() {
    const active = feed.active();
    const search = document.getElementById('awSearch');
    if (active) {
      if (previousSearchPlaceholder === null) previousSearchPlaceholder = search.placeholder;
      search.placeholder = '搜索改图 SKU / 品名';
    } else if (previousSearchPlaceholder !== null) {
      search.placeholder = previousSearchPlaceholder;
      previousSearchPlaceholder = null;
    }
    document.body.classList.toggle('aw-revised-active', active);
    section.hidden = !active;
    const pill = document.querySelector('[data-aw-revised-tab]');
    if (pill) {
      pill.classList.toggle('active', active);
      pill.setAttribute('aria-pressed', String(active));
    }
    if (active) {
      document.querySelectorAll('#awFilterPills .aw-pill:not([data-aw-revised-tab])')
        .forEach(el => el.classList.remove('active'));
    }
  }
  api.active = feed.active;
  api.load = feed.load;
  api.open = () => {
    if (!root.artworkRevisedScope().identity) return;
    root.beginArtworkRevisedView();
    page = 1;
    const promise = feed.open();
    sync();
    return promise;
  };
  api.close = () => { feed.close(); sync(); };
  api.search = () => { page = 1; return feed.load(); };
  document.getElementById('awRevisedBack').addEventListener('click', () => {
    api.close(); root.loadCurrentView();
  });
  monthInput.addEventListener('change', () => {
    month = monthInput.value || root.monthKey();
    monthInput.value = month;
    page = 1;
    feed.load();
  });
  document.getElementById('awRevisedRefresh').addEventListener('click', feed.load);
  for (const [id, delta] of [['awRevisedPrev', -1], ['awRevisedNext', 1]]) {
    document.getElementById(id).addEventListener('click', () => { page += delta; feed.load(); });
  }
  section.addEventListener('click', event => {
    const button = event.target.closest('[data-revised-review]');
    if (!button || !feed.active()) return;
    const item = (feed.data()?.items || []).find(row => String(row.id) === button.dataset.revisedReview);
    if (item?.reviewId) root.openReportCorrection(item.sku);
  });
  section.addEventListener('keydown', event => {
    const button = event.target.closest('[data-revised-image]');
    if (button && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      button.click();
    }
  });
  section.addEventListener('error', event => {
    const img = event.target;
    if (img.tagName !== 'IMG') return;
    const button = img.closest('[data-revised-image]');
    if (button) { button.textContent = '图片加载失败'; button.disabled = true; }
  }, true);
  section.addEventListener('submit', async event => {
    const form = event.target.closest('[data-revised-form]');
    if (!form) return;
    event.preventDefault();
    if (form.dataset.busy === 'true' || !form.reportValidity()) return;
    form.dataset.busy = 'true';
    const button = form.querySelector('button'), error = form.querySelector('[data-revised-error]');
    button.disabled = true;
    error.textContent = '';
    try {
      await feed.save(form.dataset.revisedForm, form.elements.sets.value, form.elements.note.value);
    } catch (failure) { if (form.isConnected) error.textContent = failure.message; }
    finally { form.dataset.busy = 'false'; button.disabled = false; }
  });
})(typeof window === 'undefined' ? globalThis : window);
