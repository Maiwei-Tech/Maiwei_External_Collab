(function (root) {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[ch]);
  const variant = task => (task.groupType || task.taskType) === 'variant';
  const members = task => (task.members || task.familyMembers || [task])
    .filter((row, index, rows) => row.sku && rows.findIndex(other => other.sku === row.sku) === index);
  const key = task => String(task.taskId || (task.groupId ? `group:${task.groupId}` : task.sku));
  const currentValue = (value, allowZero = false) => value != null && String(value).trim() !== ''
    && Number.isFinite(Number(value)) && (allowZero ? Number(value) >= 0 : Number(value) > 0) ? String(value) : '';

  function initial(task) {
    return {
      sets: currentValue(task.sets ?? task.requiredSets ?? task.artworkRequiredSets),
      memberSets: Object.fromEntries(members(task).map(row => [row.sku,
        currentValue(task.memberSets?.[row.sku] ?? row.requiredSets ?? row.artworkRequiredSets, true)]))
    };
  }

  function count(value, label, allowZero = false) {
    if (String(value ?? '').trim() === '') throw new Error(`请填写 ${label} 的预估套数`);
    const result = Number(value);
    if (!Number.isFinite(result) || result < (allowZero ? 0 : 0.25) || result > 99 || !Number.isInteger(result * 4)) {
      throw new Error(`${label} 的套数须为 ${allowZero ? '0' : '0.25'}–99，支持 0.25 步长`);
    }
    return result;
  }

  function read(task, draft = initial(task)) {
    if (!variant(task)) return { sets: count(draft.sets, task.sku || '整组') };
    const memberSets = Object.fromEntries(members(task).map(row => [row.sku, count(draft.memberSets[row.sku], row.sku, true)]));
    const sets = Object.values(memberSets).reduce((sum, value) => sum + value, 0);
    if (sets < 0.25) throw new Error('整组预估套数合计至少为 0.25，不能全部填 0');
    if (sets > 99) throw new Error('整组预估套数合计不能超过 99');
    return { sets, memberSets };
  }

  function batch(task, estimate) {
    if (task.groupId) return [{ groupId: Number(task.groupId), ...estimate }];
    if (variant(task)) return Object.entries(estimate.memberSets).map(([sku, sets]) => ({ sku, sets }));
    return [{ sku: task.sku, sets: estimate.sets }];
  }

  function fields(task, draft = initial(task), editor = false) {
    const input = (label, value, sku = '') => `<label class="aw-set-field">${esc(label)}
      <input type="number" min="${sku ? '0' : '0.25'}" max="99" step="0.25" required placeholder="填写预估套数"
        aria-label="${esc(label)}" value="${esc(value)}" data-estimate-task="${esc(key(task))}"
        ${sku ? `data-estimate-member="${esc(sku)}"` : ''}
        ${editor ? '' : 'oninput="setAssignmentEstimate(this)"'}></label>`;
    return variant(task)
      ? members(task).map(row => input(`${row.sku} · 预估套数`, draft.memberSets[row.sku], row.sku)).join('')
        + '<p class="aw-report-note">同款尺寸共用图片的成员可填 0，不重复计套；整组合计至少 0.25 套。</p>'
      : input(task.groupId || members(task).length > 1 ? '整组预估套数' : '预估套数', draft.sets);
  }

  const groupTypes = { variant: '逐款变体', variant_shared: '变体共用套图', combo: '组合产品' };
  const groupTypeHelp = '变体：颜色不一致，无法共用一套图。\n变体共用套图：仅尺码不一致，可以共用一套图。\n组合产品：由几个子体组成的一个产品。';
  let dialog, detail, editorDraft, editorType, ticket = 0, busy = false;
  async function request(path, options) {
    const response = await root._apiFetch(path, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || data.error || `请求失败（${response.status}）`);
    return data;
  }

  function mount() {
    if (dialog) return;
    dialog = document.createElement('dialog');
    dialog.className = 'aw-report-dialog';
    dialog.setAttribute('aria-labelledby', 'awEstimateTitle');
    document.body.appendChild(dialog);
    dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    dialog.addEventListener('close', () => { ticket++; detail = null; editorDraft = null; });
    dialog.addEventListener('click', event => {
      if (event.target.closest('[data-estimate-close]') && !busy) dialog.close();
    });
    dialog.addEventListener('submit', event => { event.preventDefault(); if (!busy) save(); });
    dialog.addEventListener('change', event => {
      if (busy || !detail?.groupId || event.target.name !== 'groupType') return;
      captureDraft();
      editorType = event.target.value;
      dialog.querySelector('#awEstimateFields').innerHTML = fields({ ...detail, groupType: editorType }, editorDraft, true);
    });
  }

  function frame(body) {
    dialog.innerHTML = `<header><h2 id="awEstimateTitle">${detail?.groupId ? '修改关联类型 / 套数' : '修改作图套数'}</h2>
      <button type="button" data-estimate-close aria-label="关闭">×</button></header>${body}`;
  }

  function captureDraft() {
    for (const input of dialog.querySelector('form').querySelectorAll('[data-estimate-task]')) {
      if (input.dataset.estimateMember) editorDraft.memberSets[input.dataset.estimateMember] = input.value;
      else editorDraft.sets = input.value;
    }
  }

  async function open(sku, groupId = 0) {
    if (!root.canManageArtworkSets()) { root.showToast('只有美工主管可以修改套数'); return; }
    mount();
    if (busy) return;
    const version = ++ticket;
    detail = null;
    frame('<p class="aw-report-body">正在读取主管预估套数…</p>');
    if (!dialog.open) dialog.showModal();
    try {
      const data = await request('/artwork-estimate?' + (groupId ? `groupId=${encodeURIComponent(groupId)}` : `sku=${encodeURIComponent(sku)}`));
      if (ticket !== version || !dialog.open) return;
      const subject = data.subject || {};
      detail = { ...subject, ...data, members: (subject.skus || [subject.sku]).map(value => ({ sku: value })) };
      editorDraft = initial(detail);
      editorType = Object.hasOwn(groupTypes, detail.groupType) ? detail.groupType : '';
      const typeField = detail.groupId ? `<label><span>关联类型 <span class="artwork-group-help" tabindex="0" role="img"
        aria-label="关联类型说明：${esc(groupTypeHelp)}" title="${esc(groupTypeHelp)}">?</span></span><select name="groupType" required>
        ${editorType ? '' : '<option value="" selected disabled>当前关联类型未知，请选择正确类型</option>'}
        ${Object.entries(groupTypes).map(([value, label]) => `<option value="${value}"${editorType === value ? ' selected' : ''}>${label}</option>`).join('')}
        </select></label><p class="aw-report-note">逐款变体按成员分别计套；变体共用套图和组合产品按整组计套。切换后请核对套数，不会自动分摊或累加。</p>` : '';
      frame(`<div class="aw-report-body"><p><strong>${esc(subject.sku || (subject.skus || []).join(' / '))}</strong></p>
        <form id="awEstimateForm">${typeField}<div id="awEstimateFields">${fields(detail, editorDraft, true)}</div>
        <label>修改原因<textarea name="reason" maxlength="500" rows="3" required></textarea></label>
        <p class="aw-report-note">后续上传和绩效按主管维护的这一套数计算；保留原完成日期和主管确认状态，修改记录可追溯。</p>
        <p class="aw-report-error" id="awEstimateError" role="alert"></p></form></div>
        <footer><button type="button" data-estimate-close>取消</button>
        <button class="aw-report-primary" type="submit" form="awEstimateForm">${detail.groupId ? '保存类型与套数' : '保存套数'}</button></footer>`);
    } catch (error) {
      if (ticket === version) frame(`<p class="aw-report-body aw-report-error" role="alert">${esc(error.message)}</p>`);
    }
  }

  async function save() {
    if (!detail || !root.canManageArtworkSets()) return;
    const form = dialog.querySelector('form');
    if (!form?.reportValidity()) return;
    captureDraft();
    const error = dialog.querySelector('#awEstimateError');
    try {
      if (detail.groupId && !Object.hasOwn(groupTypes, editorType)) throw new Error('请选择有效的关联类型');
      const estimate = read({ ...detail, groupType: editorType }, editorDraft);
      const reason = form.querySelector('[name="reason"]').value.trim();
      if (!reason) throw new Error('请填写修改原因');
      if (!detail.token) throw new Error('套数版本缺失，请关闭后重新打开');
      busy = true;
      dialog.querySelectorAll('button,input,textarea,select').forEach(el => { el.disabled = true; });
      const subject = detail.groupId ? { groupId: detail.groupId } : { sku: detail.sku };
      const result = await request('/artwork-estimate', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...subject, ...(detail.groupId ? { groupType: editorType } : {}),
          ...estimate, expectedToken: detail.token, reason }) });
      busy = false;
      dialog.close();
      document.dispatchEvent(new CustomEvent('artwork-report-changed', { detail: { estimateSubject: subject } }));
      const message = subject.groupId ? '关联类型与作图套数已更新' : '作图套数已更新';
      root.showToast(result.notificationWarning ? `${message}；${result.notificationWarning}` : message);
    } catch (err) { error.textContent = err.message; }
    finally { busy = false; dialog.querySelectorAll('button,input,textarea,select').forEach(el => { el.disabled = false; }); }
  }

  const api = { initial, read, fields, batch, open };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ArtworkEstimate = api;
})(typeof globalThis !== 'undefined' ? globalThis : window);
