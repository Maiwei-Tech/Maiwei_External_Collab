/* Shared explanations and snapshot comparison for the two advertising panels. */
(function (root) {
    'use strict';
    const tiers = {
        '偏低竞价': { tone: 'is-warn', color: 'var(--bi-warn)', description: '未命中高竞价和观察期，且主要投放中提价候选的花费占比 ≥ 20%。' },
        '正常竞价': { tone: 'is-good', color: 'var(--bi-good)', description: '未命中高竞价、观察期和偏低竞价的条件；不等同于已经盈利。' },
        '高竞价': { tone: 'is-bad', color: 'var(--bi-bad)', description: '主要投放中有降价或暂停建议，且这类投放的花费合计 ≥ 1 原币，或花费占比 ≥ 20%。' },
        '调价观察期': { tone: '', color: 'var(--bi-ink-4)', description: '未命中高竞价，且主要投放中待观察投放的花费占比 ≥ 50%。' },
    };
    const explanation = '档位综合近 7 / 14 / 30 天投放表现及当前竞价生成，不只看 CPC / 售价比例；档位变化不代表已执行调价。';
    const escape = value => String(value == null ? '' : value).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    function dateLabel(value) {
        return /^\d{4}-\d{2}-\d{2}$/.test(String(value || '')) ? String(value) : '';
    }
    function timeLabel(value) {
        const match = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})/.exec(String(value || ''));
        return match ? `${match[1]} ${match[2]}` : '';
    }
    function rangeLabel(start, end, format) {
        const first = format(start), last = format(end);
        if (!first || !last) return '暂无记录';
        return first === last ? first : `${first} ～ ${last}`;
    }
    function metadata(payload) {
        const snapshot = dateLabel(payload.snapshot_date);
        if (!snapshot) return '暂无可用快照，无法判断更新时间或档位变化。';
        const previous = dateLabel(payload.previous_snapshot_date);
        return `快照：${snapshot} · 生成：${rangeLabel(payload.generated_at_start, payload.generated_at_end, timeLabel)}（北京时间） · 报表截至：${rangeLabel(payload.report_date_start, payload.report_date_end, dateLabel)} · ` +
            (previous ? `对比：${previous}（上期可用快照）` : '暂无上期快照，不判定档位变化');
    }
    function disclosure() {
        const order = ['高竞价', '调价观察期', '偏低竞价', '正常竞价'];
        return '<details class="bi-ad-help"><summary>档位说明</summary>' +
            '<p>先按每个投放的实际表现生成建议，再按花费汇总成商品档位。下表按顺序判定，命中即停止。</p><dl>' +
            order.map((name, index) => `<div><dt>${index + 1}. ${escape(name)}</dt><dd>${escape(tiers[name].description)}</dd></div>`).join('') +
            '</dl><p><strong>主要投放：</strong>近 30 天单个投放花费 ≥ max（1 原币，该商品纳入投放的总花费 × 10%）；没有投放达到时，使用全部已纳入投放。占比 = 该类主要投放花费 ÷ 主要投放总花费（分母最低 0.01 原币）。</p>' +
            '<details class="bi-ad-rule-details"><summary>查看单个投放的数字规则</summary><dl>' +
            '<div><dt>降价 / 暂停</dt><dd>7 天点击 ≥ 15、订单 > 0、花费 ≥ 5 原币且 ACOS ≥ 100%：有效当前竞价 > 0.02 时建议降价，竞价缺失或 ≤ 0.02 时待观察。另有 30 天点击 ≥ 20 且 0 单时建议降价或暂停；当前竞价 ≤ 0.02 且 30 天点击 ≥ 10、0 单时建议暂停。</dd></div>' +
            '<div><dt>观察</dt><dd>上述高 ACOS 条件命中但基础竞价缺失或 ≤ 0.02；或未命中前面的风险规则，14 天点击 ≥ 10、0 单且花费 ≥ 3 原币。观察期不代表刚刚调过价。</dd></div>' +
            '<div><dt>提价候选</dt><dd>前面的风险或观察规则均未命中，当前竞价有效，30 天订单 ≥ 3、花费 ≥ 3 原币且 ACOS ≤ 所用策略门槛：标准策略 30%、特殊 / AU 策略 35%、精铺策略 25%。以商品实际采用的策略门槛为准，不仅按店铺名称判断。</dd></div>' +
            '<div><dt>保持</dt><dd>以上条件均未命中。只使用已纳入、商品绑定完整的投放；明确暂停或关闭的投放不进入商品分档。</dd></div>' +
            `</dl></details><p>${escape(explanation)}</p><p>变化与当前范围的上一可用快照比较，不一定是昨天；无上期记录的商品不计为变化。以上金额门槛按源报表币种计算。</p></details>`;
    }
    function renderTier(row, payload) {
        const meta = tiers[row.business_tier] || { tone: '', description: '暂无该档位的解释。' };
        const label = row.bid_tier_label || row.business_tier || '暂无档位';
        const description = `${label}：${meta.description}`;
        let change = '';
        const previousDate = dateLabel(payload.previous_snapshot_date);
        if (previousDate && row.tier_changed === true && row.previous_business_tier && row.business_tier) {
            const date = previousDate.slice(0, 4) === dateLabel(payload.snapshot_date).slice(0, 4) ? previousDate.slice(5) : previousDate;
            change = `<div class="bi-ad-tier-change">较 ${escape(date)}：${escape(row.previous_business_tier)} → ${escape(row.business_tier)}</div>`;
        } else if (previousDate && row.tier_changed == null) {
            change = '<div class="bi-ad-tier-uncompared">无上期记录，暂不比较</div>';
        }
        return `<span class="bi-status ${meta.tone}" title="${escape(description)}" aria-label="${escape(description)}" tabindex="0">${escape(label)}</span>${change}`;
    }
    function reset(prefix, columns, message) {
        const el = suffix => document.getElementById(`${prefix}-ad-products-${suffix}`);
        const help = el('help');
        if (help && !help.innerHTML) help.innerHTML = disclosure();
        for (const suffix of ['meta', 'pageinfo', 'snapshot']) {
            const node = el(suffix);
            if (node) node.textContent = '';
        }
        for (const suffix of ['prev', 'next']) {
            const button = el(suffix);
            if (button) button.disabled = true;
        }
        const tabs = document.getElementById(`${prefix}-ad-tier-tabs`);
        if (tabs) tabs.innerHTML = `<button class="${prefix}-ad-tier-tab active" data-tier="all" disabled>全部</button>`;
        const body = el('body');
        if (body) body.innerHTML = `<tr><td colspan="${columns}" class="bi-ad-empty">${escape(message)}</td></tr>`;
    }
    const api = { tiers, disclosure, metadata, renderTier, reset };
    if (typeof module === 'object' && module.exports) module.exports = api;
    else root.BIAdTiers = api;
})(typeof window !== 'undefined' ? window : globalThis);
