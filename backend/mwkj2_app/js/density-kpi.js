/* Only persisted daily shop facts form the trend. No synthetic history. */
(function () {
    let chart = null, resize = null, theme = null, controller = null, serial = 0, lastKey = '';
    let points = [];
    const el = id => document.getElementById(id);
    const number = value => Number.isFinite(value) ? value.toLocaleString('zh-CN', {maximumFractionDigits: 1}) : '—';
    function paint() {
        if (!chart) return;
        chart.setOption({animation: false, grid: {left: 4, right: 4, top: 5, bottom: 5},
            tooltip: {trigger: 'axis', confine: true, renderMode: 'richText',
                valueFormatter: value => value == null ? '缺少快照' : `${(value * 100).toFixed(2)}%`},
            xAxis: {type: 'category', show: false, data: points.map(p => p.date)},
            yAxis: {type: 'value', show: false, scale: true},
            series: [{name: '可比店铺销售密度', type: 'line', data: points.map(p => p.density), connectNulls: false,
                smooth: false, showSymbol: true, symbolSize: 4,
                lineStyle: {width: 2, color: BI.color('units')}, itemStyle: {color: BI.color('units')}}]}, true);
    }
    function disposeChart() {
        resize?.disconnect(); theme?.disconnect(); chart?.dispose();
        chart = resize = theme = null;
    }
    function clear() {
        ++serial; controller?.abort(); lastKey = ''; points = []; disposeChart();
        el('density-change').textContent = '';
        el('density-change').className = '';
        el('density-change').title = '';
        el('density-basis').title = '历史趋势加载中。';
    }
    async function update(totals, asOf, group, shop) {
        const key = JSON.stringify([asOf, group, shop]);
        el('density-basis').textContent = `日均 ${number(totals?.density_sales7d == null ? null : totals.density_sales7d / 7)} 件`;
        el('density-links').textContent = `有货链接 ${number(totals?.listing_count)} 条`;
        if (key === lastKey) return;
        clear(); lastKey = key;
        const revision = serial;
        controller = new AbortController();
        const params = new URLSearchParams({group_type: group, shop: shop || '', as_of: asOf});
        try {
            const response = await fetch(`/api/density-history?${params}`, {signal: controller.signal});
            if (!response.ok) throw new Error('history unavailable');
            const data = await response.json();
            if (revision !== serial) return;
            points = data.points || [];
            const known = points.filter(p => Number.isFinite(p.density)).length;
            const change = el('density-change');
            const coverage = data.coverage;
            const partial = coverage && coverage.includedStores > 0 && coverage.includedStores < coverage.totalStores;
            if (Number.isFinite(data.changePp)) {
                change.textContent = `可比店铺趋势 · ${data.changePp >= 0 ? '+' : ''}${data.changePp.toFixed(2)} 个百分点 vs 7日前`;
                change.className = data.changePp > 0 ? 'density-good' : data.changePp < 0 ? 'density-bad' : '';
            } else {
                change.textContent = known >= 2 ? '可比店铺趋势' : '';
            }
            change.title = '当前密度为当前范围实时值；趋势固定采用各日均有可用记录的同一批店铺，缺数店不补0，不与全范围实时值混算。销量按各自7天窗口已有记录汇总，不要求每天出单；记录可用不代表同步完整性已核验。历史缺日保留断点，不回填当时库存。' +
                `趋势已记录 ${known}/7 天。` +
                (partial ? `趋势覆盖 ${coverage.includedStores}/${coverage.totalStores} 家店。` : '') +
                (known && !Number.isFinite(data.changePp) ? '本期或7日前缺少可比较快照，暂不计算涨跌。' : '') +
                (!known ? '暂无可比历史趋势，当前密度仍可查看。' : '') +
                (data.state === 'not_deployed' ? '快照表尚未部署。' : '');
            el('density-basis').title = change.title;
            if (known >= 2 && window.echarts) {
                chart = echarts.init(el('density-spark'));
                paint();
                resize = new ResizeObserver(() => chart?.resize());
                resize.observe(el('density-spark'));
                theme = new MutationObserver(paint);
                theme.observe(document.documentElement, {attributes: true, attributeFilter: ['class', 'style', 'data-theme']});
            }
            el('density-spark').setAttribute('aria-label', known ? points.map(p => `${p.date} ${p.density == null ? '缺数' : (p.density*100).toFixed(2)+'%'}`).join('；') : '暂无同口径历史快照');
        } catch (err) {
            if (revision !== serial || err.name === 'AbortError') return;
            el('density-change').textContent = '';
            el('density-change').title = '历史加载失败；当前密度及计算依据不受影响。刷新数据可重试。';
            el('density-basis').title = el('density-change').title;
            lastKey = '';
        }
    }
    window.addEventListener('pagehide', () => { controller?.abort(); disposeChart(); });
    window.DensityKpi = {update, clear};
})();
