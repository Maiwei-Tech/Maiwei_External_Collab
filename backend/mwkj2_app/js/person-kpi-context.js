(function (root) {
    const numeric = value => (typeof value === 'number' || typeof value === 'string' && value.trim() !== '') &&
        Number.isFinite(Number(value)) && Number(value) >= 0 ? Number(value) : null;
    const number = (value, digits = 0) => value == null ? '—' : value.toLocaleString('zh-CN', {maximumFractionDigits: digits});
    function salesValues(data) {
        const current = numeric(data?.avgDailySales), previous = numeric(data?.prevAvgDailySales);
        const delta = current != null && previous != null ? Math.round((current - previous) * 10) / 10 : null;
        return {previous: previous == null ? '—' : `${number(previous, 1)} 件`,
            delta: delta == null ? '—' : `${delta > 0 ? '+' : ''}${number(delta, 1)} 件`};
    }
    function weeklyAverage(data) {
        const total = numeric(data?.totals?.sales_volume);
        const start = Date.parse(`${data?.startDate}T00:00:00Z`);
        const end = Date.parse(`${data?.endDate}T00:00:00Z`);
        return total != null && end - start === 6 * 86400000 ? total / 7 : null;
    }
    function inventoryValues(data) {
        const s = data?.summary;
        const shipped = numeric(s?.shipped), receiving = numeric(s?.receiving);
        const excludedFor = key => [...(s?.metricScopes?.[key]?.excludedShops || [])].sort();
        const format = (value, partial = false) => numeric(value) == null ? '—' : `${number(numeric(value))} 件${partial ? '（部分）' : ''}`;
        const transitMatches = JSON.stringify(excludedFor('shipped')) === JSON.stringify(excludedFor('receiving'));
        const excluded = s?.coverExcludedShops?.length || 0;
        const days = numeric(s?.coverDays);
        return {sellable: format(s?.sellable, excludedFor('sellable').length > 0),
            transit: format(transitMatches && shipped != null && receiving != null ? shipped + receiving : null, excludedFor('shipped').length > 0),
            aged: format(s?.aged, excludedFor('aged').length > 0),
            coverage: days == null ? (s?.sales7d === 0 ? '近7天无销量，覆盖不计算' : '可售覆盖：待核验')
                : `可售覆盖（近7日）：${number(days, 1)} 天${excluded ? ` · 排除 ${excluded} 家` : ''}`};
    }
    function set(doc, id, value, title = '') {
        const node = doc.getElementById(id);
        if (node) { node.textContent = value; node.title = title; }
    }
    function sales(data, doc = root.document) {
        const values = salesValues(data);
        set(doc, 'person-kpi-previous', values.previous, '与所选期间等长的上一周期日均销量；无订单日也计入天数。');
        set(doc, 'person-kpi-delta', values.delta, '所选期间日均减去上期日均；按接口保留的一位小数计算。');
    }
    function recent(data, doc = root.document) {
        const daily = weeklyAverage(data);
        set(doc, 'person-kpi-recent', daily == null ? '—' : `${number(daily, 1)} 件`,
            daily == null ? '近7日销量汇总尚未取得。' : `${data.startDate} 至 ${data.endDate}：销量合计 ÷ 7，来自本页近7日排行榜汇总，与库存完整性无关。`);
    }
    function inventory(data, doc = root.document) {
        const values = inventoryValues(data);
        const scope = data ? `当前所选负责人和店铺；近7日销量：${data.salesStart} 至 ${data.salesEnd}。` : '选择负责人后读取当前库存与近7天销量。';
        set(doc, 'person-kpi-sellable', values.sellable, '领星同步FBA可售，不含预留及在途；共享库存池只计一次。');
        set(doc, 'person-kpi-transit', values.transit, '已发在途＋接收入库，不含计划入库及可售；共享库存池只计一次。');
        set(doc, 'person-kpi-aged', values.aged, '181天及以上原生库龄分档数量合计；未知不按0处理。');
        set(doc, 'turnover-container', data ? values.coverage : '选择负责人查看可售覆盖', `${scope}覆盖仅使用库存概览核验通过的范围，不代表所有商品均不断货。`);
        const link = doc.getElementById('person-kpi-stock-link');
        if (link) {
            link.hidden = false;
            if (data) link.setAttribute('href', '#person-inventory-section');
            else link.removeAttribute('href');
        }
    }
    function reset(doc = root.document) { sales(null, doc); recent(null, doc); inventory(null, doc); }
    root.PersonKpiContext = {sales, recent, inventory, reset};
    if (typeof module !== 'undefined') module.exports = {salesValues, inventoryValues, weeklyAverage};
})(typeof window === 'undefined' ? globalThis : window);
