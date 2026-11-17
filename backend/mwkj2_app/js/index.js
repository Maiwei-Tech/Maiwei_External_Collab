const dateElement = document.getElementById('current-date');
const today = new Date();
dateElement.textContent = today.toLocaleDateString('zh-CN', {
    year: 'numeric', month: 'long', day: 'numeric', weekday: 'long'
});

const BI_GROUP_STORAGE_KEY = 'mwkj2:index:groupType';
const BI_MAIN_TAB_STORAGE_KEY = 'mwkj2:index:mainTab';
const WEEKLY_REPORT_API = '/api/weekly-report';
const WEEKLY_REPORT_BATCH_API = '/api/weekly-report/new-product-batches';
const PH_RANKING_EXCLUDED_OPERATORS = new Set(['演示人员013', '演示人员004', '演示人员018']);
const PH_HIDE_FIRST_SALE_NAMES = new Set(['演示人员017', '演示人员036']);
const OPERATOR_FIRST_SALE_FALLBACKS = { '数字化': '2026-07-30' };
// 会员日入口暂时关闭；明年会员日前把这里改为 true 即可恢复顶部 tab。
const MEMBER_DAY_TAB_ENABLED = false;
const BI_GROUP_TYPES = MEMBER_DAY_TAB_ENABLED ? ['all', 'jp', 'ph', 'ph-au', 'prime'] : ['all', 'jp', 'ph', 'ph-au'];
const BI_MAIN_TABS = ['dashboard', 'annual-yoy', 'weekly-report'];

function readStoredValue(key, allowed, fallback) {
    try {
        const value = window.localStorage.getItem(key);
        return allowed.includes(value) ? value : fallback;
    } catch (err) {
        return fallback;
    }
}

function writeStoredValue(key, value) {
    try {
        window.localStorage.setItem(key, value);
    } catch (err) {}
}

function shouldHidePhFirstSale(name) {
    return PH_HIDE_FIRST_SALE_NAMES.has(String(name || '').trim());
}

function visiblePhRankingRows(rows, isPh) {
    const list = Array.isArray(rows) ? rows : [];
    if (!isPh) return list;
    return list.filter(row => !PH_RANKING_EXCLUDED_OPERATORS.has(String(row?.name || '').trim()));
}

let currentGroupType = readStoredValue(BI_GROUP_STORAGE_KEY, BI_GROUP_TYPES, 'all');
let lockedGroupType = null;

function isPhGroup(type = currentGroupType) {
    return type === 'ph' || type === 'ph-au';
}

// 澳洲铺货复用铺货驾驶舱，但所有 API 在服务端按正常启用的 AU 铺货店铺 SID 收窄。
const nativeFetch = window.fetch.bind(window);
window.fetch = function scopedFetch(input, init) {
    if (currentGroupType !== 'ph-au' || (typeof input !== 'string' && !(input instanceof URL))) {
        return nativeFetch(input, init);
    }
    const original = String(input);
    const url = new URL(original, window.location.origin);
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) {
        return nativeFetch(input, init);
    }
    if (url.searchParams.get('group_type') === 'ph-au') {
        url.searchParams.set('group_type', 'ph');
    }
    url.searchParams.set('marketplace', 'AU');
    const scopedUrl = original.startsWith('http') ? url.toString() : `${url.pathname}${url.search}${url.hash}`;
    return nativeFetch(scopedUrl, init);
};

// 全局 ECharts resize handler（避免重复添加监听器）
window.addEventListener('resize', () => {
    [gmvChart, trendChart, profitChart, trend30DaysChart, trend7DaysChart, categoryChart,
     trend4WeeksChart, trend4MonthsChart, inventoryAgeChart, auForecastChart].forEach(c => { if (c) try { c.resize(); } catch(e) {} });
    if (window._jpFundChart) try { window._jpFundChart.resize(); } catch(e) {}
    if (window.fundOccupationChart) try { window.fundOccupationChart.resize(); } catch(e) {}
    if (window._breakevenQuadrant) try { window._breakevenQuadrant.resize(); } catch(e) {}
    if (window._breakevenTimeline) try { window._breakevenTimeline.resize(); } catch(e) {}
    if (window._devProgressChart) try { window._devProgressChart.resize(); } catch(e) {}
    if (window._annualYoyCharts) window._annualYoyCharts.forEach(c => { if (c) try { c.resize(); } catch(e) {} });
});

// 龙虎榜合并渲染：昨日+上周在同一卡片
let _rankingDayData = null;
let _rankingWeekData = null;
let _rankingDailyData = null; // 每人7天每日销量

// 迷你sparkline SVG（基于估算）
function _sparkSvg(dayVal, weekVal) {
    if (weekVal === undefined || weekVal === 0) return '';
    const avg = weekVal / 7;
    const ratio = dayVal / (avg || 1);
    const pts = [0.82, 0.88, 0.95, 1.02, ratio].map(r => avg * r);
    const max = Math.max(...pts.map(Math.abs), 0.01);
    const min = Math.min(...pts);
    const range = (max - min) || 1;
    const h = 20, w = 40;
    const d = pts.map((v, i) => {
        const x = (i / (pts.length - 1)) * w;
        const y = h - ((v - min) / range) * (h - 4) - 2;
        return (i === 0 ? 'M' : 'L') + x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
    const color = BI.color(ratio >= 1 ? 'good' : 'bad');
    return `<svg width="${w}" height="${h}" style="flex-shrink:0"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linecap="round"/></svg>`;
}

// 真实sparkline：7天每日销量折线 + 日均虚线
function _realSparkSvg(dailyArr) {
    if (!dailyArr || dailyArr.length === 0) return '<span class="bi-rank-muted">-</span>';
    const w = 120, h = 42, pad = 4;
    const max = Math.max(...dailyArr, 1);
    const min = Math.min(...dailyArr, 0);
    const range = (max - min) || 1;
    const avg = dailyArr.reduce((a, b) => a + b, 0) / dailyArr.length;

    // 折线路径
    const pts = dailyArr.map((v, i) => {
        const x = pad + (i / (dailyArr.length - 1)) * (w - pad * 2);
        const y = pad + (1 - (v - min) / range) * (h - pad * 2);
        return [x, y];
    });
    const d = pts.map((p, i) => (i === 0 ? 'M' : 'L') + p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');

    // 销量趋势按指标固定色（销量绿）；日均虚线保持中性灰
    const lineColor = BI.color('units');
    const avgColor = BI.color('ink-4');

    // 日均虚线 y
    const avgY = pad + (1 - (avg - min) / range) * (h - pad * 2);

    // 数据点圆点
    const dots = pts.map((p, i) => {
        const r = i === pts.length - 1 ? 2.5 : 1.5;
        return `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="${r}" fill="${lineColor}"/>`;
    }).join('');

    return `<svg width="${w}" height="${h}" style="flex-shrink:0;display:block">
        <line x1="${pad}" y1="${avgY.toFixed(1)}" x2="${w - pad}" y2="${avgY.toFixed(1)}" stroke="${avgColor}" stroke-width="0.8" stroke-dasharray="3,2" opacity="0.6"/>
        <path d="${d}" fill="none" stroke="${lineColor}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
        ${dots}
    </svg>`
}

function _trendBadge(dayVal, weekVal, isDensity) {
    if (weekVal === undefined || weekVal === 0) return '';
    const avg = isDensity ? weekVal : weekVal / 7;
    if (avg === 0) return '';
    const pct = ((dayVal - avg) / Math.abs(avg) * 100).toFixed(0);
    const tone = pct >= 0 ? 'is-good' : 'is-bad';
    return `<span class="bi-delta ${tone}">+${pct}%</span><span class="bi-delta-note">vs 近7日均值</span>`.replace('+-', '-');
}

function _setRecordCelebration(card, enabled) {
    if (!card) return;
    card.classList.toggle('record-kpi', !!enabled);
    card.querySelectorAll('.record-burst').forEach(el => el.remove());
}

function _tryMergeRankings() {
    if (!_rankingDayData) return;
    const d = _rankingDayData;
    const w = _rankingWeekData || {};
    const isPh = d.isPh;

    // ── KPI 标签（按数据返回的实际日期）──
    const dataDate = d.date || '';
    const labelPrefix = (!dataDate || _isYesterday(dataDate))
        ? '昨日'
        : `${parseInt(dataDate.slice(5,7))}月${parseInt(dataDate.slice(8,10))}日 `;
    const setLabel = (id, suffix) => {
        const el = document.getElementById(id);
        if (el) el.textContent = labelPrefix + suffix;
    };
    setLabel('kpi-sales-label', '销量');
    setLabel('kpi-revenue-label', '销售额');
    setLabel('kpi-profit-label', '利润');

    // ── KPI 卡片 ──
    const setKpi = (id, val, fmt, weekVal, isDensity, record, dataDate) => {
        const card = document.getElementById(id);
        const el = document.getElementById(id + '-val');
        const trend = document.getElementById(id + '-trend');
        if (el) el.textContent = fmt(val);
        if (card) {
            card.style.boxShadow = '';
            card.style.background = '';
            _setRecordCelebration(card, false);
        }
        if (trend) {
            let html = _trendBadge(val, weekVal, isDensity);
            let recordBlock = '';
            if (weekVal !== undefined) {
                recordBlock = `<div class="bi-kpi-context">近七日日均 ${fmt(weekVal / 7)}<span class="bi-kpi-sep">·</span>周 ${fmt(weekVal)}</div>`;
            }
            if (record && Number(record.value || 0) > 0) {
                const recordDate = record.date ? `${parseInt(record.date.slice(5, 7))}/${parseInt(record.date.slice(8, 10))}` : '';
                const recordValue = Number(record.value || 0);
                const currentValue = Number(val || 0);
                const isRecordDay = currentValue >= recordValue && (!dataDate || !record.date || dataDate === record.date);
                if (isRecordDay) {
                    _setRecordCelebration(card, true);
                    recordBlock += `<div><span class="record-badge">破纪录 ${fmt(recordValue)}</span></div>`;
                } else {
                    const gap = Math.max(0, Math.round(recordValue - currentValue));
                    const rate = recordValue > 0 ? Math.round(currentValue / recordValue * 100) : 0;
                    const recordTip = rate >= 95
                        ? `接近纪录 · ${rate}% · 差 ${fmt(gap)}`
                        : `距历史最高差 ${fmt(gap)}`;
                    recordBlock += `<div class="record-history-badge" title="历史最高 ${fmt(recordValue)}${recordDate ? ` · ${recordDate}` : ''}">${recordTip}</div>`;
                }
            }
            html += recordBlock;
            trend.innerHTML = html;
        }
    };
    setKpi('kpi-revenue', d.totals?.sales_amount || 0, fmtUSD, w.totals?.sales_amount);
    setKpi('kpi-profit', d.totals?.profit || 0, fmtCNY, w.totals?.profit);
    setKpi('kpi-sales', d.totals?.sales_volume || 0, fmtInt, w.totals?.sales_volume, false, d.records?.sales_volume, dataDate);

    const densityKpi = document.getElementById('kpi-density');
    if (isPh) {
        densityKpi.style.display = '';
        document.getElementById('kpi-density-val').textContent = fmtDensity(d.totals?.density || 0);
        DensityKpi.update(d.totals, dataDate, currentGroupType, currentShop);
    } else {
        densityKpi.style.display = 'none';
        DensityKpi.clear();
    }

    // ── 合并表格 ──
    const table = document.getElementById('merged-ranking-table');
    if (!table) return;

    // 复制数组（避免下方 eMAG 注入 push 污染缓存的 d.rankings，多次渲染会重复）
    const revenue = [...visiblePhRankingRows(d.rankings?.sales_amount, isPh)];
    const profit = [...visiblePhRankingRows(d.rankings?.profit, isPh)];
    const sales = [...visiblePhRankingRows(d.rankings?.sales_volume, isPh)];
    const density = visiblePhRankingRows(d.rankings?.density, isPh);
    const listingCounts = visiblePhRankingRows(d.rankings?.listing_count, isPh);
    const matureListingCounts = visiblePhRankingRows(d.rankings?.mature_listing_count, isPh);
    const opening90Stats = visiblePhRankingRows(d.rankings?.opening_90, isPh);
    const wRevenue = {};
    visiblePhRankingRows(w.rankings?.sales_amount, isPh).forEach(i => { wRevenue[i.name] = i.value; });
    const wProfit = {};
    visiblePhRankingRows(w.rankings?.profit, isPh).forEach(i => { wProfit[i.name] = i.value; });
    const wSales = {};
    visiblePhRankingRows(w.rankings?.sales_volume, isPh).forEach(i => { wSales[i.name] = i.value; });
    const wDensity = {};
    visiblePhRankingRows(w.rankings?.density, isPh).forEach(i => { wDensity[i.name] = i.value; });

    // ── 注入 eMAG 隔离数据（演示人员003，独立「eMAG」小组，用 7 日合计，不污染 Amazon 聚合）──
    const revenueMap = {}; revenue.forEach(r => { revenueMap[r.name] = r.value; });
    const profitMap = {}; profit.forEach(r => { profitMap[r.name] = r.value; });
    const salesMap = {}; sales.forEach(r => { salesMap[r.name] = r.value; });
    const densityMap = {}; density.forEach(r => { densityMap[r.name] = r.value; });
    const listingCountMap = {}; listingCounts.forEach(r => { listingCountMap[r.name] = r.value; });
    const matureListingCountMap = {}; matureListingCounts.forEach(r => { matureListingCountMap[r.name] = r.value; });
    const opening90Map = {};
    opening90Stats.forEach(r => {
        opening90Map[r.name] = {
            total: Number(r.value ?? r.total ?? r.opening_count ?? 0),
            listed: Number(r.listed ?? r.listed_count ?? 0),
            saleListed: Number(r.sale_listed ?? r.saleListed ?? r.sale_listed_count ?? 0),
            saleRate: Number(r.sale_rate ?? r.saleRate ?? 0),
            rate: Number(r.rate ?? 0)
        };
    });

    // 先按小组分类（小组销售额总和降序），同小组内按销售额降序
    const groupTotals = {};
    revenue.forEach(r => {
        const g = _operatorGroupOf(r.name);
        groupTotals[g] = (groupTotals[g] || 0) + (Number(r.value) || 0);
    });
    const groupSalesTotals = {};
    sales.forEach(r => {
        const g = _operatorGroupOf(r.name);
        groupSalesTotals[g] = (groupSalesTotals[g] || 0) + (Number(r.value) || 0);
    });
    const groupListingTotals = {};
    listingCounts.forEach(r => {
        const g = _operatorGroupOf(r.name);
        groupListingTotals[g] = (groupListingTotals[g] || 0) + (Number(r.value) || 0);
    });
    // 使用有效有货链接数加权，不能直接平均运营的密度百分比。
    const groupDensityTotals = {};
    listingCounts.forEach(r => {
        const g = _operatorGroupOf(r.name);
        const item = groupDensityTotals[g] || { weighted: 0, links: 0, complete: true };
        const links = Number(r.value);
        const value = densityMap[r.name];
        if (!Number.isFinite(links) || links < 0) item.complete = false;
        else if (links > 0) {
            item.links += links;
            if (value == null || !Number.isFinite(Number(value))) item.complete = false;
            else item.weighted += Number(value) * links;
        }
        groupDensityTotals[g] = item;
    });
    const groupOpening90Totals = {};
    opening90Stats.forEach(r => {
        const g = _operatorGroupOf(r.name);
        const item = groupOpening90Totals[g] || { total: 0, listed: 0 };
        item.total += Number(r.value ?? r.total ?? r.opening_count ?? 0);
        item.listed += Number(r.listed ?? r.listed_count ?? 0);
        item.saleListed = (item.saleListed || 0) + Number(r.sale_listed ?? r.saleListed ?? r.sale_listed_count ?? 0);
        groupOpening90Totals[g] = item;
    });
    const sortedGroups = Object.keys(groupTotals).sort((a, b) => groupTotals[b] - groupTotals[a]);
    const groupIdx = g => {
        const i = sortedGroups.indexOf(g);
        return i < 0 ? 999 : i;
    };
    const sortedRevenue = [...revenue].sort((a, b) => {
        const ga = _operatorGroupOf(a.name);
        const gb = _operatorGroupOf(b.name);
        if (ga !== gb) return groupIdx(ga) - groupIdx(gb);
        return (b.value || 0) - (a.value || 0);
    });
    const names = sortedRevenue.map(r => r.name);

    // 小组配色（沿用 fund chart 配色）
    const GROUP_COLORS = {
        '演示业务组01': '#3b82f6', '演示业务组02': '#10b981', '演示业务组03': '#8b5cf6',
        '演示业务组04': '#f59e0b', '演示业务组05': '#ec4899', 'PH': '#06b6d4',
        '演示人员005': '#0ea5e9', '演示人员046': '#ef4444', '演示人员015': '#14b8a6',
        '数字化': '#64748b',
        'eMAG':   '#92400e', // 新平台（eMAG）棕色，区分 Amazon 平台
    };

    // 表头
    const opening90Col = isPh ? `<div style="width:112px;text-align:center">近90开品/上架</div>` : '';
    const listingCountCol = isPh ? `<div style="width:86px;text-align:right">在售链接数</div>` : '';
    const densityCol = isPh ? `<div style="width:90px;text-align:right">密度 (7日)</div>` : '';
    const firstSaleCol = isPh ? `<div style="width:100px;text-align:center">首次出单日</div>` : '';

    let html = `
        <div class="bi-rank-head">
            <div style="width:160px">${isPh ? '运营 · 负责站点' : '销售人员'}</div>
            <div style="width:140px;text-align:center">销量趋势 (7日)</div>
            <div style="flex:1;text-align:right;padding-right:16px"><i class="bi-dot is-units"></i>销量</div>
            <div style="flex:1;text-align:right;padding-right:16px"><i class="bi-dot is-sales"></i>销售额 ($)</div>
            <div style="flex:1;text-align:right;padding-right:16px"><i class="bi-dot is-profit"></i>利润 (¥)</div>
            ${firstSaleCol}
            ${opening90Col}
            ${listingCountCol}
            ${densityCol}
        </div>
    `;

    let lastGroup = null;
    let groupInnerRank = 0;
    names.forEach((name, idx) => {
        const myGroup = _operatorGroupOf(name);
        // 分组分隔行仅在铺货视图显示（全部/精铺不分组）
        if (isPh && myGroup !== lastGroup) {
            const gColor = GROUP_COLORS[myGroup] || '#6b7280';
            const gTotal = groupTotals[myGroup] || 0;
            const gSalesTotal = groupSalesTotals[myGroup] || 0;
            const gListingTotal = listingCounts.length ? fmtInt(groupListingTotals[myGroup] || 0) : '—';
            const gDensity = groupDensityTotals[myGroup];
            const gDensityText = gDensity?.complete && gDensity.links > 0
                ? fmtDensity(gDensity.weighted / gDensity.links) : '—';
            const gOpening = groupOpening90Totals[myGroup];
            const gOpeningText = gOpening && gOpening.total > 0
                ? ` · 近90开品(剔7天) ${fmtInt(gOpening.total)} / 链接上架 ${fmtInt(gOpening.listed)} · ${((gOpening.listed / gOpening.total) * 100).toFixed(1)}%`
                : '';
            const gCount = myGroup === '数字化'
                ? (_operatorShopCounts[myGroup] || 0)
                : names.filter(n => _operatorGroupOf(n) === myGroup).length;
            const gCountUnit = myGroup === '数字化' ? '店铺' : '人';
            html += `
                <div class="bi-rank-group">
                    <span class="bi-rank-group-mark" style="background:${gColor}"></span>
                    <b>${myGroup}</b> · ${gCount} ${gCountUnit} · 销量 ${fmtInt(gSalesTotal)} · 销售额 ${fmtUSD(gTotal)}${gOpeningText} · 在售链接 ${gListingTotal} · <span title="团队销售密度（7日）：按各运营有效有货链接数加权汇总销售密度，非百分比简单平均；数据不足或无有效有货链接时显示—">销售密度（7日） ${gDensityText}</span>
                </div>
            `;
            lastGroup = myGroup;
            groupInnerRank = 0;
        }
        groupInnerRank += 1;
        const rank = groupInnerRank;
        const rankClass = rank <= 3 ? 'bi-rank-no is-top' : 'bi-rank-no';

        const rev = revenueMap[name] || 0;
        const pft = profitMap[name] || 0;
        const sl = salesMap[name] || 0;
        const dens = densityMap[name] || 0;
        const hasListingCount = Object.prototype.hasOwnProperty.call(listingCountMap, name);
        const listingCount = hasListingCount ? (listingCountMap[name] || 0) : null;
        const matureListingCount = matureListingCountMap[name] || 0;
        const opening90 = opening90Map[name];
        const wRev = wRevenue[name];
        const wPft = wProfit[name];
        const wSl = wSales[name];
        const wDens = wDensity[name];

        const isLoss = pft < 0;

        const lossTag = isLoss ? `<div style="margin-top:4px"><span class="bi-status is-bad">亏损</span></div>` : '';

        const spark = _sparkSvg(rev, wRev);

        const weekSub = (v, fmt) => v !== undefined ? `<div class="bi-rank-week">周 ${fmt(v)}</div>` : '';

        // 首次出单日
        let firstSaleCell = '';
        if (isPh) {
            if (shouldHidePhFirstSale(name)) {
                firstSaleCell = `<div class="bi-rank-muted" style="width:100px;text-align:center">—</div>`;
            } else {
                const fsd = _operatorFirstSale[name];
                if (fsd) {
                    const daysAgo = Math.max(0, Math.floor((Date.now() - new Date(fsd).getTime()) / 86400000));
                    const ageColor = daysAgo <= 30 ? 'var(--bi-good-ink)' : daysAgo <= 90 ? 'var(--bi-info-ink)' : 'var(--bi-ink-3)';
                    firstSaleCell = `
                        <div style="width:100px;text-align:center">
                            <div style="font-weight:600;font-size:16px;color:${ageColor};font-variant-numeric:tabular-nums">${fsd}</div>
                            <div class="bi-rank-meta" style="margin-top:2px">${daysAgo}天前</div>
                        </div>`;
                } else {
                    firstSaleCell = `<div class="bi-rank-muted" style="width:100px;text-align:center">—</div>`;
                }
            }
        }

        let listingCountCell = '';
        if (isPh) {
            listingCountCell = (_operatorGroups[name] === 'eMAG' || listingCount === null)
                ? `<div class="bi-rank-muted" style="width:86px;text-align:right">—</div>`
                : `<div class="bi-rank-val" style="width:86px;text-align:right;font-size:19px" title="有效有货链接：${fmtInt(listingCount)} 条&#10;其中上架满14天且当前有货：${fmtInt(matureListingCount)} 条&#10;销售密度 = 近7日日均销量 ÷ 有效有货链接数">${fmtInt(listingCount)}</div>`;
        }

        let opening90Cell = '';
        if (isPh) {
            if (_operatorGroups[name] === 'eMAG' || !opening90 || !opening90.total) {
                opening90Cell = `<div class="bi-rank-muted" style="width:112px;text-align:center">—</div>`;
            } else {
                const openTotal = Number(opening90.total || 0);
                const openListed = Number(opening90.listed || 0);
                const openRate = openTotal > 0 ? (opening90.rate || (openListed / openTotal)) : 0;
                const openPct = Math.max(0, openRate * 100);
                const rateTone = openPct >= 60 ? 'is-good' : openPct >= 30 ? 'is-warn' : 'is-bad';
                opening90Cell = `
                <div style="width:112px;text-align:center" title="近90天开品(剔除近7天新品) ${fmtInt(openTotal)}，链接上架(发货) ${fmtInt(openListed)}，上架率 ${openPct.toFixed(1)}%，售卖上架 ${fmtInt(opening90.saleListed || 0)}">
                    <div class="bi-rank-meta">开品 ${fmtInt(openTotal)}</div>
                    <div class="bi-rank-rate ${rateTone}">${openPct.toFixed(1)}%</div>
                    <div class="bi-rank-meta">上架 ${fmtInt(openListed)}</div>
                </div>`;
            }
        }

        // 密度进度条（eMAG 无在售链接数分母 → 不显示，置 —）
        let densityCell = '';
        if (isPh) {
            if (_operatorGroups[name] === 'eMAG') {
                densityCell = `<div class="bi-rank-muted" style="width:90px;text-align:right">—</div>`;
            } else {
                const pct = Math.min(dens * 100, 100);
                const barTone = pct >= 50 ? 'is-good' : pct >= 30 ? 'is-info' : 'is-bad';
                densityCell = `
                <div style="width:90px;text-align:right">
                    <div class="bi-rank-val" style="font-size:19px">${(dens * 100).toFixed(2)}%</div>
                    <div class="bi-rank-bar"><i class="${barTone}" style="width:${pct}%"></i></div>
                </div>`;
            }
        }

        html += `
            <div class="bi-rank-row${isLoss ? ' is-loss' : ''}">
                <div style="width:160px;display:flex;align-items:center;gap:8px">
                    <div class="${rankClass}">${rank}</div>
                    <div style="min-width:0;flex:1">
                        <div class="bi-rank-name" title="${name}">${name}</div>
                        ${isPh ? _countryChipsHtml(name) : ''}
                        ${lossTag}
                    </div>
                </div>
                <div style="width:140px;display:flex;flex-direction:column;align-items:center;justify-content:center">
                    ${_realSparkSvg(_rankingDailyData?.data?.[name])}
                    ${_rankingDailyData?.data?.[name] ? `<span class="bi-rank-week">日均 ${Math.round((_rankingDailyData.data[name].reduce((a,b)=>a+b,0))/_rankingDailyData.data[name].length)}</span>` : ''}
                </div>
                <div style="flex:1;text-align:right;padding-right:16px">
                    <div class="bi-rank-val bi-val-units">${fmtInt(sl)}</div>
                    ${weekSub(wSl, fmtInt)}
                </div>
                <div style="flex:1;text-align:right;padding-right:16px">
                    <div class="bi-rank-val bi-val-sales">${fmtUSD(rev)}</div>
                    ${weekSub(wRev, fmtUSD)}
                </div>
                <div style="flex:1;text-align:right;padding-right:16px">
                    <div class="bi-rank-val bi-val-profit${isLoss ? ' is-loss' : ''}">${fmtCNY(pft)}</div>
                    ${weekSub(wPft, fmtCNY)}
                </div>
                ${firstSaleCell}
                ${opening90Cell}
                ${listingCountCell}
                ${densityCell}
            </div>
        `;
    });

    table.innerHTML = html;
}
let currentDateRange = 'month';
let gmvChart = null;
let trendChart = null;
let trend30DaysChart = null;
let trend7DaysChart = null;
let trend4WeeksChart = null;
let trend4MonthsChart = null;
let profitChart = null;
let categoryChart = null;
let inventoryAgeChart = null;
let fundOccupationChart = null;
let auForecastChart = null;

const HUYUE_OPENING_OCCUPATION = 91973;
const HUYUE_RECOMMENDED_LIMIT = 300000;
const FUND_OCCUPATION_VERSION = '20260803-profit-6x-fund-v11';

function _applyFundOpeningAdjustments(rows, limit) {
    return (Array.isArray(rows) ? rows : []).map(item => {
        if (!item || item.name !== '演示人员036') return item;
        const opening = Number(item.opening_occupation || HUYUE_OPENING_OCCUPATION);
        const adjustedNet = Number(item.adjusted_net_amount ?? ((Number(item.net_amount) || 0) + opening));
        const effectiveLimit = Number(item.recommended_limit || HUYUE_RECOMMENDED_LIMIT || limit);
        return {
            ...item,
            opening_occupation: opening,
            adjusted_net_amount: adjustedNet,
            recommended_limit: Number(item.recommended_limit || HUYUE_RECOMMENDED_LIMIT),
            limit_note: item.limit_note || '老店口径：2026新增净占用 + 期初占用资金',
            over_limit: effectiveLimit ? adjustedNet > effectiveLimit : item.over_limit,
        };
    });
}

function _renderFundGroupChart(chartInstance, chartDom, data, title, totalElId) {
    if (!chartDom || typeof echarts === 'undefined') return chartInstance;
    if (!chartInstance) {
        chartInstance = echarts.init(chartDom);
    } else {
        chartInstance.resize();
    }

    const rows = Array.isArray(data) ? data : [];
    if (!rows.length) {
        chartDom.innerHTML = '<div style="display:flex;align-items:center;justify-content:center;height:100%;color:#9ca3af">暂无数据</div>';
        chartInstance.clear();
        return chartInstance;
    }

    const GROUP_COLORS = {
        '演示人员005': '#0ea5e9',
        '演示业务组01': '#0ea5e9',
        '演示人员046': '#ef4444',
        '星翊': '#14b8a6',
        '演示业务组02': '#10b981',
        '演示业务组03': '#8b5cf6',
        '演示业务组04': '#f59e0b',
        '演示业务组05': '#ec4899',
        'PH': '#06b6d4',
        'eMAG': '#92400e',
    };
    const GROUP_ORDER = ['演示人员005', '演示人员046', '星翊', '演示业务组01', '演示业务组02', '演示业务组03', '演示业务组04', '演示业务组05', 'PH', 'eMAG'];
    const orderIdx = g => {
        const i = GROUP_ORDER.indexOf(g);
        return i < 0 ? 999 : i;
    };
    const chartAmount = d => Number(d.adjusted_net_amount ?? d.net_amount ?? 0);
    const groupTotals = {};
    rows.forEach(d => {
        const groupName = d.group || '未分配';
        groupTotals[groupName] = (groupTotals[groupName] || 0) + chartAmount(d);
    });

    const groups = Object.keys(groupTotals)
        .filter(g => Math.abs(groupTotals[g]) > 0)
        .sort((a, b) => {
            const da = orderIdx(a), db = orderIdx(b);
            if (da !== db) return da - db;
            return groupTotals[b] - groupTotals[a];
        });
    const totalNet = groups.reduce((sum, g) => sum + groupTotals[g], 0);
    const fmtW = v => '¥' + (v / 10000).toFixed(1) + 'W';

    const totalEl = document.getElementById(totalElId);
    if (totalEl) {
        const parts = groups.map(g => `<span style="color:${GROUP_COLORS[g] || '#64748b'};font-weight:800">${g} ${fmtW(groupTotals[g])}</span>`);
        totalEl.innerHTML = `${parts.join(' · ')} <span style="color:#111827;margin-left:8px;">总计: ${fmtW(totalNet)}</span>`;
    }

    const option = {
        tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            formatter: params => {
                const p = params && params[0];
                if (!p) return '';
                return `<b>${p.name}</b><br/>净占用: <b>${fmtW(p.value)}</b>`;
            }
        },
        grid: { left: '5%', right: '5%', top: '13%', bottom: '18%', containLabel: true },
        legend: {
            bottom: 0,
            data: groups,
            itemWidth: 18,
            itemHeight: 10,
            textStyle: { fontSize: 13 },
        },
        xAxis: {
            type: 'category',
            data: groups,
            axisTick: { alignWithLabel: true },
            axisLabel: { interval: 0, rotate: groups.length > 5 ? 22 : 0, fontSize: 14, fontWeight: 800 },
        },
        yAxis: {
            type: 'value',
            name: '金额 (¥)',
            nameTextStyle: { fontSize: 14, fontWeight: 700 },
            axisLabel: { formatter: v => (v / 10000).toFixed(0) + 'W', fontSize: 13 },
            splitLine: { lineStyle: { type: 'dashed', color: '#dbe4f0' } },
        },
        series: groups.map(g => ({
            name: g,
            type: 'bar',
            stack: 'fundGroup',
            barMaxWidth: 58,
            data: groups.map(name => name === g ? {
                value: groupTotals[g],
                itemStyle: { color: GROUP_COLORS[g] || '#64748b' },
            } : { value: 0, itemStyle: { color: 'transparent' } }),
            label: {
                show: true,
                position: 'top',
                formatter: p => p.value ? fmtW(p.value) : '',
                color: '#1f2937',
                fontSize: 14,
                fontWeight: 800,
            },
            labelLayout: { hideOverlap: true },
        })),
    };
    chartInstance.setOption(option, true);
    return chartInstance;
}
let countrySalesChart = null;
let countryProfitChart = null;
let countryStaffChart = null;
let memberTeamChart = null;
let memberLiftChart = null;
let memberShopChart = null;
let memberTimelineChart = null;

let currentShop = '';
let currentRankingDate = ''; // 昨日 KPI + 运营榜的指定日期（YYYY-MM-DD），空 = 默认昨日
let currentAvgDailySales = 0;
let currentListingCount = 0;
let isInventoryMode = false;
let _operatorCountries = {}; // {运营名: ['UK','DE',...]}
let _operatorGroups = {};    // {运营名: '演示业务组01'}
let _operatorShopCounts = {}; // {小组名: 正常店铺数}
const OPERATOR_GROUP_FALLBACKS = {
    '数字化': '数字化',
    '演示人员017': '演示业务组05',
    '演示人员026': '演示业务组01',
    '演示人员051': '演示业务组01',
    '演示人员023': '演示业务组01',
};
let _operatorFirstSale = {}; // {运营名: 'YYYY-MM-DD'} — 仅 PH 视图使用
let _emagBi = null;          // eMAG 隔离汇总（/api/emag-bi-summary）
let _memberDayData = null;
let _memberDayCache = {};
let _memberDayTeams = [];

function _operatorGroupOf(name) {
    const raw = String(name || '').trim();
    const normalized = raw.split('|', 1)[0].replace(/\s+/g, '');
    return _operatorGroups[raw] || _operatorGroups[normalized]
        || OPERATOR_GROUP_FALLBACKS[normalized] || '未分配';
}

async function loadOperatorCountries() {
    try {
        const resp = await fetch(`/api/operator-marketplaces?group_type=${currentGroupType}`);
        if (resp.ok) {
            const countries = await resp.json();
            _operatorCountries = {};
            Object.entries(countries || {}).forEach(([name, sites]) => {
                const raw = String(name || '').trim();
                const normalized = raw.split('|', 1)[0].replace(/\s+/g, '');
                if (raw) _operatorCountries[raw] = sites;
                if (normalized) _operatorCountries[normalized] = sites;
            });
        }
    } catch (e) { /* ignore */ }
}

async function loadOperatorGroups() {
    try {
        const resp = await fetch(`/api/operator-groups?group_type=${currentGroupType}&mapping_version=20260730`);
        if (resp.ok) {
            const groups = await resp.json();
            _operatorGroups = {};
            Object.entries(groups || {}).forEach(([name, group]) => {
                const raw = String(name || '').trim();
                const normalized = raw.split('|', 1)[0].replace(/\s+/g, '');
                if (raw) _operatorGroups[raw] = group;
                if (normalized) _operatorGroups[normalized] = group;
            });
        }
    } catch (e) { /* ignore */ }
}

async function loadOperatorShopCounts() {
    try {
        const resp = await fetch(`/api/operator-shop-counts?group_type=${currentGroupType}`);
        if (resp.ok) _operatorShopCounts = await resp.json();
    } catch (e) { /* ignore */ }
}

async function loadOperatorFirstSale() {
    try {
        const resp = await fetch(`/api/operator-first-sale-date?group_type=${currentGroupType}`);
        if (resp.ok) _operatorFirstSale = { ...await resp.json(), ...OPERATOR_FIRST_SALE_FALLBACKS };
        else _operatorFirstSale = {};
    } catch (e) { _operatorFirstSale = {}; }
}

// eMAG 隔离数据（铺货 BI「emag 小组」用，独立接口不污染 Amazon 聚合）
async function loadEmagBi() {
    try {
        const resp = await fetch('/api/emag-bi-summary');
        _emagBi = resp.ok ? await resp.json() : null;
    } catch (e) { _emagBi = null; }
}

// 国家代码 → 徽标背景色（柔和、可区分）
const _countryChipColors = {
    'UK': '#1d4ed8', 'DE': '#b45309', 'FR': '#7c3aed', 'IT': '#15803d',
    'ES': '#c2410c', 'AU': '#0e7490', 'US': '#0369a1', 'CA': '#dc2626',
    'BE': '#a16207', 'NL': '#ea580c', 'PL': '#be185d', 'SE': '#0891b2',
    'IE': '#16a34a', 'TR': '#9333ea'
};
function _countryChipsHtml(name) {
    const raw = String(name || '').trim();
    const normalized = raw.split('|', 1)[0].replace(/\s+/g, '');
    const list = _operatorCountries[raw] || _operatorCountries[normalized];
    if (!list || !list.length) return '';
    return `<div class="bi-country-chips">${list.map(c => {
        const bg = _countryChipColors[c] || 'var(--bi-ink-4)';
        return `<span class="bi-country-chip"><i style="background:${bg}"></i>${c}</span>`;
    }).join('')}</div>`;
}

function bindEvents() {
    const listingDetails = document.querySelector('.listing-dev-details');
    if (listingDetails) {
        document.addEventListener('click', event => {
            if (!listingDetails.contains(event.target)) listingDetails.open = false;
        });
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && listingDetails.open) {
                listingDetails.open = false;
                listingDetails.querySelector('summary').focus();
            }
        });
    }
    document.querySelectorAll('[data-trend-period]').forEach(button => {
        button.addEventListener('click', () => {
            if (activeTrendPeriod === button.dataset.trendPeriod) return;
            activeTrendPeriod = button.dataset.trendPeriod;
            initSelectedTrendChart();
        });
    });
    syncTrendPanels();
    const trendCard = document.getElementById('sales-trend-card');
    if (trendCard) {
        const observer = new ResizeObserver(() => {
            const charts = { '7d': trend7DaysChart, '30d': trend30DaysChart, '4w': trend4WeeksChart, '4m': trend4MonthsChart };
            const chart = charts[activeTrendPeriod];
            if (chart && !chart.isDisposed()) chart.resize();
        });
        observer.observe(trendCard);
        window.addEventListener('pagehide', () => observer.disconnect(), { once: true });
    }
    const btnAll = document.getElementById('btn-all');
    const btnJp = document.getElementById('btn-jp');
    const btnPh = document.getElementById('btn-ph');
    const btnPhAu = document.getElementById('btn-ph-au');
    const btnPrime = document.getElementById('btn-prime');
    const btnRefresh = document.getElementById('btn-refresh');
    const shopSelect = document.getElementById('shop-select');
    const dateSelect = document.getElementById('date-select');
    const tabDashboard = document.getElementById('tab-dashboard');
    const tabAnnualYoy = document.getElementById('tab-annual-yoy');
    const tabWeeklyReport = document.getElementById('tab-weekly-report');

    if (btnAll) btnAll.addEventListener('click', () => switchGroupType('all'));
    if (btnJp) btnJp.addEventListener('click', () => switchGroupType('jp'));
    if (btnPh) btnPh.addEventListener('click', () => switchGroupType('ph'));
    if (btnPhAu) btnPhAu.addEventListener('click', () => switchGroupType('ph-au'));
    if (btnPrime) {
        btnPrime.style.display = MEMBER_DAY_TAB_ENABLED ? '' : 'none';
        if (MEMBER_DAY_TAB_ENABLED) {
            btnPrime.addEventListener('click', () => switchGroupType('prime'));
        }
    }
    if (tabDashboard) tabDashboard.addEventListener('click', () => switchBiMainTab('dashboard'));
    if (tabAnnualYoy) tabAnnualYoy.addEventListener('click', () => switchBiMainTab('annual-yoy'));
    if (tabWeeklyReport) tabWeeklyReport.addEventListener('click', () => switchBiMainTab('weekly-report'));
    if (btnRefresh) btnRefresh.addEventListener('click', async () => {
        btnRefresh.disabled = true;
        try {
            await clearMwkj2CacheBeforeRefresh();
            if (document.body.classList.contains('weekly-report-mode')) {
                await renderWeeklyReportDashboard(true);
            } else {
                await refreshAll();
            }
        } finally {
            btnRefresh.disabled = false;
        }
    });
    if (shopSelect) shopSelect.addEventListener('change', (e) => switchShop(e.target.value));
    if (dateSelect) dateSelect.addEventListener('change', (e) => switchDate(e.target.value));

    const rankingDate = document.getElementById('ranking-date');
    const btnDateReset = document.getElementById('btn-date-reset');
    if (rankingDate) rankingDate.addEventListener('change', (e) => switchRankingDate(e.target.value));
    if (btnDateReset) btnDateReset.addEventListener('click', () => switchRankingDate(''));

    const memberTeamSelect = document.getElementById('member-team-select');
    if (memberTeamSelect) memberTeamSelect.addEventListener('change', (e) => renderMemberDayDashboard(e.target.value, false));
    window.addEventListener('resize', () => {
        [memberTeamChart, memberLiftChart, memberShopChart, memberTimelineChart].forEach(chart => chart && chart.resize());
    });
}

async function clearMwkj2CacheBeforeRefresh() {
    try {
        await fetch('/api/mwkj2-cache/clear', { method: 'POST' });
    } catch (err) {
        console.warn('clear mwkj2 cache failed:', err);
    }
}

function normalizeGroupTypeFromOption(value) {
    if (value == null) return '';
    const text = String(value).trim();
    if (!text) return '';
    if (text === 'jp' || text === 'ph' || text === 'emag') return text;
    if (text === 'prime' && MEMBER_DAY_TAB_ENABLED) return text;
    return '';
}

function getAvailableGroupsFromFilterOptions(data) {
    const explicitGroups = [];
    if (Array.isArray(data?.groups)) explicitGroups.push(...data.groups);
    if (Array.isArray(data?.group_types)) explicitGroups.push(...data.group_types);
    if (explicitGroups.length > 0) {
        return Array.from(new Set(explicitGroups.map(item => {
            const raw = typeof item === 'object' && item !== null
                ? (item.group_type || item.type || item.value || item.name)
                : item;
            return normalizeGroupTypeFromOption(raw);
        }).filter(Boolean)));
    }

    const availableGroups = [];
    if (Array.isArray(data?.persons) && data.persons.length > 0) {
        availableGroups.push('jp');
    }
    if (Array.isArray(data?.Merchandis) && data.Merchandis.length > 0) {
        availableGroups.push('ph');
    }
    return Array.from(new Set(availableGroups));
}

function setGroupButtonState(type) {
    ['all', 'jp', 'ph', 'ph-au', 'emag', 'prime'].forEach(btnType => {
        const btn = document.getElementById(`btn-${btnType}`);
        if (!btn) return;
        btn.className = btnType === type ? 'btn-switch active' : 'btn-switch';
    });
    updateAnnualYoyAvailability(type);
}

function hideUnavailableGroupButtons(availableGroups) {
    const allowed = new Set(availableGroups || []);
    ['all', 'jp', 'ph', 'ph-au', 'emag', 'prime'].forEach(btnType => {
        const btn = document.getElementById(`btn-${btnType}`);
        if (!btn) return;
        if (btnType === 'prime' && !MEMBER_DAY_TAB_ENABLED) {
            btn.style.display = 'none';
            return;
        }
        btn.style.display = btnType === 'ph-au' ? (allowed.has('ph') ? '' : 'none') : (allowed.has(btnType) ? '' : 'none');
    });
}

function applyLockedGroupScope() {
    if (!lockedGroupType) return;
    currentGroupType = lockedGroupType;
    writeStoredValue(BI_GROUP_STORAGE_KEY, lockedGroupType);
    setGroupButtonState(lockedGroupType);
}

async function initGroupScopeLock() {
    try {
        const resp = await fetch('/api/filter-options');
        if (!resp.ok) return;
        const data = await resp.json();
        const availableGroups = getAvailableGroupsFromFilterOptions(data);
        if (availableGroups.length === 1 && availableGroups[0] === 'ph') {
            lockedGroupType = 'ph';
            hideUnavailableGroupButtons(availableGroups);
            applyLockedGroupScope();
        }
    } catch (err) {
        console.warn('init group scope lock failed:', err);
    } finally {
        const switcher = document.querySelector('.group-switcher');
        if (switcher) switcher.style.visibility = 'visible';
    }
}

// 切换"昨日 KPI + 运营龙虎榜"的日期；空字符串 = 默认昨日
function switchRankingDate(dateStr) {
    currentRankingDate = (dateStr && /^\d{4}-\d{2}-\d{2}$/.test(dateStr)) ? dateStr : '';
    const input = document.getElementById('ranking-date');
    if (input) input.value = currentRankingDate;
    // 清空缓存，避免旧数据闪现
    _rankingDayData = null;
    _rankingWeekData = null;
    _rankingDailyData = null;
    updateRankings();
    updateLastWeekRankings();
    updateRankingDailySales();
}

// 判断给定 YYYY-MM-DD 是否为"昨日"
function _isYesterday(dateStr) {
    if (!dateStr) return true;
    const y = new Date(); y.setDate(y.getDate() - 1);
    const yy = `${y.getFullYear()}-${String(y.getMonth()+1).padStart(2,'0')}-${String(y.getDate()).padStart(2,'0')}`;
    return dateStr === yy;
}

function switchShop(shop) {
    currentShop = shop;
    invalidateWeeklyReport();
    if (document.body.classList.contains('weekly-report-mode')) {
        renderWeeklyReportDashboard(true);
        return;
    }
    refreshAll();
}

function switchDate(range) {
    currentDateRange = range;

    const select = document.getElementById('date-select');
    if (select && select.value !== range) {
        select.value = range;
    }

    if (currentGroupType === 'prime') {
        renderMemberDayDashboard('all', false);
        return;
    }

    const suffixMap = {
        'month': '(本月)',
        'last_month': '(上月)',
        'year': '(本年)',
        'last_year': '(上年)'
    };
    const suffix = suffixMap[range];
    // 三 nav 模式统一按运营聚合，标题固定为"各运营"
    const shareLabel = '各运营';
    const shareTitle = document.getElementById('title-share-ranking');
    if (shareTitle) shareTitle.textContent = `${shareLabel}销量 · 销售额 · 利润占比 ${suffix}`;
    document.getElementById('title-category-sales').textContent = `各品类销售额（美元） ${suffix}`;

    refreshPeriodScopedData();
}

function getDateSuffix() {
    const suffixMap = {
        'month': '(本月)',
        'last_month': '(上月)',
        'year': '(本年)',
        'last_year': '(上年)'
    };
    return suffixMap[currentDateRange] || '';
}

function setTitleByChild(childId, text) {
    const child = document.getElementById(childId);
    const card = child ? child.closest('.dashboard-card') : null;
    const title = card ? card.querySelector('.card-title, .card-title-lg') : null;
    if (!title) return;
    // 标题前的指标色点（.bi-dot）不是文案，改标题时保留
    const dot = title.querySelector('.bi-dot');
    title.textContent = text;
    if (dot) title.prepend(dot);
}

function getDateLabel() {
    const labelMap = {
        'month': '本月',
        'last_month': '上月',
        'year': '本年',
        'last_year': '上年'
    };
    return labelMap[currentDateRange] || '本月';
}

function updatePeriodTitles() {
    const label = getDateLabel();
    setTitleByChild('gmv-usd', `${label}销售额`);
    setTitleByChild('total-sales', `${label}销量`);
    setTitleByChild('avg-daily-sales', currentDateRange === 'month' ? '近7天日均单量' : `${label}日均单量`);
    setTitleByChild('total-profit', `${label}利润汇总 (RMB)`);
}

// 2026-09-18 起固定默认 4 周（此前按日期算：1 号→4月、周一→4周、其它→7天）。
// 只在打开页面时决定默认值，刷新数据 / 切换分组不覆盖手动选择。
function getDefaultTrendPeriod() {
    return '4w';
}

let activeTrendPeriod = getDefaultTrendPeriod();

function updateTrendTitles() {
    const labels = { '7d': '近7天销售趋势', '30d': '近30天销量情况', '4w': '近4周销售趋势', '4m': '近4月销售趋势' };
    const title = document.getElementById('sales-trend-title');
    if (title) title.textContent = labels[activeTrendPeriod] + getDateSuffix();
}

function syncTrendPanels() {
    document.querySelectorAll('[data-trend-period]').forEach(button => {
        button.setAttribute('aria-pressed', String(button.dataset.trendPeriod === activeTrendPeriod));
    });
    document.querySelectorAll('[data-trend-panel]').forEach(panel => {
        panel.hidden = panel.dataset.trendPanel !== activeTrendPeriod;
    });
    updateTrendTitles();
}

async function initSelectedTrendChart() {
    syncTrendPanels();
    const period = activeTrendPeriod;
    const loaders = { '7d': initTrend7DaysChart, '30d': initTrend30DaysChart, '4w': initTrend4WeeksChart, '4m': initTrend4MonthsChart };
    const card = document.getElementById('sales-trend-card');
    if (card) card.classList.add('skeleton-loading');
    try {
        await loaders[period]();
        const charts = { '7d': trend7DaysChart, '30d': trend30DaysChart, '4w': trend4WeeksChart, '4m': trend4MonthsChart };
        if (period === activeTrendPeriod && charts[period]) charts[period].resize();
    } finally {
        if (period === activeTrendPeriod && card) card.classList.remove('skeleton-loading');
    }
}

function shouldShowDailyTrendLabel(index, count) {
    if (count <= 10) return true;
    const step = count <= 16 ? 2 : count <= 31 ? 4 : Math.ceil(count / 8);
    return index === 0 || index === count - 1 || index % step === 0;
}

function getDailyTrendLabelFontSize(count, largeSize = 14) {
    if (count <= 10) return largeSize;
    return count <= 31 ? 12 : 11;
}

function getNiceTrendAxis(values, padRatio = 0.25) {
    const nums = (values || []).map(v => Number(v)).filter(v => Number.isFinite(v));
    if (!nums.length) return { min: 0, max: 1 };
    const rawMin = Math.min(...nums, 0);
    const rawMax = Math.max(...nums, 0);
    if (rawMin === 0 && rawMax === 0) return { min: 0, max: 1 };
    const span = rawMax - rawMin || Math.abs(rawMax) || Math.abs(rawMin) || 1;
    const roughStep = span / 4;
    const pow = Math.pow(10, Math.floor(Math.log10(roughStep)));
    const step = Math.ceil(roughStep / pow) * pow;
    const min = rawMin < 0 ? Math.floor((rawMin - span * padRatio) / step) * step : 0;
    const max = Math.ceil((rawMax + span * padRatio) / step) * step;
    return { min, max: max || step };
}

function formatTrendMoney(value, prefix = '') {
    const n = Number(value) || 0;
    const sign = n < 0 ? '-' : '';
    const abs = Math.abs(n);
    if (abs >= 10000) return `${sign}${prefix}${(abs / 10000).toFixed(abs >= 100000 ? 0 : 1)}W`;
    if (abs >= 1000) return `${sign}${prefix}${(abs / 1000).toFixed(1)}K`;
    return `${sign}${prefix}${abs.toFixed(abs >= 100 ? 0 : 1)}`;
}

// 根据 currentDateRange 返回趋势图的"截止日"（YYYY-MM-DD）
// 本月/本年 → 昨天；上月 → 上月最后一天；上年 → 去年12-31
function getTrendEndDate() {
    const today = new Date();
    const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
    if (currentDateRange === 'last_month') {
        let y = today.getFullYear();
        let m = today.getMonth();
        if (m === 0) { m = 12; y -= 1; }
        const lastDay = new Date(y, m, 0).getDate();
        return `${y}-${String(m).padStart(2,'0')}-${String(lastDay).padStart(2,'0')}`;
    }
    if (currentDateRange === 'last_year') {
        return `${today.getFullYear() - 1}-12-31`;
    }
    const yest = new Date(today); yest.setDate(today.getDate() - 1);
    return fmt(yest);
}

function getDateRange() {
    const now = new Date();
    now.setDate(now.getDate() - 1);
    let startDate, endDate;

    if (currentDateRange === 'month') {
        const year = now.getFullYear();
        const month = now.getMonth() + 1;
        startDate = `${year}-${String(month).padStart(2, '0')}-01 00:00:00`;
        endDate = `${year}-${String(month).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} 23:59:59`;
    } else if (currentDateRange === 'last_month') {
        let year = now.getFullYear();
        let month = now.getMonth();
        if (month === 0) {
            month = 12;
            year -= 1;
        }
        startDate = `${year}-${String(month).padStart(2, '0')}-01 00:00:00`;
        const lastDay = new Date(year, month, 0).getDate();
        endDate = `${year}-${String(month).padStart(2, '0')}-${lastDay} 23:59:59`;
    } else if (currentDateRange === 'year') {
        const year = now.getFullYear();
        startDate = `${year}-01-01 00:00:00`;
        endDate = `${year}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} 23:59:59`;
    } else if (currentDateRange === 'last_year') {
        const year = now.getFullYear() - 1;
        startDate = `${year}-01-01 00:00:00`;
        endDate = `${year}-12-31 23:59:59`;
    }
    return { startDate, endDate };
}

function getTrendDateRange() {
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;

    if (currentDateRange === 'month') {
        const start = new Date(yesterday);
        start.setDate(yesterday.getDate() - 6);
        return {
            startDate: `${fmt(start)} 00:00:00`,
            endDate: `${fmt(yesterday)} 23:59:59`
        };
    }
    if (currentDateRange === 'year') {
        const start = new Date(yesterday.getFullYear(), 0, 1);
        return {
            startDate: `${fmt(start)} 00:00:00`,
            endDate: `${fmt(yesterday)} 23:59:59`
        };
    }
    return getDateRange();
}

function setEmagMode(enabled) {
    if (enabled) {
        setAnnualYoyMode(false);
        setWeeklyReportMode(false);
    }
    document.body.classList.toggle('emag-mode', !!enabled);
}

function setMemberMode(enabled) {
    if (enabled) {
        setAnnualYoyMode(false);
        setWeeklyReportMode(false);
    }
    document.body.classList.toggle('prime-mode', !!enabled);
}

function setAnnualYoyMode(enabled) {
    document.body.classList.toggle('annual-yoy-mode', !!enabled);
}

function setWeeklyReportMode(enabled) {
    document.body.classList.toggle('weekly-report-mode', !!enabled);
}

function isAnnualYoyMode() {
    return document.body.classList.contains('annual-yoy-mode');
}

function setBiMainTabState(tab) {
    const dashboardTab = document.getElementById('tab-dashboard');
    const annualTab = document.getElementById('tab-annual-yoy');
    const weeklyTab = document.getElementById('tab-weekly-report');
    if (dashboardTab) dashboardTab.classList.toggle('active', tab === 'dashboard');
    if (annualTab) annualTab.classList.toggle('active', tab === 'annual-yoy');
    if (weeklyTab) weeklyTab.classList.toggle('active', tab === 'weekly-report');
}

function updateAnnualYoyAvailability(type = currentGroupType) {
    const annualTab = document.getElementById('tab-annual-yoy');
    const disabled = type === 'ph-au';
    if (annualTab) annualTab.style.display = disabled ? 'none' : '';
    if (disabled && isAnnualYoyMode()) {
        setAnnualYoyMode(false);
        setBiMainTabState('dashboard');
        writeStoredValue(BI_MAIN_TAB_STORAGE_KEY, 'dashboard');
    }
}

function switchBiMainTab(tab) {
    tab = BI_MAIN_TABS.includes(tab) ? tab : 'dashboard';
    if (currentGroupType === 'ph-au' && tab === 'annual-yoy') {
        tab = 'dashboard';
    }
    writeStoredValue(BI_MAIN_TAB_STORAGE_KEY, tab);
    if (tab === 'annual-yoy') {
        setEmagMode(false);
        setMemberMode(false);
        setWeeklyReportMode(false);
        setAnnualYoyMode(true);
        setBiMainTabState('annual-yoy');
        renderAnnualYoyDashboard();
        return;
    }

    if (tab === 'weekly-report') {
        setEmagMode(false);
        setMemberMode(false);
        setAnnualYoyMode(false);
        setWeeklyReportMode(true);
        setBiMainTabState('weekly-report');
        renderWeeklyReportDashboard();
        return;
    }

    setAnnualYoyMode(false);
    setWeeklyReportMode(false);
    setBiMainTabState('dashboard');
    if (currentGroupType === 'emag') {
        renderEmagDashboard();
    } else if (currentGroupType === 'prime') {
        renderMemberDayDashboard('all', false);
    } else {
        setEmagMode(false);
        setMemberMode(false);
        setTimeout(() => {
            [gmvChart, trendChart, profitChart, trend7DaysChart, categoryChart,
             trend4WeeksChart, trend4MonthsChart, inventoryAgeChart,
             fundOccupationChart, auForecastChart].forEach(c => {
                if (c) try { c.resize(); } catch(e) {}
            });
        }, 0);
    }
}

const ANNUAL_YOY_MONTHS = ['1月', '2月', '3月', '4月', '5月', '6月'];
const ANNUAL_YOY_FALLBACK_METRICS = [
    {
        id: 'annualYoyUnitsChart',
        name: '销量',
        unit: '个',
        color: BI.color('units'),
        lastYear: [38542, 45086, 48110, 42372, 50890, 61140],
        thisYear: [42190, 45340, 48100, 42370, 56180, 64120],
        valueFormatter: value => `${(Number(value || 0) / 10000).toFixed(1)}W`,
        axisFormatter: value => Number(value || 0) >= 10000 ? `${(Number(value) / 10000).toFixed(1)}W` : Math.round(value || 0).toLocaleString(),
    },
    {
        id: 'annualYoyRevenueChart',
        name: '销售额',
        unit: '万美元',
        color: BI.color('sales'),
        lastYear: [553.1, 655.7, 699.8, 651.7, 742.0, 894.4],
        thisYear: [699.5, 767.8, 690.6, 677.9, 795.6, 874.6],
        valueFormatter: value => `$${Number(value || 0).toFixed(1)}W`,
        axisFormatter: value => `${Number(value || 0).toFixed(0)}W`,
    },
    {
        id: 'annualYoyProfitChart',
        name: '利润',
        unit: '万元',
        color: BI.color('profit'),
        lastYear: [94.46, 124.47, 126.90, 106.41, 123.66, 155.05],
        thisYear: [99.26, 148.87, 115.40, 113.78, 132.55, 170.64],
        valueFormatter: value => `¥${Number(value || 0).toFixed(2)}W`,
        axisFormatter: value => `${Number(value || 0).toFixed(0)}W`,
    },
];

let annualYoyInitialized = false;
let annualYoyCharts = [];
let annualYoyDataLoaded = false;
let annualYoyLoadingPromise = null;
let annualYoyUsingFallback = true;
let annualYoyMetrics = ANNUAL_YOY_FALLBACK_METRICS.map(metric => ({
    ...metric,
    lastYear: [...metric.lastYear],
    thisYear: [...metric.thisYear],
}));
let annualYoyMonthLabels = ANNUAL_YOY_FALLBACK_METRICS[0].lastYear.map((_, index) => `${index + 1}月`);
let annualYoyLastYear = 2025;
let annualYoyThisYear = 2026;
window._annualYoyCharts = annualYoyCharts;

function cloneAnnualYoyFallbackMetrics() {
    return ANNUAL_YOY_FALLBACK_METRICS.map(metric => ({
        ...metric,
        lastYear: [...metric.lastYear],
        thisYear: [...metric.thisYear],
    }));
}

function cloneAnnualYoyEmptyMetrics() {
    return ANNUAL_YOY_FALLBACK_METRICS.map(metric => ({
        ...metric,
        lastYear: metric.lastYear.map(() => 0),
        thisYear: metric.thisYear.map(() => 0),
    }));
}

function annualYoyMonthRange(year, month) {
    const endDay = new Date(year, month, 0).getDate();
    return {
        startDate: `${year}-${String(month).padStart(2, '0')}-01 00:00:00`,
        endDate: `${year}-${String(month).padStart(2, '0')}-${String(endDay).padStart(2, '0')} 23:59:59`,
    };
}

async function fetchAnnualYoyMonth(year, month) {
    const range = annualYoyMonthRange(year, month);
    const params = new URLSearchParams({
        group_type: 'all',
        startDate: range.startDate,
        endDate: range.endDate,
        _t: String(Date.now()),
    });
    if (year < new Date().getFullYear()) {
        params.set('include_archived_history', '1');
    }
    const resp = await fetch(`/api/daily-trend-7days?${params.toString()}`);
    if (!resp.ok) {
        throw new Error(`年度同比月度数据加载失败: ${year}-${month}, HTTP ${resp.status}`);
    }
    const rows = await resp.json();
    const list = Array.isArray(rows) ? rows : [];
    return list.reduce((acc, row) => {
        acc.revenueUsd += Number(row.revenue_usd || 0);
        acc.profitCny += Number(row.profit_cny || 0);
        acc.units += Number(row.sales_volume || 0);
        return acc;
    }, { revenueUsd: 0, profitCny: 0, units: 0 });
}

async function fetchAnnualYoyMonthly(force = false) {
    const params = new URLSearchParams({
        lastYear: '2025',
        thisYear: '2026',
        group_type: 'all',
        _t: String(Date.now()),
    });
    if (force) {
        params.set('forceRefresh', '1');
    }
    const resp = await fetch(`/api/annual-yoy-monthly?${params.toString()}`);
    if (!resp.ok) {
        throw new Error(`年度同比月度数据加载失败: HTTP ${resp.status}`);
    }
    const payload = await resp.json();
    return {
        lastYearRows: Array.isArray(payload.lastYearRows) ? payload.lastYearRows : [],
        thisYearRows: Array.isArray(payload.thisYearRows) ? payload.thisYearRows : [],
        monthLabels: Array.isArray(payload.monthLabels) ? payload.monthLabels : [],
        lastYear: payload.lastYear,
        thisYear: payload.thisYear,
        source: payload.source || {},
    };
}

function annualYoyPeriodLabel() {
    if (!annualYoyMonthLabels.length) return 'H1';
    const lastLabel = annualYoyMonthLabels[annualYoyMonthLabels.length - 1] || '';
    return `1-${lastLabel.replace('月', '')}月`;
}

function syncAnnualYoyHeaderText() {
    const subtitle = document.querySelector('#annual-yoy-dashboard .yoy-subtitle');
    if (subtitle) {
        subtitle.textContent = `${annualYoyThisYear}年${annualYoyPeriodLabel()} 对比 ${annualYoyLastYear}年同期 · 销售额、利润、销量按月展示`;
    }
}

function updateAnnualYoyBadge() {
    const badge = document.querySelector('#annual-yoy-dashboard .yoy-badge');
    if (!badge) return;
    badge.textContent = annualYoyUsingFallback
        ? '接口暂不可用，当前展示临时兜底口径'
        : '去年历史含归档店铺，当前年按当前可见店铺口径';
}

function updateAnnualYoyBadge() {
    const badge = document.querySelector('#annual-yoy-dashboard .yoy-badge');
    if (!badge) return;
    badge.textContent = annualYoyUsingFallback
        ? '年度同比数据加载失败，未展示兜底假数'
        : '2025/2026 均来自领星订单利润报表（月度缓存）';
}

function updateAnnualYoyBadge() {
    const badge = document.querySelector('#annual-yoy-dashboard .yoy-badge');
    if (badge) {
        badge.textContent = annualYoyUsingFallback
            ? '年度同比数据加载失败，未展示兜底假数'
            : '月度数据已缓存：去年/今年均为领星订单利润';
    }
    syncAnnualYoyHeaderText();
}

async function loadAnnualYoyData(force = false) {
    if (annualYoyDataLoaded && !force) return;
    if (annualYoyLoadingPromise && !force) return annualYoyLoadingPromise;

    annualYoyLoadingPromise = (async () => {
        try {
            const { lastYearRows, thisYearRows, lastYear, thisYear } = await fetchAnnualYoyMonthly(force);
            annualYoyMonthLabels = lastYearRows.map((row, index) => `${Number(row.month || String(row.date || '').slice(5, 7) || index + 1)}月`);
            annualYoyLastYear = Number(lastYear || annualYoyLastYear);
            annualYoyThisYear = Number(thisYear || annualYoyThisYear);
            const fallback = cloneAnnualYoyFallbackMetrics();
            annualYoyMetrics = fallback.map(metric => {
                if (metric.id === 'annualYoyRevenueChart') {
                    return {
                        ...metric,
                        lastYear: lastYearRows.map(row => row.revenueUsd / 10000),
                        thisYear: thisYearRows.map(row => row.revenueUsd / 10000),
                    };
                }
                if (metric.id === 'annualYoyProfitChart') {
                    return {
                        ...metric,
                        lastYear: lastYearRows.map(row => row.profitCny / 10000),
                        thisYear: thisYearRows.map(row => row.profitCny / 10000),
                    };
                }
                return {
                    ...metric,
                    lastYear: lastYearRows.map(row => row.units),
                    thisYear: thisYearRows.map(row => row.units),
                };
            });
            annualYoyUsingFallback = false;
            annualYoyDataLoaded = true;
        } catch (err) {
            console.warn('annual yoy data fallback:', err);
            annualYoyMetrics = cloneAnnualYoyEmptyMetrics();
            annualYoyUsingFallback = true;
            annualYoyDataLoaded = true;
        } finally {
            annualYoyLoadingPromise = null;
            updateAnnualYoyBadge();
        }
    })();
    return annualYoyLoadingPromise;
}

function annualYoySum(values) {
    return values.reduce((acc, value) => acc + Number(value || 0), 0);
}

function annualYoyRate(current, previous) {
    if (!previous) return 0;
    return (current - previous) / previous * 100;
}

function annualYoyText(value) {
    const sign = value >= 0 ? '+' : '';
    return `${sign}${value.toFixed(2)}%`;
}

function annualYoyClass(value) {
    return value >= 0 ? 'yoy-up' : 'yoy-down';
}

function renderAnnualYoySummary() {
    const container = document.getElementById('annualYoySummaryStrip');
    if (!container) return;
    container.innerHTML = annualYoyMetrics.map(metric => {
        const last = annualYoySum(metric.lastYear);
        const current = annualYoySum(metric.thisYear);
        const rate = annualYoyRate(current, last);
        return `
            <div class="yoy-summary-item">
                <div class="yoy-summary-label">
                    <span><i class="bi-dot" style="background:${metric.color};margin-right:7px"></i>${metric.name} ${annualYoyPeriodLabel()}</span>
                    <span class="${annualYoyClass(rate)}">${annualYoyText(rate)}</span>
                </div>
                <div class="yoy-summary-value" style="color:${metric.color}">${metric.valueFormatter(current)}</div>
                <div class="yoy-summary-compare">
                    <span>2025：${metric.valueFormatter(last)}</span>
                    <span>增量：${metric.valueFormatter(current - last)}</span>
                </div>
            </div>
        `;
    }).join('');
}

function buildAnnualYoyOption(metric) {
    const YOY_LINE_COLOR = '#b45309';
    const YOY_POS_COLOR = BI.color('good-ink');
    const YOY_NEG_COLOR = BI.color('bad-ink');
    const yoySeries = metric.thisYear.map((value, index) => annualYoyRate(value, metric.lastYear[index]));
    const maxYoy = Math.max(20, ...yoySeries.map(value => Math.abs(value)));
    return {
        color: ['#9ca3af', metric.color, YOY_LINE_COLOR],
        tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            textStyle: { fontSize: 14, fontWeight: 700 },
            extraCssText: 'line-height:1.55;',
            formatter: params => {
                const rows = params.map(item => {
                    const value = item.seriesName === '同比'
                        ? annualYoyText(Number(item.value || 0))
                        : metric.valueFormatter(item.value);
                    return `${item.marker}${item.seriesName}: <b>${value}</b>`;
                });
                return `<b>${params[0].axisValue}</b><br/>${rows.join('<br/>')}`;
            },
        },
        legend: {
            top: 4,
            right: 8,
            itemWidth: 18,
            itemHeight: 10,
            textStyle: { fontSize: 15, fontWeight: 800, color: '#374151' },
            data: ['2025', '2026', '同比'],
            data: [String(annualYoyLastYear), String(annualYoyThisYear), '鍚屾瘮'],
            data: undefined,
        },
        grid: { left: 78, right: 90, top: 68, bottom: 50, containLabel: false },
        xAxis: {
            type: 'category',
            data: annualYoyMonthLabels,
            axisTick: { alignWithLabel: true },
            axisLine: { lineStyle: { color: '#d1d5db' } },
            axisLabel: { color: '#4b5563', fontSize: 15, fontWeight: 800 },
        },
        yAxis: [
            {
                type: 'value',
                name: metric.unit,
                nameTextStyle: { color: '#4b5563', fontSize: 14, fontWeight: 800 },
                axisLabel: { formatter: metric.axisFormatter, color: '#64748b', fontSize: 14 },
                splitLine: { lineStyle: { type: 'dashed', color: '#e5edf7' } },
            },
            {
                type: 'value',
                min: -maxYoy,
                max: maxYoy,
                name: '同比',
                nameTextStyle: { color: '#4b5563', fontSize: 14, fontWeight: 800 },
                axisLabel: { formatter: value => `${value}%`, color: '#64748b', fontSize: 14 },
                splitLine: { show: false },
            },
        ],
        series: [
            {
                name: String(annualYoyLastYear),
                type: 'bar',
                data: metric.lastYear,
                barWidth: 24,
                barGap: '120%',
                itemStyle: { borderRadius: [4, 4, 0, 0], color: '#9ca3af' },
                label: {
                    show: true,
                    position: 'top',
                    formatter: value => metric.valueFormatter(value.value),
                    color: '#4b5563',
                    fontSize: 14,
                    fontWeight: 800,
                    textBorderColor: '#fff',
                    textBorderWidth: 3,
                },
                labelLayout: { hideOverlap: true },
            },
            {
                name: String(annualYoyThisYear),
                type: 'bar',
                data: metric.thisYear,
                barWidth: 24,
                itemStyle: { borderRadius: [4, 4, 0, 0], color: metric.color },
                label: {
                    show: true,
                    position: 'top',
                    formatter: value => metric.valueFormatter(value.value),
                    color: metric.color,
                    fontSize: 14,
                    fontWeight: 900,
                    textBorderColor: '#fff',
                    textBorderWidth: 3,
                },
                labelLayout: { hideOverlap: true },
            },
            {
                name: '同比',
                type: 'line',
                yAxisIndex: 1,
                data: yoySeries,
                smooth: true,
                symbol: 'circle',
                symbolSize: 9,
                lineStyle: { width: 3.5, color: YOY_LINE_COLOR },
                itemStyle: { color: YOY_LINE_COLOR, borderColor: '#fff', borderWidth: 2.5 },
                label: {
                    show: true,
                    position: 'top',
                    formatter: value => {
                        const rate = Number(value.value || 0);
                        return rate >= 0
                            ? `{pos|${annualYoyText(rate)}}`
                            : `{neg|${annualYoyText(rate)}}`;
                    },
                    color: YOY_LINE_COLOR,
                    fontSize: 14,
                    fontWeight: 900,
                    textBorderColor: '#fff',
                    textBorderWidth: 3,
                    rich: {
                        pos: { color: YOY_POS_COLOR, fontSize: 14, fontWeight: 900 },
                        neg: { color: YOY_NEG_COLOR, fontSize: 14, fontWeight: 900 },
                    },
                },
                labelLayout: { hideOverlap: true },
            },
        ],
    };
}

async function renderAnnualYoyDashboard(force = false) {
    const badge = document.querySelector('#annual-yoy-dashboard .yoy-badge');
    const summary = document.getElementById('annualYoySummaryStrip');
    if (!annualYoyDataLoaded || force) {
        if (badge) badge.textContent = '正在加载 BI 真实月度汇总口径';
        if (summary) {
            summary.innerHTML = '<div class="yoy-summary-item" style="grid-column:1 / -1;color:#6b7280;font-weight:800;text-align:center;">正在加载年度同比数据...</div>';
        }
    }
    await loadAnnualYoyData(force);
    renderAnnualYoySummary();
    if (typeof echarts === 'undefined') return;
    if (!annualYoyInitialized) {
        annualYoyCharts = annualYoyMetrics.map(metric => {
            const dom = document.getElementById(metric.id);
            if (!dom) return null;
            const chart = echarts.init(dom);
            chart.setOption(buildAnnualYoyOption(metric));
            return chart;
        }).filter(Boolean);
        window._annualYoyCharts = annualYoyCharts;
        annualYoyInitialized = true;
    } else {
        annualYoyMetrics.forEach((metric, index) => {
            const chart = annualYoyCharts[index];
            if (chart) {
                chart.setOption(buildAnnualYoyOption(metric), true);
                chart.resize();
            }
        });
    }
    updateRefreshTime();
}

let weeklyReportData = null;
let weeklyReportLoadingPromise = null;
let weeklyReportBatchLoadingPromise = null;
let weeklyReportBatchRequestToken = 0;
let weeklyReportRequestToken = 0;
let weeklyReportCharts = {};
let weeklyReportDimension = 'site';

function invalidateWeeklyReport() {
    weeklyReportData = null;
    weeklyReportRequestToken += 1;
}

function getRollingTrendDateRange(days) {
    const endText = getTrendEndDate();
    const end = new Date(`${endText}T00:00:00`);
    const start = new Date(end);
    start.setDate(end.getDate() - Math.max(1, Number(days) || 1) + 1);
    const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    return {
        startDate: `${fmt(start)} 00:00:00`,
        endDate: `${fmt(end)} 23:59:59`
    };
}

let dailyTrendLoadPromise = null;
let dailyTrendLoadKey = '';

function resetDailyTrendLoad() {
    dailyTrendLoadPromise = null;
    dailyTrendLoadKey = '';
}

function loadDailyTrendWindow() {
    const { startDate, endDate } = getRollingTrendDateRange(37);
    const key = [currentGroupType, currentShop, startDate, endDate].join('|');
    if (dailyTrendLoadPromise && dailyTrendLoadKey === key) return dailyTrendLoadPromise;
    const params = new URLSearchParams({
        group_type: currentGroupType,
        shop: currentShop,
        startDate,
        endDate,
        _t: String(Date.now())
    });
    dailyTrendLoadKey = key;
    dailyTrendLoadPromise = fetch(`/api/daily-trend-7days?${params.toString()}`)
        .then(response => {
            if (!response.ok) throw new Error(`daily trend HTTP ${response.status}`);
            return response.json();
        })
        .catch(error => {
            dailyTrendLoadPromise = null;
            dailyTrendLoadKey = '';
            throw error;
        });
    return dailyTrendLoadPromise;
}

function weeklyEscape(value) {
    return String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
}

function weeklyRateHtml(rate, current = null, previous = null, formatter = null) {
    if (rate == null) return '<span class="weekly-flat">—</span>';
    const currentValue = current == null ? null : Number(current || 0);
    const previousValue = previous == null ? null : Number(previous || 0);
    if (currentValue != null && previousValue != null) {
        const format = formatter || (value => Number(value).toLocaleString('zh-CN', {maximumFractionDigits: 1}));
        if (currentValue < 0 || previousValue < 0) {
            const direction = previousValue >= 0 && currentValue < 0 ? '由正转负' : previousValue < 0 && currentValue >= 0 ? '由负转正' : '负值变化';
            return `<span class="weekly-flat">${direction} ${weeklyEscape(format(previousValue))} → ${weeklyEscape(format(currentValue))}</span>`;
        }
        if (Math.abs(previousValue) < 100) {
            return `<span class="weekly-flat">${weeklyEscape(format(previousValue))} → ${weeklyEscape(format(currentValue))}</span>`;
        }
    }
    const value = Number(rate || 0);
    const cls = value > 0 ? 'weekly-pos' : value < 0 ? 'weekly-neg' : 'weekly-flat';
    const arrow = value > 0 ? '↑' : value < 0 ? '↓' : '';
    const display = Math.abs(value) > 200 ? '>200' : Math.abs(value).toFixed(1);
    return `<span class="${cls}">${arrow}${display}%</span>`;
}

function weeklyFormatCny(value) {
    const amount = Number(value || 0);
    if (Math.abs(amount) >= 10000) return `¥${(amount / 10000).toFixed(1)}W`;
    return '¥' + amount.toLocaleString('zh-CN', {maximumFractionDigits: 0});
}

function weeklyFormatUsd(value) {
    const amount = Number(value || 0);
    if (Math.abs(amount) >= 10000) return `$${(amount / 10000).toFixed(1)}W`;
    return '$' + amount.toLocaleString('en-US', {maximumFractionDigits: 0});
}

function weeklyPointChangeHtml(current, previous) {
    const delta = Number(current || 0) - Number(previous || 0);
    const cls = delta > 0 ? 'weekly-pos' : delta < 0 ? 'weekly-neg' : 'weekly-flat';
    const sign = delta > 0 ? '+' : '';
    return `<span class="${cls}">${sign}${delta.toFixed(1)}pct</span>`;
}

function weeklyFormatCount(value, suffix = '个') {
    const amount = Number(value || 0);
    return amount.toLocaleString('zh-CN', {maximumFractionDigits: amount % 1 ? 1 : 0}) + suffix;
}

function weeklyFormatSigned(value, formatter = value => Number(value || 0).toLocaleString('zh-CN', {maximumFractionDigits: 0})) {
    const amount = Number(value || 0);
    const cls = amount > 0 ? 'weekly-pos' : amount < 0 ? 'weekly-neg' : 'weekly-flat';
    const sign = amount > 0 ? '+' : '';
    return `<span class="${cls}">${sign}${weeklyEscape(formatter(amount))}</span>`;
}

function weeklyPlainRate(value) {
    if (value == null || Number.isNaN(Number(value))) return '—';
    return `${Number(value || 0).toFixed(1)}%`;
}

function weeklyRows(value) {
    return Array.isArray(value) ? value : [];
}

function renderWeeklyReportKpis(data) {
    const root = document.getElementById('weeklyReportKpis');
    if (!root) return;
    const current = data?.summary?.current || {};
    const previous = data?.summary?.previous || {};
    const movement = data?.summary?.movement || {};
    const cards = [
        ['近7天销量', `${Number(current.units || 0).toLocaleString('zh-CN')}个`, weeklyRateHtml(movement.units_rate, current.units, previous.units), false],
        ['近7天销售额', weeklyFormatUsd(current.revenue_usd), weeklyRateHtml(movement.revenue_rate, current.revenue_usd, previous.revenue_usd, weeklyFormatUsd), false],
        ['近7天利润', weeklyFormatCny(current.profit_cny), '成本待结算 · 以上一完整周期为准', true],
        ['近7天毛利率', `${Number(current.gross_margin_rate || 0).toFixed(1)}%`, '成本待结算 · 暂不可比', true],
    ];
    root.innerHTML = cards.map(([label, value, comparison, pending]) => `
        <article class="weekly-kpi${pending ? ' pending' : ''}">
            <div class="weekly-kpi-label">${label}</div>
            <div class="weekly-kpi-value">${value}</div>
            <div class="weekly-kpi-compare">较上一周期 ${comparison}</div>
        </article>`).join('');
}

function renderWeeklyReportQuality(data) {
    const root = document.getElementById('weeklyReportQuality');
    if (!root) return;
    const quality = data?.quality || {};
    const total = Number(quality.mature_active_count || 0);
    const invalid = Number(quality.ineffective_count || 0);
    const dormant = Number(quality.dormant_count || 0);
    const effective = Number(quality.effective_sales_count || 0);
    const rate = Number(quality.ineffective_rate || 0);
    const dormantRate = Number(quality.dormant_rate || 0);
    const effectiveRate = total > 0 ? effective / total * 100 : 0;
    const invalidRows = Array.isArray(quality.ineffective_items) ? quality.ineffective_items : [];
    const dormantRows = Array.isArray(quality.dormant_items) ? quality.dormant_items : [];
    const detailBlock = (kind, label, rows, truncated, emptyText) => `
        <button class="weekly-quality-toggle" type="button" data-quality-detail="${kind}" aria-expanded="false">
            <span>${label}</span><span>${rows.length}${truncated ? '+' : ''}条 ▾</span>
        </button>
        <div class="weekly-quality-items" data-quality-items="${kind}">
            ${rows.length ? rows.map(row => `<div class="weekly-quality-row"><span>${weeklyEscape(row.shop || '—')}</span><span>${weeklyEscape(row.operator || '未分配')}</span><b title="${weeklyEscape(row.product_name || row.asin)}">${weeklyEscape(row.sku || row.asin || '—')}</b></div>`).join('') : `<div class="weekly-empty">${emptyText}</div>`}
        </div>`;
    root.innerHTML = `
        <div class="weekly-quality-intro">
            <h3 class="weekly-quality-title">经营质量</h3>
            <div class="weekly-quality-note">${weeklyEscape(quality.definition || '上架满30天、Listing有效且FBA可售>0；历史从未出单计为无效在售')}</div>
        </div>
        <div class="weekly-quality-metric">
            <div class="weekly-quality-label">无效在售率</div>
            <div class="weekly-quality-value${invalid > 0 ? ' risk' : ''}">${rate.toFixed(1)}%</div>
            <div class="weekly-quality-sub">${invalid.toLocaleString()} / ${total.toLocaleString()}个</div>
        </div>
        <div class="weekly-quality-metric">
            <div class="weekly-quality-label">近30天沉默在售</div>
            <div class="weekly-quality-value">${dormant.toLocaleString()}个</div>
            <div class="weekly-quality-sub">历史出过单 · ${dormantRate.toFixed(1)}%</div>
        </div>
        <div class="weekly-quality-metric">
            <div class="weekly-quality-label">近30天有效动销</div>
            <div class="weekly-quality-value">${effective.toLocaleString()}个</div>
            <div class="weekly-quality-sub">动销率 ${effectiveRate.toFixed(1)}% · 共 ${total.toLocaleString()}个</div>
        </div>
        <div class="weekly-quality-detail">
            ${detailBlock('invalid', '查看无效在售明细', invalidRows, quality.detail_truncated, '当前没有历史从未出单的商品')}
            ${detailBlock('dormant', '查看沉默在售明细', dormantRows, quality.dormant_detail_truncated, '当前没有历史出单后沉默的商品')}
        </div>`;
    root.querySelectorAll('.weekly-quality-toggle').forEach(toggle => {
        toggle.addEventListener('click', () => {
            const kind = toggle.dataset.qualityDetail;
            const items = root.querySelector(`[data-quality-items="${kind}"]`);
            const rows = kind === 'dormant' ? dormantRows : invalidRows;
            const truncated = kind === 'dormant' ? quality.dormant_detail_truncated : quality.detail_truncated;
            const open = items?.classList.toggle('open');
            toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
            toggle.lastElementChild.textContent = `${rows.length}${truncated ? '+' : ''}条 ${open ? '▴' : '▾'}`;
        });
    });
}

function renderWeeklyReportConclusion(data) {
    const root = document.getElementById('weeklyReportConclusion');
    if (!root) return;
    const conclusion = data?.conclusion || {};
    const contributor = conclusion.main_contributor;
    const drag = conclusion.main_drag;
    const details = [];
    if (contributor) details.push(`主要贡献 ${weeklyEscape(contributor.site)} ${weeklyRateHtml(contributor.rate)}`);
    if (drag) details.push(`主要拖累 ${weeklyEscape(drag.site)} ${weeklyRateHtml(drag.rate)}`);
    if (conclusion.settlement_warning) details.push(`<span class="weekly-conclusion-warning">${weeklyEscape(conclusion.settlement_warning)}</span>`);
    root.innerHTML = `<div class="weekly-conclusion-body"><div class="weekly-conclusion-headline">本期趋势：${weeklyEscape(conclusion.headline || '暂无足够数据判断')}</div><div class="weekly-conclusion-detail">${details.join('<span>·</span>')}</div></div>`;
}

function renderWeeklyReportTrend(data) {
    if (typeof echarts === 'undefined') return;
    const rows = Array.isArray(data?.trend) ? data.trend : [];
    const pendingIndex = Number(data?.meta?.settlement?.period_index);
    const pendingLabel = data?.meta?.settlement?.label || '成本待结算，仅供参考';
    const periodLabels = rows.map((row, index) => `${row.period?.label || ''}${index === pendingIndex ? '\n待结算' : ''}`);
    const current = rows[rows.length - 1] || {};
    const previous = rows[rows.length - 2] || current;
    const baseline = rows[0] || current;
    const movement = data?.summary?.movement || {};
    const metrics = [
        {key:'units', label:'销量', color:BI.color('units'), chartId:'weeklyTrendUnitsChart', metaId:'weeklyTrendUnitsMeta', format:value => `${Number(value || 0).toLocaleString('zh-CN')}个`, rate:movement.units_rate, type:'line'},
        {key:'revenue_usd', label:'销售额（USD）', color:BI.color('sales'), chartId:'weeklyTrendRevenueChart', metaId:'weeklyTrendRevenueMeta', format:weeklyFormatUsd, rate:movement.revenue_rate, type:'bar'},
        {key:'profit_cny', label:'利润（CNY）', color:BI.color('profit'), chartId:'weeklyTrendProfitChart', metaId:'weeklyTrendProfitMeta', format:weeklyFormatCny, rate:movement.profit_rate, type:'bar', pending:true},
    ];
    metrics.forEach(metric => {
        const dom = document.getElementById(metric.chartId);
        const meta = document.getElementById(metric.metaId);
        if (!dom || !meta) return;
        const baselineValue = Number(baseline[metric.key] || 0);
        const currentValue = Number(current[metric.key] || 0);
        const cumulativeRate = baselineValue > 0 ? ((currentValue - baselineValue) / baselineValue) * 100 : null;
        const cumulative = metric.pending
            ? '<span class="weekly-flat">累计变化待成本结算</span>'
            : `<span>累计 ${weeklyRateHtml(cumulativeRate, currentValue, baselineValue, metric.format)}</span>`;
        const weekly = metric.pending
            ? '<span class="weekly-flat">环比待成本结算</span>'
            : `<span>环比 ${weeklyRateHtml(metric.rate, currentValue, Number(previous[metric.key] || 0), metric.format)}</span>`;
        meta.innerHTML = `<div class="weekly-trend-label">${metric.label}</div><div class="weekly-trend-value"><div class="weekly-trend-primary"><span class="weekly-trend-prefix">4周起点</span><span>${weeklyEscape(metric.format(baselineValue))} → 本周 ${weeklyEscape(metric.format(currentValue))}</span>${cumulative}</div><div class="weekly-trend-secondary"><span>上周 ${weeklyEscape(metric.format(previous[metric.key]))} → 本周 ${weeklyEscape(metric.format(currentValue))}</span>${weekly}</div></div>`;
        const chart = weeklyReportCharts[metric.key] || echarts.init(dom);
        weeklyReportCharts[metric.key] = chart;
        const values = rows.map((row, index) => metric.pending && index === pendingIndex ? {
            value:Number(row[metric.key] || 0),
            itemStyle:{color:metric.color,opacity:.42,borderColor:metric.color,borderWidth:1,borderType:'dashed'},
        } : Number(row[metric.key] || 0));
        chart.setOption({
            animationDuration:350,
            color:[metric.color],
            tooltip:{trigger:'axis',axisPointer:{type:metric.type === 'bar' ? 'shadow' : 'line'},formatter:params => {
                const item = params?.[0];
                const lines = [item?.axisValueLabel || '', `${item?.marker || ''}${metric.label}：${metric.format(item?.value)}`];
                if (metric.pending && item?.dataIndex === pendingIndex) lines.push(`<span class="weekly-settlement-note">${weeklyEscape(pendingLabel)}</span>`);
                return lines.join('<br>');
            }},
            grid:{left:10,right:12,top:28,bottom:10,containLabel:true},
            xAxis:{type:'category',data:periodLabels,axisTick:{show:false},axisLine:{lineStyle:{color:'#cbd5e1'}},axisLabel:{fontSize:14,fontWeight:700,lineHeight:19,color:'#64748b'}},
            yAxis:{type:'value',scale:metric.type === 'line',splitNumber:3,axisLabel:{fontSize:13,color:'#94a3b8',formatter:value => metric.key === 'units' ? Number(value).toLocaleString() : metric.format(value)},splitLine:{lineStyle:{color:'#e8edf4',type:'dashed'}}},
            series:[metric.type === 'line' ? {type:'line',data:values,symbol:'circle',symbolSize:8,smooth:.18,lineStyle:{width:3},areaStyle:{opacity:.08},label:{show:true,position:'top',fontSize:14,fontWeight:800,color:metric.color,formatter:params => Number(params.value).toLocaleString()}} : {type:'bar',data:values,barMaxWidth:42,itemStyle:{color:metric.color,borderRadius:[3,3,0,0]},label:{show:true,position:'top',fontSize:14,fontWeight:800,color:metric.color,formatter:params => metric.format(params.value)}}],
        }, true);
        chart.resize();
    });
}

function renderWeeklyReportAuAttribution(data) {
    const root = document.getElementById('weeklyReportAuAttribution');
    if (!root) return;
    const info = data?.au_attribution || {};
    if (!info.enabled) {
        root.innerHTML = `<div class="weekly-empty">${weeklyEscape(info.reason || '当前范围暂无 AU 增长归因')}</div>`;
        return;
    }
    const summary = info.summary || {};
    const drivers = weeklyRows(info.drivers);
    const topProducts = weeklyRows(info.top_products);
    const copyTo = weeklyRows(info.copy_to);
    root.innerHTML = `
        <div class="weekly-driver-grid">
            <article class="weekly-driver">
                <div class="weekly-driver-label">AU销量变化</div>
                <div class="weekly-driver-value">${weeklyFormatCount(summary.previous_units)} → ${weeklyFormatCount(summary.current_units)}</div>
                <div class="weekly-driver-sub">较上一周期 ${weeklyRateHtml(summary.unit_rate, summary.current_units, summary.previous_units)}</div>
            </article>
            <article class="weekly-driver">
                <div class="weekly-driver-label">AU销售额变化</div>
                <div class="weekly-driver-value">${weeklyFormatUsd(summary.previous_revenue_usd)} → ${weeklyFormatUsd(summary.current_revenue_usd)}</div>
                <div class="weekly-driver-sub">较上一周期 ${weeklyRateHtml(summary.revenue_rate, summary.current_revenue_usd, summary.previous_revenue_usd, weeklyFormatUsd)}</div>
            </article>
            ${drivers.map(driver => `
                <article class="weekly-driver">
                    <div class="weekly-driver-label">${weeklyEscape(driver.label || '')}</div>
                    <div class="weekly-driver-value">${driver.value == null ? '待验证' : weeklyFormatCount(driver.value)}</div>
                    <div class="weekly-driver-sub">${Number(driver.product_count || 0).toLocaleString()} 个产品${driver.share != null ? ` · 占比 ${weeklyPlainRate(driver.share)}` : ''}${driver.revenue_delta_usd != null ? ` · ${weeklyFormatSigned(driver.revenue_delta_usd, weeklyFormatUsd)}` : ''}</div>
                    <div class="weekly-driver-desc">${weeklyEscape(driver.description || '')}</div>
                </article>
            `).join('')}
        </div>
        ${copyTo.length ? `<div class="weekly-copy-list">${copyTo.map(item => `<div>• ${weeklyEscape(item)}</div>`).join('')}</div>` : ''}
        ${topProducts.length ? `<table class="weekly-mini-table weekly-growth-table"><thead><tr><th>产品</th><th>领星SKU</th><th>运营/店铺</th><th>上架日期</th><th>上期→本期</th><th>增量</th></tr></thead><tbody>${topProducts.map(row => `
            <tr>
                <td>
                    <div class="weekly-growth-product">
                        <span class="weekly-growth-thumb">${row.image_url ? (row.asin ? `<a href="https://www.amazon.com.au/dp/${encodeURIComponent(String(row.asin).trim())}" target="_blank" rel="noopener noreferrer" aria-label="在 Amazon AU 查看 ${weeklyEscape(row.asin)}"><img src="${weeklyEscape(localProductImage(row.image_url, true))}" alt="${weeklyEscape(row.product_name || row.lingxing_sku || row.asin || '产品图片')}" loading="lazy"></a>` : `<img src="${weeklyEscape(localProductImage(row.image_url, true))}" alt="${weeklyEscape(row.product_name || row.lingxing_sku || '产品图片')}" loading="lazy">`) : '<span>无图</span>'}</span>
                        <span class="weekly-growth-product-copy">
                            <strong>${weeklyEscape(row.sku || row.asin || '—')}</strong>
                            <small>${weeklyEscape(row.asin || row.product_name || '—')}</small>
                        </span>
                    </div>
                </td>
                <td>${weeklyEscape(row.lingxing_sku || '—')}</td>
                <td>${weeklyEscape(row.operator || '—')} / ${weeklyEscape(row.shop || '—')}</td>
                <td>${weeklyEscape(row.shelf_date || '—')}</td>
                <td>${weeklyFormatCount(row.previous_units)} → ${weeklyFormatCount(row.current_units)}</td>
                <td>${weeklyFormatSigned(row.delta_units, value => weeklyFormatCount(value))}</td>
            </tr>
        `).join('')}</tbody></table>` : ''}
    `;
}

function renderWeeklyReportActionEffectiveness(data) {
    const root = document.getElementById('weeklyReportActionEffectiveness');
    if (!root) return;
    const info = data?.action_effectiveness || {};
    const items = weeklyRows(info.items);
    if (!items.length) {
        root.innerHTML = `<div class="weekly-empty">${weeklyEscape(info.definition || '本期暂无可归类动作')}</div>`;
        return;
    }
    const sourceSummary = Object.entries(info.source_counts || {})
        .map(([label, count]) => `${weeklyEscape(label)} ${weeklyFormatCount(count, '条')}`)
        .join(' · ');
    root.innerHTML = `
        <div class="weekly-driver-grid" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:12px">
            <article class="weekly-driver">
                <div class="weekly-driver-label">已记录动作</div>
                <div class="weekly-driver-value">${weeklyFormatCount(info.total_actions || 0, '条')}</div>
                <div class="weekly-driver-sub">${sourceSummary || '本期暂无动作来源'}</div>
            </article>
            <article class="weekly-driver">
                <div class="weekly-driver-label">可评估动作</div>
                <div class="weekly-driver-value">${weeklyFormatCount(info.evaluable_actions || 0, '条')}</div>
                <div class="weekly-driver-sub">已关联 ASIN/SKU，并具备前后周期数据</div>
            </article>
            <article class="weekly-driver">
                <div class="weekly-driver-label">改善动作</div>
                <div class="weekly-driver-value">${weeklyFormatCount(info.improved_actions || 0, '条')}</div>
                <div class="weekly-driver-sub">可评估动作改善率 ${weeklyPlainRate(info.improvement_rate)}</div>
            </article>
        </div>
        <div class="weekly-action-effect-grid">
            ${items.map(item => {
                const actionCount = Number(item.action_count || 0);
                const evaluableCount = Number(item.evaluable_count || 0);
                const resultText = evaluableCount
                    ? `涉及 ${Number(item.operator_count || 0)} 个运营 · 销量 ${weeklyFormatSigned(item.unit_delta, value => weeklyFormatCount(value))} · 利润 ${weeklyFormatSigned(item.profit_delta_cny, weeklyFormatCny)}`
                    : `共 ${actionCount} 条记录 · 缺少产品标识或前后周期数据`;
                return `
                    <article class="weekly-action-card">
                        <h4>${weeklyEscape(item.label || '')}</h4>
                        <div class="metric">${evaluableCount ? weeklyPlainRate(item.improvement_rate) : '待评估'} <small>${evaluableCount ? `${Number(item.improved_count || 0)}/${evaluableCount} 条改善` : `0/${actionCount} 可评估`}</small></div>
                        <div class="sub">${resultText}</div>
                        ${weeklyRows(item.examples).length ? `<div class="sub">${weeklyRows(item.examples).map(example => `[${weeklyEscape(example.source || '运营反馈')}] ${weeklyEscape(example.operator)}：${weeklyEscape(example.summary)}`).join('<br>')}</div>` : ''}
                    </article>
                `;
            }).join('')}
        </div>
    `;
}

function renderWeeklyReportBatchTrendLegacy(data) {
    const root = document.getElementById('weeklyReportBatchTrend');
    if (!root) return;
    const info = data?.new_product_batches || {};
    const rows = weeklyRows(info.items);
    if (!info.enabled || !rows.length) {
        root.innerHTML = `<div class="weekly-empty">${weeklyEscape(info.reason || '当前范围暂无新品批次数据')}</div>`;
        return;
    }
    const totalCurrentUnits = rows.reduce((sum, row) => sum + Number(row.current_7d_units || 0), 0);
    const recentWindowStart = Math.max(0, rows.length - 6);
    const olderRows = rows.slice(0, recentWindowStart);
    const olderCurrentUnits = olderRows.reduce((sum, row) => sum + Number(row.current_7d_units || 0), 0);
    const earliestActive = rows.find(row => Number(row.current_7d_units || 0) > 0);
    const leadingCohort = rows.reduce((best, row) => Number(row.current_7d_units || 0) > Number(best?.current_7d_units || 0) ? row : best, null);
    const recentStartCohort = rows[recentWindowStart]?.cohort || '';
    const olderShare = totalCurrentUnits > 0 ? olderCurrentUnits / totalCurrentUnits * 100 : 0;
    const rateTone = (value, healthy, warning) => {
        const rate = Number(value || 0);
        return rate >= healthy ? 'tone-success' : rate >= warning ? 'tone-warning' : 'tone-danger';
    };
    const summaryParts = [
        earliestActive ? `当前近7天销量最早追溯至 <strong>${weeklyEscape(earliestActive.cohort)}</strong> 批次` : '',
        olderRows.length ? `<strong>${weeklyEscape(recentStartCohort)}</strong> 以前批次仍贡献 <strong>${weeklyFormatCount(olderCurrentUnits)}</strong>（${weeklyPlainRate(olderShare)}）` : '',
        leadingCohort ? `当前主力批次 <strong>${weeklyEscape(leadingCohort.cohort)}</strong>：${weeklyFormatCount(leadingCohort.current_7d_units)}（${weeklyPlainRate(leadingCohort.current_7d_share)}${leadingCohort.contribution_lift == null ? '' : `，效率 ${Number(leadingCohort.contribution_lift).toFixed(1)}x`}）` : '',
    ].filter(Boolean);
    const latestCohort = rows[rows.length - 1];
    const topContributionRows = [...rows]
        .filter(row => Number(row.current_7d_units || 0) > 0)
        .sort((a, b) => Number(b.current_7d_units || 0) - Number(a.current_7d_units || 0))
        .slice(0, 3)
        .sort((a, b) => String(a.cohort || '').localeCompare(String(b.cohort || '')));
    const totalListed = rows.reduce((sum, row) => sum + Number(row.listed_count || 0), 0);
    const topContributionUnits = topContributionRows.reduce((sum, row) => sum + Number(row.current_7d_units || 0), 0);
    const topContributionShare = topContributionRows.reduce((sum, row) => sum + Number(row.current_7d_share || 0), 0);
    const topListedShare = totalListed > 0
        ? topContributionRows.reduce((sum, row) => sum + Number(row.listed_count || 0), 0) / totalListed * 100
        : 0;
    const topContributionEfficiency = topListedShare > 0 ? topContributionShare / topListedShare : null;
    const topContributionCohorts = topContributionRows.map(row => row.cohort).filter(Boolean).join('、');
    const contributionVerdict = topContributionEfficiency == null
        ? '当前贡献主要由大批次的产品规模推动。'
        : topContributionEfficiency >= 1.1
            ? `其已上架规模占比 ${weeklyPlainRate(topListedShare)}，组合效率 ${topContributionEfficiency.toFixed(1)}x，规模之外仍有单位效率增益。`
            : topContributionEfficiency < 0.9
                ? `其已上架规模占比 ${weeklyPlainRate(topListedShare)}，组合效率 ${topContributionEfficiency.toFixed(1)}x，贡献主要来自较大的产品基数。`
                : `其已上架规模占比 ${weeklyPlainRate(topListedShare)}，组合效率 ${topContributionEfficiency.toFixed(1)}x，贡献与产品基数基本匹配。`;
    const firstSaleRows = rows.filter(row => row.avg_first_sale_days != null && Number(row.first_sale_count || 0) >= 30);
    const recentFirstSaleRows = firstSaleRows.slice(-3);
    const previousFirstSaleRows = firstSaleRows.slice(-6, -3);
    const averageDays = items => items.length
        ? items.reduce((sum, row) => sum + Number(row.avg_first_sale_days || 0), 0) / items.length
        : null;
    const recentFirstSaleDays = averageDays(recentFirstSaleRows);
    const previousFirstSaleDays = averageDays(previousFirstSaleRows);
    const firstSaleDelta = recentFirstSaleDays != null && previousFirstSaleDays != null
        ? previousFirstSaleDays - recentFirstSaleDays
        : null;
    const latestFirstSaleRow = recentFirstSaleRows[recentFirstSaleRows.length - 1];
    const batchInsights = [
        {
            index: '01', label: '成功率口径',
            title: '观察时间越长，累计成功率越有利',
            text: latestCohort
                ? `老批次拥有更长的出单沉淀期；最新 ${weeklyEscape(latestCohort.cohort)} 批次当前为 ${weeklyPlainRate(latestCohort.full_chain_rate)}，应结合批次成熟度持续观察，不能直接与老批次横向排名。`
                : '老批次拥有更长的出单沉淀期，新旧批次不能只按当前成功率直接排名。',
            tone: 'caution',
        },
        {
            index: '02', label: '近7天贡献',
            title: topContributionCohorts ? `${weeklyEscape(topContributionCohorts)} 是当前主力批次` : '当前贡献批次仍待形成',
            text: topContributionRows.length
                ? `合计贡献 ${weeklyFormatCount(topContributionUnits)}，占展示批次近7天销量 ${weeklyPlainRate(topContributionShare)}。${contributionVerdict}`
                : '当前没有可用于拆解批次贡献的近7天销量。',
            tone: 'brand',
        },
        {
            index: '03', label: '首次售卖速度',
            title: firstSaleDelta != null && firstSaleDelta > 0
                ? `最近3批平均缩短 ${firstSaleDelta.toFixed(1)} 天`
                : '上架后首次售卖速度仍需持续观察',
            text: recentFirstSaleDays != null && previousFirstSaleDays != null
                ? `最近3批平均 ${recentFirstSaleDays.toFixed(1)} 天，前3批平均 ${previousFirstSaleDays.toFixed(1)} 天；${latestFirstSaleRow ? `最新成熟批次 ${weeklyEscape(latestFirstSaleRow.cohort)} 为 ${Number(latestFirstSaleRow.avg_first_sale_days).toFixed(1)} 天。` : ''}`
                : '需至少形成前后各3个、首售样本不少于30个的成熟批次后再判断趋势。',
            tone: 'success',
        },
    ];
    root.innerHTML = `
        ${summaryParts.length ? `<div class="weekly-batch-summary">${summaryParts.join(' · ')}</div>` : ''}
        <div class="weekly-batch-scroll"><table class="weekly-batch-table">
            <thead><tr><th>开品批次</th><th>开品SKU</th><th>平均发货/建链</th><th>平均首次售卖</th><th>近7天真实贡献 <span class="weekly-metric-help" title="该批次产品在报告截止日前7个自然日的真实销量；贡献占比=该批次近7天销量÷全部展示批次近7天销量，全部批次合计100%。数据源：sale_all。">?</span></th><th>全链路成功率 <span class="weekly-metric-help" title="截至报告日累计出过单的SKU数÷开品SKU数。例如开品100个、其中90个产品出过单，成功率为90%。">?</span></th><th>效率倍数 <span class="weekly-metric-help" title="近7天贡献占比÷已上架SKU占比。大于1表示该批次用更少的上架SKU贡献了更高的近7天销量；等于1表示贡献与上架规模相当。">?</span></th><th>头部率 <span class="weekly-metric-help" title="计算：头部SKU数÷上架满30天SKU数。头部SKU=从shelf_date起30天内全站点累计销量≥30个；销量来自sale_all，上架日期优先取new_arrival_monitoring_history.shelf_date，其次puhuo_listing_grade_snapshot.shelf_date。">?</span></th><th>首30天SKU均销量 <span class="weekly-metric-help" title="计算：所有上架满30天SKU从shelf_date起第0-29天的累计销量÷上架满30天SKU数。不是本月销量，也不是滚动近30天日均。数据源：sale_all与shelf_date。">?</span></th><th>判断</th></tr></thead>
            <tbody>${rows.map((row, index) => {
                const judgment = row.judgment || '样本不足';
                const judgmentTone = `tone-${row.judgment_tone || 'muted'}`;
                const judgmentFactors = Array.isArray(row.judgment_factors)
                    ? row.judgment_factors.slice(0, 3)
                    : [];
                const judgmentEvidence = judgmentFactors.map(factor => {
                    const factorTone = `tone-${factor?.tone || 'muted'}`;
                    return `<span class="weekly-judgment-factor ${factorTone}">${weeklyEscape(factor?.label || '')}</span>`;
                }).join('');
                const rowTone = judgmentTone === 'tone-success'
                    ? 'batch-row-positive'
                    : judgmentTone === 'tone-danger'
                        ? 'batch-row-danger'
                        : judgmentTone === 'tone-warning'
                            ? 'batch-row-warning'
                            : 'batch-row-neutral';
                const liftTone = row.contribution_lift == null
                    ? 'tone-muted'
                    : Number(row.contribution_lift) >= 1.2
                        ? 'tone-success'
                        : Number(row.contribution_lift) >= 0.8
                            ? 'tone-warning'
                            : 'tone-danger';
                const headTone = Number(row.head_count || 0) > 0 ? 'tone-brand' : 'tone-muted';
                return `<tr class="${rowTone}">
                    <td><div class="weekly-name-main">${weeklyEscape(row.cohort || '—')}</div></td>
                    <td>${Number(row.opening_count || 0).toLocaleString()}</td>
                    <td><span class="weekly-batch-metric tone-info">${row.avg_ship_days == null ? '暂无发货' : `${Number(row.avg_ship_days).toFixed(1)}天`}</span></td>
                    <td><span class="weekly-batch-metric ${row.avg_first_sale_days == null ? 'tone-muted' : Number(row.avg_first_sale_days) <= 7 ? 'tone-success' : Number(row.avg_first_sale_days) <= 14 ? 'tone-warning' : 'tone-danger'}">${row.avg_first_sale_days == null ? '暂无首单' : `${Number(row.avg_first_sale_days).toFixed(1)}天`}</span></td>
                    <td><span class="weekly-batch-contribution">${weeklyFormatCount(row.current_7d_units || 0)} · ${weeklyPlainRate(row.current_7d_share)}</span></td>
                    <td><span class="weekly-batch-metric ${Number(row.opening_count || 0) ? rateTone(row.full_chain_rate, 70, 50) : 'tone-muted'}">${weeklyPlainRate(row.full_chain_rate)}</span></td>
                    <td><span class="weekly-batch-metric ${liftTone}">${row.contribution_lift == null ? '—' : `${Number(row.contribution_lift).toFixed(1)}x`}</span></td>
                    <td><span class="weekly-batch-metric ${headTone}">${weeklyPlainRate(row.head_rate)}</span></td>
                    <td><span class="weekly-batch-metric ${row.avg_30d_units == null ? 'tone-muted' : Number(row.avg_30d_units) >= 10 ? 'tone-success' : Number(row.avg_30d_units) >= 5 ? 'tone-warning' : 'tone-danger'}">${row.avg_30d_units == null ? '观察期不足' : weeklyFormatCount(row.avg_30d_units)}</span></td>
                    <td>
                        <div class="weekly-judgment-stack" title="${weeklyEscape(row.judgment_detail || '')}">
                            <span class="weekly-batch-judgment ${judgmentTone}">${weeklyEscape(judgment)}</span>
                            ${judgmentEvidence ? `<div class="weekly-judgment-factors">${judgmentEvidence}</div>` : ''}
                        </div>
                    </td>
                </tr>`;
            }).join('')}</tbody>
        </table></div>
        <div class="weekly-batch-insights" aria-label="新品批次经营解读">
            ${batchInsights.map(insight => `
                <article class="weekly-batch-insight tone-${insight.tone}">
                    <div class="weekly-batch-insight-head"><span>${insight.index}</span>${insight.label}</div>
                    <strong>${insight.title}</strong>
                    <p>${insight.text}</p>
                </article>
            `).join('')}
        </div>
    `;
}

function renderWeeklyReportBatchTrend(data) {
    const root = document.getElementById('weeklyReportBatchTrend');
    if (!root) return;
    const info = data?.new_product_batches || {};
    const rows = weeklyRows(info.items);
    if (!info.enabled || !rows.length) {
        root.innerHTML = `<div class="weekly-empty">${weeklyEscape(info.reason || '当前范围暂无新品批次数据')}</div>`;
        return;
    }
    const successRateTone = value => {
        if (value == null) return 'tone-muted';
        const rate = Number(value);
        if (rate <= 0) return 'tone-danger';
        return rate >= 40 ? 'tone-success' : rate >= 25 ? 'tone-brand' : 'tone-warning';
    };
    const headRateTone = value => {
        if (value == null) return 'tone-muted';
        const rate = Number(value);
        if (rate <= 0) return 'tone-danger';
        return rate >= 5 ? 'tone-success' : rate >= 2 ? 'tone-brand' : 'tone-warning';
    };
    const rateCell = (row, days) => {
        const rate = row[`success_${days}d_rate`];
        const success = Number(row[`success_${days}d_count`] || 0);
        const eligible = Number(row[`eligible_${days}d_count`] || 0);
        const threshold = days === 30
            ? 'AU累计≥3单，其他站点累计≥5单'
            : days === 60
                ? 'AU累计≥6单，其他站点累计≥10单'
                : 'AU累计≥9单，其他站点累计≥15单';
        return `<span class="weekly-batch-metric ${successRateTone(rate)}" title="D${days}成功SKU ${success}/${eligible}；${threshold}">${rate == null ? '观察期未满' : weeklyPlainRate(rate)}</span>`;
    };
    const head90Cell = row => {
        const rate = row.head_90d_rate;
        const head = Number(row.head_90d_count || 0);
        const eligible = Number(row.eligible_90d_count || 0);
        return `<span class="weekly-batch-metric ${headRateTone(rate)}" title="D90头部SKU ${head}/${eligible}；AU日均≥0.5单（90天≥45单），其他站点日均≥1单（90天≥90单）">${rate == null ? '观察期未满' : weeklyPlainRate(rate)}</span>`;
    };
    const advice = info.director_advice || {};
    const latestMature = [...rows].reverse().find(row => Number(row.eligible_30d_count || 0) >= 30);
    const matureBefore = latestMature
        ? rows.filter(row => row !== latestMature && Number(row.eligible_30d_count || 0) >= 30).slice(-3)
        : [];
    const baseline = matureBefore.length
        ? matureBefore.reduce((sum, row) => sum + Number(row.success_30d_rate || 0), 0) / matureBefore.length
        : null;
    const delta = latestMature && baseline != null ? Number(latestMature.success_30d_rate || 0) - baseline : null;
    const contributionLeaders = [...rows]
        .filter(row => Number(row.current_7d_units || 0) > 0)
        .sort((a, b) => Number(b.current_7d_units || 0) - Number(a.current_7d_units || 0))
        .slice(0, 3);
    const speedRows = rows.filter(row => row.avg_first_sale_days != null && Number(row.first_sale_count || 0) >= 30).slice(-3);
    const speedAverage = speedRows.length
        ? speedRows.reduce((sum, row) => sum + Number(row.avg_first_sale_days || 0), 0) / speedRows.length
        : null;
    root.innerHTML = `
        <div class="weekly-batch-summary"><strong>总监结论：</strong>${weeklyEscape(advice.headline || '等待成熟批次')} · ${weeklyEscape(advice.summary || '')}</div>
        <div class="weekly-batch-scroll"><table class="weekly-batch-table">
            <thead><tr>
                <th>上架批次</th><th>有效上架SKU</th>
                <th>D30成功率 <span class="weekly-metric-help" title="首次上架后满30天的SKU中，AU累计销量≥3单、其他站点累计销量≥5单的比例；D60门槛为AU≥6单/其他≥10单，D90门槛为AU≥9单/其他≥15单。">?</span></th>
                <th>D60成功率</th><th>D90成功率</th><th>D90头部率 <span class="weekly-metric-help" title="已上架满90天的SKU中，90天销量达到头部门槛的比例；AU日均≥0.5单，其他站点日均≥1单，任一站点达标即计入。">?</span></th><th>平均首次售卖</th>
                <th>近7天贡献 <span class="weekly-metric-help" title="该上架批次近7天真实销量及其占全部展示批次销量的比例。">?</span></th>
                <th>主要站点</th><th>样本状态</th><th>总监判断</th>
            </tr></thead>
            <tbody>${rows.map(row => {
                const judgmentTone = `tone-${row.judgment_tone || 'muted'}`;
                const factors = weeklyRows(row.judgment_factors).map(factor => `<span class="weekly-judgment-factor tone-${factor.tone || 'muted'}">${weeklyEscape(factor.label || '')}</span>`).join('');
                return `<tr>
                    <td><div class="weekly-name-main">${weeklyEscape(row.cohort || '—')}</div></td>
                    <td>${Number(row.listed_count || 0).toLocaleString()}</td>
                    <td>${rateCell(row, 30)}</td><td>${rateCell(row, 60)}</td><td>${rateCell(row, 90)}</td><td>${head90Cell(row)}</td>
                    <td><span class="weekly-batch-metric ${row.avg_first_sale_days == null ? 'tone-muted' : Number(row.avg_first_sale_days) <= 14 ? 'tone-success' : 'tone-warning'}">${row.avg_first_sale_days == null ? '暂无首单' : `${Number(row.avg_first_sale_days).toFixed(1)}天`}</span></td>
                    <td><span class="weekly-batch-contribution">${weeklyFormatCount(row.current_7d_units || 0)} · ${weeklyPlainRate(row.current_7d_share)}</span></td>
                    <td>${row.main_sales_site ? `<span class="weekly-batch-judgment tone-info">${weeklyEscape(row.main_sales_site)}</span>` : '—'}</td>
                    <td><span class="weekly-batch-judgment ${row.sample_status === '正式判断' ? 'tone-success' : row.sample_status === '样本不足' ? 'tone-muted' : 'tone-warning'}">${weeklyEscape(row.sample_status || '观察期不足')}</span></td>
                    <td><div class="weekly-judgment-stack" title="${weeklyEscape(row.judgment_detail || '')}"><span class="weekly-batch-judgment ${judgmentTone}">${weeklyEscape(row.judgment || '观察期不足')}</span>${factors ? `<div class="weekly-judgment-factors">${factors}</div>` : ''}</div></td>
                </tr>`;
            }).join('')}</tbody>
        </table></div>
        <div class="weekly-batch-insights" aria-label="运营总监建议">
            <article class="weekly-batch-insight tone-brand"><div class="weekly-batch-insight-head"><span>01</span>D30趋势</div><strong>${latestMature ? `${weeklyEscape(latestMature.cohort)} 为 ${weeklyPlainRate(latestMature.success_30d_rate)}` : '暂无成熟批次'}</strong><p>${delta == null ? '需形成当前批次和至少一个历史成熟批次后再判断。' : `较前3个成熟批次均值${delta >= 0 ? '提高' : '下降'} ${Math.abs(delta).toFixed(1)} 个百分点。`}</p></article>
            <article class="weekly-batch-insight tone-caution"><div class="weekly-batch-insight-head"><span>02</span>当前贡献</div><strong>${contributionLeaders.length ? contributionLeaders.map(row => weeklyEscape(row.cohort)).join('、') : '暂无贡献批次'}</strong><p>${contributionLeaders.length ? `前三批次合计贡献 ${weeklyFormatCount(contributionLeaders.reduce((sum, row) => sum + Number(row.current_7d_units || 0), 0))}，优先保护库存并复盘可复制品类。` : '当前没有可拆解的近7天销量。'}</p></article>
            <article class="weekly-batch-insight tone-success"><div class="weekly-batch-insight-head"><span>03</span>总监动作</div><strong>${speedAverage == null ? '首售速度样本待成熟' : `最近成熟批次平均首售 ${speedAverage.toFixed(1)} 天`}</strong><p>${weeklyRows(advice.actions).map(item => weeklyEscape(item)).join('；') || '待D30样本成熟后形成明确动作。'}</p></article>
        </div>`;
}

function weeklyDetailName(row, dimension) {
    if (dimension === 'site') return [row.site, '站点汇总'];
    if (dimension === 'operator') return [row.operator, row.team];
    return [row.shop, `${row.operator || '未分配'} · ${row.team || '未分配'}`];
}

function renderWeeklyReportDetails() {
    const root = document.getElementById('weeklyReportDetailTable');
    if (!root) return;
    const rows = weeklyReportData?.details?.[weeklyReportDimension] || [];
    if (!rows.length) {
        root.innerHTML = '<div class="weekly-empty">当前范围暂无周度经营明细</div>';
        return;
    }
    root.innerHTML = `<table class="weekly-table"><thead><tr><th>${weeklyReportDimension === 'site' ? '站点' : weeklyReportDimension === 'operator' ? '运营' : '店铺'}</th><th>近7天销量（个）</th><th>较上一周期</th><th>近7天销售额</th><th>较上一周期</th><th>近7天利润</th><th>较上一周期</th></tr></thead><tbody>${rows.map(row => {
        const [name, sub] = weeklyDetailName(row, weeklyReportDimension);
        return `<tr><td><div class="weekly-name-main">${weeklyEscape(name)}</div><div class="weekly-name-sub">${weeklyEscape(sub)}</div></td><td>${Number(row.current?.units || 0).toLocaleString()}</td><td>${weeklyRateHtml(row.movement?.units_rate, row.current?.units, row.previous?.units)}</td><td>${weeklyFormatUsd(row.current?.revenue_usd)}</td><td>${weeklyRateHtml(row.movement?.revenue_rate, row.current?.revenue_usd, row.previous?.revenue_usd, weeklyFormatUsd)}</td><td>${weeklyFormatCny(row.current?.profit_cny)}</td><td>${weeklyRateHtml(row.movement?.profit_rate, row.current?.profit_cny, row.previous?.profit_cny, weeklyFormatCny)}</td></tr>`;
    }).join('')}</tbody></table>`;
}

function weeklyIssueMetric(previous, current, formatter, rate, tone = 'normal') {
    const previousText = previous == null ? '—' : formatter(previous);
    const currentText = current == null ? '—' : formatter(current);
    let comparison = '无可比基期';
    let toneClass = 'neutral';
    if (rate != null && Number.isFinite(Number(rate))) {
        const value = Number(rate);
        comparison = `${value > 0 ? '↑' : value < 0 ? '↓' : ''}${Math.abs(value).toFixed(1)}%`;
        if (value !== 0 && tone !== 'neutral') {
            const isGood = tone === 'inverse' ? value < 0 : value > 0;
            toneClass = isGood ? 'good' : 'bad';
        }
    }
    return `<div class="weekly-issue-values"><span>${weeklyEscape(previousText)}</span><b>→</b><strong>${weeklyEscape(currentText)}</strong></div><div class="weekly-issue-rate ${toneClass}">${weeklyEscape(comparison)}</div>`;
}

function weeklyIssueAcos(ads = {}) {
    const previous = ads.previous?.acos;
    const current = ads.current?.acos;
    const delta = ads.movement?.acos_delta_pp;
    const previousText = previous == null ? '—' : `${Number(previous).toFixed(1)}%`;
    const currentText = current == null ? '—' : `${Number(current).toFixed(1)}%`;
    const deltaText = delta == null ? '无可比基期' : `${Number(delta) > 0 ? '↑' : Number(delta) < 0 ? '↓' : ''}${Math.abs(Number(delta)).toFixed(1)}个百分点`;
    const toneClass = delta == null || Number(delta) === 0 ? 'neutral' : Number(delta) < 0 ? 'good' : 'bad';
    return `<div class="weekly-issue-values"><span>${previousText}</span><b>→</b><strong>${currentText}</strong></div><div class="weekly-issue-rate ${toneClass}">${deltaText}</div>`;
}

function renderWeeklyReportLists(data) {
    const issuesRoot = document.getElementById('weeklyReportIssues');
    const issues = Array.isArray(data?.issues) ? data.issues : [];
    if (!issuesRoot) return;
    if (!issues.length) {
        issuesRoot.innerHTML = '<div class="weekly-empty">本期暂无利润下降项</div>';
        return;
    }
    issuesRoot.innerHTML = `<div class="weekly-issues-table-wrap"><table class="weekly-issues-table">
        <thead><tr>
            <th>运营 / 诊断</th>
            <th>销量</th>
            <th>销售额</th>
            <th>利润</th>
            <th>广告花费</th>
            <th>广告销售额</th>
            <th>ACOS</th>
            <th>广告订单</th>
        </tr></thead>
        <tbody>${issues.map(row => {
            const current = row.current || {};
            const previous = row.previous || {};
            const movement = row.movement || {};
            const ads = row.ads || {};
            const currentAds = ads.current || {};
            const previousAds = ads.previous || {};
            const adMovement = ads.movement || {};
            return `<tr>
                <td>
                    <div class="weekly-name-main">${weeklyEscape(row.operator)}</div>
                    <div class="weekly-issue-diagnosis">${weeklyEscape(row.diagnosis || row.reason || '利润较上一周期下降')}</div>
                    <div class="weekly-issue-action">建议：${weeklyEscape(row.suggested_action || '复核经营与广告变化')}</div>
                </td>
                <td>${weeklyIssueMetric(previous.units, current.units, value => `${Number(value || 0).toLocaleString()}个`, movement.units_rate)}</td>
                <td>${weeklyIssueMetric(previous.revenue_usd, current.revenue_usd, weeklyFormatUsd, movement.revenue_rate)}</td>
                <td>${weeklyIssueMetric(previous.profit_cny, current.profit_cny, weeklyFormatCny, movement.profit_rate)}</td>
                <td>${weeklyIssueMetric(previousAds.cost_usd, currentAds.cost_usd, weeklyFormatUsd, adMovement.cost_rate, 'neutral')}</td>
                <td>${weeklyIssueMetric(previousAds.ad_sales_usd, currentAds.ad_sales_usd, weeklyFormatUsd, adMovement.ad_sales_rate)}</td>
                <td>${weeklyIssueAcos(ads)}</td>
                <td>${weeklyIssueMetric(previousAds.ad_orders, currentAds.ad_orders, value => `${Number(value || 0).toLocaleString()}单`, adMovement.ad_orders_rate)}</td>
            </tr>`;
        }).join('')}</tbody>
    </table></div>`;
}
function weeklyScopeLabel(meta = {}) {
    const labels = {all:'全部业务', jp:'精铺', ph:'铺货', 'ph-au':'铺货-澳洲', emag:'eMAG'};
    return meta.shop && meta.shop !== 'all' ? meta.shop : `${labels[meta.group_type] || '全部业务'} · 全部站点`;
}

async function renderWeeklyReportDashboard(force = false) {
    const status = document.getElementById('weeklyReportStatus');
    if (weeklyReportData && !force) {
        renderWeeklyReportConclusion(weeklyReportData); renderWeeklyReportKpis(weeklyReportData); renderWeeklyReportQuality(weeklyReportData); renderWeeklyReportTrend(weeklyReportData); renderWeeklyReportAuAttribution(weeklyReportData); renderWeeklyReportActionEffectiveness(weeklyReportData); renderWeeklyReportBatchTrend(weeklyReportData); renderWeeklyReportDetails(); renderWeeklyReportLists(weeklyReportData);
        return;
    }
    if (weeklyReportLoadingPromise && !force) return weeklyReportLoadingPromise;
    if (status) status.innerHTML = '<span class="weekly-report-chip">加载中</span>';
    document.querySelectorAll('#weekly-report-dashboard .weekly-error').forEach(node => node.remove());
    const requestToken = ++weeklyReportRequestToken;
    const params = new URLSearchParams({ group_type: currentGroupType, shop: currentShop || '', include_batches: 'false' });
    weeklyReportLoadingPromise = (async () => {
        try {
            const response = await fetch(`${WEEKLY_REPORT_API}?${params.toString()}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const payload = await response.json();
            await preloadProductImageFields(payload, ['image_url'], AUTH.fetch.bind(AUTH));
            if (requestToken !== weeklyReportRequestToken) return;
            weeklyReportData = payload;
            const periods = weeklyReportData.periods || [];
            const current = periods[periods.length - 1] || {};
            const meta = weeklyReportData.meta || {};
            const subtitle = document.getElementById('weeklyReportSubtitle');
            if (subtitle) subtitle.textContent = `${current.start || '—'} 至 ${current.end || '—'} · 近7天数据 · 截止 ${meta.latest_date || current.end || '—'}`;
            if (status) status.innerHTML = [
                `<span class="weekly-report-chip">${weeklyEscape(weeklyScopeLabel(meta))}</span>`,
                `<span class="weekly-report-chip">已剔除 ${weeklyEscape((meta.excluded_operators || []).join('、') || '—')}</span>`,
                `<span class="weekly-report-chip">销售额 USD · 利润 CNY · ${weeklyEscape(meta.exchange_rate_label || '按月汇率')}</span>`,
                `<span class="weekly-report-chip pending">${weeklyEscape(meta.settlement?.label || '成本待结算，仅供参考')}</span>`,
            ].join('');
            renderWeeklyReportKpis(weeklyReportData);
            renderWeeklyReportQuality(weeklyReportData);
            renderWeeklyReportConclusion(weeklyReportData);
            renderWeeklyReportTrend(weeklyReportData);
            renderWeeklyReportAuAttribution(weeklyReportData);
            renderWeeklyReportActionEffectiveness(weeklyReportData);
            renderWeeklyReportBatchTrend(weeklyReportData);
            renderWeeklyReportDetails();
            renderWeeklyReportLists(weeklyReportData);
            updateRefreshTime();
            loadWeeklyReportBatches(requestToken, force);
        } catch (error) {
            weeklyReportData = null;
            const shell = document.querySelector('#weekly-report-dashboard .weekly-report-shell');
            if (shell) shell.insertAdjacentHTML('beforeend', `<div class="weekly-error">周报加载失败：${weeklyEscape(error.message || error)}。请点击顶部“刷新数据”重试。</div>`);
            if (status) status.innerHTML = '<strong>加载失败</strong>请刷新后重试';
        } finally {
            weeklyReportLoadingPromise = null;
        }
    })();
    return weeklyReportLoadingPromise;
}

async function loadWeeklyReportBatches(requestToken, force = false) {
    if (weeklyReportBatchLoadingPromise && weeklyReportBatchRequestToken === requestToken && !force) {
        return weeklyReportBatchLoadingPromise;
    }
    weeklyReportBatchRequestToken = requestToken;
    const root = document.getElementById('weeklyReportBatchTrend');
    if (root) root.innerHTML = '<div class="weekly-empty">新品批次数据加载中...</div>';
    const params = new URLSearchParams({ group_type: currentGroupType, shop: currentShop || '' });
    weeklyReportBatchLoadingPromise = (async () => {
        try {
            const response = await fetch(`${WEEKLY_REPORT_BATCH_API}?${params.toString()}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const batches = await response.json();
            if (requestToken !== weeklyReportRequestToken || !weeklyReportData) return;
            weeklyReportData.new_product_batches = batches;
            renderWeeklyReportBatchTrend(weeklyReportData);
        } catch (error) {
            if (requestToken === weeklyReportRequestToken && root) {
                root.innerHTML = `<div class="weekly-error">新品批次加载失败：${weeklyEscape(error.message || error)}</div>`;
            }
        } finally {
            if (weeklyReportBatchRequestToken === requestToken) weeklyReportBatchLoadingPromise = null;
        }
    })();
    return weeklyReportBatchLoadingPromise;
}

document.getElementById('weeklyReportDimension')?.addEventListener('click', event => {
    const button = event.target.closest('button[data-dimension]');
    if (!button) return;
    weeklyReportDimension = button.dataset.dimension;
    document.querySelectorAll('#weeklyReportDimension button').forEach(item => item.classList.toggle('active', item === button));
    renderWeeklyReportDetails();
});

window.addEventListener('resize', () => {
    Object.values(weeklyReportCharts).forEach(chart => chart?.resize());
});

function _setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
}

function _fmtPct(v) {
    const n = Number(v || 0);
    return `${n.toFixed(1)}%`;
}

function _fmtUsdPlain(v) {
    return '$' + Number(v || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
}

function _fmtCnyPlain(v) {
    return '¥' + Number(v || 0).toLocaleString('zh-CN', { maximumFractionDigits: 0 });
}

async function renderEmagDashboard() {
    setEmagMode(true);
        setMemberMode(false);
    const root = document.getElementById('emag-dashboard');
    if (root) root.classList.add('skeleton-loading');
    try {
        const resp = await fetch(`/api/emag-bi-summary?weekly_report=true&_t=${Date.now()}`);
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const d = await resp.json();
        if (!d.report_start_date || !d.report_end_date || !Array.isArray(d.weekly) || d.weekly.length !== 4) {
            throw new Error('周报接口尚未更新，请完成后端更新后刷新页面');
        }


        _setText('emag-refresh-time', `${d.operator || '演示人员003'} · ${d.account || 'Wear wag'} · ${(d.sites || ['eMAG.ro']).join(' / ')} · 更新 ${new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}`);
        const emRoot = document.getElementById('emag-root');
        const P = d.params || {};
        const eI = v => Math.round(Number(v || 0)).toLocaleString('zh-CN');
        const eU = v => '$' + (Math.round(Number(v || 0) * 100) / 100).toLocaleString('en-US');
        const eC = v => '¥' + (Math.round(Number(v || 0) * 100) / 100).toLocaleString('zh-CN');
        const eN = v => String(v || '0');
        const mg = q => Number(q || 0) >= 40 ? '#15803d' : Number(q || 0) >= 20 ? '#1d4ed8' : '#c2410c';
        const trendRows = Array.isArray(d.weekly) ? d.weekly : [];
        const weeklyRows = trendRows.slice().reverse();
        const reportRange = `${d.report_start_date} 至 ${d.report_end_date}`;
        const productRows = Array.isArray(d.by_product) ? d.by_product : [];
        const daysSince = d.days_since_first_sale != null ? d.days_since_first_sale : d.sale_days;
        const tmax = Math.max(1, ...trendRows.map(t => Number(t.units || 0)));
        const activeListingText = d.active_listing_count == null ? '-' : eI(d.active_listing_count);
        const activeListingSub = d.active_listing_count == null
            ? `暂无在线状态表 · 近四周出单SKU ${eI(d.sold_product_count)}`
            : `eMAG listing 快照 · 近四周出单SKU ${eI(d.sold_product_count)}`;

        const kpis = `<div class="em-kpis">
            <div class="em-kpi"><div class="lbl"><i class="bi-dot is-units"></i>近四周销量</div><div class="val bi-val-units">${eI(d.units_total)}</div><div class="sub">${reportRange}</div></div>
            <div class="em-kpi"><div class="lbl"><i class="bi-dot is-sales"></i>近四周销售额</div><div class="val bi-val-sales">${eU(d.sales_usd_total)}</div><div class="sub">${eN(d.sales_native_text)}</div></div>
            <div class="em-kpi"><div class="lbl"><i class="bi-dot is-profit"></i>近四周利润</div><div class="val bi-val-profit">${eC(d.profit_cny_total)}</div><div class="sub">最近一周 ${eC(d.profit_cny_7d)}</div></div>
            <div class="em-kpi"><div class="lbl">毛利率</div><div class="val">${d.margin_pct || 0}%</div><div class="sub">佣金${P.COMM != null ? (P.COMM * 100).toFixed(0) : '-'}% · FBE按币种</div></div>
            <div class="em-kpi"><div class="lbl">在售链接</div><div class="val">${activeListingText}</div><div class="sub">${activeListingSub}</div></div>
            <div class="em-kpi"><div class="lbl">首次出单</div><div class="val" style="font-size:19px">${d.first_sale_date || '-'}</div><div class="sub">${daysSince != null ? daysSince + '天前' : ''}</div></div>
        </div>`;

        const trend = `<div class="em-card"><h3>近四周销量趋势 · 每期 7 天</h3><div class="em-trend">` +
            (trendRows.length ? trendRows.map(t => `<div class="em-bar" style="height:${Math.round(Number(t.units || 0) / tmax * 100)}%"><span>${eI(t.units)}</span><small>${t.start_date.slice(5)}～${t.end_date.slice(5)}</small></div>`).join('') : '<span style="color:#9ca3af">暂无趋势数据</span>') +
            `</div></div>`;

        const weekly = `<div class="em-card"><h3>每周 P&amp;L · ${reportRange}</h3><div style="overflow:auto;max-height:320px;"><table>
            <tr><th>周区间</th><th>销量</th><th>原币销售额</th><th>销售额($)</th><th>利润(¥)</th><th>毛利率</th></tr>` +
            `<tr class="em-tot"><td>近四周合计</td><td>${eI(d.units_total)}</td><td>${eN(d.sales_native_text)}</td><td>${eU(d.sales_usd_total)}</td><td>${eC(d.profit_cny_total)}</td><td>${d.margin_pct || 0}%</td></tr>` +
            weeklyRows.map(x => `<tr><td>${x.start_date} 至 ${x.end_date}</td><td style="color:#15803d;font-weight:700">${eI(x.units)}</td><td>${eN(x.sales_native_text)}</td><td style="color:#1d4ed8;font-weight:700">${eU(x.sales_usd)}</td><td style="color:#c2410c;font-weight:700">${eC(x.profit_cny)}</td><td style="color:${mg(x.margin_pct)};font-weight:700">${x.margin_pct}%</td></tr>`).join('') +
            `</table></div></div>`;

        const prod = `<div class="em-card"><h3>近四周 · 按产品</h3><div style="overflow:auto;max-height:420px;"><table>
            <tr><th>产品</th><th>站点</th><th>销量</th><th>原币销售额</th><th>均价(¥)</th><th>采购</th><th>头程</th><th>利润(¥)</th><th>毛利率</th><th>ROI</th></tr>` +
            productRows.map(pp => {
                const safeName = String(pp.name || '-').replace(/"/g, '&quot;');
                return `<tr><td title="${safeName} · ${pp.sku || ''}"><div class="em-product-name">${pp.name || '-'}</div></td><td>${(pp.sites || []).join('/') || '-'}</td><td style="color:#15803d;font-weight:700">${eI(pp.units)}</td><td>${eN(pp.sales_native_text)}</td><td>${eC(pp.avg_price_cny)}</td><td>¥${pp.cg_price || 0}</td><td>¥${pp.freight || 0}</td><td style="color:#c2410c;font-weight:700">${eC(pp.profit_cny)}</td><td style="color:${mg(pp.margin_pct)};font-weight:700">${pp.margin_pct}%</td><td style="color:#9ca3af">${pp.roi_pct}%</td></tr>`;
            }).join('') + `</table></div></div>`;

        const note = `<div class="em-card"><div class="em-note"><b>口径说明：</b>
            eMAG 独立数据源，首页展示全部 eMAG 店铺；周报截至昨天，向前连续 28 天，每 7 天一期（非自然周），无订单周显示 0；汇总、周明细及产品数据均为 ${reportRange}。首次出单为历史信息，在售链接为快照信息。利润按 eMAG 模型从销售额、佣金、FBE、广告、退款、采购、头程和打包成本折算。
            当前本地暂无 eMAG 在线状态快照，“在售链接”不与已出单 SKU 混算。
            汇率 RON=${P.RON_CNY || '-'}¥，BGN=${P.BGN_CNY || '-'}¥，EUR=${P.EUR_CNY || '-'}¥，HUF=${P.HUF_CNY || '-'}¥。</div></div>`;

        if (emRoot) emRoot.innerHTML = kpis + trend + weekly + prod + note;
    } catch (err) {
        console.error('eMAG dashboard load failed:', err);
        const emRoot = document.getElementById('emag-root');
        if (emRoot) emRoot.innerHTML = '<div style="background:#fef2f2;color:#dc2626;padding:14px;border-radius:8px">eMAG 数据加载失败: ' + err.message + '</div>';
    } finally {
        if (root) root.classList.remove('skeleton-loading');
        updateRefreshTime();
    }
}

const PRIME_METRICS = {
    revenue_usd: { label: '销售额', dailyKey: 'daily_revenue_usd', color: BI.color('sales'), fmt: v => '$' + Math.round(Number(v || 0)).toLocaleString() },
    sales: { label: '销量', dailyKey: 'daily_sales', color: BI.color('units'), fmt: v => Math.round(Number(v || 0)).toLocaleString() },
    profit_cny: { label: '利润', dailyKey: 'daily_profit_cny', color: BI.color('profit'), fmt: v => '￥' + Math.round(Number(v || 0)).toLocaleString() },
};

function primeEsc(s) {
    return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function primeWindow(data, key) {
    return (data?.windows || []).find(w => w.key === key) || {};
}

function primeGrowthNumber(v) {
    const n = parseFloat(v);
    return Number.isFinite(n) ? n : 0;
}

function primeGrowthText(v) {
    const n = primeGrowthNumber(v);
    return `${n >= 0 ? '+' : ''}${n.toFixed(1)}%`;
}

function primeGrowthColor(v) {
    return primeGrowthNumber(v) >= 0 ? '#16a34a' : '#dc2626';
}

function primeValueLabel(metric, color) {
    return {
        show: true,
        position: 'top',
        color,
        fontSize: 11,
        fontWeight: 800,
        formatter: p => Number(p.value || 0) ? metric.fmt(p.value).replace('.00', '') : '',
    };
}

function primePercentLabel(color) {
    return {
        show: true,
        position: 'right',
        color,
        fontSize: 11,
        fontWeight: 800,
        formatter: p => Number(p.value || 0) ? `${Number(p.value).toFixed(1)}%` : '',
    };
}

function selectPrimeDayTeam(team) {
    _primeDayTeam = team || 'all';
    renderPrimeDayBI();
}

function primeRowsForTeam(data) {
    const rows = data?.stores || [];
    return _primeDayTeam === 'all' ? rows : rows.filter(r => r.team === _primeDayTeam);
}

function renderPrimeKpis(data) {
    const metric = PRIME_METRICS[_primeDayMetric];
    const totals = data?.totals || {};
    const eventWin = totals.windows?.event || {};
    const preWin = totals.windows?.pre15 || {};
    const lyWin = totals.windows?.lastYear || {};
    const event = primeWindow(data, 'event');
    const pre = primeWindow(data, 'pre15');
    const ly = primeWindow(data, 'lastYear');
    const cards = [
        { label: `会员日后${metric.label}`, value: metric.fmt(eventWin[_primeDayMetric]), caption: `${event.start || '-'} ~ ${event.end || '-'} · ${event.days || 0}天` },
        { label: '会员日后日均', value: metric.fmt(eventWin[metric.dailyKey]), caption: `前15天日均 ${metric.fmt(preWin[metric.dailyKey])}` },
        { label: '较前15天日均', value: primeGrowthText(totals.liftVsPre?.[_primeDayMetric]), caption: `${pre.start || '-'} ~ ${pre.end || '-'}`, color: primeGrowthColor(totals.liftVsPre?.[_primeDayMetric]) },
        { label: '同比去年同期', value: primeGrowthText(totals.yoy?.[_primeDayMetric]), caption: `${ly.start || '-'} ~ ${ly.end || '-'} · 去年日均 ${metric.fmt(lyWin[metric.dailyKey])}`, color: primeGrowthColor(totals.yoy?.[_primeDayMetric]) },
    ];
    const el = document.getElementById('prime-kpis');
    if (!el) return;
    el.innerHTML = cards.map(c => `<div class="prime-kpi">
        <div class="lbl">${primeEsc(c.label)}</div>
        <div class="val" style="${c.color ? `color:${c.color}` : ''}">${c.value}</div>
        <div class="sub">${primeEsc(c.caption)}</div>
    </div>`).join('');
}

function updatePrimeTeamOptions(data) {
    const select = document.getElementById('prime-team-select');
    if (!select) return;
    const teams = (data.teams || []).map(t => t.team);
    if (_primeDayTeam !== 'all' && !teams.includes(_primeDayTeam)) _primeDayTeam = 'all';
    const current = _primeDayTeam;
    select.innerHTML = '<option value="all">全部团队</option>' + teams.map(t => `<option value="${primeEsc(t)}">${primeEsc(t)}</option>`).join('');
    select.value = current;
}

function renderPrimeCharts(data) {
    const metric = PRIME_METRICS[_primeDayMetric];
    const dailyKey = metric.dailyKey;
    const teamRows = data.teams || [];
    const teamNames = teamRows.map(r => r.team);

    const teamDom = document.getElementById('prime-team-chart');
    if (teamDom && !_primeTeamChart) _primeTeamChart = echarts.init(teamDom);
    if (_primeTeamChart) {
        _primeTeamChart.setOption({
            tooltip: { trigger: 'axis' },
            legend: { top: 0 },
            grid: { left: 52, right: 28, top: 58, bottom: 48 },
            xAxis: { type: 'category', data: teamNames, axisLabel: { interval: 0, rotate: teamNames.length > 6 ? 30 : 0 } },
            yAxis: { type: 'value', axisLabel: { formatter: v => metric.fmt(v).replace('.00', '') } },
            series: [
                { name: '前15天日均', type: 'bar', data: teamRows.map(r => r.windows.pre15?.[dailyKey] || 0), itemStyle: { color: '#94a3b8' }, label: primeValueLabel(metric, '#64748b'), labelLayout: { hideOverlap: true } },
                { name: '会员日后日均', type: 'bar', data: teamRows.map(r => r.windows.event?.[dailyKey] || 0), itemStyle: { color: metric.color }, label: primeValueLabel(metric, metric.color), labelLayout: { hideOverlap: true } },
                { name: '去年同期日均', type: 'bar', data: teamRows.map(r => r.windows.lastYear?.[dailyKey] || 0), itemStyle: { color: '#f59e0b' }, label: primeValueLabel(metric, '#d97706'), labelLayout: { hideOverlap: true } },
            ],
        }, true);
        _primeTeamChart.resize();
    }

    const liftDom = document.getElementById('prime-lift-chart');
    if (liftDom && !_primeLiftChart) _primeLiftChart = echarts.init(liftDom);
    if (_primeLiftChart) {
        _primeLiftChart.setOption({
            tooltip: { trigger: 'axis', valueFormatter: v => `${Number(v || 0).toFixed(1)}%` },
            legend: { top: 0 },
            grid: { left: 76, right: 64, top: 44, bottom: 28 },
            xAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
            yAxis: { type: 'category', data: teamNames },
            series: [
                { name: '较前15天', type: 'bar', data: teamRows.map(r => primeGrowthNumber(r.liftVsPre?.[_primeDayMetric])), itemStyle: { color: metric.color }, label: primePercentLabel(metric.color), labelLayout: { hideOverlap: true } },
                { name: '同比', type: 'bar', data: teamRows.map(r => primeGrowthNumber(r.yoy?.[_primeDayMetric])), itemStyle: { color: '#f97316' }, label: primePercentLabel('#ea580c'), labelLayout: { hideOverlap: true } },
            ],
        }, true);
        _primeLiftChart.resize();
    }

    const storeRows = primeRowsForTeam(data)
        .slice()
        .sort((a, b) => (b.windows.event?.[dailyKey] || 0) - (a.windows.event?.[dailyKey] || 0))
        .slice(0, 18)
        .reverse();
    const storeDom = document.getElementById('prime-store-chart');
    if (storeDom && !_primeStoreChart) _primeStoreChart = echarts.init(storeDom);
    if (_primeStoreChart) {
        _primeStoreChart.setOption({
            tooltip: { trigger: 'axis' },
            legend: { top: 0 },
            grid: { left: 128, right: 38, top: 44, bottom: 28 },
            xAxis: { type: 'value', axisLabel: { formatter: v => metric.fmt(v).replace('.00', '') } },
            yAxis: { type: 'category', data: storeRows.map(r => r.shop) },
            series: [
                { name: '前15天日均', type: 'bar', data: storeRows.map(r => r.windows.pre15?.[dailyKey] || 0), itemStyle: { color: '#cbd5e1' }, label: primeValueLabel(metric, '#64748b'), labelLayout: { hideOverlap: true } },
                { name: '会员日后日均', type: 'bar', data: storeRows.map(r => r.windows.event?.[dailyKey] || 0), itemStyle: { color: metric.color }, label: primeValueLabel(metric, metric.color), labelLayout: { hideOverlap: true } },
                { name: '去年同期日均', type: 'bar', data: storeRows.map(r => r.windows.lastYear?.[dailyKey] || 0), itemStyle: { color: '#fbbf24' }, label: primeValueLabel(metric, '#d97706'), labelLayout: { hideOverlap: true } },
            ],
        }, true);
        _primeStoreChart.resize();
    }
}

function renderPrimeTable(data) {
    const metric = PRIME_METRICS[_primeDayMetric];
    const rows = primeRowsForTeam(data)
        .slice()
        .sort((a, b) => (b.windows.event?.[metric.dailyKey] || 0) - (a.windows.event?.[metric.dailyKey] || 0));
    const body = document.getElementById('prime-store-table');
    if (!body) return;
    if (!rows.length) {
        body.innerHTML = '<tr><td colspan="7" class="prime-empty">当前范围暂无店铺数据</td></tr>';
        return;
    }
    body.innerHTML = rows.map(r => {
        const event = r.windows.event || {};
        const pre = r.windows.pre15 || {};
        const ly = r.windows.lastYear || {};
        const lift = r.liftVsPre?.[_primeDayMetric];
        const yoy = r.yoy?.[_primeDayMetric];
        return `<tr>
            <td>${primeEsc(r.team)}</td>
            <td>${primeEsc(r.shop)}</td>
            <td style="font-weight:800;color:${metric.color};">${metric.fmt(event[metric.dailyKey])}</td>
            <td>${metric.fmt(pre[metric.dailyKey])}</td>
            <td>${metric.fmt(ly[metric.dailyKey])}</td>
            <td style="font-weight:800;color:${primeGrowthColor(lift)};">${primeGrowthText(lift)}</td>
            <td style="font-weight:800;color:${primeGrowthColor(yoy)};">${primeGrowthText(yoy)}</td>
        </tr>`;
    }).join('');
}

function renderPrimeDayBI() {
    if (!_primeDayBi) return;
    const metric = PRIME_METRICS[_primeDayMetric];
    updatePrimeTeamOptions(_primeDayBi);
    renderPrimeKpis(_primeDayBi);
    const event = primeWindow(_primeDayBi, 'event');
    const pre = primeWindow(_primeDayBi, 'pre15');
    const ly = primeWindow(_primeDayBi, 'lastYear');
    _setText('prime-window-label', `会员日 ${_primeDayBi.eventDate} · 会员日后 ${event.start}~${event.end} · 前15天 ${pre.start}~${pre.end} · 去年同期 ${ly.start}~${ly.end}`);
    _setText('prime-team-chart-title', `各团队${metric.label}日均对比`);
    _setText('prime-store-chart-title', `${_primeDayTeam === 'all' ? '全部团队店铺' : _primeDayTeam + '店铺'}${metric.label}日均对比`);
    renderPrimeCharts(_primeDayBi);
    renderPrimeTable(_primeDayBi);
}

async function renderPrimeDayDashboard(force = false) {
    setEmagMode(false);
    setPrimeDayMode(true);
    const root = document.getElementById('prime-day-dashboard');
    const body = document.getElementById('prime-store-table');
    if (root) root.classList.add('skeleton-loading');
    if (body && !_primeDayBi) body.innerHTML = '<tr><td colspan="7" class="prime-empty">加载中...</td></tr>';
    try {
        if (!_primeDayBi || force) {
            const resp = await fetch(`/api/prime-day-bi?_t=${Date.now()}`);
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            _primeDayBi = await resp.json();
        }
        renderPrimeDayBI();
    } catch (err) {
        console.error('prime day dashboard load failed:', err);
        if (body) body.innerHTML = `<tr><td colspan="7" class="prime-empty" style="color:#dc2626;">加载失败: ${primeEsc(err.message || err)}</td></tr>`;
    } finally {
        if (root) root.classList.remove('skeleton-loading');
        updateRefreshTime();
    }
}

function _memberFmtPct(v) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return '-';
    const n = Number(v);
    return `${n >= 0 ? '+' : ''}${n.toFixed(1)}%`;
}

function _memberCalcPct(nowVal, baseVal) {
    const a = Number(nowVal || 0);
    const b = Number(baseVal || 0);
    if (!b) return null;
    return Math.round(((a - b) / Math.abs(b)) * 1000) / 10;
}

function _memberPctClass(v) {
    return Number(v || 0) >= 0 ? 'pos' : 'neg';
}

function _memberSafe(text) {
    return String(text ?? '').replace(/[&<>"']/g, s => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[s]));
}

function _memberBarColor(v) {
    if (v === null || v === undefined) return '#94a3b8';
    return Number(v) >= 0 ? '#10b981' : '#ef4444';
}

function _memberSetChart(domId, holder, option) {
    const dom = document.getElementById(domId);
    if (!dom) return null;
    if (holder) holder.dispose();
    const chart = echarts.init(dom);
    chart.setOption(option);
    return chart;
}

async function renderMemberDayDashboard(team = 'all', forceReload = false) {
    setEmagMode(false);
    setMemberMode(true);
    const root = document.getElementById('member-day-root');
    const teamSelect = document.getElementById('member-team-select');
    const currentTeam = team || 'all';
    if (root && (forceReload || !_memberDayCache[currentTeam])) {
        root.innerHTML = '<div class="member-card" style="padding:24px;color:#94a3b8;">加载中...</div>';
    }

    try {
        if (forceReload || !_memberDayCache[currentTeam]) {
            const qs = currentTeam !== 'all' ? `&team=${encodeURIComponent(currentTeam)}` : '';
            const resp = await fetch(`/api/member-day-comparison?_t=${Date.now()}${qs}`);
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            const fresh = await resp.json();
            if (!fresh.ok) throw new Error(fresh.error || 'load failed');
            _memberDayData = fresh;
            _memberDayCache[currentTeam] = fresh;
            if (currentTeam === 'all' || _memberDayTeams.length === 0) {
                _memberDayTeams = Array.isArray(fresh.teams) ? fresh.teams : [];
            }
        }

        const data = _memberDayCache[currentTeam] || _memberDayData;
        const allTeams = _memberDayTeams.length ? _memberDayTeams : (Array.isArray(data.teams) ? data.teams : []);
        if (teamSelect) {
            teamSelect.innerHTML = '<option value="all">全部团队</option>' + allTeams.map(t => `<option value="${_memberSafe(t.team)}">${_memberSafe(t.team)}</option>`).join('');
            teamSelect.value = currentTeam;
        }

        const selectedTeam = currentTeam !== 'all'
            ? ((Array.isArray(data.teams) ? data.teams : []).find(t => t.team === currentTeam) || allTeams.find(t => t.team === currentTeam))
            : null;
        const totals = selectedTeam ? {
            member: { sales: selectedTeam.member_sales, revenue_usd: selectedTeam.member_revenue_usd, shop_count: selectedTeam.shop_count },
            pre15_avg: { sales: selectedTeam.pre15_avg_sales, revenue_usd: selectedTeam.pre15_avg_revenue_usd },
            last_year: { sales: selectedTeam.last_year_sales, revenue_usd: selectedTeam.last_year_revenue_usd },
            last_year_pre15_avg: { sales: selectedTeam.last_year_pre15_avg_sales, revenue_usd: selectedTeam.last_year_pre15_avg_revenue_usd },
            lift_pre_pct: selectedTeam.lift_pre_pct,
            last_year_lift_pre_pct: selectedTeam.last_year_lift_pre_pct,
            lift_gap_pct: selectedTeam.lift_gap_pct,
            yoy_pct: selectedTeam.yoy_pct,
        } : (data.totals || {});
        const m = totals.member || {};
        const p = totals.pre15_avg || {};
        const y = totals.last_year || {};
        const lyPre = totals.last_year_pre15_avg || {};
        const lastYearRange = data.last_year_start && data.last_year_end ? `${data.last_year_start}~${data.last_year_end}` : data.last_year_date;
        const memberRange = data.member_start && data.member_end && data.member_start !== data.member_end
            ? `${data.member_start}~${data.member_end}`
            : (data.member_start || data.date);
        const memberDays = Number(data.member_days || 1);
        const memberSeriesName = memberDays > 1 ? '会员日活动日均' : '会员日';
        const memberPeriodText = memberDays > 1 ? `会员日活动 ${memberRange} · ${memberDays}天` : `${memberRange} 会员日`;
        _setText('member-day-sub', `${memberPeriodText} · 今年前15天 ${data.pre_start}~${data.pre_end} · 去年会员日 ${lastYearRange}（前15天 ${data.last_year_pre_start}~${data.last_year_pre_end}）`);

        const selectedTeamLabel = currentTeam !== 'all' ? currentTeam : '全部团队';
        const kpiHtml = `<div class="member-kpis">
            <div class="member-kpi"><div class="lbl">会员日活动日均</div><div class="val">${fmtInt(m.sales || 0)}</div><div class="sub">${selectedTeamLabel} · ${m.shop_count || 0} 店铺 · ${memberDays}天</div></div>
            <div class="member-kpi"><div class="lbl">前15日日均</div><div class="val">${fmtInt(p.sales || 0)}</div><div class="sub">${data.pre_start} ~ ${data.pre_end}</div></div>
            <div class="member-kpi"><div class="lbl">今年活动增幅</div><div class="val ${_memberPctClass(totals.lift_pre_pct)}">${_memberFmtPct(totals.lift_pre_pct)}</div><div class="sub">活动日均 / 今年前15日日均</div></div>
            <div class="member-kpi"><div class="lbl">去年会员日日均</div><div class="val">${fmtInt(y.sales || 0)}</div><div class="sub">${lastYearRange} · ${data.last_year_days || 1} 天</div></div>
            <div class="member-kpi"><div class="lbl">两年活动增长</div><div class="val ${_memberPctClass(totals.yoy_pct)}">${_memberFmtPct(totals.yoy_pct)}</div><div class="sub">今年活动日均 / 去年会员日日均</div></div>
        </div>`;
        const summaryHtml = `<div class="member-summary">
            <div class="claim">${data.timeline?.current_year || '今年'} 活动日均销量较 ${data.timeline?.last_year || '去年'} 会员日日均 <b>${_memberFmtPct(totals.yoy_pct)}</b>；今年活动拉升 <b>${_memberFmtPct(totals.lift_pre_pct)}</b>，去年活动拉升 ${_memberFmtPct(totals.last_year_lift_pre_pct)}。</div>
            <div class="meta">今年活动日均销售额 ${fmtUSD(m.revenue_usd || 0)} · 去年会员日日均 ${fmtUSD(y.revenue_usd || 0)}<br>今年前15日日均 ${fmtInt(p.sales || 0)} 单 · 去年前15日日均 ${fmtInt(lyPre.sales || 0)} 单</div>
        </div>`;
        const unassignedRows = Array.isArray(data.unassigned_last_year_shops) ? data.unassigned_last_year_shops : [];
        const unassignedHtml = unassignedRows.length
            ? `<div class="member-unassigned">去年会员日期间未划分团队店铺：${unassignedRows.map(x => `${_memberSafe(x.shop)}（${fmtInt(x.sales || 0)}单）`).join('、')}</div>`
            : '';
        const shopTitle = currentTeam !== 'all' ? `${currentTeam} 店铺对比` : '店铺对比（按活动日均销量）';
        if (root) {
            root.innerHTML = kpiHtml + summaryHtml + unassignedHtml + `
                <div class="member-card member-wide">
                    <h3>会员日活动销售额和销量走势对比</h3>
                    <div id="member-timeline-chart" class="member-chart-hero"></div>
                </div>
                <div class="member-grid">
                    <div class="member-card">
                        <h3>团队销量对比</h3>
                        <div id="member-team-chart" class="member-chart"></div>
                    </div>
                    <div class="member-card">
                        <h3>团队提升幅度</h3>
                        <div id="member-lift-chart" class="member-chart"></div>
                    </div>
                </div>
                <div class="member-grid">
                    <div class="member-card">
                        <h3>${_memberSafe(shopTitle)}</h3>
                        <div id="member-shop-chart" class="member-chart-tall"></div>
                    </div>
                    <div class="member-card">
                        <h3>店铺明细</h3>
                        <div class="member-table-wrap" id="member-shop-table"></div>
                    </div>
                </div>`;
        }

        const teams = Array.isArray(data.teams) ? data.teams : [];
        const shops = (Array.isArray(data.shops) ? data.shops : []).filter(s => currentTeam === 'all' || s.team === currentTeam);
        const withMom = rows => rows.map((x, i, arr) => ({ ...x, mom_pct: i > 0 ? _memberCalcPct(Number(x.sales || 0), Number(arr[i - 1]?.sales || 0)) : null }));
        const timelineRows = [
            ...withMom(Array.isArray(data.timeline?.last_year_rows) ? data.timeline.last_year_rows : []).map(x => ({ ...x, period: 'last', year: data.timeline?.last_year || String(x.date || '').slice(0, 4) })),
            ...withMom(Array.isArray(data.timeline?.current) ? data.timeline.current : []).map(x => ({ ...x, period: 'current', year: data.timeline?.current_year || String(x.date || '').slice(0, 4) })),
        ];
        const timelineLabels = timelineRows.map(x => String(x.date || '').slice(5));
        const lastMemberIndexes = timelineRows.map((x, i) => x.period === 'last' && x.is_member_day ? i : -1).filter(i => i >= 0);
        const currentMemberIndexes = timelineRows.map((x, i) => x.period === 'current' && x.is_member_day ? i : -1).filter(i => i >= 0);
        const currentMemberIndex = currentMemberIndexes.length ? currentMemberIndexes[currentMemberIndexes.length - 1] : -1;
        const currentMemberRow = currentMemberIndex >= 0 ? timelineRows[currentMemberIndex] : null;
        const calloutIndex = currentMemberIndex >= 0 ? Math.max(0, currentMemberIndex - 2) : -1;
        const calloutData = timelineRows.map((_, i) => currentMemberIndex >= 0 && i >= calloutIndex && i <= currentMemberIndex ? (currentMemberRow?.sales || 0) : null);
        const timelineLabelInterval = timelineLabels.length > 36 ? 2 : (timelineLabels.length > 24 ? 1 : 0);
        const memberAxisLabel = {
            color: (value, index) => {
                const row = timelineRows[index] || {};
                if (!row.is_member_day) return '#64748b';
                return row.period === 'last' ? '#1d4ed8' : '#c2410c';
            },
            fontWeight: (value, index) => timelineRows[index]?.is_member_day ? 900 : 500,
            interval: timelineLabelInterval,
            hideOverlap: true,
            margin: 8,
        };
        const lastRevenueSeriesName = `${data.timeline?.last_year || '去年'} 销售额`;
        const currentRevenueSeriesName = `${data.timeline?.current_year || '今年'} 销售额`;
        const lastSalesSeriesName = `${data.timeline?.last_year || '去年'} 销量`;
        const currentSalesSeriesName = `${data.timeline?.current_year || '今年'} 销量`;
        const salesLineLabel = color => ({
            show: true,
            position: 'top',
            distance: 9,
            lineHeight: 14,
            formatter: p => {
                if (p.value === null || p.value === undefined) return '';
                const row = timelineRows[p.dataIndex] || {};
                const pct = _memberFmtPct(row.mom_pct);
                const pctToken = row.mom_pct == null ? '' : (Number(row.mom_pct) >= 0 ? 'pctUp' : 'pctDown');
                return `{sales|${fmtInt(p.value)}}${pctToken ? `\n{${pctToken}|${pct}}` : ''}`;
            },
            rich: {
                sales: { color, fontSize: 11, fontWeight: 900 },
                pctUp: { color: '#059669', fontSize: 10, fontWeight: 800 },
                pctDown: { color: '#dc2626', fontSize: 10, fontWeight: 800 },
            },
        });

        memberTimelineChart = _memberSetChart('member-timeline-chart', memberTimelineChart, {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'cross' },
                formatter: params => {
                    const i = params?.[0]?.dataIndex || 0;
                    const row = timelineRows[i] || {};
                    const lines = [`${row.year} · ${row.date}${row.is_member_day ? ' · 会员日' : ''}`];
                    params.forEach(pv => {
                        if (pv.value === null || pv.value === undefined) return;
                        if (String(pv.seriesName).includes('引线')) return;
                        const val = pv.seriesName.includes('销售额') ? fmtUSD(pv.value) : `${fmtInt(pv.value)} 单`;
                        const note = pv.seriesName.includes('销量') && row.mom_pct != null ? `（${_memberFmtPct(row.mom_pct)}）` : '';
                        lines.push(`${pv.marker}${pv.seriesName}: ${val}${note}`);
                    });
                    return lines.join('<br>');
                }
            },
            legend: { top: 0, right: 16, data: [lastRevenueSeriesName, currentRevenueSeriesName, lastSalesSeriesName, currentSalesSeriesName] },
            grid: [
                { left: 66, right: 72, top: 52, height: 190 },
                { left: 66, right: 72, top: 292, height: 160 },
            ],
            xAxis: [
                { type: 'category', data: timelineLabels, gridIndex: 0, axisLabel: memberAxisLabel, axisTick: { alignWithLabel: true } },
                { type: 'category', data: timelineLabels, gridIndex: 1, axisLabel: memberAxisLabel, axisTick: { alignWithLabel: true } },
            ],
            yAxis: [
                { type: 'value', gridIndex: 0, name: '销售额(USD)', axisLabel: { formatter: v => '$' + (v / 10000).toFixed(1) + 'W' }, splitLine: { lineStyle: { color: '#eef2f7' } } },
                { type: 'value', gridIndex: 1, name: '销量', axisLabel: { formatter: v => fmtInt(v) }, splitLine: { lineStyle: { color: '#eef2f7' } } },
            ],
            series: [
                { name: lastRevenueSeriesName, type: 'bar', xAxisIndex: 0, yAxisIndex: 0, data: timelineRows.map(x => x.period === 'last' ? x.revenue_usd : null), itemStyle: { color: '#4e79a7' }, label: { show: true, position: 'top', formatter: p => p.value ? fmtUSD(p.value) : '', color: '#111827', fontSize: 11 }, barMaxWidth: 34 },
                { name: currentRevenueSeriesName, type: 'bar', xAxisIndex: 0, yAxisIndex: 0, data: timelineRows.map(x => x.period === 'current' ? x.revenue_usd : null), itemStyle: { color: '#f28e2b' }, label: { show: true, position: 'top', formatter: p => p.value ? fmtUSD(p.value) : '', color: '#111827', fontSize: 11 }, barMaxWidth: 34 },
                {
                    name: lastSalesSeriesName,
                    type: 'line',
                    xAxisIndex: 1,
                    yAxisIndex: 1,
                    data: timelineRows.map(x => x.period === 'last' ? x.sales : null),
                    connectNulls: false,
                    smooth: true,
                    symbolSize: 7,
                    itemStyle: { color: '#4e79a7' },
                    lineStyle: { color: '#4e79a7', width: 3 },
                    label: salesLineLabel('#1d4ed8'),
                    labelLayout: { hideOverlap: true },
                    markArea: lastMemberIndexes.length ? {
                        silent: true,
                        itemStyle: { color: 'rgba(78,121,167,0.10)' },
                        label: { show: false },
                        data: [[{ xAxis: timelineLabels[lastMemberIndexes[0]] }, { xAxis: timelineLabels[lastMemberIndexes[lastMemberIndexes.length - 1]] }]],
                    } : undefined,
                },
                {
                    name: currentSalesSeriesName,
                    type: 'line',
                    xAxisIndex: 1,
                    yAxisIndex: 1,
                    data: timelineRows.map(x => x.period === 'current' ? x.sales : null),
                    connectNulls: false,
                    smooth: true,
                    symbolSize: 7,
                    itemStyle: { color: '#f28e2b' },
                    lineStyle: { color: '#f28e2b', width: 3 },
                    label: salesLineLabel('#c2410c'),
                    labelLayout: { hideOverlap: true },
                    markArea: currentMemberIndexes.length ? {
                        silent: true,
                        itemStyle: { color: 'rgba(242,142,43,0.10)' },
                        label: { show: false },
                        data: [[{ xAxis: timelineLabels[currentMemberIndexes[0]] }, { xAxis: timelineLabels[currentMemberIndexes[currentMemberIndexes.length - 1]] }]],
                    } : undefined,
                    markLine: currentMemberIndex >= 0 ? { silent: true, symbol: ['none', 'none'], lineStyle: { color: '#f28e2b', width: 2, type: 'dashed' }, label: { show: false }, data: [{ xAxis: timelineLabels[currentMemberIndex] }] } : undefined,
                },
                {
                    name: '会员日标注引线',
                    type: 'line',
                    xAxisIndex: 1,
                    yAxisIndex: 1,
                    data: calloutData,
                    connectNulls: false,
                    showSymbol: false,
                    silent: true,
                    tooltip: { show: false },
                    lineStyle: { color: '#f28e2b', width: 1.5, type: 'dashed' },
                    label: { show: false },
                    emphasis: { disabled: true },
                    markPoint: currentMemberIndex >= 0 ? {
                        symbol: 'circle',
                        symbolSize: 7,
                        itemStyle: { color: '#f28e2b', borderColor: '#fff', borderWidth: 2 },
                        label: { show: true, position: 'left', distance: 12, backgroundColor: '#fff7ed', borderColor: '#fdba74', borderWidth: 1, borderRadius: 6, padding: [6, 8], color: '#9a3412', fontWeight: 900, lineHeight: 16, formatter: `${data.timeline?.current_year || '今年'}活动最新日\n销量 ${fmtInt(currentMemberRow?.sales || 0)}单\n${_memberFmtPct(currentMemberRow?.mom_pct)}` },
                        data: [{ coord: [timelineLabels[calloutIndex], currentMemberRow?.sales || 0] }],
                    } : undefined,
                },
            ],
        });

        const teamNames = teams.map(x => x.team);
        memberTeamChart = _memberSetChart('member-team-chart', memberTeamChart, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            legend: { top: 0, right: 10 },
            grid: { left: 54, right: 28, top: 54, bottom: 58 },
            xAxis: { type: 'category', data: teamNames, axisLabel: { rotate: 28, fontWeight: 700 } },
            yAxis: { type: 'value', name: '销量', splitLine: { lineStyle: { color: '#eef2f7' } } },
            series: [
                { name: memberSeriesName, type: 'bar', data: teams.map(x => x.member_sales), itemStyle: { color: BI.color('units') }, label: { show: true, position: 'top', formatter: p => fmtInt(p.value), color: '#1f2937', fontWeight: 800, fontSize: 11 }, barMaxWidth: 28 },
                { name: '前15日日均', type: 'bar', data: teams.map(x => x.pre15_avg_sales), itemStyle: { color: BI.color('ink-4') }, label: { show: true, position: 'top', formatter: p => Number(p.value || 0).toFixed(1), color: BI.color('ink-3'), fontWeight: 800, fontSize: 11 }, barMaxWidth: 28 },
                { name: '去年会员日日均', type: 'bar', data: teams.map(x => x.last_year_sales), itemStyle: { color: '#f59e0b' }, label: { show: true, position: 'top', formatter: p => fmtInt(p.value), color: '#92400e', fontWeight: 800, fontSize: 11 }, barMaxWidth: 28 },
            ],
        });

        const liftTeams = [...teams].sort((a, b) => Number(a.lift_pre_pct || -9999) - Number(b.lift_pre_pct || -9999));
        memberLiftChart = _memberSetChart('member-lift-chart', memberLiftChart, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: v => `${v}%` },
            legend: { top: 0, right: 10 },
            grid: { left: 76, right: 56, top: 52, bottom: 24 },
            xAxis: { type: 'value', axisLabel: { formatter: '{value}%' }, splitLine: { lineStyle: { color: '#eef2f7' } } },
            yAxis: { type: 'category', data: liftTeams.map(x => x.team), axisLabel: { fontWeight: 700 } },
            series: [
                { name: '今年增幅', type: 'bar', data: liftTeams.map(x => x.lift_pre_pct == null ? 0 : x.lift_pre_pct), label: { show: true, position: 'right', formatter: p => `${p.value >= 0 ? '+' : ''}${Number(p.value).toFixed(1)}%`, fontWeight: 800 }, itemStyle: { color: p => _memberBarColor(p.value) }, barMaxWidth: 22 },
                { name: '去年增幅', type: 'bar', data: liftTeams.map(x => x.last_year_lift_pre_pct == null ? 0 : x.last_year_lift_pre_pct), label: { show: true, position: 'right', formatter: p => `${p.value >= 0 ? '+' : ''}${Number(p.value).toFixed(1)}%`, color: '#64748b' }, itemStyle: { color: '#94a3b8' }, barMaxWidth: 22 },
            ],
        });

        const topShops = shops.slice(0, 18).reverse();
        memberShopChart = _memberSetChart('member-shop-chart', memberShopChart, {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            legend: { top: 0, right: 10 },
            grid: { left: 92, right: 46, top: 52, bottom: 24 },
            xAxis: { type: 'value', name: '销量', splitLine: { lineStyle: { color: '#eef2f7' } } },
            yAxis: { type: 'category', data: topShops.map(x => x.shop), axisLabel: { fontWeight: 700 } },
            series: [
                { name: memberSeriesName, type: 'bar', data: topShops.map(x => x.member_sales), itemStyle: { color: BI.color('units') }, label: { show: true, position: 'right', formatter: p => fmtInt(p.value), color: '#1f2937', fontWeight: 800, fontSize: 11 }, barMaxWidth: 18 },
                { name: '前15日日均', type: 'bar', data: topShops.map(x => x.pre15_avg_sales), itemStyle: { color: BI.color('ink-4') }, label: { show: true, position: 'right', formatter: p => Number(p.value || 0).toFixed(1), color: BI.color('ink-3'), fontWeight: 800, fontSize: 11 }, barMaxWidth: 18 },
                { name: '去年会员日日均', type: 'bar', data: topShops.map(x => x.last_year_sales), itemStyle: { color: '#f59e0b' }, label: { show: true, position: 'right', formatter: p => fmtInt(p.value), color: '#92400e', fontWeight: 800, fontSize: 11 }, barMaxWidth: 18 },
            ],
        });

        const table = document.getElementById('member-shop-table');
        if (table) {
            table.innerHTML = `<table>
                <tr><th>店铺</th><th>团队</th><th>运营</th><th>今年活动日均</th><th>前15日日均</th><th>今年增幅</th><th>去年会员日日均</th><th>去年增幅</th><th>两年增长</th><th>销售额($)</th></tr>
                ${shops.map(s => `<tr>
                    <td><b>${_memberSafe(s.shop)}</b></td>
                    <td>${_memberSafe(s.team)}</td>
                    <td>${_memberSafe(s.operator)}</td>
                    <td><b>${fmtInt(s.member_sales)}</b></td>
                    <td>${Number(s.pre15_avg_sales || 0).toFixed(1)}</td>
                    <td class="${_memberPctClass(s.lift_pre_pct)}">${_memberFmtPct(s.lift_pre_pct)}</td>
                    <td>${fmtInt(s.last_year_sales || 0)}</td>
                    <td class="${_memberPctClass(s.last_year_lift_pre_pct)}">${_memberFmtPct(s.last_year_lift_pre_pct)}</td>
                    <td class="${_memberPctClass(s.yoy_pct)}">${_memberFmtPct(s.yoy_pct)}</td>
                    <td>${fmtUSD(s.member_revenue_usd || 0)}</td>
                </tr>`).join('')}
            </table>`;
        }
    } catch (err) {
        console.error('member day dashboard load failed:', err);
        if (root) root.innerHTML = `<div class="member-card" style="color:#dc2626;">会员日数据加载失败：${_memberSafe(err.message || err)}</div>`;
    } finally {
        updateRefreshTime();
    }
}

function switchGroupType(type) {
    if (!BI_GROUP_TYPES.includes(type)) {
        type = 'all';
    }
    if (lockedGroupType && type !== lockedGroupType && !(lockedGroupType === 'ph' && type === 'ph-au')) {
        type = lockedGroupType;
    }
    setAnnualYoyMode(false);
    setWeeklyReportMode(false);
    invalidateWeeklyReport();
    setBiMainTabState('dashboard');
    currentGroupType = type;
    currentShop = '';
    writeStoredValue(BI_GROUP_STORAGE_KEY, type);
    writeStoredValue(BI_MAIN_TAB_STORAGE_KEY, 'dashboard');

    setGroupButtonState(type);
    void loadShops();

    if (type === 'emag') {
        setMemberMode(false);
        renderEmagDashboard();
        return;
    }

    if (type === 'prime') {
        renderMemberDayDashboard('all', false);
        return;
    }

    setEmagMode(false);
    setMemberMode(false);

    const suffixMap = {
        'month': '(本月)',
        'last_month': '(上月)',
        'year': '(本年)',
        'last_year': '(上年)'
    };
    const suffix = suffixMap[currentDateRange] || '(本月)';
    // 三 nav 模式统一按运营聚合，标题固定为"各运营"
    const shareLabel = '各运营';
    const shareTitle = document.getElementById('title-share-ranking');
    if (shareTitle) shareTitle.textContent = `${shareLabel}销量 · 销售额 · 利润占比 ${suffix}`;

    // 精铺、铺货模式隐藏「各品类销售额（美元）」卡片
    const categoryCard = document.getElementById('card-category-sales');
    if (categoryCard) categoryCard.style.display = isPhGroup(type) || type === 'jp' ? 'none' : '';

    refreshAll();
}

async function updateShopAdsAcos() {
    const sidebarTitle = document.querySelector('.sidebar-left .sidebar-card .card-title');

    // 铺货视图：替换为「铺货项目全览」4 sections
    if (isPhGroup()) {
        if (sidebarTitle) sidebarTitle.textContent = '铺货项目全览';
        await renderPuhuoOverview();
        return;
    }

    // 其他视图：保留原"数据分析预警"逻辑
    if (sidebarTitle) sidebarTitle.textContent = '数据分析预警';
    try {
        const agedResp = await fetch(`/api/inventory-age?group_type=${currentGroupType}&for_sidebar=1`);
        const agedData = await agedResp.json();

        const newsList = document.querySelector('.news-list');
        newsList.innerHTML = '';

        // — 超龄库存（rate > 1%，置顶）—
        const aged = (agedData || []).filter(d => d.rate > 1 && d.overAge > 0)
                                     .sort((a, b) => b.rate - a.rate);
        if (aged.length > 0) {
            const sep = document.createElement('li');
            sep.className = 'news-item';
            sep.style.cssText = 'padding:4px 0 2px';
            sep.innerHTML = `<span style="font-size:14px;font-weight:700;color:#dc2626;letter-spacing:.5px">⚠ FBA超龄库存</span>`;
            newsList.appendChild(sep);

            aged.forEach(d => {
                const li = document.createElement('li');
                li.className = 'news-item';
                li.innerHTML = `
                    <span class="news-icon" style="background-color:#fee2e2;color:#dc2626;font-size:11px;font-weight:bold">AGE</span>
                    <div class="news-content">
                        <p class="news-text" style="color:#dc2626;font-weight:700">${d.name}</p>
                        <span class="news-time">总库存 ${Math.round(d.total).toLocaleString()} &nbsp;超龄 <strong>${Math.round(d.overAge).toLocaleString()}</strong> &nbsp;<strong style="color:#dc2626">${d.rate}%</strong></span>
                    </div>`;
                newsList.appendChild(li);
            });
        }

        // 广告ACOS已隐藏，不再展示

        if (newsList.children.length === 0) {
            const li = document.createElement('li');
            li.className = 'news-item';
            li.innerHTML = '<div class="news-content"><p class="news-text" style="color:#9ca3af">暂无异常数据</p></div>';
            newsList.appendChild(li);
        }

    } catch (err) {
        console.error('更新侧边栏数据失败:', err);
    }
}

// 铺货项目全览（仅 index 铺货视图）
let puhuoOverviewSequence = 0;
async function renderPuhuoOverview() {
    const sequence = ++puhuoOverviewSequence;
    const newsList = document.querySelector('.news-list');
    if (!newsList) return;
    newsList.innerHTML = '<li class="news-item"><div class="news-content"><p class="news-text" style="color:#9ca3af">加载中...</p></div></li>';

    let data;
    try {
        const resp = await fetch('/api/puhuo-overview');
        if (!resp.ok) throw new Error('http ' + resp.status);
        data = await resp.json();
        if (sequence !== puhuoOverviewSequence || !isPhGroup()) return;
    } catch (e) {
        newsList.innerHTML = `<li class="news-item"><div class="news-content"><p class="news-text" style="color:#dc2626">加载失败：${e.message}</p></div></li>`;
        return;
    }

    const TEAM_COLORS = {
        '演示业务组01': '#3b82f6', '演示业务组02': '#10b981', '演示业务组03': '#8b5cf6',
        '演示业务组04': '#f59e0b', '演示业务组05': '#ec4899', 'PH': '#06b6d4'
    };
    const inactiveOperators = new Set(['演示人员030', '演示人员011', '演示人员048', '演示人员014']);
    const cleanPersonName = value => String(value || '').split('|')[0].replace(/\s+/g, '');
    if (data.unsold && Array.isArray(data.unsold.shops)) {
        data.unsold.shops = data.unsold.shops.filter(s => !inactiveOperators.has(cleanPersonName(s.merchandising)));
        data.unsold.count = data.unsold.shops.length;
    }
    if (data.noShopOperators && Array.isArray(data.noShopOperators.list)) {
        data.noShopOperators.list = data.noShopOperators.list.filter(p => !inactiveOperators.has(cleanPersonName(p.name)));
        data.noShopOperators.count = data.noShopOperators.list.length;
    }
    const sectionHeader = (text, color, count) => `
        <li class="news-item" style="padding:8px 0 4px;border-top:1px solid #f3f4f6;margin-top:6px">
            <span style="font-size:13px;font-weight:700;color:${color};letter-spacing:.3px">${text}${count != null ? ` <span style="color:#6b7280;font-weight:600">(${count})</span>` : ''}</span>
        </li>`;

    let html = '';

    // Section 1: 各团队在售店铺
    html += sectionHeader('① 各团队在售运营（人）', 'var(--bi-sales-ink)', data.onSale.operatorCount || 0);
    data.onSale.teams.forEach(t => {
        const color = TEAM_COLORS[t.team] || '#6b7280';
        const sitesStr = t.sites.map(s => `${s.country} ${s.count}人`).join(' · ');
        html += `
            <li class="news-item" style="padding:5px 0">
                <span class="news-icon" style="background:${color}1a;color:${color};font-size:11px;font-weight:bold">${t.operatorCount}</span>
                <div class="news-content">
                    <p class="news-text" style="color:${color};font-weight:700">${t.team}</p>
                    <span class="news-time">${sitesStr}</span>
                </div>
            </li>`;
    });

    // Section 2: 整体站点分布
    html += sectionHeader('② 运营站点分布（人）', 'var(--bi-sales-ink)');
    const overallSites = data.overallSites || data.onSale.sites || [];
    const sitesLine = overallSites.map(s => `<span class="ph-site-count">${s.country} ${s.count}人</span>`).join('');
    html += `<li class="news-item" style="padding:5px 0"><div class="news-content" style="padding-left:0;flex-direction:row;flex-wrap:wrap;gap:5px">${sitesLine}</div></li>`;
    html += '<li class="news-item"><div id="ph-personal-progress" class="ph-personal-progress" aria-live="polite">个人目标进度加载中…</div></li>';

    // Section 3: 已分配未在售
    html += sectionHeader('③ 已分配未在售', '#d97706', data.unsold.count);
    if (data.unsold.count === 0) {
        html += `<li class="news-item" style="padding:5px 0"><div class="news-content"><span class="news-time" style="color:#9ca3af">无</span></div></li>`;
    } else {
        data.unsold.shops.forEach(s => {
            const color = TEAM_COLORS[s.team] || '#6b7280';
            let shipLine = '';
            if (s.shipping && s.shipping.shipOut) {
                shipLine = `<span class="news-time" style="color:#0e7490;font-size:11px">🚢 ${s.shipping.shipOut} 发出 · 约 ${s.shipping.eta} 到货 · ${s.shipping.onShelf} 上架</span>`;
            } else {
                shipLine = `<span class="news-time" style="color:#9ca3af;font-size:11px">暂无发货计划</span>`;
            }
            html += `
                <li class="news-item" style="padding:5px 0">
                    <span class="news-icon" style="background:#fef3c7;color:#92400e;font-size:11px;font-weight:bold">!</span>
                    <div class="news-content">
                        <p class="news-text" style="color:#92400e;font-weight:700">${s.shop}</p>
                        <span class="news-time"><span style="color:${color};font-weight:600">${s.team}</span> · ${s.merchandising}</span>
                        ${shipLine}
                    </div>
                </li>`;
        });
    }

    // 澳洲视图不考核运营是否分配店铺，仅普通铺货视图展示本栏。
    if (currentGroupType !== 'ph-au') {
        html += sectionHeader('④ 缺少店铺的运营', '#dc2626', data.noShopOperators.count);
        if (data.noShopOperators.count === 0) {
            html += `<li class="news-item" style="padding:5px 0"><div class="news-content"><span class="news-time" style="color:#9ca3af">无</span></div></li>`;
        } else {
            data.noShopOperators.list.forEach(p => {
                // 提取部门末段（最后一个 / 之后）
                const deptParts = (p.dept || '').split(/[,，]/);
                const main = (deptParts.find(d => d.includes('亚马逊铺货项目部')) || deptParts[0] || '').trim();
                const tail = main.split('/').slice(-2).join(' / ');
                html += `
                    <li class="news-item" style="padding:5px 0">
                        <span class="news-icon" style="background:#fee2e2;color:#dc2626;font-size:11px;font-weight:bold">缺</span>
                        <div class="news-content">
                            <p class="news-text" style="color:#dc2626;font-weight:700">${p.name}</p>
                            <span class="news-time">${tail}${p.duty ? ' · ' + p.duty : ''}</span>
                        </div>
                    </li>`;
            });
        }
    }

    newsList.innerHTML = html;
    renderPuhuoPersonalProgress(sequence);
}

async function renderPuhuoPersonalProgress(sequence) {
    const mount = document.getElementById('ph-personal-progress');
    if (!mount) return;
    const add = (parent, tag, text, className) => {
        const el = document.createElement(tag);
        if (text != null) el.textContent = text;
        if (className) el.className = className;
        parent.appendChild(el); return el;
    };
    try {
        const params = new URLSearchParams({group_type: currentGroupType, ...(currentShop && currentShop !== 'all' ? {shop: currentShop} : {})});
        const response = await fetch('/api/puhuo-personal-progress?' + params);
        if (!response.ok) throw new Error('个人目标进度加载失败，请刷新重试');
        const data = await response.json();
        if (sequence !== puhuoOverviewSequence || !mount.isConnected || !isPhGroup()) return;
        mount.replaceChildren();
        add(mount, 'strong', `${Number(data.month.slice(5))}月正式个人目标`);
        if(data.as_of)add(mount, 'div', `利润截至 ${data.as_of}`, 'ph-progress-date');
        const sorted = [...data.operators].sort((a,b) => (a.status === 'ready' ? 0 : 1) - (b.status === 'ready' ? 0 : 1) || a.operator.localeCompare(b.operator, 'zh-CN'));
        if (!sorted.length) add(mount, 'p', '当前范围暂无运营');
        for (const row of sorted) {
            const item = add(mount, 'div', null, 'ph-progress-person');
            add(item, 'b', row.operator+(row.site?' · '+row.site:''));
            if (row.status !== 'ready') {
                add(item, 'div', row.status === 'partial' ? '已选部分店铺，个人目标未拆分' : '正式目标待下发', 'ph-progress-date');
                continue;
            }
            for (const [key,label,tone,prefix] of [['profitCny','利润','profit','¥']]) {
                const target = row.target[key];
                const value = row.actual?.[key];
                const hasActual = typeof value === 'number' && Number.isFinite(value);
                const rate = target > 0 && hasActual ? value / target * 100 : null;
                const money = amount => prefix + Number(amount).toLocaleString('zh-CN',{maximumFractionDigits:2});
                add(item, 'div', `已下发目标 ${money(target)}`, 'ph-progress-date');
                add(item, 'div', `实际利润 ${hasActual?money(value):'暂无数据'}`, 'ph-progress-date');
                const line = add(item, 'div', null, `ph-progress-metric bi-val-${tone}`);
                add(line, 'span', label);
                add(line, 'span', rate == null ? hasActual?(value>=target?'已达成':'尚未达成'):'暂无进度' : `${rate.toLocaleString('zh-CN',{maximumFractionDigits:1})}%`);
                line.title = `实际 ${hasActual?money(value):'暂无数据'} / 正式目标 ${target == null ? '未设置' : prefix + Number(target).toLocaleString('zh-CN',{maximumFractionDigits:2})}`;
                if (rate != null) {
                    const track = add(item, 'div', null, `ph-progress-track bi-val-${tone}`);
                    const fill = add(track, 'i'); fill.style.width = `${Math.min(100, Math.max(0, rate))}%`;
                    track.setAttribute('role','img'); track.setAttribute('aria-label',`${label}完成率 ${rate.toFixed(1)}%`);
                }
            }
        }
    } catch (error) {
        if (sequence === puhuoOverviewSequence && mount.isConnected) mount.textContent = error.message;
    }
}

// ── 骨架屏辅助 ──
function showLoading(selector) {
    const el = document.querySelector(selector);
    if (el) el.classList.add('skeleton-loading');
}
function hideLoading(selector) {
    const el = document.querySelector(selector);
    if (el) el.classList.remove('skeleton-loading');
}
function updateRefreshTime() {
    const el = document.getElementById('last-refresh-time');
    if (el) {
        const now = new Date();
        el.textContent = '更新: ' + now.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }
}

async function refreshAll() {
    void BIExchangeRates.refresh(getDateRange());
    if (isAnnualYoyMode()) {
        await renderAnnualYoyDashboard(true);
        return;
    }
    if (currentGroupType === 'emag') {
        await renderEmagDashboard();
        return;
    }
    if (currentGroupType === 'prime') {
        _memberDayCache = {};
        await renderMemberDayDashboard('all', true);
        return;
    }
    updatePeriodTitles();
    updateTrendTitles();
    resetDailyTrendLoad();
    // 右栏销量纪录独立加载，不依赖当前选择的趋势时间窗。
    void updateIndexAnomalyAnalysis();
    // 给图表区加骨架屏
    document.querySelectorAll('.grid-charts .dashboard-card').forEach(c => c.classList.add('skeleton-loading'));
    try {
        // 批次0: 运营→国家 / 运营→小组 映射（铺货/精铺模式下表格徽标 + 分组排序依赖）
        let operatorMetadataPromise = Promise.resolve();
        if (isPhGroup() || currentGroupType === 'jp') {
            operatorMetadataPromise = Promise.all([
                loadOperatorCountries(),
                loadOperatorGroups(),
                loadOperatorShopCounts(),
                loadOperatorFirstSale(),
            ]);
        } else {
            _operatorCountries = {};
            _operatorGroups = {};
            _operatorShopCounts = {};
            _operatorFirstSale = {};
        }

        // 批次1: 顶部核心 KPI（首屏最要紧）
        const coreKpiPromise = Promise.allSettled([
            updateGMV(),
            updateAvgDailySales(),
            updateListingCount(),
            updateSalesTargets(),
        ]);
        // 排行榜包含较重的 PH 开品/上架统计，冷缓存时不应阻塞首屏 KPI 和经营图表。
        const rankingsPromise = Promise.allSettled([
            updateRankings(),
            updateLastWeekRankings(),
            updateRankingDailySales(),
        ]);
        void rankingsPromise.then(() => _tryMergeRankings());
        // 排名元数据只影响排名，不阻塞经营图表。
        void operatorMetadataPromise.then(() => _tryMergeRankings()).catch(e => console.error('运营元数据加载失败:', e));
        await coreKpiPromise;

        // 批次2: 主要图表
        const b2 = await Promise.allSettled([
            initGroupChart(),
            initSalesTrendChart(),
            initProfitChart(),
            initSelectedTrendChart(),
            initCategoryChart(),
            initCountryCharts(),
        ]);
        // 主要图表已完成；资金等慢接口仍保留骨架。
        const cards = document.querySelectorAll('.grid-charts .dashboard-card');
        [0, 1, 2, 3, 4].forEach(i => { if (cards[i]) cards[i].classList.remove('skeleton-loading'); });

        // 批次3: 次要/较慢的接口
        await Promise.allSettled([
            updateInventoryAgeChart(),
            initFundOccupationChart(),
            updateShopAdsAcos(),
            initBreakevenCharts(),
            initAuForecastChart(),
        ]);
    } catch (e) {
        console.error('refreshAll 出错:', e);
    }

    // 移除所有残留骨架屏
    document.querySelectorAll('.skeleton-loading').forEach(c => c.classList.remove('skeleton-loading'));
    // 更新数据新鲜度时间戳
    updateRefreshTime();
}

async function refreshPeriodScopedData() {
    void BIExchangeRates.refresh(getDateRange());
    updatePeriodTitles();
    updateTrendTitles();
    resetDailyTrendLoad();
    document.querySelectorAll('.grid-charts .dashboard-card').forEach(c => c.classList.add('skeleton-loading'));
    try {
        await Promise.allSettled([
            updateGMV(),
            updateAvgDailySales(),
            updateSalesTargets(),
            initGroupChart(),
            initSalesTrendChart(),
            initProfitChart(),
            initSelectedTrendChart(),
            initCategoryChart(),
            initCountryCharts(),
            initAuForecastChart(),
        ]);
    } catch (e) {
        console.error('refreshPeriodScopedData 出错:', e);
    }
    document.querySelectorAll('.skeleton-loading').forEach(c => c.classList.remove('skeleton-loading'));
    updateRefreshTime();
}

function updateTurnoverDays() {
    const container = document.getElementById('turnover-container');
    const daysEl = document.getElementById('turnover-days');

    if (isInventoryMode && currentListingCount > 0 && currentAvgDailySales > 0) {
        const days = (currentListingCount / currentAvgDailySales).toFixed(1);
        daysEl.textContent = days;
        container.style.display = 'block';
    } else {
        container.style.display = 'none';
    }
}

async function updateListingCount() {
    const selectedGroup = currentGroupType, selectedShop = currentShop;
    try {
        const params = new URLSearchParams({group_type:selectedGroup,shop:selectedShop});
        if (selectedShop) params.set('dashboard_shops', JSON.stringify([selectedShop]));
        const response = await fetch(`/api/listing-count?${params}`);
        const data = await response.json();
        if (selectedGroup !== currentGroupType || selectedShop !== currentShop) return;

        if (data.error) {
            console.error('获取Listing数量失败:', data.error);
            return;
        }

        currentListingCount = parseInt(data.count);
        document.getElementById('listing-count').textContent = currentListingCount.toLocaleString();

        const titleEl = document.getElementById('listing-title');
        const unitEl = document.getElementById('listing-unit');

        if (data.type === 'inventory') {
            titleEl.textContent = 'FBA总库存';
            unitEl.textContent = '件';
            isInventoryMode = true;
        } else {
            titleEl.textContent = '在售链接数量';
            unitEl.textContent = '条';
            isInventoryMode = false;
        }

        updateTurnoverDays();
        updateDevStats();

    } catch (err) {
        console.error('更新Listing数量失败:', err);
    }
}

let devStatsSeq = 0;
// 链接卡的月度实绩和活跃情况独立加载，切换范围后不接收迟到响应。
async function updateDevStats() {
    const seq = ++devStatsSeq;
    const container = document.getElementById('dev-stats-container');
    if (!container) return;
    if (!isPhGroup()) {
        container.style.display = 'none';
        return;
    }
    container.style.display = 'block';
    const group = currentGroupType, shop = currentShop;
    const current = () => seq === devStatsSeq && group === currentGroupType && shop === currentShop;
    const fields = ['dev-yesterday','dev-this-week','dev-last-week','upload-yesterday','upload-this-week','upload-last-week'];
    [...fields,'link-active-7d','link-inactive-30d'].forEach(id => document.getElementById(id).textContent = '—');
    document.getElementById('link-health-scope').textContent = '';
    const fmt = v => v == null ? '—' : Number(v).toLocaleString('zh-CN');
    const params = new URLSearchParams({group_type:group,shop,period:'month'});
    async function load(path, apply, errorElement) {
        try {
            const r = await fetch(`${path}?${params}`);
            if (!r.ok) throw new Error('HTTP ' + r.status);
            const d = await r.json();
            if (!current()) return;
            errorElement.title = '';
            apply(d);
        } catch (err) {
            if (current()) errorElement.title = '加载失败，请点击顶部“刷新数据”重试；未将缺失数据按0处理。';
        }
    }
    await Promise.allSettled([
        load('/api/product-dev-stats', d => {
            const values = [d.dev?.yesterday,d.dev?.this_month,d.dev?.last_month,d.upload?.yesterday,d.upload?.this_month,d.upload?.last_month];
            fields.forEach((id,i) => document.getElementById(id).textContent = fmt(values[i]));
            document.getElementById('dev-stats-grid').title = `截至 ${d.asOf || '昨日'}；开品按所选店铺运营归属统计，不按店铺分摊；上新按所选店铺统计。`;
        }, document.getElementById('dev-stats-grid')),
        load('/api/listing-link-health', d => {
            document.getElementById('link-active-7d').textContent = fmt(d.active7d) + (d.active7d == null ? '' : '条');
            document.getElementById('link-inactive-30d').textContent = fmt(d.inactive30d) + (d.inactive30d == null ? '' : '条');
            document.getElementById('link-health-scope').textContent = d.excluded7d || d.excluded30d ? '排除缺数 ⓘ' : '';
            document.getElementById('listing-link-health').title = `截至 ${d.asOf}，按店铺SID＋ASIN去重；7天动销排除 ${fmt(d.excluded7d)} 条，30天未动销排除 ${fmt(d.excluded30d)} 条（含缺上架日期 ${fmt(d.unknownShelfLinks)} 条）；全部无有效数据时显示—。`;
            document.getElementById('link-health-scope').title = document.getElementById('listing-link-health').title;
        }, document.getElementById('listing-link-health')),
    ]);
}

// 开品进度逐日大图（飞书 Base「每日开品目标」逐日口径，仅铺货组 · 仅 group_type=ph）
async function renderDevProgress() {
    const panel = document.getElementById('dev-progress-panel');
    if (!panel) return;
    if (currentGroupType !== 'ph') { panel.style.display = 'none'; return; }
    try {
        const r = await fetch('/api/product-dev-daily?group_type=ph');
        const d = await r.json();
        if (!d.enabled || !d.days || d.days.length === 0) { panel.style.display = 'none'; return; }
        panel.style.display = 'block';

        const days = d.days, done = d.done, plan = d.plan, todayIdx = d.todayIdx;

        // KPI 周聚合由服务端按真实日期算好（逐日序列跳周末/空缺，前端不能靠 index 推日期）
        const k = d.kpi || {};
        const yesterdayDone = k.yesterday_done || 0;
        const yesterdayPlan = k.yesterday_plan || 0;
        const yesterdayLabel = k.yesterday_label || (todayIdx > 0 ? days[todayIdx - 1] : '-');
        const weekPlan = k.week_plan || 0;
        const lwDone = k.last_week_done || 0;
        const lwPlan = k.last_week_plan || 0;
        const rate = lwPlan > 0 ? Math.round(lwDone / lwPlan * 100) : 0;

        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
        set('dp-today-done', yesterdayDone);
        set('dp-today-plan', '/ ' + yesterdayPlan);
        set('dp-today-foot', yesterdayLabel + ' · 昨日');
        set('dp-week-plan', weekPlan.toLocaleString());
        set('dp-lastweek-done', lwDone.toLocaleString());
        set('dp-lastweek-plan', lwPlan.toLocaleString());
        set('dp-rate', rate);
        const rateCard = document.getElementById('dp-rate-card');
        const rateVal = document.querySelector('#dp-rate-card .dp-kpi-val');
        const rateFoot = document.getElementById('dp-rate-foot');
        if (rate >= 100) {
            if (rateCard) rateCard.className = 'dp-kpi green';
            if (rateVal) rateVal.className = 'dp-kpi-val good';
            if (rateFoot) rateFoot.textContent = '✓ 已达标';
        } else {
            if (rateCard) rateCard.className = 'dp-kpi amber';
            if (rateVal) rateVal.className = 'dp-kpi-val';
            if (rateFoot) rateFoot.textContent = '未达标';
        }
        // 堆叠柱：仅展示到昨天。绿段=目标内完成，浅绿=超出目标，红段=欠缺(plan-done)。
        const chartEndIdx = Math.max(-1, todayIdx - 1);
        const chartDays = days.slice(0, chartEndIdx + 1);
        const chartDone = done.slice(0, chartEndIdx + 1).map(v => Number(v || 0));
        const chartPlan = plan.slice(0, chartEndIdx + 1).map(v => Number(v || 0));
        const doneSeg = chartDone.map((v, i) => Math.min(v, chartPlan[i]));
        const overSeg = chartDone.map((v, i) => Math.max(v - chartPlan[i], 0));
        const gapSeg = chartDone.map((v, i) => Math.max(chartPlan[i] - v, 0));
        // 完成段：达标/超额时它是柱顶 → 顶部圆角；有欠缺时在下方 → 不圆角
        const doneData = doneSeg.map((v, i) => ({
            value: v, itemStyle: { color: '#10b981', borderRadius: (gapSeg[i] > 0 || overSeg[i] > 0) ? [0, 0, 0, 0] : [5, 5, 0, 0] }
        }));
        const overData = overSeg.map(v => ({
            value: v, itemStyle: { color: '#34d399', borderRadius: [5, 5, 0, 0] }
        }));

        const chartDom = document.getElementById('dev-progress-chart');
        if (!chartDom) return;
        if (!window._devProgressChart) window._devProgressChart = echarts.init(chartDom);
        const todayLabel = null;
        window._devProgressChart.setOption({
            grid: { left: 46, right: 30, top: 36, bottom: 40 },
            tooltip: {
                trigger: 'axis', axisPointer: { type: 'shadow' },
                formatter: p => {
                    const i = p[0].dataIndex;
                    const gap = chartPlan[i] - chartDone[i];
                    const tag = gap > 0 ? `<span style="color:#dc2626">欠缺 ${gap}</span>` : `达标（超额 ${-gap}）`;
                    return `<b>${days[i]}</b><br/>已完成 <b>${done[i]}</b> / 计划 <b>${plan[i]}</b><br/>${tag}`;
                }
            },
            xAxis: { type: 'category', data: chartDays, axisLine: { lineStyle: { color: '#e5e7eb' } }, axisLabel: { color: '#374151', fontSize: 14, fontWeight: 600 } },
            yAxis: { type: 'value', splitLine: { lineStyle: { color: '#f3f4f6' } }, axisLabel: { color: '#6b7280', fontSize: 13 } },
            series: [
                { name: '已完成', type: 'bar', stack: 'dev', barWidth: '52%', z: 2, data: doneData,
                  label: { show: true, position: 'inside', color: '#fff', fontSize: 14, fontWeight: 700,
                    formatter: p => (chartDone[p.dataIndex] > 0 ? chartDone[p.dataIndex] : '') },
                  markLine: todayLabel ? { silent: true, symbol: 'none', lineStyle: { color: '#94a3b8', type: 'dashed' },
                    data: [{ xAxis: todayLabel, label: { formatter: '今天', color: '#64748b', fontSize: 13 } }] } : undefined },
                { name: '超出目标', type: 'bar', stack: 'dev', barWidth: '52%', z: 3, data: overData,
                  label: { show: true, position: 'top', color: '#059669', fontSize: 14, fontWeight: 700,
                    formatter: p => (p.value > 0 ? '超' + p.value : '') } },
                { name: '欠缺', type: 'bar', stack: 'dev', barWidth: '52%', z: 2, data: gapSeg,
                  itemStyle: { color: '#f87171', borderRadius: [5, 5, 0, 0] },
                  label: { show: true, position: 'top', color: '#dc2626', fontSize: 14, fontWeight: 700,
                    formatter: p => (p.value > 0 ? '缺' + p.value : '') } }
            ]
        }, true);
        window._devProgressChart.resize();

        const renderGroupDetail = () => {
            const titleEl = document.getElementById('dp-group-detail-title');
            const gridEl = document.getElementById('dp-group-detail-grid');
            if (!gridEl) return;
            const dateKeys = d.dateKeys || [];
            const groupDaily = d.groupDaily || {};
            const todayKey = d.todayKey || dateKeys[todayIdx] || dateKeys[dateKeys.length - 1];
            const toDate = (key) => {
                const parts = String(key || '').split('-').map(n => parseInt(n, 10));
                return parts.length === 3 && parts.every(Number.isFinite) ? new Date(parts[0], parts[1] - 1, parts[2]) : null;
            };
            const todayDate = toDate(todayKey) || new Date();
            const weekStart = new Date(todayDate);
            weekStart.setDate(todayDate.getDate() - ((todayDate.getDay() + 6) % 7));
            const weekStartKey = `${weekStart.getFullYear()}-${String(weekStart.getMonth() + 1).padStart(2, '0')}-${String(weekStart.getDate()).padStart(2, '0')}`;
            const esc = (v) => String(v == null ? '' : v)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
            const buildRows = (keys) => Object.entries(groupDaily).map(([name, byDate]) => {
                let p = 0, v = 0;
                keys.forEach(key => {
                    const row = (byDate && byDate[key]) || {};
                    p += Number(row.plan || 0);
                    v += Number(row.done || 0);
                });
                return { name, plan: p, done: v, gap: Math.max(p - v, 0), over: Math.max(v - p, 0) };
            }).filter(r => r.plan > 0 || r.done > 0)
              .sort((a, b) => (b.gap - a.gap) || (b.plan - a.plan) || a.name.localeCompare(b.name, 'zh-CN'));
            const formatKey = (dt) => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
            const prevWeekStart = new Date(weekStart);
            prevWeekStart.setDate(weekStart.getDate() - 7);
            const prevWeekEnd = new Date(weekStart);
            const currentKeys = dateKeys.filter(key => key >= weekStartKey && key < todayKey);
            const prevKeys = dateKeys.filter(key => key >= formatKey(prevWeekStart) && key < formatKey(prevWeekEnd));
            const renderSection = (title, keys, emptyText) => {
                const rows = buildRows(keys);
                const misses = rows.filter(r => r.gap > 0);
                const completed = rows.filter(r => r.gap <= 0);
                const lastKey = keys[keys.length - 1] || '';
                const lastLabel = lastKey ? lastKey.slice(5).replace('-', '/') : '暂无截止日';
                const cards = rows.length ? rows.map(r => {
                    const ok = r.gap <= 0;
                    const tag = ok ? `达标${r.over ? ' +' + r.over : ''}` : `缺${r.gap}`;
                    return `
                        <div class="dp-group-gap ${ok ? 'ok' : ''}" title="${esc(r.name)} ${title}截至${lastLabel} ${r.done}/${r.plan}">
                            <div style="min-width:0;">
                                <div class="dp-group-name">${esc(r.name)}</div>
                                <div class="dp-group-meta">${r.done} / ${r.plan}</div>
                            </div>
                            <div class="dp-group-gap-num">${tag}</div>
                        </div>`;
                }).join('') : `<div class="dp-detail-empty">${emptyText}</div>`;
                return `
                    <div class="dp-week-section">
                        <div class="dp-week-title">${title} (${rows.length}) · 未达成 ${misses.length} / 已完成 ${completed.length}</div>
                        <div class="dp-detail-grid">${cards}</div>
                    </div>`;
            };
            if (titleEl) titleEl.textContent = '小组完成情况';
            gridEl.innerHTML = [
                renderSection('本周截至昨日小组完成情况', currentKeys, '本周截至昨日暂无已截止任务'),
                renderSection('上周小组完成情况', prevKeys, '上周暂无可展示记录')
            ].join('');
        };
        renderGroupDetail();
    } catch (err) {
        console.error('开品进度大图加载失败:', err);
        panel.style.display = 'none';
    }
}

// 隐私脱敏：把 B0xxxxxxxx 形态的 ASIN 后 8 位用 * 替换；支持单个或逗号串
function maskAsin(s) {
    if (!s) return s;
    return String(s).replace(/B0[A-Z0-9]{8}/gi, m => m.substring(0, 2) + '********');
}

function fmtUSD(val) {
    const absVal = Math.abs(val);
    if (absVal > 10000) return '$' + (val / 10000).toFixed(2) + 'W';
    return '$' + Math.round(val).toLocaleString();
}

function fmtCNY(val) {
    const absVal = Math.abs(val);
    if (absVal > 10000) return '¥' + (val / 10000).toFixed(2) + 'W';
    return '¥' + Math.round(val).toLocaleString();
}

function fmtInt(val) {
    const absVal = Math.abs(val);
    if (absVal > 10000) return (val / 10000).toFixed(2) + 'W';
    return Math.round(val).toLocaleString();
}

function fmtDensity(val) {
    return (val * 100).toFixed(2) + '%';
}

// 各运营（非铺货为各小组）销量 / 销售额 / 利润占比 —— 合并排名表（2026-09-24 方案 B，替代原三张占比卡）。
// 三个接口仍各自拉取、各自调用 renderShareRanking；这里只把该项数据存起来，再整体重画同一张表：
// 每人一行，三项并排（条形以该项第一名为满格 + 数值 + 占比 + 该项名次 #n），点列头按那一项排序。
// 铺货剔除管理行、占比只按正数合计、合计含负数，均与改版前一致。
// 列顺序与昨日 KPI、排行榜一致：销量 → 销售额 → 利润；默认按利润排序（2026-09-24 用户定）
const shareRanking = BIShareRanking.create({
    isPhGroup,
    visibleRows: items => visiblePhRankingRows(items, isPhGroup()),
    escapeHtml: weeklyEscape,
});

function renderShareRanking(items, containerId, formatter) {
    shareRanking.set(items, containerId, formatter);
}

function setRankingMessage(containerId, message) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = `<span class="text-gray-400">${message}</span>`;
}

function renderPodium(items, containerId, formatter, totalValue) {
    const container = document.getElementById(containerId);
    if (!container) return;

    let totalEl = document.getElementById(containerId + '-total');
    if (!totalEl) {
        totalEl = document.createElement('div');
        totalEl.id = containerId + '-total';

        let themeClass = '';
        if (containerId.includes('revenue')) themeClass = 'ranking-total-revenue';
        else if (containerId.includes('profit')) themeClass = 'ranking-total-profit';
        else if (containerId.includes('density')) themeClass = 'ranking-total-density';
        else if (containerId.includes('sales')) themeClass = 'ranking-total-sales';

        totalEl.className = `ranking-total-badge ${themeClass}`;
        container.parentNode.insertBefore(totalEl, container);
    }
    if (totalValue !== undefined) {
        const label = containerId.includes('density') ? '平均' : '总计';
        totalEl.innerHTML = `<span class="ranking-total-label">${label}</span><span class="ranking-total-value">${formatter(totalValue)}</span>`;
    }

    if (!items || items.length === 0) {
        container.innerHTML = '<span class="text-gray-400">暂无数据</span>';
        return;
    }

    const isRevenue = containerId.includes('revenue');
    const isProfit = containerId.includes('profit');
    const isDensity = containerId.includes('density');
    const isSales = containerId.includes('sales') && !isRevenue;

    // 当铺货龙虎榜且数据大于4个时，采用紧凑列表样式
    if (isPhGroup() && items.length > 4) {
        container.classList.remove('flex', 'items-end', 'justify-around', 'h-48');
        container.style.display = 'block';
        container.style.height = 'auto';
        container.style.padding = '10px 0';
        
        const html = items.map((item, index) => {
            const rank = index + 1;
            let rankStyle = 'background-color: #f3f4f6; color: #4b5563; font-weight: bold; width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; margin-right: 12px;';
            if (rank === 1) rankStyle = 'background-color: #fef08a; color: #b45309; font-weight: bold; width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; margin-right: 12px;';
            else if (rank === 2) rankStyle = 'background-color: #e5e7eb; color: #374151; font-weight: bold; width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; margin-right: 12px;';
            else if (rank === 3) rankStyle = 'background-color: #ffedd5; color: #b45309; font-weight: bold; width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; margin-right: 12px;';
            
            return `
                <div style="display: flex; align-items: center; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid #f3f4f6;">
                    <div style="display: flex; align-items: center;">
                        <div style="${rankStyle}">${rank}</div>
                        <span style="font-weight: 600; color: #374151; font-size: 14px;">${item.name}</span>
                    </div>
                    <span style="font-weight: 600; color: #111827; font-size: 14px;">${formatter(item.value)}</span>
                </div>
            `;
        }).join('');
        container.innerHTML = html;
        return;
    }

    // 恢复默认的卡片样式所需的类名和样式
    container.classList.add('flex', 'items-end', 'justify-around', 'h-48');
    container.style.display = '';
    container.style.height = '';
    container.style.padding = '';

    const podiumOrder = [];
    if (items[3]) podiumOrder.push({ ...items[3], rank: 4 });
    if (items[1]) podiumOrder.push({ ...items[1], rank: 2 });
    if (items[0]) podiumOrder.push({ ...items[0], rank: 1 });
    if (items[2]) podiumOrder.push({ ...items[2], rank: 3 });
    if (items[4]) podiumOrder.push({ ...items[4], rank: 5 });

    const html = podiumOrder.map(item => {
        let iconColor, barColor, barBgColor;

        if (isRevenue) {
            if (item.rank === 1) {
                barColor = '#165DFF';
                barBgColor = 'rgba(22, 93, 255, 0.2)';
                iconColor = 'bg-blue-100 text-blue-600';
            } else {
                barColor = '#94BFFF';
                barBgColor = 'rgba(22, 93, 255, 0.1)';
                iconColor = 'bg-gray-100 text-gray-500';
            }
        } else if (isSales) {
            if (item.rank === 1) {
                barColor = '#00B42A';
                barBgColor = 'rgba(0, 180, 42, 0.2)';
                iconColor = 'bg-green-100 text-green-600';
            } else {
                barColor = '#86E0A4';
                barBgColor = 'rgba(0, 180, 42, 0.1)';
                iconColor = 'bg-gray-100 text-gray-500';
            }
        } else if (isDensity) {
            if (item.rank === 1) {
                barColor = '#722ED1';
                barBgColor = 'rgba(114, 46, 209, 0.2)';
                iconColor = 'bg-purple-100 text-purple-600';
            } else {
                barColor = '#B37FEB';
                barBgColor = 'rgba(114, 46, 209, 0.1)';
                iconColor = 'bg-gray-100 text-gray-500';
            }
        } else if (isProfit) {
            if (item.rank === 1) {
                barColor = '#F53F3F';
                barBgColor = 'rgba(245, 63, 63, 0.2)';
                iconColor = 'bg-red-100 text-red-600';
            } else {
                barColor = '#FFB6B6';
                barBgColor = 'rgba(245, 63, 63, 0.1)';
                iconColor = 'bg-gray-100 text-gray-500';
            }
        } else {
            barColor = '#94BFFF';
            barBgColor = 'rgba(22, 93, 255, 0.1)';
            iconColor = 'bg-gray-100 text-gray-500';
        }

        let heightClass = 'h-12';
        if (item.rank === 1) heightClass = 'h-32';
        else if (item.rank === 2) heightClass = 'h-24';
        else if (item.rank === 3) heightClass = 'h-20';
        else if (item.rank === 4) heightClass = 'h-16';

        const valueClass = isSales ? 'ranking-value ranking-value-lg' : 'ranking-value ranking-value-sm';

        return `
            <div class="ranking-item">
                <div class="flex flex-col items-center mb-2 w-full">
                    <div class="ranking-badge ${iconColor}">
                        ${item.rank}
                    </div>
                    <span class="ranking-name">${item.name}</span>
                    <span class="${valueClass}">${formatter(item.value)}</span>
                </div>
                <div class="ranking-bar-container ${heightClass}" style="background-color: ${barBgColor}">
                    <div class="ranking-bar" style="background-color: ${barColor};"></div>
                </div>
            </div>
        `;
    }).join('');

    container.innerHTML = html;
}

async function updateSalesTargets() {
    const container = document.getElementById('grid-targets');

    if (currentGroupType !== 'jp') {
        container.style.display = 'none';
        return;
    }
    container.style.display = 'grid';

    try {
        const { startDate } = getDateRange();
        const d = new Date(startDate);
        const year = d.getFullYear();
        const month = d.getMonth() + 1;

        const response = await fetch(`/api/sales-targets?year=${year}&month=${month}`);
        const data = await response.json();

        if (!data || data.length === 0) {
            container.innerHTML = '<span class="text-gray-400">暂无目标数据</span>';
            return;
        }

        const fmtK = val => {
            const abs = Math.abs(val);
            if (abs >= 10000) return '$' + (val / 10000).toFixed(2) + 'W';
            if (abs >= 1000) return '$' + (val / 1000).toFixed(1) + 'K';
            return '$' + Math.round(val).toLocaleString();
        };

        // 计算当月节奏预估
        const now = new Date();
        const selectedMonthStart = new Date(year, month - 1, 1);
        const currentMonthStart = new Date(now.getFullYear(), now.getMonth(), 1);
        const daysInMonth = new Date(year, month, 0).getDate();
        const daysPassed = selectedMonthStart.getTime() === currentMonthStart.getTime()
            ? Math.max(now.getDate() - 1, 1)
            : selectedMonthStart < currentMonthStart
                ? daysInMonth
                : 1;

        const html = data.map((item, index) => {
            const mPct = parseFloat(item.monthRate) || 0;
            const yPct = parseFloat(item.yearRate) || 0;
            const monthGap = Math.max(item.monthTarget - item.monthActual, 0);
            const yearGap = Math.max(item.yearTarget - item.yearActual, 0);
            const paceEst = (item.monthActual / daysPassed) * daysInMonth;
            const pacePct = item.monthTarget > 0 ? (paceEst / item.monthTarget) * 100 : 0;
            const mProgress = Math.min(mPct, 100);
            const yProgress = Math.min(yPct, 100);

            // 状态标签
            let statusTag = '';
            if (mPct >= 80) statusTag = '<span class="bi-status is-good">达标</span>';
            else if (mPct >= 50) statusTag = '<span class="bi-status is-warn">有风险</span>';
            else statusTag = '<span class="bi-status is-bad">落后</span>';

            if (pacePct >= 100) statusTag = '<span class="bi-status is-good">高</span>';
            else if (pacePct >= 95) statusTag = '<span class="bi-status is-info">正常</span>';
            else statusTag = '<span class="bi-status is-bad">落后</span>';

            const paceTone = pacePct >= 100 ? 'good' : pacePct >= 95 ? 'info' : 'bad';
            const mBarColor = `var(--bi-${paceTone})`;
            const mTextColor = paceTone === 'info' ? 'var(--bi-info-ink)' : `var(--bi-${paceTone}-ink)`;

            return `
                <div class="dashboard-card target-card" style="height:auto;flex:none;padding:20px 22px">
                    <div style="margin-bottom:18px;text-align:center">
                        <h3 style="font-size:18px;font-weight:700;color:var(--bi-ink);margin:0">${item.name}</h3>
                    </div>

                    <!-- 当月达成 -->
                    <div style="margin-bottom:18px">
                        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                            <span style="font-size:15px;color:var(--bi-ink-3);font-weight:500">当月达成</span>
                            <div style="display:flex;align-items:center;gap:8px">
                                <span style="font-size:16px;font-weight:700;color:${mTextColor};font-variant-numeric:tabular-nums">${mPct}%</span>
                                ${statusTag}
                            </div>
                        </div>
                        <div style="width:100%;height:10px;background:var(--bi-sunken);border-radius:5px;overflow:hidden">
                            <div style="width:${mProgress}%;height:100%;background:${mBarColor};border-radius:5px;transition:width .5s"></div>
                        </div>
                        <div style="display:flex;justify-content:space-between;margin-top:6px;font-size:14.5px;font-variant-numeric:tabular-nums">
                            <span style="color:var(--bi-ink-3)">已完成 <b style="color:var(--bi-ink)">${fmtK(item.monthActual)}</b></span>
                            <span style="color:var(--bi-ink-3)">目标 <b style="color:var(--bi-ink)">${fmtK(item.monthTarget)}</b></span>
                        </div>
                        <div style="display:flex;justify-content:space-between;margin-top:4px;font-size:14.5px;font-variant-numeric:tabular-nums">
                            <span style="color:var(--bi-ink-3)">缺口 <b style="color:var(--bi-bad-ink)">${fmtK(monthGap)}</b></span>
                            <span style="color:var(--bi-ink-3)">节奏预估 <b style="color:var(--bi-ink-2)">${fmtK(paceEst)}</b></span>
                        </div>
                    </div>

                    <!-- 全年进度 -->
                    <div style="border-top:1px solid var(--bi-line);padding-top:14px">
                        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                            <span style="font-size:15px;color:var(--bi-ink-3);font-weight:500">全年进度</span>
                            <span style="font-size:16px;font-weight:700;color:var(--bi-ink);font-variant-numeric:tabular-nums">${yPct}%</span>
                        </div>
                        <div style="width:100%;height:10px;background:var(--bi-sunken);border-radius:5px;overflow:hidden">
                            <div style="width:${yProgress}%;height:100%;background:var(--bi-sales);border-radius:5px;transition:width .5s"></div>
                        </div>
                        <div style="display:flex;justify-content:space-between;margin-top:6px;font-size:14.5px;font-variant-numeric:tabular-nums">
                            <span style="color:var(--bi-ink-3)">已完成 <b style="color:var(--bi-ink)">${fmtK(item.yearActual)}</b></span>
                            <span style="color:var(--bi-ink-3)">目标 <b style="color:var(--bi-ink)">${fmtK(item.yearTarget)}</b></span>
                        </div>
                        <div style="margin-top:4px;font-size:14.5px;color:var(--bi-ink-3);font-variant-numeric:tabular-nums">缺口 <b style="color:var(--bi-bad-ink)">${fmtK(yearGap)}</b></div>
                    </div>
                </div>
            `;
        }).join('');

        container.innerHTML = html;

    } catch (err) {
        console.error('更新销售目标失败:', err);
    }
}

let rankingRequestSeq = 0;
async function updateRankings() {
    const revision = ++rankingRequestSeq;
    const scope = JSON.stringify([currentGroupType, currentShop, currentRankingDate]);
    DensityKpi.clear();
    try {
        const dateQs = currentRankingDate ? `&date=${currentRankingDate}` : '';
        const response = await fetch(`/api/yesterday-rankings?group_type=${currentGroupType}&shop=${currentShop}${dateQs}`);
        if (!response.ok) return;
        const data = await response.json();
        if (revision !== rankingRequestSeq || scope !== JSON.stringify([currentGroupType, currentShop, currentRankingDate])) return;
        _rankingDayData = data;
        _tryMergeRankings();
    } catch (err) {
        console.error('更新排名失败:', err);
    }
}

async function updateLastWeekRankings() {
    try {
        const dateQs = currentRankingDate ? `&date=${currentRankingDate}` : '';
        const response = await fetch(`/api/last-week-rankings?group_type=${currentGroupType}&shop=${currentShop}${dateQs}`);
        if (!response.ok) return;
        const data = await response.json();
        if (!data || data.error) return;
        _rankingWeekData = data;
        _tryMergeRankings();
    } catch (err) {
        console.error('更新上周排名失败:', err);
    }
}

async function updateRankingDailySales() {
    try {
        const dateQs = currentRankingDate ? `&date=${currentRankingDate}` : '';
        const response = await fetch(`/api/ranking-daily-sales?group_type=${currentGroupType}&shop=${currentShop}${dateQs}`);
        if (!response.ok) return;
        const data = await response.json();
        if (!data || data.error) return;
        _rankingDailyData = data; // { dates: [...], data: { name: [d1,d2,...d7] } }
        _tryMergeRankings();
    } catch (err) {
        console.error('更新每日销量趋势失败:', err);
    }
}

async function updateAvgDailySales() {
    try {
        const { startDate, endDate } = getTrendDateRange();
        const params = new URLSearchParams({
            group_type: currentGroupType,
            shop: currentShop,
            startDate,
            endDate,
            _t: String(Date.now())
        });
        const response = await fetch(`/api/avg-daily-sales-7days?${params.toString()}`);
        const data = await response.json();

        if (data.error) {
            console.error('获取日均单量失败:', data.error);
            return;
        }

        currentAvgDailySales = parseFloat(data.avgDailySales) || 0;
        document.getElementById('avg-daily-sales').textContent = data.avgDailySales;
        document.getElementById('avg-sales-date-range').textContent = `${data.startDate} ~ ${data.endDate}`;

        const growthEl = document.getElementById('avg-sales-growth');
        const growth = parseFloat(data.growth);

        growthEl.textContent = (growth >= 0 ? '+' : '') + growth + '% 环比';
        growthEl.className = growth >= 0 ? 'growth-badge growth-up' : 'growth-badge growth-down';

        updateTurnoverDays();

    } catch (err) {
        console.error('更新日均单量失败:', err);
    }
}

async function updateGMV() {
    try {
        const { startDate, endDate } = getDateRange();
        const params = new URLSearchParams({
            group_type: currentGroupType,
            shop: currentShop,
            startDate,
            endDate,
            _t: String(Date.now())
        });
        const response = await fetch(`/api/gmv?${params.toString()}`);
        const data = await response.json();

        if (data.error) {
            console.error('获取数据失败:', data.error);
            return;
        }

        document.getElementById('gmv-usd').textContent = '$' + (parseFloat(data.gmvUsd) / 10000).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + 'W';
        document.getElementById('gmv-cny').textContent = `≈ ¥${(parseFloat(data.gmvCny) / 10000).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}W`;
        document.getElementById('total-sales').textContent = data.totalSales.toLocaleString();
        const startDay = new Date(`${startDate.slice(0, 10)}T00:00:00`);
        const endDay = new Date(`${endDate.slice(0, 10)}T00:00:00`);
        const periodDays = Math.max(1, Math.round((endDay - startDay) / 86400000) + 1);
        const dailyAverage = Number(data.totalSales || 0) / periodDays;
        document.getElementById('sales-daily-average').textContent = `日均 ${dailyAverage.toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;

        const profitVal = parseFloat(data.totalProfitCny);
        document.getElementById('total-profit').textContent = '¥' + (profitVal / 10000).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + 'W';

        const gmvGrowthEl = document.getElementById('gmv-growth');
        const salesGrowthEl = document.getElementById('sales-growth');
        const profitGrowthEl = document.getElementById('profit-growth');

        const updateGrowthStyle = (el, val) => {
            const numVal = parseFloat(val);
            el.textContent = (numVal >= 0 ? '+' : '') + val + '% 环比';
            el.className = numVal >= 0 ? 'growth-badge growth-up mt-1' : 'growth-badge growth-down mt-1';
        };

        updateGrowthStyle(gmvGrowthEl, data.gmvGrowth);
        updateGrowthStyle(salesGrowthEl, data.salesGrowth);
        updateGrowthStyle(profitGrowthEl, data.profitGrowth);
    } catch (err) {
        console.error('更新 GMV 失败:', err);
    }
}

async function loadShops() {
    try {
        const response = await fetch('/api/get-all-shops');
        const shops = await response.json();
        const select = document.getElementById('shop-select');

        select.innerHTML = '<option value="">全部站点</option>';

        shops.forEach(shop => {
            const option = document.createElement('option');
            option.value = shop;
            option.textContent = shop;
            select.appendChild(option);
        });
    } catch (err) {
        console.error('加载店铺列表失败:', err);
    }
}

loadShops();

// 铺货=按运营(merchandising) 聚合；全部/精铺=按小组(group) 聚合
function _shareDimension() { return isPhGroup() ? 'merchandising' : 'group'; }
function _shareTitlePrefix() { return isPhGroup() ? '各运营' : '各小组'; }
function _updateShareTitles() {
    const suffix = isPhGroup() ? '' : '';
    const p = _shareTitlePrefix();
    const setTxt = (id, txt) => { const el = document.getElementById(id); if (el) el.innerText = txt; };
    // 保留原有 "(本月)" 等周期后缀：只替换前缀
    const replaceTitle = (id, base) => {
        const el = document.getElementById(id);
        if (!el) return;
        const t = el.innerText || '';
        // 取出末尾括号后缀（如 "(本月)" / "(上月)"），用当前 prefix 重组
        const m = t.match(/\(([^)]*)\)\s*$/);
        const period = m ? ` (${m[1]})` : '';
        el.innerText = `${p}${base}${period}`;
    };
    replaceTitle('title-share-ranking', '销量 · 销售额 · 利润占比');
}

async function initGroupChart() {
    try {
        _updateShareTitles();
        const { startDate, endDate } = getDateRange();
        const dim = _shareDimension();
        const response = await fetch(`/api/gmv-by-group?group_type=${currentGroupType}&startDate=${startDate}&endDate=${endDate}&dimension=${dim}&shop=${currentShop}`);
        const data = await response.json();
        if (gmvChart) { gmvChart.dispose(); gmvChart = null; }
        renderShareRanking(data || [], 'groupSalesChart', fmtUSD);
    } catch (err) {
        console.error('初始化小组图表失败:', err);
    }
}

async function initSalesTrendChart() {
    try {
        if (trendChart) {
            trendChart.dispose();
            trendChart = null;
        }
        const { startDate, endDate } = getDateRange();
        const dim = _shareDimension();
        const response = await fetch(`/api/sales-volume-by-group?group_type=${currentGroupType}&startDate=${startDate}&endDate=${endDate}&dimension=${dim}&shop=${currentShop}`);
        const data = await response.json();
        renderShareRanking(data || [], 'orderTrendChart', fmtInt);
    } catch (err) {
        console.error('初始化销量趋势图表失败:', err);
    }
}

async function initProfitChart() {
    try {
        const { startDate, endDate } = getDateRange();
        const dim = _shareDimension();
        const response = await fetch(`/api/profit-by-group?group_type=${currentGroupType}&startDate=${startDate}&endDate=${endDate}&dimension=${dim}&shop=${currentShop}&_t=${Date.now()}`);
        const rawData = await response.json();

        if (profitChart) {
            profitChart.dispose();
            profitChart = null;
        }
        // 空数据也写进合并排名表：利润列显示「—」，不残留上一次的数
        renderShareRanking(Array.isArray(rawData) ? rawData : [], 'profitChart', fmtCNY);
    } catch (err) {
        console.error('初始化利润图表失败:', err);
    }
}

// ── 国家分布 3 饼图（销售/利润/店铺人员） ──
function _renderCountryPie(domId, instanceKey, title, data, valueFormatter, totalElId, totalText, metric) {
    const chartDom = document.getElementById(domId);
    if (!chartDom) return;
    // dispose previous instance if any
    const prev = window[instanceKey];
    if (prev) { try { prev.dispose(); } catch (e) {} }

    const totalEl = totalElId ? document.getElementById(totalElId) : null;
    if (totalEl) totalEl.innerHTML = '';

    if (!data || !data.length) {
        chartDom.innerHTML = `<div class="flex items-center justify-center h-full text-gray-400" style="height:100%;display:flex;align-items:center;justify-content:center;">暂无数据</div>`;
        window[instanceKey] = null;
        return;
    }

    chartDom.innerHTML = '';
    const chart = echarts.init(chartDom);
    window[instanceKey] = chart;

    const total = data.reduce((s, d) => s + (Number(d.value) || 0), 0);
    if (totalEl) totalEl.innerHTML = totalText || `总计: ${valueFormatter(total)}`;

    // 销售额 / 利润：按指标固定色的深浅着色（数值最大的块最深）；店铺人员不是经营指标，沿用国家色
    const shades = metric ? BI.tints(metric, data.length) : null;
    const rankOf = new Map([...data].sort((a, b) => (Number(b.value) || 0) - (Number(a.value) || 0)).map((item, i) => [item, i]));
    const colored = data.map((item, idx) => {
        const c = shades
            ? shades[rankOf.get(item)]
            : (_countryChipColors && _countryChipColors[item.name]) || ['#10b981','#f59e0b','#3b82f6','#ec4899','#6366f1','#8b5cf6','#14b8a6','#ef4444'][idx % 8];
        return { ...item, itemStyle: { color: c } };
    });

    chart.setOption({
        tooltip: {
            trigger: 'item',
            formatter: function (params) {
                return `${params.name}: ${valueFormatter(params.value)}`;
            }
        },
        legend: {
            bottom: '0%',
            left: 'center',
            itemWidth: 22,
            itemHeight: 12,
            textStyle: { fontSize: 14, fontWeight: 700, color: BI.color('ink') }
        },
        series: [{
            name: title,
            type: 'pie',
            radius: ['31%', '50%'],
            center: ['50%', '43%'],
            avoidLabelOverlap: true,
            label: {
                show: true,
                formatter: p => `${p.name}: ${valueFormatter(p.value)}`,
                overflow: 'none',
                color: BI.color('ink'),
                fontSize: 14,
                fontWeight: 800
            },
            labelLine: { length: 10, length2: 14 },
            data: colored
        }]
    });
}

async function initCountryCharts() {
    // 仅普通铺货模式展示；铺货-澳洲已限定单一国家，无需国家占比图。
    const cardIds = ['country-sales-chart','country-profit-chart','country-staff-chart'];
    const showCards = currentGroupType === 'ph';
    cardIds.forEach(id => {
        const d = document.getElementById(id);
        if (!d) return;
        const card = d.closest('.dashboard-card');
        if (card) card.style.display = showCards ? '' : 'none';
    });
    if (!showCards) {
        ['countrySalesChart','countryProfitChart','countryStaffChart'].forEach(k => {
            if (window[k]) { try { window[k].dispose(); } catch (e) {} window[k] = null; }
        });
        cardIds.forEach(id => {
            const d = document.getElementById(id);
            if (d) d.innerHTML = '';
        });
        return;
    }
    try {
        const { startDate, endDate } = getDateRange();
        const resp = await fetch(`/api/country-distribution?group_type=${currentGroupType}&startDate=${startDate}&endDate=${endDate}&shop=${currentShop}&_v=20260728-active-staff-v2`);
        if (!resp.ok) throw new Error('country-distribution HTTP ' + resp.status);
        const payload = await resp.json();

        _renderCountryPie('country-sales-chart', 'countrySalesChart', '销售', payload.sales || [], fmtUSD, 'country-sales-total', undefined, 'sales');
        _renderCountryPie('country-profit-chart', 'countryProfitChart', '利润', payload.profit || [], fmtCNY, 'country-profit-total', undefined, 'profit');
        const staffCountryPersonTotal = Number(payload.staffCountryPersonTotal ?? (payload.staff || []).reduce((s, d) => s + (Number(d.value) || 0), 0));
        const staffUniqueTotal = Number(payload.staffUniqueTotal ?? staffCountryPersonTotal);
        const staffTotalText = staffUniqueTotal === staffCountryPersonTotal
            ? `总计: ${Math.round(staffUniqueTotal)} 人`
            : `去重: ${Math.round(staffUniqueTotal)} 人 · 分布: ${Math.round(staffCountryPersonTotal)} 人次`;
        _renderCountryPie('country-staff-chart', 'countryStaffChart', '店铺人员', payload.staff || [], v => Math.round(v) + ' 人', 'country-staff-total', staffTotalText);
    } catch (err) {
        console.error('初始化国家分布图表失败:', err);
    }
}

function formatTrendChange(value, label) {
    const number = Number(value);
    if (!Number.isFinite(number)) return `${label} —`;
    const arrow = number >= 0 ? '↑' : '↓';
    return `${label}${arrow}${Math.abs(number).toFixed(1)}%`;
}

async function initTrend30DaysChart() {
    const chartDom = document.getElementById('trend30DaysChart');
    if (!chartDom) return;
    try {
        const allData = await loadDailyTrendWindow();
        const data = (Array.isArray(allData) ? allData : []).slice(-30);
        if (!data.length) {
            if (trend30DaysChart) {
                try { trend30DaysChart.dispose(); } catch (e) {}
                trend30DaysChart = null;
            }
            chartDom.removeAttribute('_echarts_instance_');
            chartDom.innerHTML = '<div class="flex items-center justify-center h-full text-gray-400">暂无销量数据</div>';
            return;
        }
        // Empty/error states replace chart children. A stale instance then fails in setOption.
        if (!chartDom.querySelector('canvas, svg')) {
            if (trend30DaysChart) {
                try { trend30DaysChart.dispose(); } catch (e) {}
                trend30DaysChart = null;
            }
            chartDom.removeAttribute('_echarts_instance_');
            chartDom.innerHTML = '';
        }
        trend30DaysChart = echarts.getInstanceByDom(chartDom) || echarts.init(chartDom);

        const dates = data.map(item => item.date.substring(5));
        const volumes = data.map(item => Number(item.sales_volume) || 0);
        const minValue = Math.min(...volumes);
        const maxValue = Math.max(...volumes);
        const minIndex = volumes.indexOf(minValue);
        const maxIndex = volumes.indexOf(maxValue);
        const displayOffset = Math.max(0, allData.length - data.length);
        const changeAt = (index) => {
            const sourceIndex = displayOffset + index;
            const current = Number(allData[sourceIndex]?.sales_volume) || 0;
            const previousDay = Number(allData[sourceIndex - 1]?.sales_volume) || 0;
            const previousWeek = Number(allData[sourceIndex - 7]?.sales_volume) || 0;
            return {
                daily: previousDay > 0 ? (current - previousDay) / previousDay * 100 : null,
                weekly: previousWeek > 0 ? (current - previousWeek) / previousWeek * 100 : null
            };
        };
        const minChange = changeAt(minIndex);
        const maxChange = changeAt(maxIndex);
        const changeColor = value => BI.color(Number(value) >= 0 ? 'good-ink' : 'bad-ink');
        const annotationLeftAt = (index) => {
            const pointRatio = dates.length > 1 ? index / (dates.length - 1) : 0.5;
            const plotPercent = 4 + pointRatio * 93;
            return `${Math.max(8, Math.min(88, plotPercent)).toFixed(1)}%`;
        };

        trend30DaysChart.setOption({
            animationDuration: 450,
            tooltip: {
                trigger: 'axis',
                formatter: params => {
                    const point = params[0];
                    const index = point.dataIndex;
                    const change = changeAt(index);
                    return `${data[index].date}<br/>${point.marker} 销量：<b>${Number(point.value).toLocaleString()} 个</b><br/>${formatTrendChange(change.daily, '日环比 ')}<br/>${formatTrendChange(change.weekly, '周同比 ')}`;
                }
            },
            title: [
                {
                    text: `最低：${minValue.toLocaleString()}`,
                    subtext: `${formatTrendChange(minChange.daily, '环 ')}\n${formatTrendChange(minChange.weekly, '同 ')}`,
                    left: annotationLeftAt(minIndex),
                    top: 0,
                    textAlign: 'center',
                    textStyle: { color: '#111827', fontSize: 15, fontWeight: 800 },
                    subtextStyle: { color: changeColor(minChange.daily), fontSize: 13, fontWeight: 700, lineHeight: 19 }
                },
                {
                    text: `最高：${maxValue.toLocaleString()}`,
                    subtext: `${formatTrendChange(maxChange.daily, '环 ')}\n${formatTrendChange(maxChange.weekly, '同 ')}`,
                    left: annotationLeftAt(maxIndex),
                    top: 0,
                    textAlign: 'center',
                    textStyle: { color: '#111827', fontSize: 15, fontWeight: 800 },
                    subtextStyle: { color: changeColor(maxChange.daily), fontSize: 13, fontWeight: 700, lineHeight: 19 }
                }
            ],
            grid: { left: '4%', right: '3%', top: 78, bottom: 42, containLabel: true },
            xAxis: {
                type: 'category',
                boundaryGap: false,
                data: dates,
                axisLabel: { fontSize: 13, interval: 3, rotate: 30 },
                axisTick: { alignWithLabel: true }
            },
            yAxis: {
                type: 'value',
                name: '销量（个）',
                min: 0,
                axisLabel: { fontSize: 13 },
                splitLine: { lineStyle: { color: '#e5e7eb', type: 'dashed' } }
            },
            series: [{
                name: '销量',
                type: 'line',
                data: volumes,
                smooth: 0.18,
                symbol: 'circle',
                symbolSize: 5,
                lineStyle: { color: BI.color('units'), width: 3 },
                itemStyle: { color: BI.color('units') },
                areaStyle: {
                    color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                        { offset: 0, color: BI.color('units', 0.28) },
                        { offset: 1, color: BI.color('units', 0.03) }
                    ])
                },
                markLine: {
                    silent: true,
                    symbol: 'none',
                    label: { show: false },
                    data: [
                        { xAxis: dates[minIndex], lineStyle: { color: BI.color('bad'), type: 'dashed', width: 1 } },
                        { xAxis: dates[maxIndex], lineStyle: { color: BI.color('good'), type: 'dashed', width: 1 } }
                    ]
                }
            }]
        }, true);
    } catch (err) {
        console.error('初始化近30天销量趋势图失败:', err);
        if (trend30DaysChart) {
            try { trend30DaysChart.dispose(); } catch (e) {}
            trend30DaysChart = null;
        }
        chartDom.removeAttribute('_echarts_instance_');
        chartDom.innerHTML = '<div class="flex items-center justify-center h-full text-gray-400">近30天销量数据加载失败</div>';
    }
}

async function initTrend7DaysChart() {
    try {
        let data;
        if (currentDateRange === 'month') {
            const allData = await loadDailyTrendWindow();
            data = (Array.isArray(allData) ? allData : []).slice(-7);
        } else {
            const { startDate, endDate } = getTrendDateRange();
            const params = new URLSearchParams({
                group_type: currentGroupType,
                shop: currentShop,
                startDate,
                endDate,
                _t: String(Date.now())
            });
            const response = await fetch(`/api/daily-trend-7days?${params.toString()}`);
            data = await response.json();
        }

        const chartDom = document.getElementById('trend7DaysChart');
        if (!trend7DaysChart) {
            trend7DaysChart = echarts.init(chartDom);
            // resize handled by global handler
        }

        const dates = data.map(item => item.date.substring(5));
        const revenue = data.map(item => item.revenue_usd);
        const profit = data.map(item => item.profit_cny);
        const volume = data.map(item => item.sales_volume);
        const labelCount = dates.length;
        const barLabelFontSize = getDailyTrendLabelFontSize(labelCount, 14);
        const lineLabelFontSize = getDailyTrendLabelFontSize(labelCount, 16);
        const amountAxis = getNiceTrendAxis([...revenue, ...profit], 0.35);
        const volumeAxis = getNiceTrendAxis(volume, 0.35);

        const option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'cross' },
                formatter: function (params) {
                    let result = `${params[0].axisValue}<br/>`;
                    const metricOrder = name => { const i = ['销量', '销售额', '利润'].findIndex(k => name.includes(k)); return i < 0 ? 9 : i; };
                    params.slice().sort((a, b) => metricOrder(a.seriesName) - metricOrder(b.seriesName)).forEach(item => {
                        let val = item.value;
                        let unit = '';
                        if (item.seriesName.includes('销售额')) {
                            unit = '$';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else if (item.seriesName.includes('利润')) {
                            unit = '¥';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else {
                            unit = '';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        }
                        result += `${item.marker} ${item.seriesName}: ${unit}${val}<br/>`;
                    });
                    return result;
                }
            },
            legend: {
                data: ['销量', '销售额(USD)', '利润(CNY)'],
                bottom: 0,
                textStyle: { fontSize: 14 }
            },
            grid: {
                left: '3%',
                right: '3%',
                bottom: '10%',
                top: '20%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: dates,
                axisPointer: { type: 'shadow' },
                axisLabel: { fontSize: 14 }
            },
            yAxis: [
                {
                    type: 'value',
                    name: '金额',
                    min: amountAxis.min,
                    max: amountAxis.max,
                    axisLabel: {
                        formatter: function (value) {
                            return formatTrendMoney(value);
                        },
                        fontSize: 14
                    },
                    splitLine: { show: true, lineStyle: { type: 'dashed' } }
                },
                {
                    type: 'value',
                    name: '销量',
                    min: volumeAxis.min,
                    max: volumeAxis.max,
                    axisLabel: {
                        formatter: function (value) {
                            return Number(value).toLocaleString();
                        },
                        fontSize: 14
                    },
                    splitLine: { show: false }
                }
            ],
            series: [
                {
                    name: '销售额(USD)',
                    type: 'bar',
                    data: revenue,
                    itemStyle: { color: BI.color('sales') },
                    barMinHeight: 4,
                    barGap: '30%',
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: barLabelFontSize,
                        fontWeight: 'bold',
                        color: BI.color('sales-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            if (!shouldShowDailyTrendLabel(params.dataIndex, labelCount)) return '';
                            return formatTrendMoney(params.value, '$');
                        }
                    }
                },
                {
                    name: '利润(CNY)',
                    type: 'bar',
                    data: profit,
                    itemStyle: { color: BI.color('profit') },
                    barMinHeight: 4,
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: barLabelFontSize,
                        fontWeight: 'bold',
                        color: BI.color('profit-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            if (!shouldShowDailyTrendLabel(params.dataIndex, labelCount)) return '';
                            return formatTrendMoney(params.value, '¥');
                        }
                    }
                },
                {
                    name: '销量',
                    type: 'line',
                    yAxisIndex: 1,
                    data: volume,
                    itemStyle: { color: BI.color('units') },
                    lineStyle: { width: 3 },
                    symbol: 'circle',
                    symbolSize: 8,
                    label: {
                        show: true,
                        position: 'top',
                        offset: [0, -6],
                        distance: 10,
                        fontSize: lineLabelFontSize,
                        fontWeight: 'bold',
                        color: BI.color('units-ink'),
                        backgroundColor: 'rgba(255,255,255,0.9)',
                        padding: [4, 6],
                        borderRadius: 4,
                        formatter: function (params) {
                            if (!shouldShowDailyTrendLabel(params.dataIndex, labelCount)) return '';
                            let valStr = params.value.toLocaleString();

                            const index = params.dataIndex;
                            if (data[index] && data[index].volume_growth !== undefined) {
                                const growth = data[index].volume_growth;
                                const sign = growth > 0 ? '+' : '';
                                return `{a|${valStr}}\n{${growth >= 0 ? 'up' : 'down'}|${sign}${growth}%}`;
                            }
                            return '{a|' + valStr + '}';
                        },
                        rich: {
                            a: {
                                fontSize: lineLabelFontSize,
                                fontWeight: 'bold',
                                color: BI.color('units-ink'),
                                align: 'center',
                                padding: [0, 0, 4, 0]
                            },
                            up: {
                                color: BI.color('good-ink'),
                                fontSize: 12,
                                align: 'center',
                                fontWeight: 'bold'
                            },
                            down: {
                                color: BI.color('bad-ink'),
                                fontSize: 12,
                                align: 'center',
                                fontWeight: 'bold'
                            }
                        }
                    }
                }
            ]
        };

        option && trend7DaysChart.setOption(option);

    } catch (err) {
        console.error('初始化近7天趋势图失败:', err);
    }
}

function _auForecastFormatNumber(value, unit = '') {
    const number = Number(value || 0);
    if (Math.abs(number) >= 10000) return `${unit}${(number / 10000).toFixed(2)}W`;
    return `${unit}${Math.round(number).toLocaleString('zh-CN')}`;
}

function _auForecastChangeText(value) {
    if (value == null || !Number.isFinite(Number(value))) return '较近30天 —';
    const number = Number(value);
    return `较近30天 ${number >= 0 ? '+' : ''}${number.toFixed(1)}%`;
}

function _auForecastKpi(label, value, sub, className = '') {
    return `<div class="au-forecast-kpi">
        <div class="au-forecast-kpi-label">${label}</div>
        <div class="au-forecast-kpi-value ${className}">${value}</div>
        <div class="au-forecast-kpi-sub">${sub}</div>
    </div>`;
}

async function initAuForecastChart() {
    const card = document.getElementById('au-forecast-card');
    const chartDom = document.getElementById('auForecastChart');
    const kpis = document.getElementById('au-forecast-kpis');
    const subtitle = document.getElementById('au-forecast-subtitle');
    const note = document.getElementById('au-forecast-note');
    if (!card || !chartDom || !kpis || !subtitle) return;

    if (currentGroupType !== 'ph-au') {
        card.style.display = 'none';
        if (auForecastChart) auForecastChart.clear();
        return;
    }

    card.style.display = '';
    card.classList.add('skeleton-loading');
    try {
        const params = new URLSearchParams({ shop: currentShop || '' });
        const response = await fetch(`/api/au-sales-profit-forecast?${params.toString()}`);
        if (!response.ok) {
            const detail = await response.json().catch(() => ({}));
            throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        const payload = await response.json();
        const rows = Array.isArray(payload.series) ? payload.series : [];
        if (!rows.length) throw new Error('暂无足够历史数据');

        const summary = payload.summary || {};
        const quality = payload.quality || {};
        const model = payload.model || {};
        const grade = String(quality.grade || 'D').toUpperCase();
        kpis.innerHTML = [
            _auForecastKpi('未来30天销量', _auForecastFormatNumber(summary.forecast_sales, ''), `预测日均 ${_auForecastFormatNumber(summary.forecast_daily_sales, '')} · ${_auForecastChangeText(summary.sales_change_pct)}`, 'sales'),
            _auForecastKpi('未来30天利润', _auForecastFormatNumber(summary.forecast_profit_cny, '¥'), _auForecastChangeText(summary.profit_change_pct), 'profit'),
            _auForecastKpi('模型可信度', grade, '用于趋势判断', `grade-${grade.toLowerCase()}`),
            _auForecastKpi('回测误差 WAPE', `${quality.sales_wape ?? '—'}% / ${quality.profit_wape ?? '—'}%`, '销量 / 利润'),
        ].join('');
        subtitle.textContent = `${payload.actual_start_date} 至 ${payload.as_of_date} 实际与回测 · ${payload.forecast_start_date} 至 ${payload.forecast_end_date} 预测`;
        if (note) {
            note.textContent = `本次选模：销量 ${model.sales_model || '—'} · 利润 ${model.profit_model || '—'}；StatsForecast + 原基线按最近${model.backtest_days || 14}天 WAPE 动态选优，结果会随每日数据更新。仅用于经营趋势判断，不替代采购与预算审批。`;
        }

        if (!auForecastChart) auForecastChart = echarts.init(chartDom);
        const style = getComputedStyle(card);
        const salesColor = style.getPropertyValue('--au-sales').trim() || '#2563eb';
        const profitColor = style.getPropertyValue('--au-profit').trim() || '#059669';
        const dates = rows.map(item => item.date);
        const metricArrays = (prefix) => {
            const actual = rows.map(item => item[`${prefix}_actual`] ?? null);
            const backtest = rows.map(item => item[`${prefix}_backtest`] ?? null);
            const forecast = rows.map(item => item[`${prefix}_forecast`] ?? null);
            const lower = rows.map(item => item[`${prefix}_lower`] ?? null);
            const band = rows.map(item => item[`${prefix}_upper`] == null || item[`${prefix}_lower`] == null
                ? null
                : Number(item[`${prefix}_upper`]) - Number(item[`${prefix}_lower`]));
            return { actual, backtest, forecast, lower, band };
        };
        const sales = metricArrays('sales');
        const profit = metricArrays('profit');
        const forecastStart = payload.forecast_start_date;
        const axisLabel = value => {
            const index = dates.indexOf(value);
            if (index === 0 || index === dates.length - 1 || value === forecastStart || index % 5 === 0) {
                return value.slice(5).replace('-', '/');
            }
            return '';
        };
        const tooltipFormatter = params => {
            const visible = params.filter(item => item.value != null && !item.seriesName.includes('区间'));
            if (!visible.length) return '';
            return `<strong>${visible[0].axisValue}</strong><br>` + visible.map(item => {
                const isProfit = item.seriesName.startsWith('利润');
                return `${item.marker}${item.seriesName}：${_auForecastFormatNumber(item.value, isProfit ? '¥' : '')}`;
            }).join('<br>');
        };
        const forecastLine = {
            silent: true,
            symbol: ['none', 'none'],
            lineStyle: { color: '#94a3b8', type: 'dashed', width: 1 },
            label: { show: true, formatter: '预测起点', color: '#64748b', fontSize: 12, position: 'insideEndTop' },
            data: [{ xAxis: forecastStart }],
        };
        const lineSeries = (name, data, xAxisIndex, yAxisIndex, color, type, withMark = false) => ({
            name,
            type: 'line',
            xAxisIndex,
            yAxisIndex,
            data,
            showSymbol: false,
            connectNulls: false,
            lineStyle: { color, width: type === 'actual' ? 2.5 : 2, type: type === 'backtest' ? 'dotted' : type === 'forecast' ? 'dashed' : 'solid' },
            itemStyle: { color },
            emphasis: { focus: 'series' },
            markLine: withMark ? forecastLine : undefined,
            z: 4,
        });
        const bandSeries = (name, lower, band, xAxisIndex, yAxisIndex, color) => [
            {
                name: `${name}区间下界`, type: 'line', xAxisIndex, yAxisIndex, data: lower,
                stack: `${name}-interval`, symbol: 'none', silent: true,
                lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 }, tooltip: { show: false }, z: 1,
            },
            {
                name: `${name}80%区间`, type: 'line', xAxisIndex, yAxisIndex, data: band,
                stack: `${name}-interval`, symbol: 'none', silent: true,
                lineStyle: { opacity: 0 }, areaStyle: { color, opacity: 0.10 }, tooltip: { show: false }, z: 1,
            },
        ];

        auForecastChart.setOption({
            animationDuration: 450,
            tooltip: { trigger: 'axis', confine: true, formatter: tooltipFormatter },
            title: [
                { text: '销量（件）', left: 8, top: 20, textStyle: { fontSize: 14, fontWeight: 700, color: '#334155' } },
                { text: '利润（元）', left: 8, top: '51%', textStyle: { fontSize: 14, fontWeight: 700, color: '#334155' } },
            ],
            grid: [
                { left: 72, right: 28, top: 60, height: '31%', containLabel: false },
                { left: 72, right: 28, top: '58%', height: '30%', containLabel: false },
            ],
            xAxis: [
                { type: 'category', gridIndex: 0, data: dates, boundaryGap: false, axisLabel: { show: false }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#cbd5e1' } } },
                { type: 'category', gridIndex: 1, data: dates, boundaryGap: false, axisLabel: { formatter: axisLabel, color: '#64748b', fontSize: 12 }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#cbd5e1' } } },
            ],
            yAxis: [
                { type: 'value', gridIndex: 0, min: 0, splitNumber: 4, axisLabel: { color: '#64748b', fontSize: 12 }, splitLine: { lineStyle: { color: '#e2e8f0', type: 'dashed' } } },
                { type: 'value', gridIndex: 1, splitNumber: 4, axisLabel: { color: '#64748b', fontSize: 12, formatter: value => _auForecastFormatNumber(value, '¥') }, splitLine: { lineStyle: { color: '#e2e8f0', type: 'dashed' } } },
            ],
            series: [
                ...bandSeries('销量', sales.lower, sales.band, 0, 0, salesColor),
                lineSeries('销量实际', sales.actual, 0, 0, salesColor, 'actual'),
                lineSeries('销量回测', sales.backtest, 0, 0, salesColor, 'backtest'),
                lineSeries('销量预测', sales.forecast, 0, 0, salesColor, 'forecast', true),
                ...bandSeries('利润', profit.lower, profit.band, 1, 1, profitColor),
                lineSeries('利润实际', profit.actual, 1, 1, profitColor, 'actual'),
                lineSeries('利润回测', profit.backtest, 1, 1, profitColor, 'backtest'),
                lineSeries('利润预测', profit.forecast, 1, 1, profitColor, 'forecast', true),
            ],
        }, true);
        requestAnimationFrame(() => auForecastChart && auForecastChart.resize());
    } catch (err) {
        console.error('初始化澳洲站预测图失败:', err);
        kpis.innerHTML = '';
        subtitle.textContent = `预测数据加载失败：${err.message || err}`;
        if (auForecastChart) auForecastChart.clear();
    } finally {
        card.classList.remove('skeleton-loading');
    }
}

let indexAnomalyRequestSeq = 0;
let indexAnomalyController = null;
async function updateIndexAnomalyAnalysis() {
    const list = document.getElementById('index-anomaly-list');
    if (!list) return;
    const seq = ++indexAnomalyRequestSeq;
    const group = currentGroupType;
    const shop = currentShop;
    const isCurrent = () => seq === indexAnomalyRequestSeq && group === currentGroupType && shop === currentShop;
    indexAnomalyController?.abort();
    const controller = indexAnomalyController = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    list.innerHTML = '<li class="news-item"><div class="news-content"><p class="news-text">销量纪录加载中…</p></div></li>';

    const formatUsd = (val) => {
        const n = parseFloat(val) || 0;
        if (n >= 10000) return '$' + (n / 10000).toFixed(2) + 'W';
        return '$' + n.toLocaleString(undefined, { maximumFractionDigits: 2 });
    };

    const shopParam = encodeURIComponent(currentShop || '');
    let extremes = null;
    try {
        const res = await fetch(`/api/sales-extremes?group_type=${group}&person=all&shop=${shopParam}`, { signal: controller.signal });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        extremes = await res.json();
    } catch (e) {
        extremes = null;
    } finally {
        clearTimeout(timeout);
    }
    if (!isCurrent()) return;
    list.innerHTML = '';

    if (!extremes || extremes.error) {
        const li = document.createElement('li');
        li.className = 'alert-item';
        li.innerHTML = `
            <span class="alert-icon">!</span>
            <div class="news-content">
                <p class="news-text">销量纪录加载失败，请点击顶部“刷新数据”重试。</p>
            </div>
        `;
        list.appendChild(li);
        return;
    }

    const historyRangeText = (extremes.historyRange && extremes.historyRange.minDate && extremes.historyRange.maxDate)
        ? `数据：${extremes.historyRange.minDate} ~ ${extremes.historyRange.maxDate}`
        : '';
    if (historyRangeText) {
        const li = document.createElement('li');
        li.className = 'news-item';
        li.innerHTML = `
            <div class="news-content">
                <p class="news-text">${historyRangeText}</p>
            </div>
        `;
        list.appendChild(li);
    }

    const makeRow = (dir, title, detail) => {
        const li = document.createElement('li');
        li.className = 'news-item';
        const iconClass = dir === 'up' ? 'up' : 'down';
        const arrow = dir === 'up' ? '↑' : '↓';
        li.innerHTML = `
            <span class="news-icon ${iconClass}">${arrow}</span>
            <div class="news-content">
                <p class="news-text">${title}：${detail}</p>
            </div>
        `;
        return li;
    };

    const fmtVol = (v) => (parseFloat(v) || 0).toLocaleString();

    const dMax = extremes.daily?.max;
    const wMax = extremes.window7d?.max;
    const wMin = extremes.window7d?.min;
    if (dMax) list.appendChild(makeRow('up', '单日销量最高', `${dMax.date}，销量 <strong style="color:#111827;">${fmtVol(dMax.sales_volume)}</strong>，销售额 ${formatUsd(dMax.revenue_usd)}`));

    if (wMax) list.appendChild(makeRow('up', '7天销量最高', `${wMax.startDate} ~ ${wMax.endDate}，总销量 <strong style="color:#111827;">${fmtVol(wMax.sales_volume)}</strong>，销售额 ${formatUsd(wMax.revenue_usd)}`));

    if (wMin) {
        list.appendChild(makeRow('down', '7天销量最低', `${wMin.startDate} ~ ${wMin.endDate}，总销量 <strong style="color:#111827;">${fmtVol(wMin.sales_volume)}</strong>，销售额 ${formatUsd(wMin.revenue_usd)}`));
    }

    // 新增：追加各小组环比异常产品UI模块 (由于是追加到最后，这里直接调用即可)
    if (!dMax && !wMax && !wMin) {
        const li = document.createElement('li');
        li.className = 'news-item';
        li.textContent = '当前范围暂无销量纪录';
        list.appendChild(li);
    }
    await renderGroupSkuAnomaly(list, isCurrent);
}

// 渲染各小组异常产品
async function renderGroupSkuAnomaly(containerList, isCurrent = () => true) {
    // "全部" 视图不展示按小组分析（Top3 涨跌幅）
    if (currentGroupType === 'all') return;
    const risesOnly = currentGroupType === 'ph-au' || currentGroupType === 'jp';
    try {
        const res = await fetch(`/api/group-sku-anomaly?group_type=${currentGroupType}&_t=${Date.now()}`);
        const data = await res.json();
        await preloadProductImageFields(data, ['imageUrl'], AUTH.fetch.bind(AUTH));
        if (!isCurrent()) return;
        if (!Array.isArray(data) || data.length === 0) return;

        const headerLi = document.createElement('li');
        headerLi.className = 'news-item';
        headerLi.style.marginTop = '15px';
        headerLi.style.borderTop = '1px dashed #e5e7eb';
        headerLi.style.paddingTop = '15px';
        headerLi.innerHTML = `
            <div class="news-content">
                <p class="news-text" style="font-weight: bold; color: #374151;">按小组分析 (近7天环比${risesOnly ? '涨幅' : '涨跌幅'}Top3)</p>
            </div>
        `;
        containerList.appendChild(headerLi);

        const buildProductsHtml = (products) => products.map(p => {
            const growth = parseFloat(p.growth) || 0;
            const growthText = `${growth > 0 ? '+' : ''}${growth}%`;
            const isUp = growth > 0, isDown = growth < 0;
            const growthColor = isUp ? 'var(--bi-good-ink)' : (isDown ? 'var(--bi-bad-ink)' : 'var(--bi-ink-3)');
            const growthBg = isUp ? 'var(--bi-good-soft)' : (isDown ? 'var(--bi-bad-soft)' : 'var(--bi-sunken)');
            const arrow = isUp ? '▲' : (isDown ? '▼' : '●');
            const diff = (parseInt(p.currentSales) || 0) - (parseInt(p.prevSales) || 0);
            const diffText = diff > 0 ? `+${diff}` : `${diff}`;
            const diffColor = diff > 0 ? 'var(--bi-good-ink)' : (diff < 0 ? 'var(--bi-bad-ink)' : 'var(--bi-ink-3)');
            const yesterdaySales = Number(p.yesterdaySales || 0).toLocaleString('zh-CN');
            const yesterdayGrowthValue = p.yesterdayGrowth == null ? null : Number(p.yesterdayGrowth);
            const yesterdayGrowthText = Number.isFinite(yesterdayGrowthValue)
                ? `${yesterdayGrowthValue > 0 ? '+' : ''}${yesterdayGrowthValue.toFixed(1)}%`
                : '—';
            const yesterdayGrowthColor = !Number.isFinite(yesterdayGrowthValue)
                ? '#94a3b8'
                : (yesterdayGrowthValue > 0 ? 'var(--bi-good-ink)' : (yesterdayGrowthValue < 0 ? 'var(--bi-bad-ink)' : 'var(--bi-ink-3)'));
            const sellerRank = Number(p.sellerRank) > 0 ? `#${Number(p.sellerRank).toLocaleString('zh-CN')}` : '—';
            const smallRank = Number(p.smallRank) > 0 ? `#${Number(p.smallRank).toLocaleString('zh-CN')}` : '—';
            const img = p.imageUrl
                ? `<img src="${localProductImage(p.imageUrl, true)}" alt="" style="width:56px;height:56px;object-fit:cover;border-radius:6px;flex-shrink:0;" onerror="this.style.display='none';this.insertAdjacentHTML('afterend','<div style=\\'width:56px;height:56px;background:#f3f4f6;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:10px;color:#9ca3af;flex-shrink:0;\\'>图片</div>')">`
                : `<div style="width:56px;height:56px;background:#f3f4f6;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:10px;color:#9ca3af;flex-shrink:0;">图片</div>`;
            // 主力变体
            const hasMain = p.mainAsin && p.variantCount > 1 && p.mainAsin !== p.sku;
            const mainDiff = (parseInt(p.mainCurrent) || 0) - (parseInt(p.mainPrev) || 0);
            const mainDiffColor = mainDiff > 0 ? '#ef4444' : (mainDiff < 0 ? '#10b981' : '#6b7280');
            const mainGrowthVal = parseFloat(p.mainGrowth) || 0;
            const mainGrowthColor = mainGrowthVal > 0 ? '#ef4444' : (mainGrowthVal < 0 ? '#10b981' : '#6b7280');
            const mainGrowthText = mainGrowthVal !== 0 ? `${mainGrowthVal > 0 ? '+' : ''}${mainGrowthVal}%` : '0%';

            return `
                <div style="width:100%;margin-top:6px;padding:10px;background:#ffffff;border:1px solid #f1f5f9;border-radius:8px;">
                    <div style="display:flex;align-items:center;gap:10px;">
                        ${img}
                        <div style="flex:1;min-width:0;">
                            <div style="font-size:0.88rem;font-weight:600;color:#111827;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:2px;" title="${p.productName}">${p.productName || '未知产品'}</div>
                            <div style="font-size:0.72rem;color:#9ca3af;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="子ASIN: ${maskAsin(p.childAsins || p.sku)}">
                                <span style="font-family:monospace;color:#6b7280;">${maskAsin(p.sku)}</span>${p.variantCount > 1 ? ` · <span style="color:#4f46e5;">${p.variantCount}变体</span>` : ''}
                            </div>
                            <div style="margin-top:3px;">
                                <span style="display:inline-block;font-size:0.75rem;font-weight:700;color:${growthColor};background:${growthBg};padding:2px 8px;border-radius:4px;white-space:nowrap;">${arrow} ${growthText.replace(/^-/, '')}</span>
                            </div>
                        </div>
                    </div>
                    <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:2px;margin-top:10px;padding-top:10px;border-top:1px solid #f1f5f9;">
                        <div style="text-align:center;">
                            <div style="font-size:0.7rem;color:#9ca3af;margin-bottom:2px;">近7天</div>
                            <div style="font-size:1rem;font-weight:700;color:#111827;">${p.currentSales}</div>
                        </div>
                        <div style="text-align:center;border-left:1px solid #f1f5f9;border-right:1px solid #f1f5f9;">
                            <div style="font-size:0.7rem;color:#9ca3af;margin-bottom:2px;">上期</div>
                            <div style="font-size:1rem;font-weight:700;color:#6b7280;">${p.prevSales}</div>
                        </div>
                        <div style="text-align:center;">
                            <div style="font-size:0.7rem;color:#9ca3af;margin-bottom:2px;">差值</div>
                            <div style="font-size:1rem;font-weight:700;color:${diffColor};">${diffText}</div>
                        </div>
                    </div>
                    <div style="margin-top:9px;padding-top:9px;border-top:1px solid #f1f5f9;">
                        <div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:6px;">
                            <div style="display:flex;align-items:center;justify-content:space-between;gap:5px;padding:6px 7px;background:#f8fafc;border-radius:4px;min-width:0;">
                                <span style="font-size:13.5px;color:#64748b;white-space:nowrap;">昨日销量</span>
                                <strong style="font-size:14px;color:#111827;white-space:nowrap;">${yesterdaySales}</strong>
                            </div>
                            <div style="display:flex;align-items:center;justify-content:space-between;gap:5px;padding:6px 7px;background:#f8fafc;border-radius:4px;min-width:0;">
                                <span style="font-size:13.5px;color:#64748b;white-space:nowrap;">日环比</span>
                                <strong style="font-size:14px;color:${yesterdayGrowthColor};white-space:nowrap;">${yesterdayGrowthText}</strong>
                            </div>
                        </div>
                        <div style="display:grid;gap:5px;margin-top:7px;">
                            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;min-width:0;" title="${p.sellerCategory || '暂无大类名称'}">
                                <span style="font-size:13.5px;color:#64748b;white-space:nowrap;">大类排名</span>
                                <strong style="font-size:14px;color:#111827;white-space:nowrap;">${sellerRank}</strong>
                            </div>
                            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;min-width:0;" title="${p.smallCategory || '暂无小类名称'}">
                                <span style="font-size:13.5px;color:#64748b;white-space:nowrap;">小类排名</span>
                                <strong style="font-size:14px;color:#111827;white-space:nowrap;">${smallRank}</strong>
                            </div>
                        </div>
                    </div>
                    ${hasMain ? `
                    <div style="margin-top:10px;padding:8px;background:#f9fafb;border-radius:6px;border-left:3px solid #4f46e5;">
                        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:0.7rem;color:#6b7280;gap:6px;">
                            <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;flex:1;" title="${p.mainProductName || ''}">⭐ <span style="font-family:monospace;color:#4f46e5;font-weight:600;">${maskAsin(p.mainAsin)}</span>${p.mainVariant ? ` · <span style="background:#eef2ff;color:#4338ca;padding:1px 6px;border-radius:3px;font-weight:600;">${p.mainVariant}</span>` : ''}</span>
                            <span style="font-weight:700;color:${mainGrowthColor};flex-shrink:0;">${mainGrowthText}</span>
                        </div>
                        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:2px;">
                            <div style="text-align:center;">
                                <div style="font-size:0.65rem;color:#9ca3af;">近7天</div>
                                <div style="font-size:0.9rem;font-weight:700;color:#111827;">${p.mainCurrent}</div>
                            </div>
                            <div style="text-align:center;border-left:1px solid #e5e7eb;border-right:1px solid #e5e7eb;">
                                <div style="font-size:0.65rem;color:#9ca3af;">上期</div>
                                <div style="font-size:0.9rem;font-weight:700;color:#6b7280;">${p.mainPrev}</div>
                            </div>
                            <div style="text-align:center;">
                                <div style="font-size:0.65rem;color:#9ca3af;">差值</div>
                                <div style="font-size:0.9rem;font-weight:700;color:${mainDiffColor};">${mainDiff > 0 ? '+' : ''}${mainDiff}</div>
                            </div>
                        </div>
                    </div>` : ''}
                </div>
            `;
        }).join('');

        data.forEach(groupData => {
            const { group, riseProducts, groupGrowth } = groupData;
            const declineProducts = risesOnly ? [] : groupData.declineProducts;
            if ((!declineProducts || declineProducts.length === 0) && (!riseProducts || riseProducts.length === 0)) return;

            const groupLi = document.createElement('li');
            groupLi.className = 'news-item';
            groupLi.style.flexDirection = 'column';
            groupLi.style.alignItems = 'flex-start';
            groupLi.style.marginBottom = '12px';

            const gg = parseFloat(groupGrowth);
            const ggNum = Number.isFinite(gg) ? gg : 0;
            const ggText = `${ggNum > 0 ? '+' : ''}${ggNum.toFixed(1)}%`;
            const ggColor = ggNum > 0 ? '#ef4444' : (ggNum < 0 ? '#10b981' : '#6b7280');

            const declineHtml = declineProducts && declineProducts.length > 0
                ? `<div style="font-size:0.8rem;font-weight:600;color:#10b981;margin-top:10px;margin-bottom:2px;">▼ 跌幅Top3</div>${buildProductsHtml(declineProducts)}`
                : '';
            const riseHtml = riseProducts && riseProducts.length > 0
                ? `<div style="font-size:0.8rem;font-weight:600;color:#ef4444;margin-top:10px;margin-bottom:2px;">▲ 涨幅Top3</div>${buildProductsHtml(riseProducts)}`
                : '';

            groupLi.innerHTML = `
                <div style="font-weight: 600; font-size: 0.95rem; margin-bottom: 4px; display: flex; align-items: center; justify-content: space-between; width: 100%;">
                    <div style="display: flex; align-items: center; color: #4f46e5;">
                        <span style="display: inline-block; width: 6px; height: 14px; background: #4f46e5; border-radius: 3px; margin-right: 6px;"></span>
                        ${group}
                    </div>
                    <div style="font-weight: 700; color: ${ggColor};">${ggText}</div>
                </div>
                <div style="width: 100%;">
                    ${declineHtml}
                    ${riseHtml}
                </div>
            `;

            containerList.appendChild(groupLi);
        });

    } catch (e) {
        console.error('获取小组异常产品失败:', e);
    }
}

async function initCategoryChart() {
    const card = document.getElementById('card-category-sales');
    const hidden = isPhGroup() || currentGroupType === 'jp';
    if (card) card.style.display = hidden ? 'none' : '';
    if (hidden) return;
    try {
        const { startDate, endDate } = getDateRange();
        const response = await fetch(`/api/sales-by-category?group_type=${currentGroupType}&startDate=${startDate}&endDate=${endDate}&shop=${currentShop}`);
        const data = await response.json();

        const chartDom = document.getElementById('categorySalesChart');
        if (!categoryChart) {
            categoryChart = echarts.init(chartDom);
            // resize handled by global handler
        }

        const option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'shadow' },
                formatter: function (params) {
                    return `${params[0].name}: $${params[0].value.toLocaleString()}`;
                }
            },
            grid: {
                left: '3%',
                right: '4%',
                bottom: '3%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: data.map(item => item.name),
                axisLabel: {
                    interval: 0,
                    rotate: 30,
                    color: '#6b7280',
                    fontSize: 14,
                    fontWeight: 'bold'
                },
                axisLine: { lineStyle: { color: '#9ca3af' } }
            },
            yAxis: {
                type: 'value',
                axisLabel: {
                    formatter: function (value) {
                        return value > 10000
                            ? '$' + (value / 10000).toFixed(1) + 'w'
                            : '$' + Math.round(value).toLocaleString();
                    },
                    color: '#6b7280',
                    fontSize: 14
                },
                splitLine: { lineStyle: { color: '#f3f4f6' } }
            },
            series: [
                {
                    name: '销售额',
                    type: 'bar',
                    data: data.map(item => item.value),
                    itemStyle: {
                        borderRadius: [4, 4, 0, 0],
                        color: function () {
                            return BI.color('sales');
                        }
                    },
                    barWidth: '60%',
                    label: {
                        show: true,
                        position: 'top',
                        formatter: function (params) {
                            const val = params.value;
                            return val > 10000
                                ? '$' + (val / 10000).toFixed(2) + 'w'
                                : '$' + Math.round(val).toLocaleString();
                        },
                        fontSize: 16,
                        fontWeight: 'bold'
                    }
                }
            ]
        };

        option && categoryChart.setOption(option);

    } catch (err) {
        console.error('初始化品类图表失败:', err);
    }
}

async function initTrend4WeeksChart() {
    const __endDateForTrend = getTrendEndDate();
    try {
        const response = await fetch(`/api/weekly-trend-4weeks?group_type=${currentGroupType}&shop=${currentShop}&endDate=${__endDateForTrend}`);
        const data = await response.json();

        const chartDom = document.getElementById('trend4WeeksChart');
        if (!trend4WeeksChart) {
            trend4WeeksChart = echarts.init(chartDom);
            // resize handled by global handler
        }

        const dates = data.map(item => item.date);
        const revenue = data.map(item => item.revenue_usd);
        const revenueCny = data.map(item => item.revenue_cny || 0);
        const profit = data.map(item => item.profit_cny);
        const volume = data.map(item => item.sales_volume);
        const marginRates = data.map((item, idx) => {
            const revCny = parseFloat(revenueCny[idx]) || 0;
            const profCny = parseFloat(profit[idx]) || 0;
            return revCny > 0 ? (profCny / revCny) * 100 : 0;
        });

        const option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'cross' },
                formatter: function (params) {
                    let result = `${params[0].axisValue}<br/>`;
                    const metricOrder = name => { const i = ['销量', '销售额', '利润'].findIndex(k => name.includes(k)); return i < 0 ? 9 : i; };
                    params.slice().sort((a, b) => metricOrder(a.seriesName) - metricOrder(b.seriesName)).forEach(item => {
                        let val = item.value;
                        let unit = '';
                        if (item.seriesName.includes('销售额')) {
                            unit = '$';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else if (item.seriesName.includes('利润')) {
                            unit = '¥';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else {
                            unit = '';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        }
                        result += `${item.marker} ${item.seriesName}: ${unit}${val}<br/>`;
                    });
                    return result;
                }
            },
            legend: {
                data: ['销量', '销售额(USD)', '利润(CNY)', '利润率'],
                bottom: 0,
                textStyle: { fontSize: 14 }
            },
            grid: {
                left: '3%',
                right: '3%',
                bottom: '10%',
                top: '20%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: dates,
                axisPointer: { type: 'shadow' },
                axisLabel: { fontSize: 14 }
            },
            yAxis: [
                {
                    type: 'value',
                    name: '金额',
                    axisLabel: {
                        formatter: function (value) {
                            return value >= 10000 ? (value / 10000).toFixed(0) + 'W' : value;
                        },
                        fontSize: 14
                    },
                    splitLine: { show: true, lineStyle: { type: 'dashed' } }
                },
                {
                    type: 'value',
                    name: '销量',
                    axisLabel: {
                        formatter: function (value) {
                            return value >= 10000 ? (value / 10000).toFixed(0) + 'W' : value;
                        },
                        fontSize: 14
                    },
                    splitLine: { show: false }
                }
            ],
            series: [
                {
                    name: '销售额(USD)',
                    type: 'bar',
                    data: revenue,
                    itemStyle: { color: BI.color('sales') },
                    barGap: '30%',
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('sales-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            const val = params.value;
                            const formatted = val > 10000 ? (val / 10000).toFixed(1) + 'W' : val.toFixed(1);
                            return '$' + formatted;
                        }
                    }
                },
                {
                    name: '利润(CNY)',
                    type: 'bar',
                    data: profit,
                    itemStyle: { color: BI.color('profit') },
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('profit-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            const val = params.value;
                            const formatted = val > 10000 ? (val / 10000).toFixed(1) + 'W' : val.toFixed(1);
                            return '¥' + formatted;
                        }
                    }
                },
                {
                    name: '销量',
                    type: 'line',
                    yAxisIndex: 1,
                    data: volume,
                    itemStyle: { color: BI.color('units') },
                    lineStyle: { width: 3 },
                    symbol: 'circle',
                    symbolSize: 8,
                    label: {
                        show: true,
                        position: 'top',
                        offset: [-20, 0],
                        distance: 10,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('units-ink'),
                        backgroundColor: 'rgba(255,255,255,0.9)',
                        padding: [4, 6],
                        borderRadius: 4,
                        formatter: function (params) {
                            let valStr = params.value.toLocaleString();

                            const index = params.dataIndex;
                            if (data[index] && data[index].volume_growth !== undefined) {
                                const growth = data[index].volume_growth;
                                const sign = growth > 0 ? '+' : '';
                                return `{a|${valStr}}\n{${growth >= 0 ? 'up' : 'down'}|${sign}${growth}%}`;
                            }
                            return '{a|' + valStr + '}';
                        },
                        rich: {
                            a: {
                                fontSize: 16,
                                fontWeight: 'bold',
                                color: BI.color('units-ink'),
                                align: 'center',
                                padding: [0, 0, 4, 0]
                            },
                            up: {
                                color: BI.color('good-ink'),
                                fontSize: 12,
                                align: 'center',
                                fontWeight: 'bold'
                            },
                            down: {
                                color: BI.color('bad-ink'),
                                fontSize: 12,
                                align: 'center',
                                fontWeight: 'bold'
                            }
                        }
                    }
                }
            ]
        };

        option && trend4WeeksChart.setOption(option);

    } catch (err) {
        console.error('初始化近4周趋势图失败:', err);
    }
}

async function initTrend4MonthsChart() {
    const __endDateForTrend = getTrendEndDate();
    try {
        const response = await fetch(`/api/monthly-trend-4months?group_type=${currentGroupType}&shop=${currentShop}&endDate=${__endDateForTrend}`);
        const data = await response.json();

        const chartDom = document.getElementById('trend4MonthsChart');
        if (!trend4MonthsChart) {
            trend4MonthsChart = echarts.init(chartDom);
            // resize handled by global handler
        }

        if (!data || !Array.isArray(data) || data.length === 0) {
            chartDom.innerHTML = '<div class="flex items-center justify-center h-full text-gray-400">暂无数据</div>';
            trend4MonthsChart.clear();
            return;
        }

        const dates = data.map(item => item.date);
        const revenue = data.map(item => item.revenue_usd);
        const revenueCny = data.map(item => item.revenue_cny || 0);
        const profit = data.map(item => item.profit_cny);
        const volume = data.map(item => item.sales_volume);
        const marginRates = data.map((item, idx) => {
            const revCny = parseFloat(revenueCny[idx]) || 0;
            const profCny = parseFloat(profit[idx]) || 0;
            return revCny > 0 ? (profCny / revCny) * 100 : 0;
        });

        const option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'cross' },
                formatter: function (params) {
                    let result = `${params[0].axisValue}<br/>`;
                    const metricOrder = name => { const i = ['销量', '销售额', '利润'].findIndex(k => name.includes(k)); return i < 0 ? 9 : i; };
                    params.slice().sort((a, b) => metricOrder(a.seriesName) - metricOrder(b.seriesName)).forEach(item => {
                        let val = item.value;
                        let unit = '';
                        if (item.seriesName.includes('销售额')) {
                            unit = '$';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else if (item.seriesName.includes('利润')) {
                            unit = '¥';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        } else {
                            unit = '';
                            val = val > 10000 ? (val / 10000).toFixed(2) + 'W' : val.toLocaleString();
                        }
                        result += `${item.marker} ${item.seriesName}: ${unit}${val}<br/>`;
                    });
                    return result;
                }
            },
            legend: {
                data: ['销量', '销售额(USD)', '利润(CNY)', '利润率'],
                bottom: 0,
                textStyle: { fontSize: 14 }
            },
            grid: {
                left: '3%',
                right: '3%',
                bottom: '10%',
                top: '20%',
                containLabel: true
            },
            xAxis: {
                type: 'category',
                data: dates,
                axisPointer: { type: 'shadow' },
                axisLabel: { fontSize: 14 }
            },
            yAxis: [
                {
                    type: 'value',
                    name: '金额',
                    axisLabel: {
                        formatter: function (value) {
                            return value >= 10000 ? (value / 10000).toFixed(0) + 'W' : value;
                        },
                        fontSize: 14
                    },
                    splitLine: { show: true, lineStyle: { type: 'dashed' } }
                },
                {
                    type: 'value',
                    name: '销量',
                    axisLabel: {
                        formatter: function (value) {
                            return value >= 10000 ? (value / 10000).toFixed(0) + 'W' : value;
                        },
                        fontSize: 14
                    },
                    splitLine: { show: false }
                }
            ],
            series: [
                {
                    name: '销售额(USD)',
                    type: 'bar',
                    data: revenue,
                    itemStyle: { color: BI.color('sales') },
                    barGap: '30%',
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('sales-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            const val = params.value;
                            const formatted = val > 10000 ? (val / 10000).toFixed(1) + 'W' : val.toFixed(1);
                            return '$' + formatted;
                        }
                    }
                },
                {
                    name: '利润(CNY)',
                    type: 'bar',
                    data: profit,
                    itemStyle: { color: BI.color('profit') },
                    label: {
                        show: true,
                        position: 'top',
                        distance: 5,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('profit-ink'),
                        hideOverlap: true,
                        formatter: function (params) {
                            const val = params.value;
                            const formatted = val > 10000 ? (val / 10000).toFixed(1) + 'W' : val.toFixed(1);
                            return '¥' + formatted;
                        }
                    }
                },
                {
                    name: '销量',
                    type: 'line',
                    yAxisIndex: 1,
                    data: volume,
                    itemStyle: { color: BI.color('units') },
                    lineStyle: { width: 3 },
                    symbol: 'circle',
                    symbolSize: 8,
                    label: {
                        show: true,
                        position: 'top',
                        offset: [-20, -24],
                        distance: 28,
                        fontSize: 14,
                        fontWeight: 'bold',
                        color: BI.color('units-ink'),
                        backgroundColor: 'rgba(255,255,255,0.9)',
                        padding: [2, 4],
                        borderRadius: 4,
                        formatter: function (params) {
                            const idx = params.dataIndex;
                            const rate = marginRates[idx];
                            const rateStr = revenueCny[idx] > 0 ? rate.toFixed(1) + '%' : '-';
                            return `{rate|${rateStr}} {sales|${params.value.toLocaleString()}}`;
                        },
                        rich: {
                            sales: {
                                fontSize: 14,
                                fontWeight: 'bold',
                                color: BI.color('units-ink')
                            },
                            rate: {
                                fontSize: 14,
                                fontWeight: 'bold',
                                color: '#f59e0b'
                            }
                        }
                    }
                },
                {
                    name: '利润率',
                    type: 'line',
                    data: marginRates.map(() => null),
                    itemStyle: { color: '#f59e0b' },
                    lineStyle: { color: '#f59e0b' },
                    showSymbol: false,
                    tooltip: { show: false },
                    silent: true
                }
            ]
        };

        option && trend4MonthsChart.setOption(option);

    } catch (err) {
        console.error('初始化近4月趋势图失败:', err);
    }
}

async function updateInventoryAgeChart() {
    // 隐藏FBA超龄库存图表
    const existingChart = document.getElementById('inventoryAgeChart');
    if (existingChart) {
        const card = existingChart.closest('.dashboard-card');
        if (card) card.style.display = 'none';
    }
    return;
    try {
        const response = await fetch(`/api/inventory-age?group_type=${currentGroupType}&shop=${currentShop}`);
        const data = await response.json();

        const chartDom = document.getElementById('inventoryAgeChart');
        if (!chartDom) {
            const container = document.querySelector('.grid-charts');
            if (container) {
                const newCard = document.createElement('div');
                newCard.className = 'dashboard-card col-span-3';
                newCard.innerHTML = `
                    <h3 class="card-title-lg mb-4">FBA超龄库存</h3>
                    <div id="inventoryAgeChart" class="inventory-age-chart"></div>
                `;
                container.appendChild(newCard);
            }
        }

        const finalChartDom = document.getElementById('inventoryAgeChart');
        if (!finalChartDom) return;

        if (!inventoryAgeChart) {
            inventoryAgeChart = echarts.init(finalChartDom);
            // resize handled by global handler
        }

        const names = data.map(item => item.name || 'Unknown');
        const overAges = data.map(item => item.overAge);
        const rates = data.map(item => item.rate);
        const totals = data.map(item => item.total);

        const option = {
            tooltip: {
                trigger: 'axis',
                axisPointer: { type: 'cross' },
                formatter: function (params) {
                    let relVal = params[0].name + '<br/>';
                    const idx = params[0].dataIndex;
                    const rate = rates[idx];
                    relVal += `<span style="display:inline-block;margin-right:4px;border-radius:10px;width:10px;height:10px;background-color:#ccc;"></span>总库存: ${totals[idx]}<br/>`;

                    params.forEach(p => {
                        let val = p.value;
                        let unit = p.seriesName.includes('占比') ? '%' : '';
                        relVal += p.marker + p.seriesName + ': ' + val + unit + '<br/>';
                    });

                    if (rate > 1) {
                        relVal += `<br/><span style="color:red;font-weight:bold;">⚠️ 该小组/店铺超龄库存已经预警，请及时处理</span>`;
                    }
                    return relVal;
                }
            },
            legend: {
                data: ['超龄库存', '超龄占比'],
                bottom: 0,
                textStyle: { fontSize: 16 }
            },
            grid: {
                left: '3%',
                right: '3%',
                bottom: '10%',
                containLabel: true
            },
            xAxis: [
                {
                    type: 'category',
                    data: names,
                    axisPointer: { type: 'shadow' },
                    axisLabel: { interval: 0, rotate: 30, fontSize: 16, fontWeight: 'bold' }
                }
            ],
            yAxis: [
                {
                    type: 'value',
                    name: '超龄库存',
                    min: 0,
                    nameTextStyle: { fontSize: 16, fontWeight: 'bold' },
                    axisLabel: { formatter: '{value}', fontSize: 16 },
                    splitLine: { show: true, lineStyle: { type: 'dashed' } }
                },
                {
                    type: 'value',
                    name: '占比',
                    min: 0,
                    max: 100,
                    interval: 20,
                    nameTextStyle: { fontSize: 16, fontWeight: 'bold' },
                    axisLabel: { formatter: '{value} %', fontSize: 16 },
                    splitLine: { show: false }
                }
            ],
            series: [
                {
                    name: '超龄库存',
                    type: 'bar',
                    barMaxWidth: 60,
                    itemStyle: {
                        color: function (params) {
                            const rate = rates[params.dataIndex];
                            return rate > 1 ? '#ef4444' : '#fca5a5';
                        }
                    },
                    data: overAges,
                    label: {
                        show: true,
                        position: 'top',
                        fontSize: 16,
                        fontWeight: 'bold',
                        formatter: '{c}'
                    }
                },
                {
                    name: '超龄占比',
                    type: 'line',
                    yAxisIndex: 1,
                    itemStyle: { color: '#3b82f6' },
                    lineStyle: { width: 4 },
                    symbol: 'circle',
                    symbolSize: 10,
                    data: rates,
                    label: {
                        show: true,
                        position: 'top',
                        formatter: function (params) {
                            if (params.value > 1) {
                                return '{warn|⚠️ ' + params.value + '%}';
                            }
                            return '{normal|' + params.value + '%}';
                        },
                        rich: {
                            warn: {
                                color: '#ffffff',
                                backgroundColor: '#dc2626',
                                padding: [6, 10],
                                borderRadius: 6,
                                fontSize: 20,
                                fontWeight: 'bold',
                                shadowBlur: 10,
                                shadowColor: 'rgba(0, 0, 0, 0.5)'
                            },
                            normal: {
                                color: '#000000',
                                fontSize: 14,
                                fontWeight: 'bold',
                                padding: [2, 4]
                            }
                        }
                    },
                    markLine: {
                        data: [{ yAxis: 1, label: { formatter: '预警线 1%', fontSize: 14, position: 'end' }, lineStyle: { color: 'red', type: 'solid', width: 2 } }]
                    }
                }
            ]
        };

        inventoryAgeChart.setOption(option);
    } catch (err) {
        console.error('更新超龄库存图表失败:', err);
    }
}

// ── 通用资金占用图表渲染 ──
function _renderFundChart(chartInstance, chartDom, data, title, limit, totalElId) {
    chartDom.style.height = '400px';
    if (!chartInstance) {
        chartInstance = echarts.init(chartDom);
        // resize handled by global handler
    } else {
        chartInstance.resize();
    }

    const pendingRows = (data || []).filter(row => row.fund_scope_status === 'partial');
    data = (data || []).filter(row => row.fund_scope_status !== 'partial');
    const pendingEl = document.getElementById(`${totalElId}-pending`);
    if (pendingEl) {
        const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
        const amount = value => value == null ? '—' : `¥${Number(value).toLocaleString('zh-CN')}`;
        pendingEl.innerHTML = pendingRows.map(row => `<details class="fund-pending-detail">
            <summary><strong>${esc(row.name)}</strong> · 净占用待确认 · 采购归属未完整，未计入总计</summary>
            <div class="bi-kpi-foot">范围：${esc((row.scope_shops || []).join('、'))}</div>
            <div class="bi-kpi-foot">已明确归属采购 ${amount(row.purchase)} · 快递费 ${amount(row.shipping)} · 打包费 ${amount(row.packaging)}</div>
            <div class="bi-kpi-foot">物流费 ${amount(row.logistics)} · 回款 ${amount(row.withdrawal_cny)} · 待回款 ${amount(row.shop_balance_cny)}</div>
            <div class="bi-kpi-foot">${esc(row.fund_scope_note)}</div>
        </details>`).join('');
        pendingEl.hidden = pendingRows.length === 0;
    }
    if (!data || data.length === 0) {
        const totalEl = document.getElementById(totalElId);
        if (totalEl) totalEl.textContent = pendingRows.length ? '总计：—（资金归属待确认）' : '';
        chartInstance.clear();
        chartDom.style.display = 'none';
        return chartInstance;
    }
    chartDom.style.display = '';
    chartInstance.resize();

    data = _applyFundOpeningAdjustments(data, limit);

    // 小组配色（铺货 6 组 + 精铺 3 组 + 新平台）。超额时仍用红色。
    const GROUP_COLORS = {
        // 铺货组
        '演示业务组01': '#3b82f6', // 蓝
        '演示业务组02':   '#10b981', // 绿
        '演示业务组03': '#8b5cf6', // 紫
        '演示业务组04':   '#f59e0b', // 橙
        '演示业务组05':   '#ec4899', // 粉
        'PH':     '#06b6d4', // 青
        // 精铺组
        '演示人员005': '#0ea5e9', // 天蓝
        '演示人员046': '#ef4444', // 红
        '演示人员015':   '#14b8a6', // 蓝绿
        // 新平台（独立类目，区分 Amazon）
        'eMAG':   '#92400e', // 棕色
    };
    const DEFAULT_COLOR = '#3b82f6';

    // 按小组在 X 轴聚拢：稳定排序（按小组顺序 → 组内净占用倒序）
    const GROUP_ORDER = ['演示业务组01','演示业务组02','演示业务组03','演示业务组04','演示业务组05','PH','eMAG','演示人员005','演示人员046','演示人员015'];
    const orderIdx = g => { const i = GROUP_ORDER.indexOf(g); return i < 0 ? 999 : i; };
    const chartAmount = d => Number(d.adjusted_net_amount ?? d.net_amount ?? 0);
    data = [...data].sort((a, b) => {
        const da = orderIdx(a.group), db = orderIdx(b.group);
        if (da !== db) return da - db;
        return chartAmount(b) - chartAmount(a);
    });

    const names = data.map(item => item.name || '未分配');
    const totalNet = data.reduce((s, d) => s + chartAmount(d), 0);
    const recommendedLimit = data.reduce((m, d) => Math.max(m, Number(d.recommended_limit || 0)), 0);
    // 建议额度不是实际占用，不参与纵轴范围，避免个别老店额度压扁全部柱子。
    const axisPeak = Math.max(1, Number(limit || 0), ...data.map(chartAmount));
    const axisStep = Math.pow(10, Math.floor(Math.log10(axisPeak)));
    const axisMax = Math.ceil(axisPeak * 1.15 / axisStep) * axisStep;

    // 按小组汇总
    const groupTotals = {};
    data.forEach(d => {
        const g = d.group || '未分配';
        groupTotals[g] = (groupTotals[g] || 0) + chartAmount(d);
    });

    const totalEl = document.getElementById(totalElId);
    if (totalEl) {
        const fmtW = v => '¥' + (v / 10000).toFixed(1) + 'W';
        const parts = GROUP_ORDER
            .filter(g => groupTotals[g])
            .map(g => `<span style="color:${GROUP_COLORS[g]};font-weight:600">${g} ${fmtW(groupTotals[g])}</span>`);
        // 任何不在 GROUP_ORDER 中的小组（兜底）
        Object.keys(groupTotals).filter(g => !GROUP_ORDER.includes(g))
            .forEach(g => parts.push(`<span style="color:#6b7280;font-weight:600">${g} ${fmtW(groupTotals[g])}</span>`));
        const totalStr = fmtW(totalNet);
        totalEl.innerHTML = `<span style="font-size:0.85rem;font-weight:500">${parts.join(' · ')}</span>　总计: <span style="color:#2563eb">${totalStr}</span>${pendingRows.length ? ` <span class="bi-kpi-foot">（另${pendingRows.length}项待确认，未计入）</span>` : ''}`;
        if (recommendedLimit) {
            const owner = data.find(d => Number(d.recommended_limit || 0) === recommendedLimit);
            const note = document.createElement('div');
            note.className = 'bi-kpi-foot';
            note.textContent = `${owner?.name || '最高'}建议额度 ${fmtW(recommendedLimit)}（参考值，不参与纵轴缩放）`;
            totalEl.appendChild(note);
        }
    }

    // 动态 legend：只列当前数据中出现的小组
    const legendGroups = GROUP_ORDER.filter(g => groupTotals[g]);
    Object.keys(groupTotals).filter(g => !GROUP_ORDER.includes(g)).forEach(g => legendGroups.push(g));
    const legendData = legendGroups.map(g => ({
        name: g,
        icon: 'rect',
        itemStyle: { color: GROUP_COLORS[g] || '#9ca3af' },
        textStyle: { color: GROUP_COLORS[g] || '#374151' }
    }));
    const barCount = names.length;
    const isDenseFundChart = barCount > 16;
    const labelFontSize = barCount > 28 ? 11 : (barCount > 18 ? 12 : 15);
    const xAxisFontSize = barCount > 28 ? 12 : (barCount > 18 ? 13 : 16);
    const shouldShowFundLabel = (p) => {
        if (!p.value) return false;
        if (!isDenseFundChart) return true;
        const row = data[p.dataIndex] || {};
        if (row.over_limit) return true;
        if (p.dataIndex < 8) return true;
        return barCount <= 24 ? p.dataIndex % 2 === 0 : p.dataIndex % 3 === 0;
    };

    const option = {
        tooltip: {
            trigger: 'axis', axisPointer: { type: 'shadow' },
            formatter: function (params) {
                const idx = params[0].dataIndex;
                const d = data[idx];
                const fmtY = v => '¥' + Math.round(v).toLocaleString();
                const overTag = d.over_limit ? ' <span style="color:#ef4444;font-weight:bold">⚠️超额</span>' : '';
                const groupTag = d.group ? ` <span style="color:${GROUP_COLORS[d.group]||'#6b7280'};font-weight:600">[${d.group}]</span>` : '';
                const ccLine = d.credit_card ? `&nbsp;&nbsp;├ <span style="color:#f59e0b">信用卡充值: ${fmtY(d.credit_card)}</span><br/>` : '';
                const balanceLine = d.shop_balance_cny ? `&nbsp;&nbsp;├ <span style="color:#0f766e">待回款金额(店铺余额): ${fmtY(d.shop_balance_cny)}</span><br/>` : '';
                const opening = Number(d.opening_occupation || 0);
                const currentNet = chartAmount(d);
                const openingLine = opening ? `&nbsp;&nbsp;├ <span style="color:#7c3aed;font-weight:600">期初占用资金: ${fmtY(opening)}</span><br/>` : '';
                const recommendedLine = d.recommended_limit ? `&nbsp;&nbsp;└ 建议额度: <span style="color:#f59e0b;font-weight:700">${fmtY(d.recommended_limit)}</span><br/>` : '';
                const netLine = opening
                    ? `<b>当前净占用: ${fmtY(currentNet)}</b><br/><span style="color:#6b7280;font-size:12px">${d.limit_note || '含期初占用资金'}</span><br/>`
                    : `<b>净占用: ${fmtY(d.net_amount)}</b>`;
                return `<b>${params[0].name}</b>${groupTag}${overTag}<br/>
                    &nbsp;&nbsp;├ 采购金额: ${fmtY(d.purchase)}<br/>
                    &nbsp;&nbsp;├ 快递费: ${fmtY(d.shipping)}<br/>
                    &nbsp;&nbsp;├ 打包费(${(d.quantity||0).toLocaleString()}件×2): ${fmtY(d.packaging)}<br/>
                    &nbsp;&nbsp;├ 物流费: ${fmtY(d.logistics || 0)}<br/>
                    ${ccLine}&nbsp;&nbsp;├ 回款: ${fmtY(d.withdrawal_cny)}<br/>
                    ${balanceLine}
                    ${openingLine}
                    <hr style="margin:3px 0;border-color:#ddd"/>
                    ${netLine}${recommendedLine}`;
            }
        },
        legend: { data: legendData, bottom: 0, textStyle: { fontSize: 14 }, itemGap: 18 },
        grid: { left: '3%', right: '8%', bottom: '8%', top: isDenseFundChart ? '16%' : '12%', containLabel: true },
        xAxis: [{ type: 'category', data: names, axisPointer: { type: 'shadow' }, axisLabel: { interval: 0, rotate: barCount > 18 ? 35 : 30, fontSize: xAxisFontSize, fontWeight: 'bold' } }],
        yAxis: [{ type: 'value', name: '金额 (¥)', nameTextStyle: { fontSize: 16, fontWeight: 'bold' },
            max: axisMax,
            axisLabel: { formatter: v => (v / 10000).toFixed(0) + 'W', fontSize: 15 },
            splitLine: { show: true, lineStyle: { type: 'dashed' } }
        }],
        // 每个小组一个 series，借此让 legend 与 itemStyle 颜色绑定；同一 X 轴位置只有所属小组那条 series 有值。
        series: legendGroups.map(g => ({
            name: g,
            type: 'bar',
            stack: 'net',           // 同 X 位置仅一个组有值，stack 让条形居中且不重叠
            barMaxWidth: 55,
            data: data.map((d, i) => {
                if (d.group !== g) return { value: 0, itemStyle: { color: 'transparent' } };
                return { value: chartAmount(d), itemStyle: { color: d.over_limit ? '#ef4444' : (GROUP_COLORS[g] || DEFAULT_COLOR) } };
            }),
            label: {
                show: true,
                position: 'top',
                distance: isDenseFundChart ? 4 : 6,
                formatter: p => {
                    if (!shouldShowFundLabel(p)) return '';
                    const row = data[p.dataIndex] || {};
                    const opening = Number(row.opening_occupation || 0);
                    if (opening) return '¥' + (p.value / 10000).toFixed(1) + 'W\n期初占用资金 ¥' + (opening / 10000).toFixed(1) + 'W';
                    return '¥' + (p.value / 10000).toFixed(1) + 'W';
                },
                fontSize: labelFontSize,
                fontWeight: 'bold'
            },
            labelLayout: { hideOverlap: true },
            markLine: limit && g === legendGroups[0] ? {
                silent: true,
                data: [
                    { yAxis: limit, name: '额度上限' },
                ],
                lineStyle: { color: '#ef4444', type: 'dashed', width: 2 },
                label: {
                    formatter: () => '上限 ' + (limit/10000) + 'W',
                    color: '#ef4444',
                    fontSize: 13,
                    position: 'insideEndTop'
                }
            } : undefined
        }))
    };
    chartInstance.setOption(option, true);
    return chartInstance;
}

// === 盈亏平衡双图（仅铺货） ===
const BK_TEAM_COLORS = {
    '演示业务组01': '#3b82f6', '演示业务组02': '#10b981', '演示业务组03': '#8b5cf6',
    '演示业务组04': '#f59e0b', '演示业务组05': '#ec4899', 'PH': '#06b6d4'
};

async function initBreakevenCharts() {
    const qCard = document.getElementById('breakeven-quadrant-card');
    const tCard = document.getElementById('breakeven-timeline-card');
    if (!qCard || !tCard) return;
    qCard.style.display = 'none';
    tCard.style.display = 'none';
    return;
    // 仅铺货 / 全部模式显示
    if (currentGroupType !== 'ph' && currentGroupType !== 'all') {
        qCard.style.display = 'none';
        tCard.style.display = 'none';
        return;
    }
    qCard.style.display = 'block';
    tCard.style.display = 'block';

    let shops = [];
    try {
        const res = await fetch('/api/shop-profit-breakeven?group_type=ph');
        const j = await res.json();
        shops = (j.shops || []).filter(s => s.net_profit_usd != null);
    } catch (e) {
        console.error('盈亏平衡数据加载失败', e);
        return;
    }
    if (!shops.length) return;

    // ---- 图 D：象限散点 ----
    const qEl = document.getElementById('breakevenQuadrantChart');
    if (!window._breakevenQuadrant) window._breakevenQuadrant = echarts.init(qEl);
    const maxRev = Math.max(...shops.map(s => s.revenue_usd || 0), 1);
    const minSize = 14, maxSize = 56;
    const sizeOf = (rev) => minSize + ((rev || 0) / maxRev) * (maxSize - minSize);

    // 团队分组
    const byTeam = {};
    shops.forEach(s => {
        const team = (s.team || '未分组').trim() || '未分组';
        if (!byTeam[team]) byTeam[team] = [];
        byTeam[team].push(s);
    });
    const qSeries = Object.entries(byTeam).map(([team, arr]) => ({
        name: team,
        type: 'scatter',
        symbolSize: (data) => sizeOf(data[2]),
        data: arr.map(s => [
            s.days_active, s.net_profit_usd, s.revenue_usd,
            s.shop, s.merchandising, s.balance_date, s.currency, s.net_profit
        ]),
        itemStyle: { color: BK_TEAM_COLORS[team] || '#6b7280', opacity: 0.85, borderColor: '#fff', borderWidth: 1 },
        emphasis: { focus: 'series', itemStyle: { opacity: 1, shadowBlur: 10, shadowColor: 'rgba(0,0,0,0.2)' } },
        markLine: undefined
    }));
    const WANTED_WEEKS = [4, 10, 20, 30];
    const maxDays = Math.max(...shops.map(s => s.days_active || 0), 7);
    const xMax = Math.max(Math.ceil(maxDays / 7) * 7, 30 * 7);
    const visibleWeeks = WANTED_WEEKS.filter(w => w * 7 <= xMax);

    // 把 markLine 放第一个 series 即可：Y=0 水平线 + 4 条周区间垂直线
    if (qSeries.length) {
        const verticalMarks = visibleWeeks.map(w => ({
            xAxis: w * 7,
            label: { show: true, position: 'insideEndBottom', distance: 6, rotate: 0, color: '#111827', fontSize: 13, fontWeight: 700, formatter: `${w}周` },
            lineStyle: { color: '#9ca3af', type: 'dashed', width: 1, opacity: 0.7 }
        }));
        qSeries[0].markLine = {
            silent: true,
            symbol: 'none',
            data: [
                { yAxis: 0, label: { show: true, position: 'end', color: '#111827', fontSize: 14, fontWeight: 700, formatter: '平衡线 Y=0' }, lineStyle: { color: '#dc2626', type: 'dashed', width: 2 } },
                ...verticalMarks
            ]
        };
    }

    const balanced = shops.filter(s => s.balance_date).length;
    const unbalanced = shops.length - balanced;
    document.getElementById('breakeven-quadrant-summary').textContent =
        `共 ${shops.length} 店 · 已平衡 ${balanced} · 未平衡 ${unbalanced}`;
    window._breakevenQuadrant.setOption({
        legend: { top: 8, textStyle: { fontSize: 15, color: '#111827', fontWeight: 700 }, itemWidth: 20, itemHeight: 16 },
        grid: { left: 90, right: 40, top: 60, bottom: 60 },
        tooltip: {
            trigger: 'item',
            textStyle: { fontSize: 13 },
            formatter: (p) => {
                const [days, netUsd, revUsd, shop, merch, bd, ccy, netOrig] = p.data;
                const weeks = (days / 7).toFixed(1);
                const bdStr = bd ? `<br>🟢 已平衡 ${bd}` : `<br>🟡 缺口 ${ccy} ${Math.abs(netOrig).toLocaleString()}`;
                return `<b style="font-size:14px">${shop}</b> · ${merch || ''} · ${p.seriesName}<br>` +
                    `在售：${days} 天（${weeks} 周）<br>` +
                    `净利润：${(netUsd||0).toLocaleString()} USD<br>` +
                    `累计营收：${(revUsd||0).toLocaleString()} USD${bdStr}`;
            }
        },
        xAxis: {
            type: 'value',
            name: '在售周数',
            nameLocation: 'middle',
            nameGap: 18,
            min: 0,
            max: xMax,
            nameTextStyle: { fontSize: 15, color: '#111827', fontWeight: 700 },
            axisLabel: { show: false },
            axisTick: { show: false },
            splitLine: { show: false },
            axisLine: { lineStyle: { color: '#374151', width: 1.5 } }
        },
        yAxis: {
            type: 'value',
            name: '净利润 (USD)',
            nameLocation: 'middle',
            nameGap: 70,
            nameTextStyle: { fontSize: 15, color: '#111827', fontWeight: 700 },
            axisLabel: { fontSize: 13, color: '#1f2937', fontWeight: 600 },
            axisLine: { lineStyle: { color: '#374151', width: 1.5 } },
            splitLine: { lineStyle: { color: '#e5e7eb' } }
        },
        series: qSeries
    }, true);

    // ---- 图 A：时间轴瀑布 ----
    // 排序：① 按小组固定顺序  ② 组内已平衡在前  ③ 同状态内按用时短→长
    const BK_TEAM_ORDER = ['演示业务组01', '演示业务组02', '演示业务组03', '演示业务组04', '演示业务组05', 'PH'];
    const teamRank = (t) => {
        const i = BK_TEAM_ORDER.indexOf((t || '').trim());
        return i === -1 ? BK_TEAM_ORDER.length : i;
    };
    const elapsedOf = (s) => {
        if (s.balance_date && s.first_sale) return _daysBetween(s.first_sale, s.balance_date);
        return s.days_active || 0;
    };
    // 状态档位：0 已平衡（健康）/ 1 已平衡但当前回亏 / 2 未平衡-有预测 / 3 未平衡-无预测
    const statusTier = (s) => {
        if (s.balance_date && !s.currently_negative) return 0;
        if (s.balance_date && s.currently_negative) return 1;
        if (s.forecast && s.forecast.days) return 2;
        return 3;
    };
    const sorted = [...shops].sort((a, b) => {
        const tr = teamRank(a.team) - teamRank(b.team);
        if (tr !== 0) return tr;
        const st = statusTier(a) - statusTier(b);
        if (st !== 0) return st;                         // 已平衡 → 有预测 → 无预测
        return elapsedOf(a) - elapsedOf(b);              // 同档位内用时短→长
    });

    const yLabels = sorted.map(s => s.merchandising || s.shop);
    // 每店所属团队（用于 y 轴 label 颜色 + tooltip）
    const teamOfRow = sorted.map(s => (s.team || '').trim());
    // 收集出现过的团队，构造 legend（用隐形 series 充当图例项）
    const teamsPresent = [];
    sorted.forEach(s => {
        const team = (s.team || '').trim();
        if (team && !teamsPresent.includes(team)) teamsPresent.push(team);
    });

    // 两段堆叠：① 已用天数（团队色） ② 预测剩余（团队色 + 30% 透明 + 斜纹）
    const elapsedData = []; // 深色段
    const forecastData = []; // 浅色虚化段
    const labelData = []; // bar 末端文字
    sorted.forEach((s, i) => {
        const team = (s.team || '').trim();
        const color = BK_TEAM_COLORS[team] || '#6b7280';
        if (s.balance_date && s.first_sale) {
            const days = _daysBetween(s.first_sale, s.balance_date);
            elapsedData.push({ value: days, itemStyle: { color: color } });
            forecastData.push({ value: 0, itemStyle: { color: 'transparent' } });
            if (s.currently_negative) {
                const gapStr = `${s.currency || ''} ${Math.abs(Number(s.net_profit) || 0).toLocaleString()}`;
                labelData.push({ kind: 'regress', days, gap: gapStr });
            } else {
                labelData.push({ kind: 'balanced', text: `${days}天 ✅` });
            }
        } else {
            const days = s.days_active || 0;
            const fc = s.forecast && s.forecast.days ? s.forecast.days : 0;
            elapsedData.push({ value: days, itemStyle: { color: color } });
            forecastData.push({ value: 0, itemStyle: { color: 'transparent' } });
            const gapStr = `${s.currency || ''} ${Math.abs(Number(s.net_profit) || 0).toLocaleString()}`;
            if (fc > 0) {
                const fcLabel = fc > 365 ? '>1年 ⚠️' : `${fc}`;
                labelData.push({ kind: 'forecast', days, fcLabel, gap: gapStr });
            } else {
                labelData.push({ kind: 'gap', days, gap: gapStr });
            }
        }
    });

    const tEl = document.getElementById('breakevenTimelineChart');
    if (!window._breakevenTimeline) window._breakevenTimeline = echarts.init(tEl);
    // 自适应高度（每店 32px + 上下 padding + legend 空间）
    tEl.style.height = Math.max(400, sorted.length * 32 + 110) + 'px';
    window._breakevenTimeline.resize();

    // 团队图例 series（用 markPoint 风格的虚拟系列做出图例）
    const legendSeries = teamsPresent.map(t => ({
        name: t, type: 'bar', data: [], itemStyle: { color: BK_TEAM_COLORS[t] || '#6b7280' }
    }));

    window._breakevenTimeline.setOption({
        legend: {
            top: 6,
            data: teamsPresent,
            selectedMode: false,
            textStyle: { fontSize: 13, color: '#111827', fontWeight: 600 },
            itemWidth: 18, itemHeight: 14
        },
        grid: { left: 90, right: 170, top: 50, bottom: 40 },
        tooltip: {
            trigger: 'axis', axisPointer: { type: 'shadow' },
            formatter: (params) => {
                const i = params[0].dataIndex;
                const s = sorted[i];
                const days = s.balance_date && s.first_sale ? _daysBetween(s.first_sale, s.balance_date) : (s.days_active || 0);
                const fc = !s.balance_date && s.forecast && s.forecast.days ? s.forecast.days : 0;
                return `<b>${s.shop}</b> · ${s.team} · ${s.merchandising || ''}<br>` +
                    `首单日：${s.first_sale}<br>` +
                    (s.balance_date
                        ? (s.currently_negative
                            ? `⚠️ 已平衡 ${s.balance_date}（${days} 天）<br>当前回亏：${s.currency} ${Math.abs(s.net_profit).toLocaleString()}`
                            : `🟢 已平衡 ${s.balance_date}（${days} 天）`)
                        : `🟡 已用 ${days} 天` + (fc ? ` + 预测 ${fc} 天` : '') + `<br>缺口：${s.currency} ${Math.abs(s.net_profit).toLocaleString()}`);
            }
        },
        xAxis: {
            type: 'value', name: '在售周数', nameLocation: 'middle', nameGap: 26,
            axisLine: { lineStyle: { color: '#6b7280' } },
            axisLabel: { show: false },
            axisTick: { show: false },
            splitLine: { show: false }
        },
        yAxis: {
            type: 'category', data: yLabels, inverse: true,
            axisLine: { show: false }, axisTick: { show: false },
            axisLabel: {
                fontSize: 13, color: '#111827', fontWeight: 600,
                formatter: (val, idx) => val,
                rich: {}
            }
        },
        series: [
            ...legendSeries,
            {
                name: '_elapsed_', type: 'bar', stack: 'time', data: elapsedData, barWidth: 22,
                label: { show: false }, silent: false, legendHoverLink: false, tooltip: { show: true },
                markLine: {
                    silent: true, symbol: 'none', animation: false,
                    data: [4, 10, 20, 30].map(w => ({
                        xAxis: w * 7,
                        label: { show: true, position: 'insideEndBottom', distance: 6, rotate: 0, color: '#111827', fontSize: 13, fontWeight: 700, formatter: `${w}周` },
                        lineStyle: { color: '#9ca3af', type: 'dashed', width: 1, opacity: 0.7 }
                    }))
                }
            },
            {
                name: '_forecast_', type: 'bar', stack: 'time', data: forecastData, barWidth: 22,
                label: {
                    show: true, position: 'right',
                    formatter: (p) => {
                        const ld = labelData[p.dataIndex];
                        if (ld.kind === 'balanced') return `{dim|${ld.text}}`;
                        if (ld.kind === 'regress') return `{warn|⚠️ 已平衡 ${ld.days}天  ·  }{gap|当前回亏 ${ld.gap}}`;
                        if (ld.kind === 'forecast') return `{dim|已用${ld.days} + 预${ld.fcLabel}  ·  }{gap|缺口 ${ld.gap}}`;
                        return `{dim|已用${ld.days}  ·  }{gap|缺口 ${ld.gap}}`;
                    },
                    rich: {
                        dim: { color: '#374151', fontSize: 13, fontWeight: 600 },
                        warn: { color: '#b45309', fontSize: 13, fontWeight: 700 },
                        gap: { color: '#dc2626', fontSize: 13, fontWeight: 700 }
                    }
                }
            }
        ]
    }, true);

    document.getElementById('breakeven-timeline-summary').textContent =
        `已平衡 ${balanced} · 未平衡 ${unbalanced}（按用时/预测排序）`;
}

function _daysBetween(a, b) {
    const da = new Date(a), db = new Date(b);
    return Math.max(0, Math.round((db - da) / 86400000));
}

async function initFundOccupationChart() {
    const phContainer = document.getElementById('fundOccupationChart').parentNode.parentNode;
    // 确保精铺容器存在
    let jpContainer = document.getElementById('jpFundOccupationChart');
    if (!jpContainer) {
        const wrapper = document.createElement('div');
        wrapper.className = 'dashboard-card col-span-3';
        wrapper.id = 'jp-fund-card';
        wrapper.innerHTML = `
            <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px 18px;">
                <h3 class="card-title-lg" style="margin:0;flex-shrink:0;">精铺店铺占用资金情况（按小组）</h3>
                <span id="fund-occupation-total-jp" style="font-size:1.05rem;font-weight:bold;color:#1f2937;text-align:right;"></span>
            </div>
            <div class="fund-chart-body"><div id="jpFundOccupationChart" class="chart-container"></div></div>
            <div id="fund-occupation-total-jp-pending" hidden></div>
        `;
        phContainer.parentNode.insertBefore(wrapper, phContainer.nextSibling);
        jpContainer = document.getElementById('jpFundOccupationChart');
    }
    const jpCard = document.getElementById('jp-fund-card');

    // 铺货标题（totalEl 已在 HTML 中定义，和精铺一致的结构）

    const PH_LIMIT = await fetch('/api/config/fund-limit').then(r => r.json()).then(j => j.limit || 180000).catch(() => 180000);
    try {
        if (currentGroupType === 'ph' || currentGroupType === 'all') {
            phContainer.style.display = 'block';
            const phRes = await fetch(`/api/fund-occupation?group_type=ph&_v=${FUND_OCCUPATION_VERSION}`);
            const phData = await phRes.json();
            const phRows = _applyFundOpeningAdjustments(phData, PH_LIMIT);
            fundOccupationChart = _renderFundChart(fundOccupationChart, document.getElementById('fundOccupationChart'), phRows, '铺货', PH_LIMIT, 'fund-occupation-total');
            window.fundOccupationChart = fundOccupationChart;
        } else {
            phContainer.style.display = 'none';
        }

        if (currentGroupType === 'jp' || currentGroupType === 'all') {
            jpCard.style.display = 'block';
            const jpRes = await fetch(`/api/fund-occupation?group_type=jp`);
            const jpData = await jpRes.json();
            window._jpFundChart = _renderFundChart(window._jpFundChart, jpContainer, jpData, '精铺', null, 'fund-occupation-total-jp');
        } else {
            jpCard.style.display = 'none';
        }
    } catch (err) {
        console.error('更新资金占用图表失败:', err);
    }
}

(async function initPage() {
    bindEvents();
    await initGroupScopeLock();
    setGroupButtonState(currentGroupType);
    const initialMainTab = readStoredValue(BI_MAIN_TAB_STORAGE_KEY, BI_MAIN_TABS, 'dashboard');
    if (initialMainTab !== 'dashboard') {
        switchBiMainTab(initialMainTab);
    } else {
        refreshAll();
    }
})();
