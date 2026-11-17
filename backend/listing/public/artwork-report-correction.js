(function () {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);
  const statusText = { pending: '待主管确认', rejected: '主管退回', approved: '已确认', completed: '已完成' };
  let dialog, current, busy = false, version = 0;

  function mount() {
    if (dialog) return;
    dialog = document.createElement('dialog');
    dialog.className = 'aw-report-dialog';
    dialog.setAttribute('aria-labelledby', 'awReportTitle');
    document.body.appendChild(dialog);
    dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    dialog.addEventListener('click', event => {
      if (event.target.closest('[data-report-close]') && !busy) dialog.close();
      const decision = event.target.closest('[data-report-decision]');
      if (decision && !busy) decide(Number(decision.dataset.reviewId), decision.dataset.reportDecision);
      const scope = event.target.closest('[data-report-scope]');
      if (scope && !busy) render(current, scope.dataset.reportScope === 'increment');
    });
    dialog.addEventListener('submit', event => {
      event.preventDefault();
      if (!busy && current?.canCorrect === true) submit();
    });
    dialog.addEventListener('input', event => {
      if (event.target.name !== 'sets' || !current) return;
      const preview = dialog.querySelector('[data-report-workload]');
      if (preview) preview.textContent = ArtworkWorkload.summary(event.target.value, correctionWorkload(current));
    });
  }

  async function request(path, options) {
    const response = await _apiFetch(path, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `请求失败（${response.status}）`);
    return data;
  }

  function frame(body) {
    dialog.innerHTML = `<header><h2 id="awReportTitle">作图交付记录</h2>
      <button type="button" data-report-close aria-label="关闭">×</button></header>${body}`;
  }

  function correctionWorkload(data) {
    const rows = data.rows || [];
    const row = data.formIncrement ? rows.find(item => item.id === data.increment.reviewId)
      : rows.reduce((last, item) => !last || item.id > last.id ? item : last, null);
    return row && Object.hasOwn(row, 'artworkWorkload') ? row.artworkWorkload : data.artworkWorkload || null;
  }

  function reviewImages(data) {
    const images = (Array.isArray(data.artworkImages) ? data.artworkImages : []).flatMap(value => {
      if (typeof value !== 'string' || !value.trim()) return [];
      try {
        const url = new URL(value, location.origin);
        return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? [url.href] : [];
      } catch (_) { return []; }
    });
    if (!images.length) return '<p class="aw-report-note">暂无可查看的已上传图片，请核对交付记录。</p>';
    return '<p><strong>当前作图图片</strong> · 点击查看原图</p><div class="aw-artwork-strip">' + images.map((url, i) =>
      `<a class="aw-art-thumb" href="${esc(url)}" target="_blank" rel="noopener noreferrer" aria-label="新标签页查看作图图片 ${i + 1} 原图"><img src="${esc(url)}" alt="作图图片 ${i + 1}" loading="lazy" referrerpolicy="no-referrer"></a>`).join('') + '</div>';
  }

  function render(data, single = false) {
    data.formIncrement = data.canCorrect === true && single && !!data.increment;
    const editable = data.canCorrect === true;
    const hasDecisions = data.rows.some(row => row.canDecide === true);
    const rows = data.rows.map(row => `<tr><td data-label="流水">#${row.id}</td>
      <td data-label="状态">${esc(statusText[row.status] || row.status)}</td>
      <td data-label="本次计套">${esc(row.accountingSets ?? row.claimedSets)} 套<div class="aw-report-note">${esc(ArtworkWorkload.summary(row.accountingSets ?? row.claimedSets, row.artworkWorkload, row.performanceSets))}</div></td>
      <td data-label="作图日期">${esc((row.accountingAt || '').slice(0, 10))}</td>
      <td data-label="审核记录">${row.status === 'completed' ? '上传成功，系统完成' : row.status === 'pending' ? '保存结果待核实' : `${esc(row.decidedByName || '审核人未记录')}${row.decidedAt ? `<br>${esc(row.decidedAt)}` : ''}`}${row.rejectReason ? `<br>${esc(row.rejectReason)}` : ''}
        ${editable && row.id === data.increment?.reviewId ? '<br><button type="button" data-report-scope="increment">修改本次数量</button>' : ''}</td>
      ${hasDecisions ? `<td data-label="操作">${row.canDecide === true ? `${row.canApprove === true ? `<button type="button" data-review-id="${row.id}" data-report-decision="approve">确认图片完成</button>` : ''}
      <button type="button" data-review-id="${row.id}" data-report-decision="reject">退回修改</button>` : ''}</td>` : ''}</tr>`).join('');
    frame(`<div class="aw-report-body"><p><strong>${esc(data.sku)}</strong> · ${esc(data.designer)}</p>
      <p class="aw-report-note">上传成功即完成，主管可按需检查或退回修改；套数仍由主管维护。</p>
      ${reviewImages(data)}
      <div class="aw-report-scroll"><table><thead><tr><th>流水</th><th>状态</th><th>实际套数 / 绩效折算</th><th>作图日期</th><th>审核记录</th>${hasDecisions ? '<th>操作</th>' : ''}</tr></thead>
      <tbody>${rows || '<tr><td colspan="6">暂无作图交付记录</td></tr>'}</tbody></table></div>
      ${data.blockedReason && !data.formIncrement ? `<p class="aw-report-error">${esc(data.blockedReason)}</p>` : ''}
      ${editable ? `<form id="awReportForm">
        ${data.formIncrement ? `<p>本次修改流水 #${data.increment.reviewId}；此前累计 ${data.increment.retainedSets} 套保持不变。</p>` : ''}
        <label>${data.formIncrement ? '本次重新报数（套）' : '本 SKU 修正后合计（套）'}<input name="sets" type="number" min="0" max="99" step="0.25" value="${data.formIncrement ? data.increment.sets : data.total}" required></label>
        <p class="aw-report-note">填写实际套数，服务端沿用原流水的作图类型与折算率。</p>
        <p class="aw-report-note" data-report-workload>${esc(ArtworkWorkload.summary(data.formIncrement ? data.increment.sets : data.total, correctionWorkload(data)))}</p>
        <label>纠错原因<textarea name="reason" maxlength="500" rows="3" required></textarea></label>
        <label class="aw-report-consent"><input type="checkbox" name="confirmed" required>
          ${data.formIncrement ? '仅修正本笔数量，保留历史记录并重新送审' : data.rows.length > 1 ? '确认上述各笔是同一次交付的报数错误或误重传，合并重新报数' : '确认修正上述报数并重新送审'}
        </label><p class="aw-report-note">原图、原作图日期保留；修正结果待美工主管确认。</p>
        <p class="aw-report-error" id="awReportError" role="alert"></p>
      </form>` : '<p class="aw-report-error" id="awReportError" role="alert"></p>'}</div>
      ${editable ? '<footer><button type="button" data-report-close>取消</button><button class="aw-report-primary" type="submit" form="awReportForm">修正并重新送审</button></footer>' : ''}`);
  }

  async function open(sku) {
    mount();
    if (busy) return;
    const ticket = ++version;
    current = null;
    frame('<p class="aw-report-body">正在读取作图交付记录…</p>');
    if (!dialog.open) dialog.showModal();
    try {
      const data = await request('/artwork-report-correction?sku=' + encodeURIComponent(sku));
      if (ticket !== version) return;
      current = data;
      render(data);
    } catch (error) {
      if (ticket === version) frame(`<p class="aw-report-body aw-report-error" role="alert">${esc(error.message)}</p>`);
    }
  }

  function setBusy(value) {
    busy = value;
    dialog.querySelectorAll('button, input, textarea').forEach(el => { el.disabled = value; });
  }

  async function perform(path, body) {
    const sku = current.sku;
    setBusy(true);
    try {
      const result = await request(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      setBusy(false);
      document.dispatchEvent(new CustomEvent('artwork-report-changed', { detail: { sku } }));
      await open(sku);
      const notice = document.createElement('p');
      notice.className = 'aw-report-note';
      notice.setAttribute('role', 'status');
      notice.textContent = result.notificationWarning || (result.reviewId ? `已重新送审，确认记录 #${result.reviewId}` : '处理结果已保存');
      dialog.querySelector('.aw-report-body')?.prepend(notice);
    } catch (error) {
      const alert = dialog.querySelector('#awReportError');
      if (alert) alert.textContent = error.message;
    } finally { setBusy(false); }
  }

  function submit() {
    const form = dialog.querySelector('form');
    if (!form.reportValidity()) return;
    const values = new FormData(form);
    const reason = String(values.get('reason')).trim();
    if (!reason) { dialog.querySelector('#awReportError').textContent = '请填写纠错原因'; return; }
    perform('/artwork-report-correction', { sku: current.sku, token: current.token,
      sets: Number(values.get('sets')), reason,
      ...(current.formIncrement ? { review_id: current.increment.reviewId } : {}) });
  }

  function decide(id, decision) {
    const row = current?.rows.find(item => item.id === id);
    if (row?.canDecide !== true || !['approve', 'reject'].includes(decision)
        || (decision === 'approve' && row.canApprove !== true)) return;
    let reason = '';
    if (decision === 'reject') {
      reason = window.prompt('退回修改理由（必填）：');
      if (!reason?.trim()) return;
    } else {
      if (!window.confirm(`确认流水 #${id} 的图片符合要求并完成？\n${ArtworkWorkload.summary(row?.accountingSets ?? row?.claimedSets, row?.artworkWorkload, row?.performanceSets)}`)) return;
    }
    perform(`/artwork-report-correction/${id}/decision`, { decision, reason });
  }

  window.openReportCorrection = open;
  document.addEventListener('DOMContentLoaded', () => {
    const sku = new URLSearchParams(location.search).get('reviewSku');
    if (sku) open(sku);
  });
})();
