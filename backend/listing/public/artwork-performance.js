(function (root) {
  'use strict';
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
  const number = value => value == null ? '待核实' : value;

  function defaultLine(data, designer) {
    return (data?.designerBusinessLines?.[designer] || data?.defaultBusinessLine) === 'jingpu'
      ? 'jingpu' : 'puhuo';
  }

  function allowedLines(data, designer) {
    const identity = (data?.items || []).find(item => item.name === designer);
    if (!identity || !Array.isArray(data?.allowedBusinessLines)) return [];
    const allowed = ['jingpu', 'puhuo'].filter(line => data.allowedBusinessLines.includes(line));
    return identity.role === 'leader' ? allowed
      : allowed.filter(line => line === data.designerBusinessLines?.[designer]);
  }

  function query(month, businessLine) {
    return new URLSearchParams({ month, businessLine }).toString();
  }

  function assertLine(data, line) {
    if ((data?.businessLine || 'puhuo') !== line) {
      throw new Error('业务线响应不一致，请确认绩效接口已更新后重试');
    }
  }

  function renderJingpu(data, designer = '') {
    assertLine(data, 'jingpu');
    const items = (data.items || []).filter(row => !designer || row.designer === designer);
    if (!items.length) return '<div class="aw-quota-empty">本月暂无精铺产出记录</div>';
    return '<div class="aw-jp-note">精铺（非 PH）· 系统原始产出保留，主管可在下方补录或调整。待确认、驳回和调整净额分别列示；套数标准与结算规则待核实。</div>'
      + '<div class="aw-jp-table-wrap"><table class="aw-quota-table aw-jp-table"><thead><tr>'
      + ['美工', '系统已记录套数', '产出记录数', '套数未记录', '历史原表套数', '历史原表任务数', '历史套数待核', '待确认套数', '驳回未整改', '调整净额', '结算状态']
        .map(label => `<th>${label}</th>`).join('') + '</tr></thead><tbody>'
      + items.map(row => '<tr>' + [row.designer, number(row.recordedSets), number(row.recordedEntries),
        number(row.unknownSetEntries), number(row.historyRecordedSets), number(row.historySourceRows), number(row.historyUnknownSetRows), number(row.pendingSets), number(row.rejectedSets),
        number(row.adjustmentSets), '待核实'].map(value => `<td>${escape(value)}</td>`).join('') + '</tr>').join('')
      + '</tbody></table></div>';
  }

  function reverseDeltaText(value) {
    const text = String(value ?? '').trim();
    if (!/^-?\d+\.\d{2}$/.test(text) || Number(text) === 0) throw new Error('原流水套数格式不完整，请刷新流水');
    return text.startsWith('-') ? text.slice(1) : '-' + text;
  }

  function renderAdjustments(data, canManage = false) {
    const types = { special: '绩效调整', backfill: '产出补录', reversal: '冲销' };
    const parts = data.breakdown || {};
    const summary = ['special', 'backfill', 'reversal'].map(type => `${types[type]} ${number(parts[type]?.sets)} 套`).join(' · ');
    const rows = (data.items || []).map(item => {
      const id = Number(item.id);
      const status = item.type === 'reversal' ? `冲销原账 #${item.reversesId}`
        : item.reversed ? `已由 #${item.reversedById} 冲销` : '有效';
      const action = canManage && item.canReverse === true && Number.isSafeInteger(id) && id > 0
        ? `<button class="aw-quota-save" type="button" onclick="openPerfAdjustment(${id})">冲销</button>` : '';
      return '<tr>' + [item.id, item.designer, types[item.type] || item.type,
        item.deltaSetsText ?? number(item.deltaSets), item.reason, item.operator,
        String(item.createdAt || '').replace('T', ' '), status].map(value => `<td>${escape(value)}</td>`).join('')
        + `<td>${action}</td></tr>`;
    }).join('');
    return `<div class="aw-jp-note">${escape(summary)} · 调整净额 <strong>${escape(number(parts.net))}</strong> 套</div>`
      + (rows ? '<div class="aw-jp-table-wrap"><table class="aw-quota-table aw-jp-table"><thead><tr>'
        + ['流水', '美工', '类型', '变动套数', '原因', '操作人', '时间', '状态', '操作'].map(label => `<th>${label}</th>`).join('')
        + '</tr></thead><tbody>' + rows + '</tbody></table></div>' : '<div class="aw-quota-empty">本月暂无调整或补录流水</div>');
  }

  function imageUrl(value) {
    try {
      const url = new URL(value);
      return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : '';
    } catch (_) { return ''; }
  }

  function renderHistory(data) {
    const items = data.items || [];
    if (!items.length) return '<div class="aw-quota-empty">当前筛选下暂无历史图片归档</div>';
    return items.map(item => {
      const images = Array.isArray(item.images) ? item.images : [];
      const archiveMonth = item.archiveMonth && item.archiveMonth !== 'unknown'
        ? item.archiveMonth : '月份待核';
      const sku = item.mappingStatus === 'needs_review' ? `来源编号 ${item.sku}（SKU待核）` : item.sku;
      const kind = ({ artwork: '图片归档', aplus: 'A+', revision: '改图' })[item.kind] || item.kind || '类型待核';
      const evidence = (item.sheetEvidence || []).map(row => `<p>原表 ${escape(row.sheetName)} / 第 ${escape(row.row)} 行 · ${escape(row.completedDate || '日期待核')} · ${escape(row.sourceReportedSets ?? '待核')} 套</p>`).join('');
      const previews = images.map(img => {
        const url = imageUrl(img.url);
        return url ? `<a href="${escape(url)}" target="_blank" rel="noopener noreferrer"><img src="${escape(url)}" alt="${escape(img.fileName || item.sku)}" loading="lazy" referrerpolicy="no-referrer"><span>${escape(img.fileName || '原图')}</span></a>` : '';
      }).join('');
      return `<details class="aw-jp-archive"><summary><strong>${escape(sku)}</strong><span>${escape(item.designer)}</span><span>归档 ${escape(archiveMonth)}</span><span>${escape(kind)}</span><span>${images.length} 张</span><span>套数待核</span></summary><p>${escape(item.folder || '')}</p>${item.mappingReason ? `<p>${escape(item.mappingReason)}</p>` : ''}${evidence}<div class="aw-jp-images">${previews || '暂无可用的图床图片'}</div></details>`;
    }).join('');
  }

  const api = { defaultLine, allowedLines, query, assertLine, renderJingpu, renderHistory, reverseDeltaText, renderAdjustments };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ArtworkPerformance = api;
})(typeof globalThis !== 'undefined' ? globalThis : window);
