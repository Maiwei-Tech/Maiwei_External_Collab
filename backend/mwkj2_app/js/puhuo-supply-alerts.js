(function () {
    const card = document.getElementById('puhuo-supply-alerts');
    const body = document.getElementById('supply-body');
    const meta = document.getElementById('supply-meta');
    let scope = '', kind = 'head', page = 1, total = 0, sequence = 0;
    let inView = false, loaded = false, controller;
    let trialConfig;
    const tabs = ['head', 'urgent', 'second', 'trial'];
    const pageSize = 5;
    const actionStatus = document.getElementById('supply-action-status');
    function cell(row, text) {
        const td = document.createElement('td');
        String(text).split('\n').forEach((line, index) => {
            const part = document.createElement('span');
            part.className = index ? 'supply-secondary' : 'supply-primary';
            part.textContent = line;
            td.appendChild(part);
        });
        row.appendChild(td);
        return td;
    }
    const value = (v, suffix = '') => v == null ? '待确认' : v + suffix;
    const selectedShop = () => document.getElementById('shop-select')?.value || 'all';
    function message(text) {
        body.replaceChildren();
        const tr = document.createElement('tr');
        cell(tr, text).colSpan = 7;
        body.appendChild(tr);
    }
    function buttons(busy) {
        document.getElementById('supply-prev').disabled = busy || page <= 1;
        document.getElementById('supply-next').disabled = busy || page * pageSize >= total;
        document.getElementById('supply-page').textContent = `第 ${page} 页 · 每页 ${pageSize} 条 · 共 ${total} 条`;
        for (const tab of tabs) document.getElementById('supply-tab-' + tab).setAttribute('aria-pressed', String(tab === kind));
    }
    async function load() {
        if (!scope || !inView) return;
        const seq = ++sequence;
        controller?.abort();
        controller = new AbortController();
        loaded = true;
        message('备货提醒加载中…');
        meta.textContent = '正在读取当前运营的等级、逐日销量与备货快照…';
        buttons(true);
        const params = new URLSearchParams({operator: currentMerchandising, shop: selectedShop(), kind, page: String(page), size: String(pageSize)});
        try {
            if (!trialConfig) {
                const configResponse = await fetch('/api/puhuo-supply-trial/config', {signal: controller.signal});
                if (!configResponse.ok) throw new Error('读取测试权限失败，请重试');
                const config = await configResponse.json();
                if (seq !== sequence) return;
                trialConfig = config;
                document.getElementById('supply-trial-controls').hidden = false;
                document.getElementById('supply-open-tracking').disabled = !config.trackingEnabled;
                document.getElementById('supply-tab-trial').hidden = !config.enabled;
                document.getElementById('supply-trial-note').textContent = config.trackingEnabled
                    ? '运营处理已移至备货跟踪；只记录决定，不创建采购或发货单。'
                    : '备货跟踪尚未向当前账号开通；历史测试记录仅供查阅。';
            }
            const response = await fetch((kind === 'trial' ? '/api/puhuo-supply-trial/orders?' : '/api/puhuo-supply-alerts?') + params, {signal: controller.signal});
            const data = await response.json();
            if (!response.ok) throw new Error(data.detail || '加载失败');
            if (seq !== sequence) return;
            total = data.total;
            meta.textContent = kind === 'trial' ? '历史测试记录，仅供查阅；不代表真实采购或发货。新的处理决定请进入备货跟踪。' : `库存/等级快照 ${data.snapshotDate} · 订单 ${data.salesStart}～${data.salesEnd} · 本周断货 ${data.counts.urgent || 0} / 头部风险 ${data.counts.head} / 二次补货 ${data.counts.second}（同品可同时触发）`;
            body.replaceChildren();
            for (const record of data.rows) {
                const item = kind === 'trial' ? record.row : record;
                const tr = document.createElement('tr');
                cell(tr, `${item.name || item.asin}\n${item.localSku || item.sku}\n${item.asin}`);
                cell(tr, `${item.shop}\n${item.operator}`);
                const stateLabels = {pending:'待运营确认',blocked:'证据待补齐',expired:'数据已变，请重新生成',confirmed:'已确认 · 模拟交接',completed:'已回填 · 测试'};
                const status = cell(tr, `${item.grade} · ${kind === 'trial' ? stateLabels[record.status] : item.status}${item.costumePriority ? '\n装扮类优先' : ''}${item.stale ? '\n快照过期' : ''}`);
                status.className = 'supply-status' + (item.status === '已断货' || item.kind === 'urgent' ? ' is-danger' : '');
                const ordersCell = cell(tr, '日均销量 ' + value(item.dailyAverage, ' 件'));
                const days = document.createElement('div');
                days.className = 'supply-days';
                days.setAttribute('aria-label', '近7个完整自然日订单，按时间先后排列；横线表示未知');
                item.dailyOrders.forEach((amount, index) => {
                    const day = document.createElement('span');
                    day.className = 'supply-day' + (amount == null ? ' is-unknown' : '');
                    day.textContent = amount == null ? '—' : String(amount);
                    day.title = `第${index + 1}天：${value(amount, ' 单')}`;
                    days.appendChild(day);
                });
                ordersCell.insertBefore(days, ordersCell.firstChild);
                cell(tr, value(item.fba,' 件') + '\n可售 ' + value(item.daysRemaining,' 天'));
                cell(tr, value(item.inbound,' 件') + '\n' + (item.eta ? `${item.eta}（约${item.arrivalDays}天到，预估）` : '到货待确认'));
                const next = cell(tr, `建议补货 ${value(item.suggestedQty, ' 件')}\n已有采购 ${value(item.purchasingQty, ' 件')}\n` + (item.kind === 'urgent' ? `本周连续零库存 ${item.stockout.weekDays} 天 · 最近出单 ${item.stockout.lastSale}\n` : '') + item.action);
                if (kind === 'trial') {
                    if (record.reasons.length) next.appendChild(document.createTextNode('\n' + record.reasons.join('；')));
                    if (record.result.handoff) next.appendChild(document.createTextNode('\n' + record.result.handoff.text));
                    if (record.result.receipt) {
                        const receipt = record.result.receipt;
                        next.appendChild(document.createTextNode(`\n【模拟】已下单 ${receipt.quantity} 件 · 国内到货 ${receipt.warehouseArrival} · FBA可售 ${receipt.fbaAvailable || '未确认'}`));
                    }
                }
                body.appendChild(tr);
            }
            if (!data.rows.length) message(kind === 'trial' ? '暂无历史测试记录。新的处理决定请进入备货跟踪。' : '当前范围没有已核实符合条件的产品；不代表缺失数据的产品没有风险。');
        } catch (error) {
            if (seq !== sequence || error.name === 'AbortError') return;
            total = 0;
            meta.textContent = '读取失败，不代表没有风险；请点击刷新清单重试。';
            message(error.message);
        } finally {
            if (seq === sequence) buttons(false);
        }
    }
    window.refreshPuhuoSupplyAlerts = function () {
        const name = currentMerchandising;
        const visible = name && name !== 'all' && name !== '数字化' && name !== EMAG_OPERATOR
            && (PH_MERCHANDISERS.includes(name) || (lockedOperatorName === name && lockedOperatorGroupType === 'ph'));
        const next = visible ? JSON.stringify([name, selectedShop()]) : '';
        card.style.display = visible ? '' : 'none';
        if (next === scope) return;
        scope = next; page = 1; total = 0; loaded = false; sequence++;
        actionStatus.textContent = '';
        controller?.abort();
        message('滚动到此处加载');
        meta.textContent = '仅展示当前运营及店铺范围';
        buttons(false);
        if (inView && scope) void load();
    };
    const observer = new IntersectionObserver(entries => {
        inView = entries[0].isIntersecting;
        if (inView && !loaded && scope) void load();
    }, {rootMargin:'200px'});
    observer.observe(card);
    window.addEventListener('pagehide',()=>{observer.disconnect();controller?.abort();});
    document.getElementById('supply-refresh').onclick = () => {inView=true;void load();};
    for (const tab of tabs) document.getElementById('supply-tab-'+tab).onclick = () => {kind=tab;page=1;void load();};
    document.getElementById('supply-open-tracking').onclick = () => {
        if (!trialConfig?.trackingEnabled) return;
        const params = new URLSearchParams();
        if (currentMerchandising && currentMerchandising !== 'all') params.set('owner', currentMerchandising);
        if (selectedShop() !== 'all') params.set('store', selectedShop());
        const hash = '#/restock-tracking/index?' + params.toString();
        try {
            if (window.top !== window) { window.top.location.hash = hash; return; }
        } catch (error) { /* 独立页使用同源门户入口。 */ }
        window.location.href = '/' + hash;
    };
    for (const [id, delta] of [['supply-prev',-1],['supply-next',1]]) document.getElementById(id).onclick = () => {page+=delta;void load();};
    window.refreshPuhuoSupplyAlerts();
})();
