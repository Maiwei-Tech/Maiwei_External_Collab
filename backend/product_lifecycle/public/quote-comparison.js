/* Read-only quotation matching. No inferred warehouse countries, FX or fee totals. */
(function (root) {
  'use strict';
  const codes = value => [...new Set(String(value || '').toUpperCase().match(/(?<![A-Z0-9])[A-Z]{3,4}\d{1,2}(?![A-Z0-9])/g) || [])];
  const number = value => value !== null && value !== undefined && String(value).trim() !== '' && Number.isFinite(Number(value)) ? Number(value) : null;
  const country = value => ({ '澳大利亚': '澳洲' }[value] || value || '');
  function transport(row) {
    const value = row.transport_override || row.priority_mode || '';
    return ({ air: '空运', sea: '海运', land: '卡航', rail: '铁路', '空派': '空运', '海派': '海运' })[value] || value;
  }
  function tiers(row) {
    return (row.display_tiers?.length ? row.display_tiers : row.tiers || []).filter(t => t && typeof t === 'object');
  }
  function metadata(row) {
    const source = row.import_row || {}, channel = String(row.channel || '');
    // Notes often contain an entire multi-channel source sheet. They must never
    // supply this row's warehouse, cargo or tax identity.
    const destination = String(source.destination || row.destination || channel);
    const cargoText = String(source.cargo || row.cargo || channel);
    const taxText = String(source.tax || row.tax || channel);
    const cargos = [[/普货|普通货/, '普通货'], [/带电|电池/, '带电货'], [/纺织|服装/, '纺织品']].filter(([pattern]) => pattern.test(cargoText));
    const cargo = cargos.length === 1 ? cargos[0][1] : '';
    const selfTax = /不包税|自税|递延|不含税|不含\s*VAT|\bDDU\b/i.test(taxText);
    const includedTax = /包税|含税|\bDDP\b/i.test(taxText.replace(/不包税|不含税/g, ''));
    const tax = selfTax && !includedTax ? '自税 / 递延' : includedTax && !selfTax ? '包税' : '';
    return { country: country(row.country), transport: transport(row), cargo, tax, destination, codes: codes(destination) };
  }
  function warehouseMatch(destination, code) {
    if (!code) return 'unknown';
    const lines = String(destination || '').replace(/不含税|不含\s*VAT|不包税/gi, '').split(/[;；\n。]/).filter(Boolean);
    const negative = '不接|不派送|不送|不收|不可|不支持|不含|不适用|排除|暂停|禁发|除';
    const exclusions = lines.filter(line => new RegExp(`${negative}|除外`).test(line));
    // A cargo restriction near a warehouse code is not a warehouse exclusion.
    const directlyExcluded = new RegExp(`(?:${negative})[:：\\s]*(?:[A-Z]{3,4}\\d{1,2}[\\s、,，/]+)*${code}(?![A-Z0-9])|(?<![A-Z0-9])${code}(?![A-Z0-9])[\\s仓库（）()]*(?:除外|不接|不派送|不送|不收|不支持|不适用|暂停|禁发)`, 'i');
    if (exclusions.some(line => directlyExcluded.test(line))) return 'excluded';
    if (exclusions.some(line => codes(line).includes(code))) return 'unknown';
    const included = lines.filter(line => !exclusions.includes(line));
    if (included.some(line => codes(line).includes(code))) return 'matched';
    // A list of specific warehouses does not imply the other warehouses work.
    if (codes(included.join(';')).length) return 'excluded';
    if (/全境|全国|全仓|所有.*仓|全部.*仓/i.test(destination || '') && !/偏远|部分|区域|另询|除|不含|不接|不送/.test(destination)) return 'matched';
    return 'unknown';
  }
  function band(tier) {
    const value = String(tier || '').trim().toLowerCase().replace(/[～~—–至]/g, '-').replace(/\s/g, '');
    let m = value.match(/^(\d+(?:\.\d+)?)(?:kg|公斤)?-(\d+(?:\.\d+)?)(?:kg|公斤)$/);
    if (m && Number(m[1]) <= Number(m[2])) return { min: Number(m[1]), max: Number(m[2]), open: false };
    m = value.match(/^(\d+(?:\.\d+)?)(?:kg|公斤)(?:\+|以上|起)$/);
    if (m) return { min: Number(m[1]), max: Infinity, open: true };
    m = value.match(/^(\d+(?:\.\d+)?)(?:kg|公斤)(?:以下|以内)$/);
    return m ? { min: 0, max: Number(m[1]), open: false } : null;
  }
  function price(row, weight) {
    if (!(weight > 0)) return { status: 'unknown', reason: '填写计费重后匹配价档' };
    if (row.quote_is_image) return { status: 'unknown', reason: '图片报价，需核实数值' };
    const values = tiers(row).map(tier => ({ tier, range: band(tier.tier), value: number(tier.price),
      unit: tier.unit || row.unit, currency: tier.currency || row.currency }));
    const kg = values.filter(t => t.unit === 'kg' && t.range && t.value > 0 && t.currency);
    const eligible = kg.filter(t => weight >= t.range.min && weight <= t.range.max);
    if (!eligible.length) return { status: values.length && kg.length === values.length ? 'excluded' : 'unknown', reason: kg.length === values.length && values.length ? '不在已提供的重量档内' : '价档、币种或计费单位待核实；非公斤价请查原表' };
    const floor = Math.max(...eligible.filter(t => t.range.open).map(t => t.range.min), -Infinity);
    const picked = eligible.filter(t => !t.range.open || t.range.min === floor);
    // Unknown tiers might override an otherwise matching price; don't pick the
    // cheapest number from a partially parsed tariff.
    if (values.length !== kg.length || picked.some(t => t.currency !== picked[0].currency || t.value !== picked[0].value)) {
      return { status: 'unknown', reason: '存在重叠或无法核实的价档，请查原表' };
    }
    const selected = picked[0];
    return { status: 'matched', tier: selected.tier, currency: selected.currency, rate: selected.value,
      amount: Math.round((weight * selected.value + Number.EPSILON) * 100) / 100 };
  }
  function feeTerms(row) {
    const supplied = row.import_row?.fees_note;
    const entries = typeof supplied === 'string' && supplied.trim() ? supplied.split('\n') :
      [...(Array.isArray(row.fee_notes) ? row.fee_notes : []), ...(Array.isArray(row.name_fee_notes) ? row.name_fee_notes : [])];
    // A short row-owned fee note can be shown verbatim. Whole-sheet source
    // excerpts stay in the original terms, never summarized as an applicable fee.
    if (!entries.length && typeof row.note === 'string' && row.note.length <= 180 &&
        /费|加收|另收|加价|免费/.test(row.note) && !/原表第|其他渠道|来源[:：]/.test(row.note)) entries.push(row.note);
    const values = [...new Set(entries.filter(value => typeof value === 'string').map(value => value.trim()).filter(Boolean))];
    return { preview: values.filter(value => value.length <= 180).slice(0, 2), count: values.length };
  }
  function match(row, meta, query) {
    const reasons = [], statuses = [];
    if (query.warehouse) {
      const result = warehouseMatch(meta.destination, query.warehouse);
      if (result === 'excluded') return null;
      statuses.push(result);
      if (result === 'unknown') reasons.push('目的仓库范围待核实');
      if (!query.country) { statuses.push('unknown'); reasons.push('请先选择国家'); }
    }
    for (const key of ['cargo', 'tax']) {
      if (!query[key]) continue;
      if (meta[key] && meta[key] !== query[key]) return null;
      if (!meta[key]) { statuses.push('unknown'); reasons.push(`${key === 'cargo' ? '货型' : '税制'}待核实`); }
    }
    const pricing = price(row, query.weight);
    if (query.weight > 0 && pricing.status === 'excluded') return null;
    if (query.weight > 0 && pricing.status === 'unknown') reasons.push(pricing.reason);
    if (row.suspended || row.active === false) { statuses.push('unknown'); reasons.push(row.suspended ? '渠道已停发' : '历史报价，仅供核对'); }
    return { row, meta, pricing, reasons, confirmed: !!query.warehouse && !statuses.includes('unknown') };
  }
  function compare(items, query) {
    const results = items.map(item => {
      const result = match(item.row, item.meta, query);
      return result ? { ...result, index: item.index } : null;
    }).filter(Boolean);
    const minimums = new Map(), counts = new Map();
    function group(item) {
      const m = item.meta;
      return item.confirmed && m.transport && m.cargo && m.tax && item.pricing.status === 'matched' ?
        JSON.stringify([m.country, m.transport, m.cargo, m.tax, item.pricing.currency]) : null;
    }
    results.forEach(item => {
      item.group = group(item);
      if (item.group) {
        minimums.set(item.group, Math.min(minimums.get(item.group) ?? Infinity, item.pricing.amount));
        counts.set(item.group, (counts.get(item.group) || 0) + 1);
      }
    });
    return results.map(item => ({ ...item, groupCount: counts.get(item.group) || 0,
      difference: counts.get(item.group) > 1 ? Math.round((item.pricing.amount - minimums.get(item.group)) * 100) / 100 : null }));
  }
  const api = { codes, number, country, transport, tiers, metadata, warehouseMatch, band, price, feeTerms, compare };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.QuoteComparison = api;
})(typeof window === 'undefined' ? globalThis : window);
