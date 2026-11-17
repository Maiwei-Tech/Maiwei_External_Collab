(function (root) {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);
  let dialog, state = null, busy = false, version = 0;

  function mount() {
    if (dialog) return;
    dialog = document.createElement('dialog');
    dialog.className = 'artwork-unlink-dialog';
    dialog.setAttribute('aria-labelledby', 'artworkUnlinkTitle');
    document.body.appendChild(dialog);
    dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    dialog.addEventListener('close', () => finish(false));
    dialog.addEventListener('click', event => {
      if (event.target.closest('[data-unlink-close]') && !busy) dialog.close();
      if (event.target.closest('[data-unlink-refresh]') && !busy && state) loadPreview();
    });
    dialog.addEventListener('submit', event => { event.preventDefault(); submit(); });
    dialog.addEventListener('input', event => {
      if (state && event.target.name === 'reason') state.reason = event.target.value;
    });
  }

  function finish(result) {
    const previous = state;
    state = null;
    version++;
    if (previous) previous.resolve(result);
  }

  function frame(body, footer = '') {
    dialog.innerHTML = `<header><h2 id="artworkUnlinkTitle">取消作图关联</h2>
      <button type="button" data-unlink-close aria-label="关闭">×</button></header>
      <div class="artwork-unlink-body">${body}</div>${footer}`;
  }

  function setBusy(value) {
    busy = value;
    dialog.querySelectorAll('button, textarea, input').forEach(el => { el.disabled = value; });
    const submit = dialog.querySelector('[data-unlink-submit]');
    if (submit) submit.disabled = value || !state?.preview?.canUnlink;
  }

  async function loadPreview() {
    const current = state;
    const ticket = ++version;
    const reason = current.reason || '';
    frame('<p role="status">正在核对整组关联及作图记录…</p>');
    setBusy(true);
    try {
      const data = await current.request(`/artwork-groups/${current.id}/unlink-preview`);
      if (state !== current || ticket !== version) return;
      current.preview = data;
      const members = (data.members || []).map(member => `<tr>
        <td>${esc(member.sku)}<div class="artwork-unlink-note">${esc(member.productName || '')}</div></td>
        <td>${esc(member.designer || '未分配')}</td><td>${esc(member.requiredSets ?? '未确认')} 套</td>
        <td>${esc(member.completedSets ?? 0)} 套</td></tr>`).join('');
      frame(`<p>将取消关联 #${esc(data.groupId)}，共 ${esc((data.skus || []).length)} 个 SKU，恢复各自作图任务。</p>
        <p>各款已填写的作图需求、分配美工和状态保留，商品自身的组合关系不变。取消后可重新选择正确的商品关联。</p>
        <div class="artwork-unlink-scroll"><table><thead><tr><th>SKU / 品名</th><th>美工</th><th>需求</th><th>完成</th></tr></thead>
          <tbody>${members}</tbody></table></div>
        ${data.canUnlink ? `<form id="artworkUnlinkForm">
          <label>取消原因<textarea name="reason" maxlength="500" rows="3" required>${esc(reason)}</textarea></label>
          <label class="artwork-unlink-consent"><input type="checkbox" name="confirmed" required>确认取消上述整组关联，保留各款作图需求</label>
        </form>` : `<p class="artwork-unlink-error" role="alert">${esc(data.blockReason || '当前关联暂不能取消')}</p>`}
        <p class="artwork-unlink-error" data-unlink-error role="alert"></p>`,
      `<footer><button type="button" data-unlink-close>返回</button>
        <button type="button" data-unlink-refresh>重新核对</button>
        ${data.canUnlink ? '<button class="artwork-unlink-primary" type="submit" form="artworkUnlinkForm" data-unlink-submit>确认取消关联</button>' : ''}</footer>`);
    } catch (error) {
      if (state !== current || ticket !== version) return;
      current.preview = null;
      frame(`<p class="artwork-unlink-error" role="alert">${esc(error.message || '关联读取失败')}</p>`,
        '<footer><button type="button" data-unlink-close>返回</button><button type="button" data-unlink-refresh>重新核对</button></footer>');
    } finally { if (state === current && ticket === version) setBusy(false); }
  }

  async function submit() {
    if (busy || !state?.preview?.canUnlink) return;
    const form = dialog.querySelector('form');
    if (!form?.reportValidity()) return;
    const reason = form.querySelector('[name="reason"]').value.trim();
    const errorBox = dialog.querySelector('[data-unlink-error]');
    if (!reason) { errorBox.textContent = '请填写取消原因'; return; }
    const current = state;
    setBusy(true);
    errorBox.textContent = '';
    try {
      await current.request(`/artwork-groups/${current.id}/unlink`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedToken: current.preview.expectedToken, reason })
      });
      finish(true);
      dialog.close();
    } catch (error) {
      errorBox.textContent = error.message || '取消失败，请核对后重试';
      if (error.status === 409) {
        current.preview = null;
        form.querySelector('[name="confirmed"]').checked = false;
      }
    } finally { setBusy(false); }
  }

  function open(groupId, request) {
    mount();
    if (state || busy || !Number.isInteger(Number(groupId)) || Number(groupId) <= 0) return Promise.resolve(false);
    return new Promise(resolve => {
      state = { id: Number(groupId), request, resolve, preview: null, reason: '' };
      if (!dialog.open) dialog.showModal();
      loadPreview();
    });
  }

  root.ArtworkGroupUnlink = { open };
})(typeof globalThis !== 'undefined' ? globalThis : window);
