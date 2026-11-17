/* Shared monthly share ranking for the company and team dashboards. */
(function (root) {
'use strict';
root.BIShareRanking = { create({ isPhGroup, visibleRows, escapeHtml }) {
const SHARE_METRICS = [
    { key: 'units', containerId: 'orderTrendChart', label: '销量', name: '销量' },
    { key: 'sales', containerId: 'groupSalesChart', label: '销售额 ($)', name: '销售额' },
    { key: 'profit', containerId: 'profitChart', label: '利润 (¥)', name: '利润' },
];
const _shareData = { sales: null, units: null, profit: null };
let _shareSortKey = 'profit';

function renderShareRanking(items, containerId, formatter) {
    const metric = SHARE_METRICS.find(m => m.containerId === containerId);
    if (!metric) return;
    _shareData[metric.key] = { items: [...visibleRows(items)], formatter };
    renderShareTable();
}

function renderShareTable() {
    const table = document.getElementById('share-ranking-table');
    const totalsEl = document.getElementById('share-ranking-totals');
    if (!table) return;

    const stats = {};
    const names = [];
    const seen = new Set();
    SHARE_METRICS.forEach(m => {
        const entry = _shareData[m.key];
        if (!entry) return;
        const list = entry.items
            .map(i => ({ name: String(i?.name ?? ''), value: parseFloat(i?.value) || 0 }))
            .sort((a, b) => b.value - a.value);
        // 占比仅基于正值，避免负值/0 占比把分母拉小；条形以该项第一名为满格
        const positiveTotal = list.reduce((s, i) => (i.value > 0 ? s + i.value : s), 0);
        const total = list.reduce((s, i) => s + i.value, 0);
        const max = list.length ? Math.max(list[0].value, 0) : 0;
        const byName = new Map();
        list.forEach((i, idx) => byName.set(i.name, {
            value: i.value,
            rank: idx + 1,
            pct: (i.value > 0 && positiveTotal > 0) ? i.value / positiveTotal * 100 : 0,
            rel: (i.value > 0 && max > 0) ? i.value / max * 100 : 0,
        }));
        stats[m.key] = { byName, total, fmt: entry.formatter };
        list.forEach(i => { if (!seen.has(i.name)) { seen.add(i.name); names.push(i.name); } });
    });

    // 排序列没数据时（接口还没回来 / 返回空）退到第一个有数据的列
    const sortKey = stats[_shareSortKey]?.byName.size ? _shareSortKey
        : (SHARE_METRICS.find(m => stats[m.key]?.byName.size) || {}).key;
    const sortStats = sortKey ? stats[sortKey] : null;
    const ordered = sortStats
        ? [...names].sort((a, b) => {
            const ra = sortStats.byName.get(a);
            const rb = sortStats.byName.get(b);
            if (ra && rb) return ra.rank - rb.rank;
            return ra ? -1 : (rb ? 1 : 0);
        })
        : names;

    if (totalsEl) {
        totalsEl.innerHTML = '<span>总计</span>' + SHARE_METRICS.map(m => {
            const s = stats[m.key];
            const text = s && s.byName.size ? s.fmt(s.total) : '—';
            return `<span><i class="bi-dot is-${m.key}"></i>${m.label}<b class="bi-val-${m.key}">${text}</b></span>`;
        }).join('');
    }

    const head = `<colgroup><col class="bi-share-col-rank"><col class="bi-share-col-name"><col><col><col></colgroup>
        <thead><tr>
            <th class="bi-share-rank">排名</th>
            <th>${isPhGroup() ? '运营' : '小组'}</th>
            ${SHARE_METRICS.map(m => {
                const on = m.key === sortKey;
                return `<th class="bi-share-mh${on ? ' is-sorted' : ''}" aria-sort="${on ? 'descending' : 'none'}"><button type="button" class="bi-share-sort" data-share-sort="${m.key}" title="按${m.name}排序"><i class="bi-dot is-${m.key}"></i>${m.label}<span class="bi-share-arrow" aria-hidden="true">▼</span></button></th>`;
            }).join('')}
        </tr></thead>`;

    const body = ordered.length ? ordered.map(name => {
        const r = sortStats ? sortStats.byName.get(name) : null;
        const rankCell = r
            ? `<div class="bi-rank-no${r.rank <= 3 ? ' is-top' : ''}">${r.rank}</div>`
            : '<span class="bi-rank-muted">—</span>';
        const cells = SHARE_METRICS.map(m => {
            const s = stats[m.key];
            const c = s ? s.byName.get(name) : null;
            const on = m.key === sortKey;
            if (!c) return `<td class="${on ? 'is-sorted' : ''}"><div class="bi-share-cell"><span class="bi-share-empty">—</span></div></td>`;
            const valClass = c.value < 0 ? 'bi-share-val is-loss' : `bi-share-val bi-val-${m.key}`;
            return `<td class="${on ? 'is-sorted' : ''}"><div class="bi-share-cell">`
                + `<div class="bi-share-track"><i class="is-${m.key}" style="width:${c.rel.toFixed(2)}%"></i></div>`
                + `<span class="${valClass}">${s.fmt(c.value)}</span>`
                + `<span class="bi-share-pct">${c.pct.toFixed(2)}%</span>`
                + `<span class="bi-share-mrank">${on ? '' : '#' + c.rank}</span>`
                + `</div></td>`;
        }).join('');
        return `<tr><td class="bi-share-rank">${rankCell}</td><td class="bi-share-name" title="${escapeHtml(name)}">${escapeHtml(name)}</td>${cells}</tr>`;
    }).join('') : '<tr><td colspan="5" class="bi-share-none">暂无数据</td></tr>';

    table.innerHTML = head + `<tbody>${body}</tbody>`;
    table.onclick = e => {
        const btn = e.target.closest('[data-share-sort]');
        if (!btn) return;
        _shareSortKey = btn.dataset.shareSort;
        renderShareTable();
    };
}
return { set: renderShareRanking, clear() { SHARE_METRICS.forEach(m => { _shareData[m.key] = null; }); } };
} };
})(window);
