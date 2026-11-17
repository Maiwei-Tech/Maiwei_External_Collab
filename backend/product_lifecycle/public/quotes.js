/* Quotation browsing only: neither filters nor original-file reads affect recommendations. */
(function () {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const comparison = window.QuoteComparison;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const text = (value, missing = '未提供') => value == null || String(value).trim() === '' ? missing : String(value);
  const state = { quotes: [], quoteMeta: [], details: new Map(), view: 'rules', files: [], filesReady: false, noticesReady: false, search: '', page: 1, pageSize: 30, quotesReady: false, quoteSeq: 0, fileSeq: 0, readerSeq: 0, noticeSeq: 0,
    file: null, sheets: [], sheet: '', sourceQuery: '', version: null, offset: 0, totalRows: 0, nextOffset: null, editId: null, writing: false, canManage: false };
  let disposed = false;
  let searchTimer;
  const objectUrls = new Set();
  const activeRequests = new Set();

  function releaseImages() { objectUrls.forEach(url => URL.revokeObjectURL(url)); objectUrls.clear(); }
  function clearProtectedData() {
    state.quoteSeq++; state.fileSeq++; state.readerSeq++; state.noticeSeq++;
    state.quotes = []; state.quoteMeta = []; state.details.clear(); state.files = []; state.filesReady = false; state.noticesReady = false; state.file = null; state.sheets = []; state.sourceRows = []; state.images = []; state.quotesReady = false;
    releaseImages();
    state.canManage = false; $('#openImport').hidden = true;
    $('#quoteResults').innerHTML = ''; $('#quotePagination').hidden = true; $('#files').innerHTML = ''; $('#sourceReader').innerHTML = '';
    $('#comparisonSummary').textContent = ''; $('#comparisonSummary').hidden = true; $('#pendingToggle').hidden = true; $('#warehouseOptions').innerHTML = ''; $('#fWarehouse').value = '';
    $('#quoteSummary').textContent = '当前数据不可用'; $('#meta').textContent = '需重新验证权限'; $('#notices').innerHTML = '';
    ['fCountry', 'fCarrier', 'fMode'].forEach(id => { $(`#${id}`).value = ''; });
    options('#fCountry', [], '全部国家'); options('#fCarrier', [], '全部物流商'); options('#fMode', [], '全部方式');
    ['refreshQuotes', 'refreshFiles', 'refreshNotices'].forEach(id => { $(`#${id}`).disabled = false; });
    document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close());
    status('#quoteState', '登录或权限已变化，请重新登录后刷新。', 'quotes', true);
    status('#fileState', '登录或权限已变化，请重新登录后刷新。', 'files', true);
    status('#noticeState', '登录或权限已变化，请重新登录后刷新。', 'notices', true);
  }
  async function request(path, init = {}, binary = false) {
    const controller = new AbortController(); activeRequests.add(controller);
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(`/api/product-lifecycle${path}`, { ...init, signal: controller.signal });
      if (response.status === 401 || response.status === 403) clearProtectedData();
      if (binary && response.ok) return await response.blob();
      let data;
      try { data = await response.json(); } catch { throw new Error(`服务未返回有效数据（HTTP ${response.status}），请重试`); }
      if (!response.ok) {
        const detail = data.detail?.message || data.detail || data.error;
        const error = new Error(typeof detail === 'string' ? detail : `请求失败（HTTP ${response.status}）`);
        error.status = response.status; throw error;
      }
      if (data.error) throw new Error(String(data.error));
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('读取超时，请重试；提交操作请先核对结果。');
      throw error;
    } finally { clearTimeout(timer); activeRequests.delete(controller); }
  }
  function status(selector, message, retry = '', error = false) {
    const el = $(selector); el.hidden = !message; el.dataset.error = String(error);
    el.innerHTML = `${esc(message)}${retry ? ` <button type="button" data-retry="${esc(retry)}">重试</button>` : ''}`;
  }
  function validPrice(value) {
    return (typeof value === 'number' || typeof value === 'string' && value.trim() !== '') && Number.isFinite(Number(value));
  }
  function tiers(row) { const values = row.display_tiers || row.tiers; return Array.isArray(values) ? values.filter(t => t && typeof t === 'object') : []; }
  function numeric(row) { return !row.quote_is_image && tiers(row).some(t => validPrice(t.price)); }
  function mode(row) { return text(comparison.transport(row), '未注明'); }
  function fact(label, value, wide = false) { return `<dl class="q-fact${wide ? ' wide' : ''}"><dt>${esc(label)}</dt><dd>${esc(text(value))}</dd></dl>`; }
  function readableBlocks(values) {
    const blocks = [];
    for (const value of values) {
      if (typeof value !== 'string' || !value.trim()) continue;
      // Collapse exact adjacent repeats only. The same wording under a later
      // channel/region heading may have a different scope and must stay there.
      let previous = '';
      let block = value.split(/\r?\n/).filter(line => {
        const key = line.trim(), duplicate = key && key === previous;
        previous = key; return !duplicate;
      }).join('\n').trim();
      if (!block || blocks.some(existing => `\n${existing}\n`.includes(`\n${block}\n`))) continue;
      // Published remarks may begin with the exact terms already shown above.
      for (const existing of blocks) if (block.startsWith(`${existing}\n`)) block = block.slice(existing.length + 1).trim();
      if (block) blocks.push(block);
    }
    return blocks;
  }
  function feeSections(row) {
    const feeText = readableBlocks([row.import_row?.fees_note, row.note, ...(Array.isArray(row.fee_notes) ? row.fee_notes : []), ...(Array.isArray(row.name_fee_notes) ? row.name_fee_notes : [])]);
    const labels = [['品名费 / 品名限制', /品名/], ['类目费', /类目|类别/], ['清关 / 报关费', /清关|报关/], ['操作 / 处理费', /操作费|处理费/],
      ['偏远 / 住宅费', /偏远|住宅/], ['超长 / 超重费', /超长|超重|超尺寸/], ['燃油费', /燃油/], ['税费', /税|VAT/], ['仓储 / 派送费', /仓储|派送|配送/]];
    const allText = [...feeText, row.import_row?.terms, row.remark].filter(Boolean).join('\n');
    return `<section class="q-full-terms"><h4>费用与计费条件</h4><p class="q-meta">保留原币种、计费单位、起收条件及减免规则；未注明不代表免费。</p>
      <div class="q-fee-tags">${labels.filter(([, pattern]) => pattern.test(allText)).map(([label]) => `<span class="q-status">${esc(label)}</span>`).join('')}</div>
      ${feeText.length ? feeText.map(value => `<p class="q-raw q-fee-block">${esc(value)}</p>`).join('') : '<p>未单独注明费用，请核对下方完整注意事项或向物流商询价。</p>'}
      <h4>收货要求、计泡规则与其他注意事项</h4>${readableBlocks([row.import_row?.terms, row.remark]).map(value => `<p class="q-raw q-fee-block">${esc(value)}</p>`).join('') || '<p>未注明。</p>'}
      ${row.import_row?.volumetric_divisor ? `<p class="q-raw">计泡规则：${esc(row.import_row.volumetric_divisor)}</p>` : ''}
      ${Array.isArray(row.source_supplements) && row.source_supplements.length ? `<h4>本原表其他收费与注意事项 · 适用渠道待核对</h4><p>以下是原表仅含收费条款的片段，未自动计入本渠道价格，请核对适用范围。</p>${row.source_supplements.map(item => `<p class="q-raw q-fee-block">${esc(readableBlocks([item.fees_note, item.terms]).join('\n'))}</p><p class="q-meta">来源：${esc((item.source_refs || []).join('、'))}</p>`).join('')}` : ''}</section>`;
  }
  async function ensureDetails(index) {
    const row = state.quotes[index], seq = state.quoteSeq;
    if (!row) throw new Error('报价已刷新，请重新展开');
    if (!row.detail_pending) return row;
    if (!state.details.has(index)) state.details.set(index, request(`/quotes/${encodeURIComponent(row.id)}/detail${row.version_id ? `?version_id=${encodeURIComponent(row.version_id)}` : ''}`)
      .then(data => {
        if (seq !== state.quoteSeq || disposed) throw new Error('报价已刷新，请重新展开');
        if (!data.quote || data.quote.id !== row.id || (row.version_id && data.quote.version_id !== row.version_id)) throw new Error('报价版本不一致，请刷新后重试');
        if (!row.version_id && row.updated_at && data.quote.updated_at !== row.updated_at) throw new Error('报价已更新，请刷新后重新展开');
        return data.quote;
      }).catch(error => { if (seq === state.quoteSeq) state.details.delete(index); throw error; }));
    return state.details.get(index);
  }
  async function expandQuote(index, button) {
    const container = $(`#quote-detail-${index}`), seq = state.quoteSeq;
    if (!container) return;
    container.hidden = !container.hidden;
    document.querySelectorAll(`[data-quote-details="${index}"],[data-fee-details="${index}"]`).forEach(toggle => toggle.setAttribute('aria-expanded', String(!container.hidden)));
    if (container.hidden) return;
    const slot = container.querySelector('td'); slot.textContent = '正在读取完整费用与注意事项…';
    try { const row = await ensureDetails(index); if (!disposed && seq === state.quoteSeq && slot.isConnected) { slot.innerHTML = quoteRow(row, index); container.closest('.q-table-scroll').scrollLeft = 0; } }
    catch (error) { if (!disposed && seq === state.quoteSeq && slot.isConnected) slot.innerHTML = `<p role="status">读取失败：${esc(error.message)} <button type="button" data-detail-retry="${index}">重试</button></p>`; }
  }
  function quoteRow(row, index) {
    const priceHtml = tiers(row).map(t => `<div><dt>${esc(text(t.tier, '档位未注明'))}</dt><dd><strong>${validPrice(t.price) ? esc(t.price) : '待核实'}</strong>${t.currency || row.currency ? ` ${esc(t.currency || row.currency)}` : ''}${t.unit || row.unit ? ` / ${esc(t.unit || row.unit)}` : ''}</dd></div>`).join('');
    const label = row.active === false ? '历史留存 · 已替换' : row.suspended ? '已停发' : row.quote_is_image ? '图片报价 · 待核实' : !numeric(row) ? '基价待核实' : row.is_manual ? '人工维护' : '';
    const source = row.source_file || '';
    const unknownUnit = tiers(row).some(t => validPrice(t.price) && (!(t.currency || row.currency) || !(t.unit || row.unit)));
    return `<article class="q-row" data-quote-index="${index}">
      <div class="q-row-main"><div class="q-identity"><h4>${esc(text(row.carrier, '物流商待核实'))}</h4><p>${esc(text(row.channel, '渠道待核实'))}</p><div class="q-meta">${esc(mode(row))}</div>${label ? `<span class="q-status" data-warning="${row.suspended || !numeric(row)}">${esc(label)}</span>` : ''}</div>
      <div>${row.quote_is_image ? '<p>报价在原始图片中，请查看资料核实。</p>' : priceHtml ? `<dl class="q-tiers">${priceHtml}</dl>${unknownUnit ? '<p class="q-meta">部分价档币种或计费单位未注明，请核对原表。</p>' : ''}` : `<p class="q-raw">${esc(text(row.quote_raw, '暂无可核实的数值报价'))}</p>`}</div>
      <div class="q-aging"><div><span class="q-meta">参考时效</span><p class="q-raw">${esc(text(row.aging_text, '待核实'))}</p></div><div><span class="q-meta">报价日期</span><p>${esc(text(row.quote_date, '未注明'))}</p></div></div></div>
      ${feeSections(row)}<details><summary>记录与出处</summary><div class="q-facts">
        ${fact('记录状态', row.active === false ? '历史留存，已被替换，不作为当前报价' : '现行报价记录')}${fact('特别说明', row.note)}${fact('补充备注', row.remark)}${fact('生效报价全文', row.quote_raw)}${fact('全部价档原文', tiers(row).map(t => t.raw || [t.price, t.tier].filter(v => v != null).join(' / ')).join('\n'))}
        ${fact('Excel 原报价', row.quote_excel ?? row.quote_raw)}${fact('人工覆盖报价', row.is_manual ? row.quote_override : '未使用人工覆盖')}${fact('来源文件', source)}${fact('优先方式 / 指定运输方式', [row.priority_mode, row.transport_override].filter(Boolean).join(' / '))}${fact('本条导入时间', row.imported_at)}${fact('本条更新时间', row.updated_at)}
      </div><div class="q-row-actions">${row.source_import_id ? `<button type="button" data-import-source="${esc(row.source_import_id)}" data-source-filename="${esc(source)}">下载此报价原表</button>` : source ? `<button type="button" data-source-name="${esc(source)}" data-source-carrier="${esc(row.carrier || '')}">查找此来源资料</button>` : ''}${row.id != null && state.canManage ? `<button type="button" data-edit-index="${index}">维护报价</button>` : '<span class="q-meta">仅供查看</span>'}</div></details>
    </article>`;
  }
  function selectedRows() {
    const country = $('#fCountry').value, carrier = $('#fCarrier').value, transport = $('#fMode').value, filter = $('#fStatus').value, query = $('#q').value.trim().toLocaleLowerCase();
    return state.quotes.map((row, index) => ({ row, index, meta: state.quoteMeta[index] })).filter(({ row, meta }) =>
      (!country || meta.country === country) && (!carrier || row.carrier === carrier) && (!transport || mode(row) === transport) &&
      (!filter || filter === 'numeric' && numeric(row) || filter === 'unresolved' && !numeric(row) || filter === 'suspended' && row.suspended || filter === 'manual' && row.is_manual) &&
      (!query || row.detail_pending && query === state.search.toLocaleLowerCase() || [row.country, row.carrier, row.channel, row.note, row.remark, row.quote_raw, row.quote_excel, row.source_file, row.aging_text, ...tiers(row).map(t => t.raw)].join('\n').toLocaleLowerCase().includes(query)));
  }
  function warehouses() {
    const country = $('#fCountry').value;
    const values = state.quoteMeta.filter(meta => !country || meta.country === country).flatMap(meta => meta.codes);
    $('#warehouseOptions').innerHTML = [...new Set(values)].sort().map(code => `<option value="${esc(code)}"></option>`).join('');
  }
  function comparisonQuery() {
    return { country: $('#fCountry').value, warehouse: $('#fWarehouse').value.trim().toUpperCase(), weight: comparison.number($('#fWeight').value), cargo: $('#fCargo').value, tax: $('#fTax').value };
  }
  const money = (amount, currency) => `${esc(currency)} ${Number(amount).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  function comparisonTable(items, query) {
    return `<div class="q-table-scroll" role="region" aria-label="渠道报价对比表" tabindex="0"><table class="q-compare-table"><thead><tr><th scope="col">物流商</th><th scope="col">具体渠道 / 目的仓</th><th scope="col">价格 / 重量档</th><th scope="col">加价 / 附加费原文</th><th scope="col">参考时效</th><th scope="col" class="q-number">本票运费基价</th><th scope="col">原文</th></tr></thead><tbody>${items.map(item => {
      const { row, meta, pricing, index } = item;
      const applicable = state.view === 'rules' ? row.active === false ? '历史留存 · 已替换' : row.suspended ? '已停发' : meta.destination === row.channel ? '' : meta.destination : item.confirmed ? `可到达 ${query.warehouse}` : item.reasons.join('；') || '目的仓适用范围待核实';
      const values = tiers(row), fees = comparison.feeTerms(row);
      return `<tr data-comparison-index="${index}"><td><strong>${esc(text(row.carrier))}</strong><div class="q-meta">${esc([meta.country, meta.transport, meta.cargo, meta.tax].filter(Boolean).join(' · '))}</div></td>
      <td><div class="q-channel">${esc(text(row.channel))}</div><div class="q-match" data-confirmed="${item.confirmed}">${esc(applicable)}</div></td>
      <td>${pricing.status === 'matched' ? `<strong>${money(pricing.rate, pricing.currency)} / kg</strong><div class="q-meta">${esc(pricing.tier.tier)}</div>` : values.map(t => `<div>${esc(t.price ?? '待核实')} ${esc(t.currency || row.currency || '币种待核实')}/${esc(t.unit || row.unit || '单位待核实')}<div class="q-meta">${esc(t.tier || '档位未注明')}</div></div>`).join('') || '基价待核实'}</td>
      <td>${fees.preview.map(value => `<p class="q-raw">${esc(value)}</p>`).join('') || '<p class="q-meta">品名、类目、清关及其他费用请展开核对</p>'}<button type="button" data-fee-details="${index}" aria-expanded="false" aria-controls="quote-detail-${index}">全部费用与注意事项</button></td>
      <td class="q-raw">${esc(text(row.aging_text, '待核实'))}<div class="q-meta">报价日期：${esc(text(row.quote_date, '未注明'))}</div></td>
      <td class="q-number">${pricing.status === 'matched' ? `<strong>${money(pricing.amount, pricing.currency)}</strong><div class="q-meta">不含附加费</div>` : esc(pricing.reason)}${item.difference == null ? '' : `<div class="q-meta">${item.difference === 0 ? '同组最低基价' : `较同组最低 +${money(item.difference, pricing.currency)}`}</div>`}</td>
      <td><button type="button" data-quote-details="${index}" aria-expanded="false" aria-controls="quote-detail-${index}">查看详情</button></td></tr><tr id="quote-detail-${index}" hidden><td colspan="7" data-quote-detail-slot="${index}"></td></tr>`;
    }).join('')}</tbody></table></div>`;
  }
  function renderQuotes() {
    if (!state.quotesReady) return;
    const query = comparisonQuery();
    const ready = query.country && query.warehouse && $('#fMode').value;
    $('#pendingToggle').hidden = state.view !== 'compare' || !ready;
    $('#comparisonSummary').hidden = state.view !== 'compare' || !ready;
    if (state.view === 'compare' && (query.warehouse && !/^[A-Z0-9]{3,10}$/.test(query.warehouse) || !$('#fWeight').checkValidity())) {
      $('#quoteResults').innerHTML = ''; $('#quotePagination').hidden = true; $('#comparisonSummary').hidden = true;
      $('#meta').textContent = '待完善查询条件';
      status('#quoteState', '仓库代码请填写 3–10 位英文字母或数字；计费重需为 0.01–1000000 kg，最多两位小数。'); return;
    }
    if (state.view === 'compare' && !ready) {
      $('#quoteResults').innerHTML = ''; $('#quotePagination').hidden = true;
      $('#meta').textContent = `${state.quotes.length} 条报价已载入`;
      status('#quoteState', '请选择国家、目的仓库代码和运输方式，系统将列出可到达的物流商、具体渠道、价格、加价及参考时效。计费重可留空。'); return;
    }
    const matched = comparison.compare(selectedRows(), state.view === 'compare' ? query : { ...query, warehouse: '', weight: null }).filter(item => state.view !== 'compare' || !item.row.suspended);
    const confirmed = matched.filter(item => item.confirmed), pending = matched.filter(item => !item.confirmed);
    const rows = state.view === 'compare' ? [...confirmed, ...($('#fPending').checked ? pending : [])] : matched;
    const pages = Math.max(1, Math.ceil(rows.length / state.pageSize)); state.page = Math.min(state.page, pages);
    const start = (state.page - 1) * state.pageSize, shown = rows.slice(start, start + state.pageSize), groups = new Map();
    shown.forEach(item => { const country = text(item.row.country, '国家待核实'); if (!groups.has(country)) groups.set(country, []); groups.get(country).push(item); });
    $('#quoteResults').innerHTML = state.view === 'compare' ? [true, false].map(known => {
      const items = shown.filter(item => item.confirmed === known);
      return items.length ? `<section class="q-country" data-reachable="${known}"><h3>${known ? `可到达 ${esc(query.warehouse)} 的物流报价` : '待核实报价 · 暂未确认可达'}<span>本页 ${items.length} 条</span></h3>${comparisonTable(items, query)}</section>` : '';
    }).join('') : [...groups].map(([country, items]) => `<section class="q-country"><h3>${esc(country)}<span>本页 ${items.length} 条</span></h3>${comparisonTable(items, { ...query, warehouse: '', weight: null })}</section>`).join('');
    $('#comparisonSummary').textContent = `${[query.country, query.warehouse, $('#fMode').value, query.cargo || '全部货型', query.tax || '全部税制', query.weight > 0 ? `${query.weight} kg` : '未填计费重'].join(' / ')} · 可达报价 ${confirmed.length} 条 · 适用范围待核实 ${pending.length} 条`;
    status('#quoteState', rows.length ? '' : state.view === 'compare' && pending.length ? '暂无已确认可达的报价，可勾选“查看适用范围待核实的报价”，核对原始范围。' : state.quotes.length ? '没有符合条件的报价，试试调整筛选。' : '当前没有报价记录。原始资料可在下方独立查看。');
    $('#meta').textContent = `${rows.length} / ${state.quotes.length} 条报价`;
    $('#quotePagination').hidden = !rows.length;
    $('#quotePagination').innerHTML = `<span>匹配 ${rows.length} 条 · 当前 ${start + 1}–${Math.min(start + state.pageSize, rows.length)} 条</span><div class="q-actions"><label>每页<select id="pageSize">${[30, 60, 100].map(n => `<option ${n === state.pageSize ? 'selected' : ''}>${n}</option>`).join('')}</select></label><button type="button" data-page="${state.page - 1}" ${state.page === 1 ? 'disabled' : ''}>上一页</button><span>${state.page} / ${pages} 页</span><button type="button" data-page="${state.page + 1}" ${state.page === pages ? 'disabled' : ''}>下一页</button></div>`;
  }
  function options(selector, values, allLabel) {
    const el = $(selector), selected = el.value;
    el.innerHTML = `<option value="">${allLabel}</option>` + [...new Set([...values, selected].filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN')).map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    el.value = [...el.options].some(option => option.value === selected) ? selected : '';
  }
  async function loadQuotes() {
    clearTimeout(searchTimer);
    const seq = ++state.quoteSeq; state.quotesReady = false;
    state.details.clear();
    state.canManage = false; $('#openImport').hidden = true;
    $('#quoteResults').innerHTML = ''; $('#quotePagination').hidden = true; $('#refreshQuotes').disabled = true;
    $('#comparisonSummary').hidden = true; $('#pendingToggle').hidden = true;
    status('#quoteState', '正在读取全部渠道报价…'); $('#quoteSummary').textContent = '正在读取…';
    try {
      const selectedWeek = $('#fWeek').value, params = new URLSearchParams({ summary: 'true' });
      state.search = $('#q').value.trim();
      if (selectedWeek) params.set('week_start', selectedWeek);
      if (state.search) params.set('search', state.search);
      const data = await request(`/quotes?${params}`); if (disposed || seq !== state.quoteSeq) return;
      if (!Array.isArray(data.quotes)) throw new Error('报价响应缺少清单，请重试');
      state.quotes = data.quotes.filter(row => row && typeof row === 'object').sort((a, b) => String(a.country ?? '').localeCompare(String(b.country ?? ''), 'zh-CN') || String(a.carrier ?? '').localeCompare(String(b.carrier ?? ''), 'zh-CN') || String(a.channel ?? '').localeCompare(String(b.channel ?? ''), 'zh-CN'));
      state.canManage = data.can_manage_quotes === true && !selectedWeek;
      $('#openImport').hidden = !state.canManage;
      if (Array.isArray(data.available_weeks)) {
        const weeks = [...data.available_weeks];
        if (selectedWeek && !weeks.some(week => week.start === selectedWeek)) weeks.push({ start: selectedWeek, end: data.week_end || '周日' });
        $('#fWeek').innerHTML = '<option value="">全部现行报价</option>' + weeks.map(week => `<option value="${esc(week.start)}">${esc(week.start)} 至 ${esc(week.end)}</option>`).join('');
        $('#fWeek').value = selectedWeek;
      }
      $('#periodBasis').textContent = `${selectedWeek ? `${data.week_start || selectedWeek} 至 ${data.week_end || '周日'} · ` : ''}${data.period_basis || '按报价日期归周，仅展示已留存记录。'} 未提供的费用不能按 0 计算。`;
      state.quoteMeta = state.quotes.map(comparison.metadata);
      options('#fCountry', state.quoteMeta.map(meta => meta.country), '全部国家'); options('#fCarrier', state.quotes.map(row => row.carrier), '全部物流商'); options('#fMode', state.quotes.map(mode), '全部方式'); warehouses();
      const carriers = new Set(state.quotes.map(row => row.carrier).filter(Boolean)).size, unresolved = state.quotes.filter(row => !numeric(row)).length;
      $('#quoteSummary').textContent = `${state.quotes.length} 条报价 · ${carriers} 家物流商 · ${unresolved} 条基价待核实${data.store === 'db' ? ' · 已入库' : ' · 文件数据'}`;
      state.quotesReady = true; renderQuotes();
    } catch (error) { if (!disposed && seq === state.quoteSeq) { status('#quoteState', `报价读取失败：${error.message}`, 'quotes', true); $('#quoteSummary').textContent = '读取失败，不能确认报价数量'; $('#meta').textContent = '报价待重试'; } }
    finally { if (!disposed && seq === state.quoteSeq) $('#refreshQuotes').disabled = false; }
  }
  async function loadNotices() {
    const seq = ++state.noticeSeq; $('#refreshNotices').disabled = true; $('#notices').innerHTML = '';
    status('#noticeState', '正在读取调价通知…');
    try {
      const data = await request('/published-quote-sources'); if (disposed || seq !== state.noticeSeq) return;
      if (!Array.isArray(data.notices)) throw new Error('调价通知响应无效');
      const groups = new Map();
      data.notices.forEach(notice => { const carrier = text(notice.carrier, '物流商待核实'); if (!groups.has(carrier)) groups.set(carrier, []); groups.get(carrier).push(notice); });
      $('#notices').innerHTML = [...groups].map(([carrier, notices]) => `<section class="q-country"><h3>${esc(carrier)}<span>${notices.length} 份通知</span></h3>${notices.map(notice => `<article class="q-notice"><h4>${esc(text(notice.name))}</h4><p class="q-meta q-raw">生效日期：${esc(text(notice.effective_date, '未注明'))} · 来源：${esc(text(notice.source))}</p><details><summary>查看完整调价内容</summary><div class="q-notice-rules">${notice.body ? `<div>${fact('完整通知原文', notice.body, true)}</div>` : ''}${(Array.isArray(notice.rules) ? notice.rules : []).map(rule => `<div>${fact('适用产品 / 渠道', rule.product)}${fact('调整内容', rule.change)}${fact('状态', rule.status)}${fact('条款原文', rule.text, true)}</div>`).join('') || '<p>暂无可读取的规则，请核对原始通知。</p>'}</div></details></article>`).join('')}</section>`).join('');
      state.noticesReady = true;
      status('#noticeState', data.notices.length ? `${data.notices.length} 份随报价发布的通知；仅展示原文，不自动加减渠道报价。` : '已发布报价未附单独的调价通知。渠道内的费用和注意事项请展开报价查看。');
    } catch (error) { if (!disposed && seq === state.noticeSeq) status('#noticeState', `调价通知读取失败：${error.message}`, 'notices', true); }
    finally { if (!disposed && seq === state.noticeSeq) $('#refreshNotices').disabled = false; }
  }
  function renderFiles() {
    const query = $('#fileSearch').value.trim().toLocaleLowerCase();
    const matches = state.files.filter(file => [file.name, file.carrier].join(' ').toLocaleLowerCase().includes(query));
    $('#files').innerHTML = matches.map(file => `<button type="button" class="q-file" data-file-id="${esc(file.id)}" aria-pressed="${state.file?.id === file.id}"><b>${esc(file.name)}</b><small>${esc(text(file.carrier))} · ${esc(text(file.modified, '日期未注明'))}${file.size_kb != null ? ` · ${esc(file.size_kb)} KB` : ''}</small></button>`).join('') || '<div class="q-state">没有匹配的文件。</div>';
  }
  async function loadFiles() {
    const seq = ++state.fileSeq; $('#refreshFiles').disabled = true; status('#fileState', '正在读取资料目录…');
    try {
      const data = await request('/published-quote-sources'); if (disposed || seq !== state.fileSeq) return;
      if (!Array.isArray(data.files)) throw new Error('资料目录响应无效');
      state.files = data.files.filter(file => file.id && file.name); state.filesReady = true; renderFiles();
      status('#fileState', state.files.length ? `共 ${state.files.length} 份已发布原件，已保存在数据库，可按需下载核对。价格、费用和注意事项直接在上方报价中查看。` : '暂无随发布保存的原件。上方已入库报价可正常查看；旧本地资料可按需查找。');
    } catch (error) { if (!disposed && seq === state.fileSeq) status('#fileState', `附件清单暂时不可用：${error.message} 上方报价独立读取。`, 'files', true); }
    finally { if (!disposed && seq === state.fileSeq) $('#refreshFiles').disabled = false; }
  }
  function readerHead() {
    return `<div class="q-reader-head"><h3>${esc(state.file.name)}</h3><div class="q-reader-controls">${state.sheets.length ? `<label>工作表<select id="sourceSheet">${state.sheets.map(sheet => `<option value="${esc(sheet.name)}" ${sheet.name === state.sheet ? 'selected' : ''}>${esc(sheet.name)}${sheet.hidden ? '（原表隐藏）' : ''}</option>`).join('')}</select></label>` : ''}<button type="button" data-download-file>下载完整原表</button></div>${state.sheets.length ? '<form id="sourceSearchForm" class="q-reader-search"><label>在此工作表查找<input id="sourceQuery" type="search" maxlength="200" placeholder="查找渠道、国家、费用或原文（最多200字）"></label><button type="submit">搜索原文</button><button type="button" data-source-clear>清空查找</button></form>' : ''}</div><div id="readerState" class="q-state" role="status"></div><div id="sourceContent"></div><div id="sourcePagination" class="q-pagination" hidden></div>`;
  }
  async function openFile(id) {
    const file = state.files.find(item => item.id === id); if (!file) return;
    const seq = ++state.readerSeq; releaseImages(); state.file = file; state.sheets = []; state.sheet = ''; state.sourceQuery = ''; state.version = null; state.offset = 0; renderFiles();
    if (file.source_import_id) {
      $('#sourceReader').innerHTML = readerHead() + `<div class="q-state">本原件已留存，发布报价 ${esc(file.quotes)} 条，生效日期 ${esc(file.effective_from || '未注明')}。无需打开原表即可在上方查看价格、全部费用与注意事项。</div>`;
      return;
    }
    $('#sourceReader').innerHTML = '<div class="q-state" role="status">正在读取工作表…</div>';
    try {
      const data = await request(`/quote-files/${encodeURIComponent(id)}/sheets`); if (disposed || seq !== state.readerSeq) return;
      if (!Array.isArray(data.sheets)) throw new Error('工作表目录响应无效');
      state.sheets = data.sheets; state.fileWarnings = Array.isArray(data.warnings) ? data.warnings : []; state.version = data.file?.version ?? file.version; state.sheet = data.sheets[0]?.name || '';
      if (!state.sheet) { $('#sourceReader').innerHTML = readerHead(); status('#readerState', '这份资料没有可读取的工作表，可下载原件核对。'); return; }
      $('#sourceReader').innerHTML = readerHead(); await loadSheet(0);
    } catch (error) { if (!disposed && seq === state.readerSeq) { $('#sourceReader').innerHTML = readerHead(); status('#readerState', `工作表读取失败：${error.message} 可下载原件核对。`, 'source', true); } }
  }
  const cellsPerBatch = 24;
  function sourceCell(cell) {
    const semanticLabel = cell.label && !/^[A-Z]+列$/.test(cell.label) && cell.label !== cell.ref;
    return `<dl class="q-source-cell"><dt>${semanticLabel ? `${esc(cell.label)} <span class="q-meta">${esc(cell.ref)}</span>` : esc(cell.ref)}${cell.mergedRange ? ` · 合并区域 ${esc(cell.mergedRange)}` : ''}${cell.hiddenColumn ? ' · 原表隐藏列' : ''}</dt><dd>${esc(text(cell.value, ''))}${cell.formula ? `<div class="q-meta">公式（仅展示）：${esc(cell.formula)}</div>${cell.cachedValue != null ? `<div class="q-meta">缓存结果：${esc(cell.cachedValue)}</div>` : ''}` : ''}</dd></dl>`;
  }
  function sourceRows(data) {
    state.sourceRows = data.rows;
    return data.rows.map((row, index) => {
      const cells = Array.isArray(row.cells) ? row.cells : [];
      return `<article class="q-source-row" data-source-row="${index}"><h4>第 ${esc(row.row)} 行${row.hidden ? ' · 原表隐藏行' : ''}${cells.length > cellsPerBatch ? ` · 共 ${cells.length} 项内容` : ''}</h4><div class="q-source-fields">${cells.slice(0, cellsPerBatch).map(sourceCell).join('')}</div>${cells.length > cellsPerBatch ? `<button type="button" data-more-cells="${index}" data-shown-cells="${cellsPerBatch}">继续显示后 ${Math.min(cellsPerBatch, cells.length - cellsPerBatch)} 项 · 还有 ${cells.length - cellsPerBatch} 项</button>` : ''}</article>`;
    }).join('');
  }
  function moreCells(index, button) {
    const cells = state.sourceRows?.[index]?.cells; if (!Array.isArray(cells)) return;
    const shown = Number(button.dataset.shownCells), end = Math.min(shown + cellsPerBatch, cells.length);
    button.parentElement.querySelector('.q-source-fields').insertAdjacentHTML('beforeend', cells.slice(shown, end).map(sourceCell).join(''));
    if (end >= cells.length) button.remove();
    else { button.dataset.shownCells = String(end); button.textContent = `继续显示后 ${Math.min(cellsPerBatch, cells.length - end)} 项 · 还有 ${cells.length - end} 项`; }
  }
  async function loadSheet(offset) {
    if (!state.file || !state.sheet) return;
    const seq = ++state.readerSeq, id = state.file.id, sheet = state.sheet; releaseImages(); state.offset = offset; state.sourceRows = []; state.images = [];
    $('#sourceContent').innerHTML = ''; $('#sourcePagination').hidden = true; status('#readerState', '正在读取原文…');
    try {
      const params = new URLSearchParams({ sheet, offset: String(offset), limit: '60' });
      if (state.sourceQuery) params.set('query', state.sourceQuery);
      const data = await request(`/quote-files/${encodeURIComponent(id)}/sheet?${params}`); if (disposed || seq !== state.readerSeq) return;
      if (state.version != null && data.version !== state.version) { state.version = null; status('#readerState', '原文件已更新，请刷新工作表后重新阅读，避免混用两个版本。', 'source', true); return; }
      if (!Array.isArray(data.rows) || !Number.isInteger(data.totalRows)) throw new Error('原文响应缺少完整分页信息');
      state.version = data.version; state.offset = offset; state.totalRows = data.totalRows; state.nextOffset = data.nextOffset;
      const sourceTotal = Number.isInteger(data.sourceTotalRows) ? data.sourceTotalRows : data.totalRows;
      const images = Array.isArray(data.images) ? [...new Map(data.images.map(img => [img.id, img])).values()] : [];
      const warnings = [...new Set([...(state.fileWarnings || []), ...(Array.isArray(data.warnings) ? data.warnings : [])])];
      const annotations = Array.isArray(data.annotations) ? data.annotations : [];
      const scopeLabel = state.sourceQuery ? `“${state.sourceQuery}”匹配 ${data.totalRows} 行 / 全部 ${sourceTotal} 行非空原文` : `${sourceTotal} 行非空原文`;
      status('#readerState', `${scopeLabel}${images.length ? ` · ${images.length} 张图片` : ''}；按原表位置展示，不删减单元格内容。${state.sourceQuery && !data.totalRows ? '\n没有匹配的原文，请调整关键词；图片和补充说明仍可查看。' : ''}${warnings.length ? `\n${warnings.join('\n')}` : ''}`);
      $('#sourceContent').innerHTML = sourceRows(data) + (annotations.length ? `<details class="q-source-row"><summary>原表补充说明 · ${annotations.length} 项</summary>${annotations.map(item => `<div class="q-source-row"><h4>${esc(text(item.ref, '原表'))} · ${esc(text(item.kind, '说明'))}</h4><p class="q-raw">${esc(text(item.text))}</p></div>`).join('')}</details>` : '') + (images.length ? `<details class="q-source-row"><summary>查看本工作表的 ${images.length} 张报价图片</summary><div>${images.map((img, index) => `<div class="q-source-row"><h4>${esc(img.ref || `图片 ${index + 1}`)}</h4>${img.supported && img.url ? `<button type="button" data-image-index="${index}">加载原图</button><div data-image-slot="${index}"></div>` : '<p>该图片格式暂不支持预览，请下载原表查看。</p>'}</div>`).join('')}</div></details>` : '') || '<div class="q-state">此工作表没有非空文字或图片。</div>';
      state.images = images;
      if (state.sourceQuery && !data.rows.length && !images.length && !annotations.length) $('#sourceContent').innerHTML = '<div class="q-state">本次查找没有匹配内容，清空查找可查看全部原文。</div>';
      $('#sourcePagination').hidden = data.totalRows === 0 && !state.sourceQuery;
      $('#sourcePagination').innerHTML = `<span>${state.sourceQuery ? `匹配 ${data.totalRows} 行 / ` : ''}全部 ${sourceTotal} 行 · 当前 ${data.rows.length ? offset + 1 : 0}–${offset + data.rows.length} 行</span><div class="q-actions"><button type="button" data-source-offset="${Math.max(0, offset - 60)}" ${offset === 0 ? 'disabled' : ''}>上一页原文</button><button type="button" data-source-offset="${data.nextOffset ?? ''}" ${data.nextOffset == null ? 'disabled' : ''}>下一页原文</button></div>`;
    } catch (error) { if (!disposed && seq === state.readerSeq) status('#readerState', `原文读取失败：${error.message}`, 'sheet', true); }
  }
  async function imagePreview(index, button) {
    const item = state.images?.[index], seq = state.readerSeq; if (!item) return;
    const prefix = `/api/product-lifecycle/quote-files/${encodeURIComponent(state.file.id)}/images/`;
    if (!String(item.url).startsWith(prefix)) return;
    button.disabled = true; button.textContent = '图片读取中…';
    try {
      const blob = await request(item.url.replace('/api/product-lifecycle', ''), {}, true);
      if (disposed || seq !== state.readerSeq || !button.isConnected) return;
      const url = URL.createObjectURL(blob); objectUrls.add(url);
      const image = document.createElement('img'); image.className = 'q-source-image'; image.src = url; image.alt = `${state.sheet} ${item.ref || '报价图片'}`;
      $(`[data-image-slot="${index}"]`).replaceChildren(image); button.hidden = true;
    } catch (error) { if (!disposed && seq === state.readerSeq && button.isConnected) { button.disabled = false; button.textContent = `读取失败，点击重试：${error.message}`; } }
  }
  async function downloadFile(button) {
    const file = state.file, seq = state.readerSeq; if (!file) return;
    button.disabled = true;
    try {
      const endpoint = file.source_import_id ? `/quote-imports/${encodeURIComponent(file.source_import_id)}/published-source` : `/quote-files/${encodeURIComponent(file.id)}/download`;
      const blob = await request(endpoint, {}, true); if (disposed || seq !== state.readerSeq) return;
      const url = URL.createObjectURL(blob), link = document.createElement('a'); link.href = url; link.download = file.name; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { if (!disposed && seq === state.readerSeq) status('#readerState', `下载失败：${error.message}`, '', true); }
    finally { if (button.isConnected) button.disabled = false; }
  }
  async function openEdit(index) {
    if (!state.canManage || state.writing || !state.quotesReady) return;
    const seq = state.quoteSeq;
    let row;
    try { row = await ensureDetails(index); }
    catch (error) { if (seq === state.quoteSeq) status('#quoteState', `编辑资料读取失败：${error.message}`, '', true); return; }
    if (seq !== state.quoteSeq || !state.canManage || row.id == null) return;
    state.editId = row.id; $('#editIdentity').textContent = [row.country, row.carrier, row.channel].filter(Boolean).join(' · ');
    $('#editValue').value = row.is_manual ? row.quote_override || '' : row.quote_excel || row.quote_raw || '';
    $('#saveQuote').disabled = false; status('#editMessage', ''); $('#quoteEditor').showModal();
  }
  async function saveQuote(event) {
    event.preventDefault(); if (!state.canManage || state.writing || !$('#editForm').reportValidity()) return;
    state.writing = true; $('#saveQuote').disabled = true; status('#editMessage', '正在保存…');
    try {
      await request(`/quotes/${encodeURIComponent(state.editId)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ quote: $('#editValue').value }) });
      status('#editMessage', '报价已保存。'); await loadQuotes();
    } catch (error) { status('#editMessage', error.status && error.status < 500 ? error.message : `保存结果未确认：${error.message} 请关闭后刷新报价核对，不要连续提交。`, '', true); if (error.status && error.status < 500) $('#saveQuote').disabled = false; }
    finally { state.writing = false; }
  }
  async function importQuotes(event) {
    event.preventDefault(); if (!state.canManage || state.writing || !$('#importForm').reportValidity()) return;
    const file = $('#up').files[0]; if (!file) return;
    state.writing = true; $('#submitImport').disabled = true; status('#importMessage', '正在导入完整汇总表…');
    const form = new FormData(); form.append('file', file);
    try {
      const result = await request('/quotes/import', { method: 'POST', body: form });
      status('#importMessage', `导入完成：新增 ${text(result.created, '待核实')} · 更新 ${text(result.updated, '待核实')} · 下架 ${text(result.deactivated, '待核实')} · 保留人工值 ${text(result.kept_override, '待核实')}${result.kept_versioned ? ` · ${result.kept_versioned} 条已版本化报价保持原状，请到“报价上传与发布”更新` : ''}`); await loadQuotes();
    } catch (error) { status('#importMessage', error.status && error.status < 500 ? error.message : `导入结果未确认：${error.message} 请关闭后刷新报价核对，不要重复导入。`, '', true); if (error.status && error.status < 500) $('#submitImport').disabled = false; }
    finally { state.writing = false; }
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('button'); if (!button || button.disabled) return;
    if (button.dataset.close) { if (!state.writing) $(`#${button.dataset.close}`).close(); return; }
    if (button.dataset.retry === 'quotes') loadQuotes();
    else if (button.dataset.retry === 'files') loadFiles();
    else if (button.dataset.retry === 'notices') loadNotices();
    else if (button.dataset.retry === 'source') openFile(state.file?.id);
    else if (button.dataset.retry === 'sheet') loadSheet(state.offset);
    else if (button.dataset.quoteView) {
      state.view = button.dataset.quoteView; state.page = 1;
      document.querySelectorAll('[data-quote-view]').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.quoteView === state.view)));
      renderQuotes();
    }
    else if (button.hasAttribute('data-quote-details')) {
      expandQuote(Number(button.dataset.quoteDetails), button);
    }
    else if (button.hasAttribute('data-fee-details')) expandQuote(Number(button.dataset.feeDetails), button);
    else if (button.hasAttribute('data-detail-retry')) { const index = Number(button.dataset.detailRetry), toggle = $(`[data-quote-details="${index}"]`); $(`#quote-detail-${index}`).hidden = true; expandQuote(index, toggle); }
    else if (button.dataset.page) { state.page = Number(button.dataset.page); renderQuotes(); $('#quoteTitle').scrollIntoView({ block: 'start' }); }
    else if (button.dataset.fileId) openFile(button.dataset.fileId);
    else if (button.hasAttribute('data-source-offset')) loadSheet(Number(button.dataset.sourceOffset));
    else if (button.hasAttribute('data-image-index')) imagePreview(Number(button.dataset.imageIndex), button);
    else if (button.hasAttribute('data-more-cells')) moreCells(Number(button.dataset.moreCells), button);
    else if (button.hasAttribute('data-source-clear')) { state.sourceQuery = ''; $('#sourceQuery').value = ''; loadSheet(0); }
    else if (button.hasAttribute('data-download-file')) downloadFile(button);
    else if (button.dataset.importSource) {
      const seq = state.quoteSeq;
      button.disabled = true;
      request(`/quote-imports/${encodeURIComponent(button.dataset.importSource)}/published-source`, {}, true)
        .then(blob => { if (disposed || seq !== state.quoteSeq) return; const url = URL.createObjectURL(blob), link = document.createElement('a'); link.href = url; link.download = button.dataset.sourceFilename || '报价原表.xlsx'; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); })
        .catch(error => { if (!disposed && seq === state.quoteSeq) status('#quoteState', `原表下载失败：${error.message}`, 'quotes', true); })
        .finally(() => { button.disabled = false; });
    }
    else if (button.hasAttribute('data-edit-index')) openEdit(Number(button.dataset.editIndex));
    else if (button.dataset.sourceName) {
      $('#sourceLibrary').open = true;
      const source = button.dataset.sourceName, carrier = button.dataset.sourceCarrier;
      const matched = state.files.find(file => file.name === source || file.name.includes(source) || source.includes(file.name));
      $('#fileSearch').value = matched ? matched.name : carrier || '';
      state.readerSeq++; releaseImages(); state.file = null; state.sheets = []; state.sourceRows = []; state.images = [];
      $('#sourceReader').innerHTML = '<div class="q-state">选择一份文件查看工作表与原文。</div>';
      renderFiles(); status('#fileState', matched ? '已查找对应来源文件，请核对版本。' : carrier ? '未找到同名原文件；按物流商查看资料，请核对版本。' : '未找到同名原文件，请在资料目录中核对。');
      $('#sourceLibrary').scrollIntoView({ block: 'start' });
    }
  });
  $('#loadLegacyFiles').addEventListener('click', async () => {
    const seq = ++state.fileSeq; status('#fileState', '正在查找旧本地资料…');
    try {
      const data = await request('/quote-files'); if (seq !== state.fileSeq || disposed) return;
      if (!Array.isArray(data.files)) throw new Error('资料清单无效');
      const readable = data.files.filter(file => file.id && file.name && !file.error);
      state.files = [...state.files.filter(file => file.source_import_id), ...readable]; renderFiles();
      status('#fileState', readable.length ? `另找到 ${readable.length} 份旧本地资料。请核对报价版本。` : '旧本地资料暂不可读；已入库报价与已发布附件可正常使用。');
    } catch { if (seq === state.fileSeq && !disposed) status('#fileState', '旧本地资料暂不可读；已入库报价与已发布附件可正常使用。'); }
  });
  document.querySelectorAll('.q-heading a[href^="#"]').forEach(link => link.addEventListener('click', () => { $(link.getAttribute('href')).open = true; }));
  document.addEventListener('change', event => {
    if (event.target.id === 'fWeek') { state.page = 1; loadQuotes(); }
    if (event.target.id === 'pageSize') { state.pageSize = Number(event.target.value); state.page = 1; renderQuotes(); }
    if (event.target.id === 'sourceSheet') { state.sheet = event.target.value; state.sourceQuery = ''; $('#sourceQuery').value = ''; state.offset = 0; loadSheet(0); }
  });
  document.addEventListener('submit', event => {
    if (event.target.id !== 'sourceSearchForm') return;
    event.preventDefault(); if (!event.target.reportValidity()) return;
    state.sourceQuery = $('#sourceQuery').value.trim(); loadSheet(0);
  });
  $('#quoteFilters').addEventListener('submit', event => event.preventDefault());
  document.addEventListener('toggle', event => {
    const detail = event.target;
    if (detail.id === 'sourceLibrary' && detail.open && !state.filesReady) { loadFiles(); return; }
    if (detail.id === 'noticeLibrary' && detail.open && !state.noticesReady) { loadNotices(); return; }
  }, true);
  ['fCountry', 'fCarrier', 'fMode', 'fStatus', 'fCargo', 'fTax', 'fPending'].forEach(id => $(`#${id}`).addEventListener('change', () => {
    if (id === 'fCountry') { $('#fWarehouse').value = ''; warehouses(); }
    state.page = 1; renderQuotes();
  }));
  ['fWarehouse', 'fWeight'].forEach(id => $(`#${id}`).addEventListener('input', () => { state.page = 1; renderQuotes(); }));
  $('#q').addEventListener('input', () => { state.page = 1; clearTimeout(searchTimer); searchTimer = setTimeout(loadQuotes, 350); });
  $('#resetFilters').addEventListener('click', () => { const week = $('#fWeek').value, searched = state.search || $('#q').value; $('#quoteFilters').reset(); $('#fWeek').value = week; $('#fPending').checked = false; warehouses(); state.page = 1; if (searched) loadQuotes(); else renderQuotes(); });
  $('#fileSearch').addEventListener('input', renderFiles);
  $('#refreshQuotes').addEventListener('click', loadQuotes); $('#refreshFiles').addEventListener('click', loadFiles);
  $('#refreshNotices').addEventListener('click', loadNotices);
  $('#editForm').addEventListener('submit', saveQuote); $('#importForm').addEventListener('submit', importQuotes);
  $('#openImport').addEventListener('click', () => { if (!state.canManage || state.writing) return; $('#importForm').reset(); status('#importMessage', ''); $('#submitImport').disabled = false; $('#quoteImport').showModal(); });
  document.querySelectorAll('dialog').forEach(dialog => dialog.addEventListener('cancel', event => { if (state.writing) event.preventDefault(); }));
  window.addEventListener('pagehide', () => { disposed = true; clearTimeout(searchTimer); activeRequests.forEach(controller => controller.abort()); releaseImages(); });
  loadQuotes();
})();
