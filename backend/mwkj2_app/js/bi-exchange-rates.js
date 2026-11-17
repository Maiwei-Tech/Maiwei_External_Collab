/* Shared read-only monthly FX entry. Existing KPI conversions stay untouched. */
(function (root) {
    'use strict';
    const currencies = ['USD', 'GBP', 'AUD', 'EUR', 'CAD', 'SEK', 'PLN', 'RON', 'HUF'];
    function rangeLabel(range) {
        const first = range.startDate.slice(0, 7), last = range.endDate.slice(0, 7);
        return first === last ? `汇率 · ${first}` : '汇率 · 按月折算';
    }
    function formatRate(value) {
        const number = Number(value);
        return value != null && Number.isFinite(number) && number > 0
            ? number.toLocaleString('zh-CN', { maximumFractionDigits: 8 }) : '未配置';
    }
    function render(data) {
        // Only known currency codes and validated month strings enter HTML.
        const rows = data.months.map(item => {
            if (!/^\d{4}-\d{2}$/.test(item.month)) throw new Error('Invalid month');
            return currencies.map(code => `<tr><th scope="row">${item.month}</th><td>${code}</td>` +
                `<td>${formatRate(item.ratesUsd?.[code])}</td><td>${formatRate(item.rates[code])}</td></tr>`).join('');
        }).join('');
        return '<p>本地月汇率 · 1单位原币兑换美金（USD）／人民币（CNY）</p>' +
            '<table><thead><tr><th scope="col">月份</th><th scope="col">原币</th>' +
                '<th scope="col">原币 → USD</th><th scope="col">原币 → CNY</th>' +
            `</tr></thead><tbody>${rows}</tbody></table>` +
            '<p>销售额按原币直接折美金，不经人民币中转。跨月按各月汇率分别折算后汇总；未配置不以1代替。</p>';
    }
    let entry, label, panel, key, controller, sequence = 0, loadedAt = 0;
    function mount() {
        if (entry) return;
        const select = document.getElementById('date-select');
        entry = document.createElement('details');
        entry.className = 'bi-fx';
        entry.innerHTML = '<summary class="select-control" aria-label="查看本地月汇率">汇率</summary>' +
            '<div class="bi-fx-panel" role="region" aria-label="本地月汇率明细" aria-live="polite"></div>';
        select.after(entry);
        label = entry.querySelector('summary');
        panel = entry.querySelector('.bi-fx-panel');
        function position() {
            const rect = label.getBoundingClientRect();
            panel.style.top = `${rect.bottom + 8}px`;
            panel.style.left = `${Math.max(8, Math.min(rect.left, document.documentElement.clientWidth - panel.offsetWidth - 8))}px`;
        }
        entry.addEventListener('toggle', () => { if (entry.open) position(); });
        window.addEventListener('resize', () => { if (entry.open) position(); });
        document.addEventListener('click', event => { if (!entry.contains(event.target)) entry.open = false; });
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && entry.open) { entry.open = false; label.focus(); }
        });
    }
    async function refresh(range) {
        mount();
        label.textContent = rangeLabel(range);
        const nextKey = range.startDate + '|' + range.endDate;
        if (key === nextKey && Date.now() - loadedAt < 600000) return;
        key = nextKey;
        const seq = ++sequence;
        controller?.abort();
        controller = new AbortController();
        const current = controller;
        const timer = setTimeout(() => current.abort(), 10000);
        panel.textContent = '正在读取本地月汇率…';
        label.title = '点击查看本地月汇率';
        try {
            const response = await fetch('/api/bi-monthly-exchange-rates?' + new URLSearchParams(range), { signal: current.signal });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            const data = await response.json();
            if (seq !== sequence) return;
            panel.innerHTML = render(data);
            loadedAt = Date.now();
            label.title = data.months.map(item => item.month + '：' + currencies.map(code =>
                code + '→USD ' + formatRate(item.ratesUsd?.[code]) + ' / →CNY ' + formatRate(item.rates[code])).join('；')).join('\n');
        } catch (error) {
            if (seq !== sequence) return;
            key = null;
            panel.textContent = '汇率加载失败，请点击顶部“刷新数据”重试。';
            label.title = panel.textContent;
        } finally { clearTimeout(timer); }
    }
    root.BIExchangeRates = { refresh };
    if (typeof module !== 'undefined') module.exports = { rangeLabel, formatRate, render };
})(typeof window === 'undefined' ? globalThis : window);
