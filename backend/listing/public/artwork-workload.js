(function (root) {
  'use strict';
  const labels = { standard: '普通套图', aplus: '普通A+', premium_aplus: '高级A+' };
  // Explicit corrections mirror listing.constants; all other TJ SKUs retain their line.
  const puhuoSkuCorrections = new Set(['TJ26B20149', 'TJ26B20149-1', 'TJ26B20149-2', 'TJ26B20014', 'TJ26B20014-1', 'TJ26B20001-1']);
  function businessLineOf(sku) {
    const value = String(sku || '').trim().toUpperCase();
    return value.startsWith('PH') || puhuoSkuCorrections.has(value) ? 'puhuo' : 'jingpu';
  }
  const format = value => Number.isFinite(Number(value)) ? String(Math.round(Number(value) * 1000) / 1000) : '待核实';
  function type(workload) { return Object.hasOwn(labels, workload?.deliverableType) ? workload.deliverableType : 'standard'; }
  function options(selected = 'standard', keep = false) {
    return (keep ? '<option value="">不改作图类型</option>' : '') + Object.entries(labels)
      .map(([value, label]) => `<option value="${value}"${value === selected ? ' selected' : ''}>${label}</option>`).join('');
  }
  function preview(sku, deliverableType, actualSets, saved = null) {
    const businessLine = saved?.businessLine || businessLineOf(sku);
    const kind = Object.hasOwn(labels, deliverableType) ? deliverableType : type(saved);
    const factor = kind === 'standard' ? 1 : businessLine === 'puhuo'
      ? (kind === 'aplus' ? 8 : 10) : (kind === 'aplus' ? 1 : 1.5);
    return { version: 1, deliverableType: kind, businessLine, factor, actualSets, performanceSets: Number(actualSets) * factor };
  }
  function summary(actualSets, workload = null, performanceSets = null) {
    const factor = workload == null ? 1 : Number(workload.factor);
    const actual = Number(actualSets);
    const result = performanceSets == null ? actual * factor : Number(performanceSets);
    if (!Number.isFinite(factor) || factor <= 0 || !Number.isFinite(actual) || !Number.isFinite(result)) return '折算套数待核实';
    return `${labels[type(workload)]} · 实际 ${format(actual)} 套 × ${format(factor)} = 折算 ${format(result)} 套`;
  }
  const api = { labels, format, type, options, businessLineOf, preview, summary };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ArtworkWorkload = api;
})(typeof globalThis !== 'undefined' ? globalThis : window);
