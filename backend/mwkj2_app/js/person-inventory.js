(function (root) {
    const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const number = (value, decimals = 0) => value == null ? '—' : Number(value).toLocaleString('zh-CN', {maximumFractionDigits: decimals});
    const cover = row => row.coverDays != null ? `${number(row.coverDays, 1)} 天`
        : row.sales7d === 0 ? '近7天无销量' : '待核验';
    const coverLevel = days => !Number.isFinite(days) || days < 0 ? 'unknown'
        : days < 30 ? 'low' : days <= 60 ? 'normal' : days < 90 ? 'watch' : 'high';
    const coverLabels = {low:'小于30天 · 库存偏紧', normal:'30–60天', watch:'大于60且小于90天', high:'90天及以上 · 库存偏高', unknown:'无有效覆盖天数'};
    const coverBadge = (row, emptyText) => {
        const level = coverLevel(row.coverDays);
        const value = level === 'unknown' ? (emptyText || cover({...row, coverDays:null})) : cover(row);
        return `<span class="person-stock-cover" data-level="${level}" title="${coverLabels[level]}" aria-label="${esc(value)}，${coverLabels[level]}">${esc(value)}</span>`;
    };
    const metric = (label, value, note) => `<div class="person-stock-metric"><h3 class="card-title"><i class="bi-dot" aria-hidden="true"></i>${label}</h3>
        <div class="metric-container"><strong class="metric-value">${value}</strong><span class="metric-sub">${note}</span></div></div>`;
    const columns = [
        ['店铺 / 运营', '当前负责人及所选店铺范围内的店铺、运营。共享库存池合并一行，物理库存只计一次，不代表各店独占。'],
        ['FBA可售', '领星当前FBA可售库存数量（afn_fulfillable_quantity）。不含FBA预留、已发在途及接收入库。'],
        ['近7日日均', '公式：截至昨日最近7个完整自然日的销量件数合计 ÷ 7。显示保留最多2位小数；覆盖天数使用未舍入值。'],
        ['覆盖天数', '公式：FBA可售 ÷ 近7日日均销量，等同于 FBA可售 × 7 ÷ 近7天销量件数。近7天无销量不计算；缺数、库存时间异常或超过48小时、未选完整共享池时不计算。整体覆盖不代表每个商品均不断货。'],
        ['昨日销量', '昨日完整自然日的销量件数合计，来源sale_all.Sales；不是订单数，不参与覆盖天数计算。'],
        ['FBA预留', '直接读取领星同步表的FBA预留数量（afn_reserved_quantity），不将待调仓数量加进来，也不以子项合计替换源值。'],
        ['已发在途', '领星FBA标发在途数量（afn_inbound_shipped_quantity），不含计划入库及接收入库，不等同于导出中的FBA实际在途。'],
        ['接收中', '领星FBA入库中数量（afn_inbound_receiving_quantity），已进入亚马逊接收流程，尚未计入可售。'],
        ['181天以上', '公式：181–270天 + 271–330天 + 331–365天 + 365天以上各原生库龄分档件数。只展示数量，不表示已生成强制清仓任务。'],
    ];

    function render(data) {
        const s = data.summary;
        const excluded = s.coverExcludedShops || [];
        const coverDaily = s.coverAvgDaily !== undefined ? s.coverAvgDaily : s.avgDaily;
        const coverValue = coverBadge(s, '暂无可比数据');
        const coverScope = s.coverIncludedShops != null
            ? `纳入 ${s.coverIncludedShops} 家${excluded.length ? ` · 排除 ${excluded.length} 家` : ''}` : '整体参考';
        const inventoryMetric = (label, key, note) => {
            const scope = s.metricScopes?.[key];
            const omitted = scope?.excludedShops || [];
            const scopeNote = omitted.length ? ` · 纳入 ${scope.includedShops} 家 · 排除 ${omitted.length} 家` : '';
            return metric(label, number(s[key]), `${note}${scopeNote}`);
        };
        const stock = inventoryMetric('FBA可售', 'sellable', '件 · 不含预留及在途')
            + inventoryMetric('FBA预留', 'reserved', '件')
            + inventoryMetric('已发在途', 'shipped', '件 · 不含接收入库')
            + inventoryMetric('接收入库', 'receiving', '件 · 尚未转为可售');
        const health = inventoryMetric('181天以上库存', 'aged', '件')
            + metric('可售覆盖天数', coverValue, `${coverScope} · 有效范围近7日日均 ${number(coverDaily, 2)} 件`);
        const summaryExclusions = Object.entries(s.metricScopes || {})
            .filter(([key, scope]) => ['sellable','reserved','shipped','receiving','aged'].includes(key) && scope.excludedShops.length)
            .map(([key, scope]) => `<p class="person-stock-note">${({sellable:'FBA可售',reserved:'FBA预留',shipped:'已发在途',receiving:'接收入库',aged:'181天以上库存'})[key]}汇总已排除：${scope.excludedShops.map(esc).join('、')}。</p>`).join('');
        const pending = r => r.coverDays == null && r.sales7d !== 0;
        const pendingRows = data.rows.filter(pending);
        const visibleRows = data.rows.filter(r => !pending(r));
        const renderRows = items => items.map(r => {
            const issues = [...r.issues];
            if ([r.sellable, r.reserved, r.shipped, r.receiving, r.aged].some(v => v == null)) issues.push('部分库存字段未取得有效数量');
            const note = issues.length ? `<details class="person-stock-issues"><summary>数据说明</summary>${issues.map(x => `<div>${esc(x)}</div>`).join('')}</details>` : '';
            return `<tr><td class="person-stock-identity"><div>${r.shops.map(esc).join(' / ')}</div><small>${r.operators.map(esc).join(' / ')}</small>
                ${r.shared ? '<span class="bi-status">共享库存池 · 非独占</span>' : r.poolBasis === 'account_eu_missing' ? '<span class="bi-status">同账号欧盟站点 · 库存缺数</span>' : ''}${note}</td>
                <td>${number(r.sellable)}</td><td>${number(r.avgDaily, 2)}</td><td>${coverBadge(r)}</td><td>${number(r.yesterday)}</td>
                <td>${number(r.reserved)}</td><td>${number(r.shipped)}</td><td>${number(r.receiving)}</td><td>${number(r.aged)}</td></tr>`;
        }).join('');
        const table = (items, label) => `<div class="person-stock-scroll" tabindex="0" role="region" aria-label="${label}，可横向滚动"><table class="data-table person-stock-table">
            <thead><tr>${columns.map(([label, explanation]) => `<th scope="col" title="${esc(explanation)}" tabindex="0" aria-label="${esc(`${label}：${explanation}`)}">${label}</th>`).join('')}</tr></thead>
            <tbody>${renderRows(items)}</tbody></table></div>`;
        return `<div class="person-stock-states">${stock}</div><div class="person-stock-health">${health}</div>
            <div class="person-stock-cover-legend" aria-label="覆盖天数等级">覆盖天数：${['low','normal','watch','high'].map(level => `<span class="person-stock-cover" data-level="${level}">${coverLabels[level]}</span>`).join('')}</div>
            ${s.shared ? '<p class="person-stock-note">含共享库存池：物理库存只计一次；部分选店不拆分库存，也不计算覆盖天数。</p>' : ''}
            <p class="person-stock-note">库存数量按各项有效数据汇总，异常、缺数、库存过期或不完整共享池不纳入，明细仍保留；无有效数据时显示“—”，不将缺数当0。整体覆盖天数 = 可比店铺可售库存合计 ÷ 同范围未舍入的近7日日均销量；无销量不纳入覆盖计算。整体覆盖不代表每个商品均不断货。单位：件。</p>
            ${summaryExclusions ? `<details class="person-stock-issues"><summary>汇总排除明细</summary>${summaryExclusions}</details>` : ''}
            ${excluded.length ? `<p class="person-stock-note">覆盖计算已排除：${excluded.map(esc).join('、')}。可比范围可售 ${number(s.coverSellable)} 件 / 近7天销量 ${number(s.coverSales7d)} 件。</p>` : ''}
            ${visibleRows.length ? table(visibleRows, '店铺库存明细') : '<p class="person-stock-note">暂无可直接展示的库存明细，请展开待核验明细查看。</p>'}
            ${pendingRows.length ? `<details class="person-stock-pending"><summary>待核验明细（${pendingRows.length}组 · ${pendingRows.reduce((n,r) => n + r.shops.length, 0)}家店铺）</summary>${table(pendingRows, '待核验库存明细')}</details>` : ''}`;
    }

    function create({element, fetchData, scope, onData = () => {}}) {
        let seq = 0, controller;
        const body = element.querySelector('[data-stock-body]');
        const meta = element.querySelector('[data-stock-meta]');
        const title = element.querySelector('h2');
        const button = element.querySelector('button');
        async function refresh() {
            const request = ++seq;
            controller?.abort();
            const selected = scope();
            onData(null);
            element.hidden = !selected.person || selected.person === 'all';
            body.innerHTML = '';
            meta.textContent = '';
            if (element.hidden) { element.setAttribute('aria-busy', 'false'); button.disabled = false; return; }
            title.textContent = `${selected.person} · 库存概览`;
            element.setAttribute('aria-busy', 'true');
            button.disabled = true;
            body.innerHTML = '<p class="person-stock-note" role="status">正在读取当前库存与近7天销量…</p>';
            controller = new AbortController();
            const active = controller;
            const timer = setTimeout(() => active.abort(), 30000);
            const current = () => request === seq && selected.key === scope().key;
            try {
                const params = new URLSearchParams({person: selected.person, group_type: selected.groupType});
                const response = await fetchData(`/api/person-inventory-overview?${params}`, {signal: active.signal});
                const data = await response.json();
                if (!current()) return;
                if (!Array.isArray(data.rows) || !data.summary) throw new Error('库存响应格式异常');
                onData(data);
                meta.textContent = `当前库存同步：${data.sourceMin || '未知'}${data.sourceMax && data.sourceMax !== data.sourceMin ? ` ～ ${data.sourceMax}` : ''} · 销量：${data.salesStart} ～ ${data.salesEnd} · 昨日：${data.salesEnd}`;
                body.innerHTML = data.rows.length ? render(data) : '<p class="person-stock-note" role="status">所选范围没有可展示店铺，请检查店铺选择。</p>';
            } catch (error) {
                if (!current()) return;
                body.innerHTML = '<p class="person-stock-note" role="alert">库存加载失败或超时，请点击本区“刷新”重试；未将缺失数据按0处理。</p>';
            } finally {
                clearTimeout(timer);
                if (current()) { element.setAttribute('aria-busy', 'false'); button.disabled = false; }
            }
        }
        button.addEventListener('click', refresh);
        return {refresh};
    }
    root.PersonInventory = {create, render, cover};
    if (typeof module !== 'undefined') module.exports = {create, render, cover};
})(typeof window === 'undefined' ? globalThis : window);
