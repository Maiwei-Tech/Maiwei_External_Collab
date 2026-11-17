/* Same-session shipment draft; only the explicit logistics confirmation can issue paid queries. */
(() => {
    const root = document.getElementById('new-product-shipping-dashboard');
    if (!root) return;
    const el = id => document.getElementById(id);
    let rows = [], loadedScope = null, loadedSkus = [], loadedPaste = '', loadedSource = 'available', requestSeq = 0, busy = false, channelPrices = [], channelPricesUnavailable = false;
    let traceActions = [];
    let traceAction = null, traceShop = '', traceRunning = false, tracePreviewing = false, traceLoading = false, traceVersion = 0;
    let traceOperator = '', traceSkus = [], traceScopeSnapshot = null;
    let traceRequiresLoadedScope = false, traceReloadSkus = [], traceReloadSource = 'available';
    const drafts = new Map();
    let knownShops = [];
    let pendingDraftSelection = [];
    let loadedDraftKey = '', loadedDraftMode = '', permissionFingerprint = '', sessionNotice = '';
    let verifiedSummary = null, blockedPreview = null, manualPreviewActive = false, manualPreviewKey = null;
    let creationAttempt = null;
    let traceOrders = [], traceBefore = new Map(), tracePermission = '', traceTruncated = false;
    const traceReports = new Map();
    const transportModes = ['空派', '海派', '卡航'];
    const transportMode = value => {
        const matches = transportModes.filter(mode => String(value || '').includes(mode));
        return matches.length === 1 && !/停发|停运|暂停/.test(String(value || '')) ? matches[0] : '';
    };
    const modeOptions = value => `<option value="">同批量方式</option>${transportModes.map(mode => `<option value="${mode}" ${mode === value ? 'selected' : ''}>${mode}</option>`).join('')}`;
    function suggestedChannels(row) {
        const advice = row.restock_advice, shipping = advice?.shipping;
        if (advice?.current !== true || advice.status === 'pending' || !shipping) return [];
        const fields = ['air', 'kahang', 'sea', 'total'];
        if (!fields.every(key => Number.isInteger(shipping[key]) && shipping[key] >= 0 && shipping[key] <= 1000000)
            || shipping.total <= 0 || shipping.air + shipping.kahang + shipping.sea !== shipping.total) return [];
        return [['air', '空派'], ['kahang', '卡航'], ['sea', '海派']]
            .filter(([key]) => shipping[key] > 0).map(([, mode]) => mode);
    }
    const allocations = row => {
        if (!row.allocations) {
            const channels = suggestedChannels(row);
            row.allocations = channels.length ? channels.map(channel => ({quantity:'', channel, suggested_channel:true}))
                : [{quantity:'', channel:undefined}];
        }
        return row.allocations;
    };
    function suggestedQuantities(row, total) {
        const items = allocations(row), channels = suggestedChannels(row);
        if (items.length < 2 || !Number.isInteger(total) || total <= 0 || items.length !== channels.length
            || new Set(items.map(item => item.channel)).size !== channels.length
            || !items.every(item => item.suggested_channel && String(item.quantity).trim() === '' && channels.includes(item.channel))) return null;
        const shipping = row.restock_advice.shipping;
        const fields = {'空派':'air', '卡航':'kahang', '海派':'sea'};
        const portions = items.map((item, index) => ({item, index,
            quantity:Math.floor(total * shipping[fields[item.channel]] / shipping.total),
            remainder:total * shipping[fields[item.channel]] % shipping.total}));
        const remaining = total - portions.reduce((sum, item) => sum + item.quantity, 0);
        const priority = [...portions].sort((a, b) => b.remainder - a.remainder || a.index - b.index);
        for (let index = 0; index < remaining; index++) priority[index].quantity++;
        return portions.filter(item => item.quantity > 0).map(({item, quantity}) => ({...item, quantity:String(quantity)}));
    }
    const rowTotal = row => allocations(row).reduce((sum, item) => sum + (Number(item.quantity) > 0 ? Number(item.quantity) : 0), 0);
    const validQuantities = row => allocations(row).every(item => String(item.quantity).trim() !== '' && Number.isInteger(Number(item.quantity)) && Number(item.quantity) > 0);
    const selectedVisibleRows = () => [...el('shipping-table-body').querySelectorAll('tr[data-index]')]
        .map(tr => rows[Number(tr.dataset.index)]).filter(row => row?.selected && row.status === '可发货');
    const visibleIndices = () => new Set([...el('shipping-table-body').querySelectorAll('tr[data-index]')]
        .map(tr => Number(tr.dataset.index)));
    const draftKey = (name, sid) => JSON.stringify([name, sid]);
    const draftMode = (source, skus) => JSON.stringify([source, skus]);
    const optionShopName = option => option?.dataset.shopName || option?.textContent || '';
    const TRACE_BATCH_SIZE = 20;
    let qcObserver, qcActive = 0;
    const qcCache = new Map(), qcPending = new Set(), qcQueue = [];
    let profitObserver, profitLoading = false;
    const profitQueue = [], profitPending = new Set();
    const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const operator = () => el('shipping-operator').value;
    function updateShopChoices(selected, previous = '') {
        const shops = knownShops.filter(item => !selected || item.operator === selected);
        el('shipping-shop').innerHTML = '<option value="">全部店铺</option>' + shops.map(item => `<option value="${escape(item.sid)}" data-shop-name="${escape(item.name)}" data-search="${escape(`${item.name} ${item.sid}`)}">${escape(item.name)}</option>`).join('');
        el('shipping-shop').value = shops.some(item => item.sid === previous) ? previous
            : (selected && shops.length === 1 ? shops[0].sid : '');
        shopSearch.sync();
    }
    const scope = () => JSON.stringify([operator(), el('shipping-shop').value, loadedSkus, loadedSource]);
    const parsePaste = raw => {
        const parsed = ShippingPaste.parse(raw);
        if (parsed.errors.length) throw new Error(parsed.errors.map(error => `第 ${error.line} 行：${error.message}`).join('；'));
        return parsed;
    };
    const message = text => { el('shipping-message').textContent = text; };
    function saveDraft() {
        if (!loadedDraftKey || loadedScope === null) return;
        drafts.set(loadedDraftKey, {mode:loadedDraftMode, rawPaste:loadedPaste, channel:el('shipping-channel').value,
            rows:rows.map(row => ({key:row.key, selected:!!row.selected, product_group:row.product_group,
                default_product_group:row.default_product_group,
                allocations:allocations(row).map(item => ({quantity:item.quantity, channel:item.channel,
                    suggested_channel:item.suggested_channel})), quantity:row.quantity}))});
        paintDraftShops();
    }
    function paintDraftShops() {
        for (const option of el('shipping-shop').options) {
            const count = drafts.get(draftKey(operator(), option.value))?.rows.filter(row => row.selected).length || 0;
            const name = option.dataset.shopName || option.textContent;
            option.dataset.shopName = name;
            option.textContent = name + (count ? ` · 待准备 ${count} 项` : '');
        }
    }
    function paintResumeSelection() {
        const button = el('shipping-resume-selection');
        button.hidden = !pendingDraftSelection.length;
        button.disabled = busy;
        button.textContent = `继续上次 ${pendingDraftSelection.length} 项勾选`;
    }
    function restoreDraft(source, skus, restoreSelection) {
        loadedDraftKey = draftKey(operator(), el('shipping-shop').value);
        loadedDraftMode = draftMode(source, skus);
        const saved = drafts.get(loadedDraftKey);
        if (!saved || saved.mode !== loadedDraftMode) return;
        el('shipping-channel').value = transportMode(saved.channel);
        const indexed = new Map(saved.rows.map(row => [row.key, row]));
        let restored = 0, invalid = 0, changed = 0, filled = 0;
        for (const row of rows) {
            const edit = indexed.get(row.key);
            if (!edit) continue;
            if (edit.product_group !== (edit.default_product_group ?? row.product_name)) row.product_group = edit.product_group;
            if (!edit.allocations.every(item => item.suggested_channel && String(item.quantity).trim() === '')) {
                const currentChannels = suggestedChannels(row);
                row.allocations = edit.allocations.map(item => ({...item,
                    channel:item.suggested_channel && !currentChannels.includes(item.channel) ? undefined : item.channel}));
            }
            if (edit.allocations.some(item => String(item.quantity).trim() !== '' || (item.channel !== undefined && !item.suggested_channel))
                || edit.product_group !== (edit.default_product_group ?? row.product_name)) filled++;
            const validSelection = edit.selected && canEditPlan(row);
            row.selected = restoreSelection && validSelection;
            if (validSelection && !restoreSelection) pendingDraftSelection.push(row.key);
            if (edit.selected && !canEditPlan(row)) invalid++;
            if (edit.selected && row.selected) restored++;
            if (edit.quantity !== row.quantity && (edit.selected || rowTotal(row))) changed++;
            indexed.delete(row.key);
        }
        invalid += [...indexed.values()].filter(row => row.selected).length;
        sessionNotice = `${restoreSelection ? `已保留本次 ${restored} 项勾选` : `已恢复本店 ${filled} 项填写内容，旧勾选未自动恢复`}，已重新查询最新数据。${changed ? ` ${changed} 项可发上限变化，保留原填写量，请重新核对。` : ''}${invalid ? ` ${invalid} 项来源、链接或状态变化，已取消无效选择，请重新选择。` : ''}`;
    }
    function applyPastedItems(items, applyQuantities) {
        let applied = 0, multiple = 0, blocked = 0;
        for (const item of items) {
            const candidates = rows.filter(row => row.sku === item.sku);
            for (const row of candidates) {
                row.pasted_name = item.name;
                row.pasted_quantity = item.quantity;
                if (item.quantity !== null && candidates.length > 1) row.paste_note = '同SKU有多个候选来源，请选择仓库后手动填写件数，未重复带入输入量。';
            }
            if (!applyQuantities || item.quantity === null) continue;
            if (candidates.length > 1) { multiple++; continue; }
            if (candidates.length !== 1 || !canEditPlan(candidates[0]) ||
                !['msku', 'fnsku', 'asin'].every(field => String(candidates[0][field] || '').trim())) { blocked++; continue; }
            const row = candidates[0];
            const prior = allocations(row);
            row.allocations = [{quantity:item.quantity, channel:prior.length === 1 ? prior[0].channel : undefined,
                suggested_channel:prior.length === 1 ? prior[0].suggested_channel : undefined}];
            if (prior.length > 1) row.paste_note = '备货建议包含多种方式，输入总件数未自动分摊，请确认发货方式或增加分配。';
            row.selected = true;
            applied++;
        }
        const notes = [applied ? `已按输入件数带入并勾选 ${applied} 个SKU；品名仅供核对，不覆盖官方或合并品名。` : '',
            multiple ? `${multiple} 个SKU有多个候选来源，请选择仓库后手动填写，未重复带量。` : '',
            blocked ? `${blocked} 个SKU未满足当前编辑条件，保留原处理提示。` : ''];
        sessionNotice = [sessionNotice, ...notes].filter(Boolean).join(' ');
    }
    function checkPermissions(filters) {
        const identity = filters.viewer_id ?? filters.actor_id ?? (typeof AUTH !== 'undefined' ? AUTH.getUser()?.id : 'isolated');
        const fingerprint = JSON.stringify([identity, [...filters.operators].sort(),
            filters.shops.map(shop => [shop.sid, shop.operator]).sort()]);
        if (permissionFingerprint && permissionFingerprint !== fingerprint) {
            window.ShippingRecords?.close();
            creationAttempt = null;
            drafts.clear();
            pendingDraftSelection = []; paintResumeSelection();
            traceReports.clear();
            sessionNotice = '账号或授权范围变化，已清除本次浏览会话的草稿。';
        }
        permissionFingerprint = fingerprint;
    }
    const shopCountry = shop => Object.entries({'-UK':'英国','-DE':'德国','-AU':'澳洲','-CA':'加拿大','-FR':'法国','-RO':'罗马尼亚'})
        .find(([suffix]) => shop.toUpperCase().endsWith(suffix))?.[1];
    function paintChannelPrices() {
        const shop = optionShopName(el('shipping-shop').selectedOptions[0]);
        const country = shopCountry(shop);
        const allowed = new Set([...el('shipping-shop').options].map(option => shopCountry(optionShopName(option))).filter(Boolean));
        const query = el('shipping-channel-prices-search').value.trim().toLocaleLowerCase();
        const scoped = channelPrices.filter(price => country ? price.country === country : allowed.has(price.country));
        const visible = scoped.filter(price => `${price.country} ${price.carrier} ${price.channel}`.toLocaleLowerCase().includes(query));
        el('shipping-channel-prices-title').textContent = `历史物流单价参考 · ${scoped.length} 条渠道`;
        el('shipping-channel-prices-body').innerHTML = visible.length ? visible.map(price => `<tr><td>${escape(price.country)}</td><td>${escape(price.carrier)}</td><td>${escape(price.channel)}</td><td>¥${Number(price.cost_per_kg).toFixed(2)}</td><td>${escape(price.shipments)}</td></tr>`).join('')
            : `<tr><td colspan="5">${channelPricesUnavailable ? '历史运价数据暂不可用' : query ? '没有匹配的物流商或渠道' : '当前店铺国家暂无可核实的历史单价'}</td></tr>`;
    }
    const confirmedManualPreview = () => {
        try { return manualPreviewActive && manualPreviewKey === JSON.stringify(payload(true)); } catch (_) { return false; }
    };
    const previewStillBlocked = () => {
        try { return blockedPreview?.key === JSON.stringify(payload(confirmedManualPreview())); } catch (_) { return false; }
    };
    const setBusy = value => {
        busy = value;
        paintResumeSelection();
        el('shipping-clear-hidden-selection').disabled = value;
        const visible = visibleIndices();
        el('shipping-select-all').disabled = value || !rows.some((row, index) => visible.has(index) && canEditPlan(row));
        el('shipping-refresh').disabled = value;
        el('shipping-lookup').disabled = value;
        el('shipping-skus').disabled = value;
        el('shipping-preview').disabled = value || !rows.length;
        el('shipping-replenish').disabled = value || loadedScope === null || loadedScope !== scope() || traceRunning;
        el('shipping-export').disabled = value || !rows.length || previewStillBlocked();
        el('shipping-approval').disabled = value || !rows.length || previewStillBlocked() || confirmedManualPreview();
        el('shipping-manual-preview').disabled = value;
        el('shipping-export').title = previewStillBlocked() ? '本批有方案未达起送条件，请先凑货或调整件数并重新预览' : confirmedManualPreview() ? '按已确认的手填数量下载库存待核草稿，执行前核对库存' : '';
        el('shipping-export').textContent = confirmedManualPreview() ? '下载库存待核草稿' : '下载发货计划 Excel';
        el('shipping-export-check').disabled = value || !rows.length;
        el('shipping-apply-available').disabled = value || !selectedVisibleRows().length;
        el('shipping-table-body').inert = value;
    };
    async function readResponse(response) {
        if (!response.ok) {
            if ([401, 403].includes(response.status)) {
                window.ShippingRecords?.close();
                creationAttempt = null;
                knownShops = [];
                drafts.clear(); rows = []; loadedScope = null; loadedDraftKey = '';
                pendingDraftSelection = []; paintResumeSelection();
                traceReports.clear();
                el('shipping-trace-feedback').hidden = true;
                el('shipping-session-notice').textContent = '账号或授权已变化，已清除本次浏览会话的草稿，请重新查询授权范围。';
                el('shipping-session-notice').hidden = false;
                render();
            }
            if (response.status === 404) throw new Error('发货计划服务暂未就绪，请刷新页面；若仍失败请联系管理员。');
            const data = await response.json().catch(() => ({}));
            throw new Error(typeof data.detail === 'string' ? data.detail : `请求失败（${response.status}），请检查输入或重试`);
        }
        return response;
    }
    function planEvidence(row) {
        const plans = row.shipping_plans || [];
        if (!plans.length) return '<span class="shipping-plan-empty">近期无未完成发货计划</span>';
        const summary = `未完成发货计划 ${plans.length} 条 · 待处理占用 ${row.pending_reserved ?? '待核对'} 件`;
        return `<details class="shipping-plan-details"><summary>${escape(summary)}</summary>${plans.map(plan =>
            `<div>单号 ${escape(plan.serial_number || '缺失')} · ${escape(plan.status)}${plan.current_node ? ` · ${escape(plan.current_node)}` : ''} · 计划 ${escape(plan.plan_quantity ?? '待核实')} 件 / 实际 ${escape(plan.actual_quantity ?? '待核实')} 件${plan.reservation_note ? `<div>${escape(plan.reservation_note)}</div>` : ''}</div>`).join('')}</details>`;
    }
    function signedEvidence(row) {
        if (!row.signed_available) return '';
        const evidence = (row.signed_evidence || []).map(item =>
            `${item.tracking || '运单待核'}${item.signed_at ? ` · 签收 ${item.signed_at}` : ''}`);
        return `<details class="shipping-plan-details shipping-signed-details"><summary>签收采购单 ${escape((row.signed_orders || []).join('、'))}</summary><div>${escape(evidence.join('；') || '物流已签收')}</div><div>仅入库数为0的采购行按实购减退货估算，实际件数请与仓库核对。</div></details>`;
    }
    function updateWeightSummary(previewSummary) {
        el('shipping-apply-available').disabled = busy || !selectedVisibleRows().length;
        const selected = rows.filter(row => row.selected);
        const visible = visibleIndices();
        const hiddenSelected = rows.filter((row, index) => row.selected && !visible.has(index));
        const selectable = rows.filter((row, index) => visible.has(index) && canEditPlan(row));
        const visibleSelected = selectable.filter(row => row.selected).length;
        const selectAll = el('shipping-select-all');
        selectAll.checked = selectable.length > 0 && visibleSelected === selectable.length && !hiddenSelected.length;
        selectAll.indeterminate = selected.length > 0 && (hiddenSelected.length > 0 || visibleSelected < selectable.length);
        selectAll.disabled = busy || !selectable.length;
        el('shipping-hidden-selection').hidden = !hiddenSelected.length;
        el('shipping-hidden-selection-count').textContent = `隐藏已选 ${hiddenSelected.length} 项，仍会参与预览和下载。`;
        el('shipping-clear-hidden-selection').disabled = busy;
        const summaryKey = JSON.stringify([loadedScope, el('shipping-channel').value,
            selected.map(row => [row.key, row.product_group, allocations(row).map(item => [item.quantity, item.channel])])]);
        if (previewSummary) verifiedSummary = {key:summaryKey, data:previewSummary};
        previewSummary = verifiedSummary?.key === summaryKey ? verifiedSummary.data : undefined;
        const skuCount = previewSummary?.sku_count ?? new Set(selected.map(row => row.sku)).size;
        const totalQuantity = previewSummary?.quantity ?? selected.reduce((sum, row) => sum + (validQuantities(row) ? rowTotal(row) : 0), 0);
        const missing = previewSummary?.missing_weight_skus ?? [...new Set(selected.filter(row => !(Number(row.unit_weight_g) > 0)).map(row => row.sku))];
        const invalid = selected.filter(row => !validQuantities(row));
        const exceeded = selected.filter(row => rowTotal(row) > row.quantity);
        const kilograms = previewSummary?.known_weight_kg ?? selected.reduce((sum, row) => sum +
            (Number(row.unit_weight_g) > 0 && validQuantities(row)
                ? Number(row.unit_weight_g) * rowTotal(row) / 1000 : 0), 0);
        el('shipping-weight-summary').textContent = selected.length
            ? `本次已选合计：总SKU ${skuCount} · 总数量 ${totalQuantity} 件 · 总重量 ${kilograms.toFixed(3)} kg（按产品单件毛重估算）${previewSummary ? ` · 体积重 ${formatKg(previewSummary.volume_weight_kg)} · 计费重估算 ${formatKg(previewSummary.estimated_chargeable_weight_kg)}` : ''}${missing.length ? `；${missing.length} 个SKU缺少单件毛重，重量合计不完整` : ''}${invalid.length ? `；${invalid.length} 行本次件数未填或无效，未计入合计，请填写` : ''}${exceeded.length ? `；${exceeded.length} 行分配合计超过最新上限，${confirmedManualPreview() ? '按手填数量下载库存待核草稿' : '需确认库存未满足后生成预览'}` : ''}`
            : '本次已选合计：未选择产品';
        el('shipping-visible-count').textContent = rows.length
            ? `显示 ${visible.size} / ${rows.length} 条 · 已选 ${selected.length} 条${hiddenSelected.length ? `（当前 ${visibleSelected} · 隐藏 ${hiddenSelected.length}）` : ''}${el('shipping-state').value.startsWith('advice_') ? ' · 本次清单内当日建议' : ''}`
            : '';
    }
    function paintAllocationTotal(row, tr) {
        const total = rowTotal(row), exceeded = total > row.quantity;
        for (const input of tr.querySelectorAll('input[type=number]')) {
            input.setAttribute('aria-invalid', String(exceeded));
            input.title = exceeded ? `各渠道合计 ${total} 件，超过可发上限 ${row.quantity} 件` : `可发上限 ${row.quantity} 件`;
            input.classList.toggle('shipping-allocation-invalid', exceeded);
        }
    }
    function paintQc(sku) {
        const evidence = qcCache.get(sku);
        for (const cell of el('shipping-table-body').querySelectorAll('[data-qc-sku]')) {
            if (cell.dataset.qcSku !== sku) continue;
            const size = [evidence?.length_cm, evidence?.width_cm, evidence?.height_cm];
            cell.textContent = evidence?.status || '查询中…';
            cell.title = `${evidence?.source || '正在核对领星产品管理'}${size.every(value => Number(value) > 0) ? `；包装尺寸 ${size.join('×')} cm` : ''}`;
        }
        for (const cell of el('shipping-table-body').querySelectorAll('[data-cargo-sku]')) {
            if (cell.dataset.cargoSku !== sku) continue;
            const row = rows[Number(cell.closest('tr').dataset.index)];
            const allocation = row ? allocations(row)[Number(cell.dataset.allocation || 0)] : null;
            const channel = allocation?.resolved_channel || allocation?.channel || el('shipping-channel').value.trim();
            const carrier = Object.entries({'八稳':6000, '袋数':6000, '袋你飞':6000, '壹壹':7000, '鼎宸':6000, '易达':6000, '美邦':6000})
                .find(([name]) => channel.includes(name));
            const divisor = row?.shop?.toUpperCase().endsWith('-AU') ? 4000 : carrier?.[1] ?? 5000;
            const values = [evidence?.length_cm, evidence?.width_cm, evidence?.height_cm, evidence?.weight_g].map(Number);
            const valid = values.every(value => Number.isFinite(value) && value > 0);
            const volumeWeight = valid ? values[0] * values[1] * values[2] / divisor : null;
            cell.textContent = valid ? `${volumeWeight > values[3] / 1000 ? '抛货' : '重货'}${cell.hasAttribute('data-allocation') ? ` · ÷${divisor}` : ''}` : '待核对';
            cell.title = valid
                ? `体积重 ${volumeWeight.toFixed(3)} kg；领星毛重 ${(values[3] / 1000).toFixed(3)} kg；长×宽×高(cm)÷${divisor}，体积重大于毛重为抛货`
                : '包装尺寸或单件毛重缺失，无法自动核算货型';
            if (row && !cell.hasAttribute('data-allocation') && allocations(row).length > 1) cell.textContent = '按渠道核算货型';
            if (cell.hasAttribute('data-allocation')) {
                cell.parentElement.querySelector('[data-field=channel]').title = `${cell.textContent}；${cell.title}`;
            }
        }
    }
    function drainQc() {
        while (qcActive < 3 && qcQueue.length) {
            const {sku, seq} = qcQueue.shift();
            if (seq !== requestSeq) { qcPending.delete(sku); continue; }
            qcActive++;
            fetch(`/api/new-product-shipping/qc-status/${encodeURIComponent(sku)}`)
                .then(readResponse).then(response => response.json())
                .then(evidence => { if (seq === requestSeq) { qcCache.set(sku, evidence); paintQc(sku); } })
                .catch(() => { if (seq === requestSeq) { qcCache.set(sku, {status:'待核对',source:'质检资料暂不可查，请稍后重试'}); paintQc(sku); } })
                .finally(() => { qcPending.delete(sku); qcActive--; drainQc(); });
        }
    }
    function observeQc() {
        qcObserver?.disconnect();
        qcObserver = new IntersectionObserver(entries => {
            for (const entry of entries) {
                if (!entry.isIntersecting) continue;
                const sku = entry.target.dataset.sku;
                qcObserver.unobserve(entry.target);
                if (qcCache.has(sku) || qcPending.has(sku)) continue;
                qcPending.add(sku);
                qcQueue.push({sku, seq:requestSeq});
            }
            drainQc();
        });
        for (const row of el('shipping-table-body').querySelectorAll('tr[data-sku]')) {
            if (!qcCache.has(row.dataset.sku)) qcObserver.observe(row);
        }
    }
    const needsLink = row => row.status.includes('待补链接') || row.status === '待补链接';
    function profitContext(row) {
        const data = row.order_profit;
        if (!row.msku || !row.asin || !row.fnsku) return '<span class="shipping-group-hint">链接待核对</span>';
        if (!data) return '<span class="shipping-group-hint">利润读取中…</span>';
        if (!data.available || !Number.isFinite(data.profitCny)) {
            return `<span class="shipping-group-hint" title="${escape(data.note || '领星订单利润暂不可用')}">利润待核对</span>`;
        }
        const number = value => Number.isFinite(value) ? value.toLocaleString('zh-CN', {maximumFractionDigits:2}) : '待核对';
        const margin = Number.isFinite(data.margin) ? `${(data.margin * 100).toFixed(2)}%` : '待核对';
        const title = `领星订单利润 · 人民币；${data.periodStart} 至 ${data.periodEnd}（近30天含今天）；查询于 ${data.dataThrough || '时间待核对'}；销售额 ¥${number(data.revenueCny)}；${data.note || ''}`;
        return `<div class="shipping-profit-context" title="${escape(title)}"><div class="${data.profitCny < 0 ? 'shipping-profit-negative' : ''}">毛利 <strong>¥${data.profitCny.toFixed(2)}</strong></div><div>毛利率 ${margin}</div><div>销量 ${number(data.units)} 件</div></div>`;
    }
    function paintProfit() {
        for (const cell of el('shipping-table-body').querySelectorAll('[data-profit-sku]')) {
            const row = rows[Number(cell.closest('tr').dataset.index)];
            if (row) cell.innerHTML = profitContext(row);
        }
    }
    async function drainProfit() {
        if (profitLoading) return;
        const batch = profitQueue.splice(0).filter(item => item.seq === requestSeq);
        const skus = [...new Set(batch.map(item => item.sku))].slice(0, 20);
        if (!skus.length || loadedScope === null || loadedScope !== scope()) return;
        profitQueue.push(...batch.filter(item => !skus.includes(item.sku)));
        const seq = requestSeq, snapshot = scope();
        profitLoading = true;
        let evidence = [];
        try {
            const data = await (await readResponse(await fetch('/api/new-product-shipping/order-profit', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({operator:operator(), shop_sid:el('shipping-shop').value, skus})
            }))).json();
            evidence = data.items || [];
        } catch (_) { /* Profit failure must not block selecting or editing shipments. */ }
        if (seq === requestSeq && snapshot === scope()) {
            for (const row of rows.filter(row => skus.includes(row.sku))) {
                const item = evidence.find(item => item.sku === row.sku && item.sid === String(row.sid)
                    && item.msku === row.msku && item.asin === row.asin);
                row.order_profit = item?.profit || {available:false, note:'利润暂不可用或链接已变化，请重新查询产品核对'};
            }
            paintProfit();
        }
        skus.forEach(sku => profitPending.delete(`${seq}|${sku}`));
        profitLoading = false;
        void drainProfit();
    }
    function observeProfit() {
        profitObserver?.disconnect();
        profitObserver = new IntersectionObserver(entries => {
            for (const entry of entries) {
                if (!entry.isIntersecting) continue;
                profitObserver.unobserve(entry.target);
                const row = rows[Number(entry.target.closest('tr').dataset.index)];
                if (!row || row.order_profit || !row.msku || !row.asin || !row.fnsku) continue;
                const key = `${requestSeq}|${row.sku}`;
                if (profitPending.has(key)) continue;
                profitPending.add(key);
                profitQueue.push({sku:row.sku, seq:requestSeq});
            }
            void drainProfit();
        });
        for (const cell of el('shipping-table-body').querySelectorAll('[data-profit-sku]')) profitObserver.observe(cell);
    }
    const hasReservation = row => row.pending_reserved > 0 || row.cross_shop_pending_reserved > 0
        || row.cross_shop_pending_reserved === null || !!row.cross_shop_issue || row.status.includes('计划占用');
    function productStatusBadge(row) {
        const status = row.product_status || '待核对';
        const tone = status === '新品' ? 'is-new' : status === '老品' ? 'is-old' : 'is-pending';
        const first = status === '新品' ? row.first_shipment_status : '';
        const title = `${row.product_status_source || '等级来源待核对'}${row.product_grade ? ` · 等级 ${row.product_grade}` : ''}${first ? ` · ${first}（按本店现有历史发货记录判定）` : ''}`;
        const badge = `<span class="shipping-product-status ${tone}" title="${escape(title)}">${escape(status)}</span>`;
        if (first === '待首发') return `${badge} <span class="shipping-product-status is-awaiting-first" title="未查到本店已完成的正数实发记录">待首发</span>`;
        if (first === '首发待核') return `${badge} <span class="shipping-product-status is-pending" title="本店历史发货流程或实发数量待核实">首发待核</span>`;
        return badge;
    }
    function productImage(row) {
        const url = typeof row.image_url === 'string' ? row.image_url.trim() : '';
        const imageUrl = /^https?:\/\//i.test(url) || /^\/(?!\/)/.test(url) ? url : '';
        return `<div class="shipping-image-frame">${imageUrl ? `<img class="shipping-product-image" src="${escape(localProductImage(imageUrl, true))}" alt="${escape(row.sku)} 产品图片" loading="lazy" decoding="async" referrerpolicy="no-referrer">` : ''}<span class="shipping-image-empty" ${imageUrl ? 'hidden' : ''}>暂无图片</span></div>`;
    }
    function historyEvidence(row) {
        const pending = row.signed_pending_verification_quantity;
        const pendingDetail = pending === null || pending > 0 ? `<div>${pending === null ? '另有采购签收待核，不计入可发（数量未知）' : `另有${escape(pending)}件签收待核，不计入可发`}；采购单 ${escape((row.signed_pending_verification_orders || []).join('、') || '待核对')}</div>` : '';
        return `<details class="shipping-history"><summary>采购与计划追溯</summary><div>原品名 ${escape(row.product_name || row.sku)}</div>${row.pasted_name ? `<div>输入品名（核对参考）${escape(row.pasted_name)}</div>` : ''}${row.pasted_quantity !== null && row.pasted_quantity !== undefined ? `<div>输入件数 ${escape(row.pasted_quantity)} 件${row.paste_note ? ` · ${escape(row.paste_note)}` : ''}</div>` : ''}<div>开发：${escape(row.developer || '待核对')} · 运营：${escape(row.operator || '待核对')}</div><div>仓库可用 ${escape(row.available ?? '待核实')} · 签收未入库 ${escape(row.signed_available ?? '待核实')} 件</div>${assemblyEvidence(row)}<div>本店计划占用 ${escape(row.pending_reserved ?? '待核实')} 件</div>${row.cross_shop_pending_reserved > 0 || row.cross_shop_pending_reserved === null ? `<div>公共跨店计划占用 ${escape(row.cross_shop_pending_reserved ?? '待核实')} 件（仅合计）</div>` : ''}${pendingDetail}${row.signed_available > 0 ? '<div>签收件可先做草稿，装箱前与仓库核实实物。</div>' : ''}<div>采购单 ${escape((row.purchase_orders || []).join('、') || '无匹配记录')}</div>${signedEvidence(row)}${planEvidence(row)}</details>`;
    }
    function assemblyEvidence(row) {
        if (!row.is_combo || !Object.hasOwn(row, 'assembly_available')) return '';
        const resources = new Map((row.assembly_resources || []).map(resource => [resource.key, resource]));
        return `<div>子件齐套待组装 ${escape(row.assembly_available ?? '待核')} 套；${escape(row.assembly_note || '装箱前与仓库核实组装和实物')}</div>`
            + (row.assembly_evidence || []).map(plan => `<div>采购计划 ${escape(plan.plan_sn)} · 加工计划 ${escape(plan.ptp_sn)} · 计划 ${escape(plan.pp_quantity)} 套 · 同步 ${escape(plan.sync_time || '待核')}</div>`
                + (plan.materials || []).map(material => `<div>${escape(material.sku)} × ${escape(material.rate)} · 已核签收 ${escape(material.signed_quantity ?? '待核')} 件 · 采购单 ${escape([...new Set((material.resource_keys || []).map(key => resources.get(key)?.order_sn).filter(Boolean))].join('、') || '待核')}</div>`).join('')).join('');
    }
    function quantityFields(row) {
        const disabled = canEditPlan(row) ? '' : 'disabled';
        return allocations(row).map((item, index) => `<div class="shipping-allocation"><input data-allocation="${index}" aria-label="${escape(row.sku)} 发货数量${index ? ` 渠道${index + 1}` : ''}" type="number" min="1" max="${row.quantity}" placeholder="填写件数" value="${escape(item.quantity)}" ${disabled}></div>`).join('');
    }
    function channelFields(row) {
        const disabled = canEditPlan(row) ? '' : 'disabled';
        return allocations(row).map((item, index) => {
            if (item.channel !== undefined) item.channel = transportMode(item.channel) || undefined;
            return `<div class="shipping-allocation"><div class="shipping-allocation-controls"><select data-field="channel" data-allocation="${index}" aria-label="${escape(row.sku)} 发货方式${index ? ` ${index + 1}` : ''}" ${disabled}>${modeOptions(item.channel || '')}</select>${allocations(row).length > 1 ? `<button type="button" class="shipping-row-action shipping-allocation-remove" data-action="remove" data-allocation="${index}" aria-label="${escape(row.sku)} 删除发货方式 ${index + 1}" title="删除此方式及对应件数" ${disabled}>删除</button>` : ''}</div>${allocations(row).length > 1 ? `<span data-cargo-sku="${escape(row.sku)}" data-allocation="${index}" hidden>核算中…</span>` : ''}</div>`;
        }).join('');
    }

    function lowStockDays(row) {
        const days = row.sales_context?.stock_days;
        return Number.isFinite(days) && days >= 0 && days < 40;
    }
    function salesContext(row) {
        const data = row.sales_context;
        const value = number => Number.isFinite(number) ? escape(number) : '待核对';
        const advice = row.restock_advice;
        const modes = channels => channels ? [['air', '空派'], ['kahang', '卡航'], ['sea', '海派']]
            .filter(([key]) => channels[key] > 0).map(([key, name]) => `${name} ${escape(channels[key])} 件`).join('、') : '';
        const shipping = advice?.status === 'pending' ? null : advice?.shipping;
        const purchase = advice?.status === 'pending' ? null : advice?.purchase;
        const summary = `${shipping?.total > 0 ? `<div><strong>建议发货 ${escape(shipping.total)} 件</strong></div>` : ''}${purchase?.total > 0 ? `<div>新增采购 ${escape(purchase.total)} 件</div>` : ''}`;
        const adviceDetail = !advice ? escape(row.restock_advice_note || '发货与备货建议待核对') : shipping?.total === 0 && purchase?.total === 0
            ? '<div>无需发货或新增采购</div>'
            : `${shipping ? `<div>建议发货 ${escape(shipping.total)} 件${shipping.total > 0 ? `：${modes(shipping)}` : ''}</div>` : '<div>发货建议待核对</div>'}${purchase ? `<div>新增采购 ${escape(purchase.total)} 件${purchase.total > 0 ? `：${modes(purchase)}` : ''}</div>` : '<div>采购备货建议待核对</div>'}`;
        const historical = advice && !advice.current && advice.status !== 'pending' ? `<div class="shipping-group-hint">历史建议 ${escape(advice.snapshot_date)}</div>` : '';
        const transitDetail = data ? `备货建议在途：空派 ${value(data.inbound_air)} 件；慢通道（海派/卡航）${value(data.inbound_slow)} 件；方式待核 ${value(data.inbound_unknown)} 件。空派预计到达 ${data.inbound_air_eta || '待核对'}；慢通道预计到达 ${data.inbound_slow_eta || '待核对'}。数量与到达时间均按快照，仅供补货参考。` : '';
        const coverageTitle = '（FBA可售＋在途）÷销速；不含预留、本地仓、采购中或本次件数，不保证到货前不会断货';
        const context = data ? `<div>可售 <strong>${value(data.fba_available)}</strong> · 预留 <strong>${value(data.fba_reserved)}</strong></div><div>${data.in_transit !== 0 ? `<span title="${escape(transitDetail)}">在途 <strong>${value(data.in_transit)}</strong> 件 · </span>` : ''}销速 <strong>${value(data.daily_sales)}</strong> 件/天</div><div><span class="${lowStockDays(row) ? 'shipping-stock-days-low' : ''}" ${lowStockDays(row) ? 'title="可售天数低于40天"' : ''}>可售天数 ${value(data.stock_days)}</span>${data.in_transit > 0 ? `<span title="${escape(coverageTitle)}"> · 含途约 ${value(data.coverage_with_transit_days)} 天</span>` : ''}</div>`
            : `<span class="shipping-group-hint">${escape(row.sales_context_note || '备货数据待核对')}</span>`;
        const stockDetail = data ? `<div>快照 ${escape(data.snapshot_date)}</div><div title="${escape(transitDetail)}">在途 ${value(data.in_transit)} 件</div><div title="${escape(coverageTitle)}">含在途覆盖 ${value(data.coverage_with_transit_days)} 天（估算）</div><div>${escape(transitDetail)}</div>` : '';
        const adviceNote = advice ? `<div>建议日期 ${escape(advice.snapshot_date)}，同一SKU各仓共用此建议；发货前核对当前可发上限与已有计划。</div>${advice.execution_summary ? `<div>${escape(advice.execution_summary)}</div>` : ''}${advice.note ? `<div>${escape(advice.note)}</div>` : ''}` : '';
        return `<div class="shipping-sales-context" title="${escape(data ? `备货建议快照 ${data.snapshot_date}；${data.rate_source || ''} ${data.rate_window || ''}；预留不等于当前可售，发货数量与方式由运营决定` : row.sales_context_note || '备货数据待核对')}">${context}${historical}${summary}<details class="shipping-sales-details"><summary>数据详情</summary><div>${stockDetail}${adviceDetail}${adviceNote}</div></details></div>`;
    }

    function canEditPlan(row) {
        return !needsLink(row);
    }

    function rowOperations(row) {
        if (row.status !== '可发货') return '';
        return `<details class="shipping-more shipping-row-options"><summary>更多</summary><div><button type="button" class="shipping-row-action" data-action="fill">发完可用量</button><button type="button" class="shipping-row-action" data-action="add">增加方式</button></div></details>`;
    }
    function showMain() {
        el('shipping-main-table').hidden = false;
        el('shipping-weight-summary').hidden = false;
        el('shipping-selection-summary').hidden = false;
        el('shipping-stock-filter-options').hidden = false;
        el('shipping-ticket-list').hidden = false;
        root.querySelector('.shipping-list-filters').hidden = false;
    }
    function matchesStockFilter(value, filter) {
        if (filter === 'all') return true;
        const known = Number.isFinite(value) && value >= 0;
        if (filter === 'unknown') return !known;
        if (!known) return false;
        if (filter === 'zero') return value === 0;
        const [comparison, limit] = filter.split(':');
        return comparison === 'lte' ? value <= Number(limit)
            : comparison === 'lt' ? value < Number(limit)
            : comparison === 'gte' ? value >= Number(limit) : value > Number(limit);
    }
    function resetFilters(state = 'ready') {
        el('shipping-state').value = state;
        el('shipping-product-state').value = 'all';
        el('shipping-product-search').value = '';
        ['shipping-stock-days', 'shipping-transit-days', 'shipping-fba-stock', 'shipping-dispatch-stock'].forEach(id => { el(id).value = 'all'; });
    }
    function matchesState(row, state) {
        if (state === 'all') return true;
        if (state === 'advice_shipping' || state === 'advice_purchase') {
            const advice = row.restock_advice;
            const channels = advice?.[state === 'advice_shipping' ? 'shipping' : 'purchase'];
            return advice?.current === true && advice.status !== 'pending' && Number.isFinite(channels?.total) && channels.total > 0;
        }
        return state === 'ready' ? row.status === '可发货' : state === 'links' ? needsLink(row)
            : state === 'reserved' ? hasReservation(row) : row.status !== '可发货';
    }
    function render() {

        const state = el('shipping-state').value;
        const productState = el('shipping-product-state').value;
        const search = el('shipping-product-search').value.trim().toLocaleLowerCase();
        const active = Number(state !== 'ready') + Number(productState !== 'all') + Number(!!search)
            + ['shipping-stock-days', 'shipping-transit-days', 'shipping-fba-stock', 'shipping-dispatch-stock'].filter(id => el(id).value !== 'all').length;
        el('shipping-active-filters').textContent = active ? ` · ${active}项已筛选` : '';
        const visible = rows.map((row, index) => ({row, index}))
            .filter(({row}) => matchesState(row, state))
            .filter(({row}) => productState === 'all' || row.product_status === productState)
            .filter(({row}) => matchesStockFilter(row.sales_context?.stock_days, el('shipping-stock-days').value))
            .filter(({row}) => matchesStockFilter(row.sales_context?.coverage_with_transit_days, el('shipping-transit-days').value))
            .filter(({row}) => matchesStockFilter(row.sales_context?.fba_available, el('shipping-fba-stock').value))
            .filter(({row}) => matchesStockFilter(row.quantity, el('shipping-dispatch-stock').value))
            .filter(({row}) => !search || `${row.sku} ${row.product_name}`.toLocaleLowerCase().includes(search))
            .sort((a, b) => Number(lowStockDays(b.row)) - Number(lowStockDays(a.row))
                || Number(b.row.signed_available > 0) - Number(a.row.signed_available > 0));
        el('shipping-visible-count').textContent = rows.length ? `显示 ${visible.length} / ${rows.length} 条 · 已选 ${rows.filter(row => row.selected).length} 条` : '';
        el('shipping-table-body').innerHTML = visible.map(({row, index}) => `<tr data-index="${index}" data-sku="${escape(row.sku)}">
            <td><input aria-label="选择 ${escape(row.sku)}" type="checkbox" ${canEditPlan(row) ? (row.selected ? 'checked' : '') : 'disabled'}></td>
            <td>${productImage(row)}</td>
            <td>${escape(row.shop)}<br>${escape(row.warehouse)}</td>
            <td><strong>${escape(row.sku)}</strong> ${productStatusBadge(row)}<div class="shipping-product-name" title="${escape(row.product_name)}">${escape(row.product_name)}</div><div title="${escape(`开发：${row.developer || '待核对'}；运营：${row.operator || '待核对'}`)}">运营：${escape(row.operator || '待核对')}</div></td>
            <td><div>毛重 ${escape(row.unit_weight_g ?? '待核对')} g</div><span data-qc-sku="${escape(row.sku)}" title="${escape(qcCache.get(row.sku)?.source || '正在核对领星产品管理')}">${escape(qcCache.get(row.sku)?.status || '查询中…')}</span> · <span data-cargo-sku="${escape(row.sku)}" title="按目标店铺体积系数自动核算">核算中…</span></td>
            <td>${escape(row.msku)}<br>${escape(row.fnsku)}<br>${escape(row.asin)}</td>
            <td><div class="shipping-availability"><div class="shipping-available-limit" title="数量上限，不是补货建议；本次件数由运营决定"><span>新计划可发</span><strong>${escape(row.quantity ?? '待核实')}</strong></div>${row.available !== 0 ? `<div><span>仓库可用</span><strong>${escape(row.available ?? '待核实')}</strong></div>` : ''}${row.signed_available !== 0 ? `<div title="物流已核实签收且采购行入库数为0"><span>签收未入库</span><strong>${escape(row.signed_available ?? '待核实')}</strong></div>` : ''}${row.is_combo && Object.hasOwn(row, 'assembly_available') ? `<div title="${escape(row.assembly_note || '子件可配套估算，待仓库组装，装箱前核实')}"><span>${row.assembly_available === null ? '组装供给待核' : '子件齐套待组装'}</span><strong>${escape(row.assembly_available ?? '待核')} ${row.assembly_available === null ? '' : '套'}</strong></div>` : ''}</div>${row.signed_pending_verification_quantity === null || row.signed_pending_verification_quantity > 0 ? `<span class="shipping-group-hint" title="${escape(`未核实签收，不计入可发；采购单：${(row.signed_pending_verification_orders || []).join('、') || '待核对'}；完整库存与占用见采购与计划追溯`)}">${row.is_combo ? '子件签收待核' : '签收待核'} ${escape(row.signed_pending_verification_quantity ?? '数量待核')} ${row.signed_pending_verification_quantity === null ? '' : '件'}</span>` : ''}</td>
            <td>${salesContext(row)}</td>
            <td class="shipping-profit-cell" data-profit-sku="${escape(row.sku)}">${profitContext(row)}</td>
            <td class="shipping-edit-cell">${quantityFields(row)}</td>
            <td class="shipping-edit-cell"><input data-field="group" aria-label="${escape(row.sku)} 合并品名" type="text" maxlength="120" value="${escape(row.product_group)}" ${row.auto_grouped ? 'title="已按确认品类或颜色、件装建议合并，可修改"' : ''} ${canEditPlan(row) ? '' : 'disabled'}></td>
            <td class="shipping-edit-cell">${channelFields(row)}</td>
            <td>${escape(row.status)}${traceReports.has(`${scope()}|${row.sku}`) ? `<div class="shipping-trace-mark" title="${escape(traceReports.get(`${scope()}|${row.sku}`).text)}">${escape(traceReports.get(`${scope()}|${row.sku}`).rowText)}</div>` : ''}${row.issue_detail || row.listing_issue || row.cross_shop_issue ? `<div>${escape(row.issue_detail || row.listing_issue || row.cross_shop_issue)}</div>` : ''}${needsLink(row) ? '<div>补齐本店MSKU/FNSKU/ASIN后重新查询。</div>' : ''}${historyEvidence(row)}${rowOperations(row)}</td></tr>`).join('');
        for (const tr of el('shipping-table-body').querySelectorAll('tr[data-index]')) paintAllocationTotal(rows[Number(tr.dataset.index)], tr);
        paintTraceReports();
        resetManualPreview();
        for (const sku of new Set(visible.map(({row}) => row.sku))) {
            if (qcCache.has(sku)) paintQc(sku);
        }
        observeQc();
        observeProfit();
        refreshValidation();
    }
    window.refreshNewProductShipping = async (options = {}) => {
        verifiedSummary = null; manualPreviewActive = false; manualPreviewKey = null;
        saveDraft();
        const priorDraftKey = loadedDraftKey;
        const priorScope = loadedScope;
        const priorPendingSelection = pendingDraftSelection;
        const priorPermission = permissionFingerprint;
        pendingDraftSelection = []; paintResumeSelection();
        sessionNotice = '';
        let source = options.source || (options.restoreStore ? 'available' : options.manual ? 'new' : loadedSource);
        const restoreStoreMode = options.restoreStore || (!options.source && !options.manual);
        let requestedPaste = '', pasted = {skus:[], items:[]};
        if (options.manual !== false && !restoreStoreMode && source !== 'signed' && (options.manual || loadedSkus.length)) {
            requestedPaste = el('shipping-skus').value;
            try { pasted = parsePaste(requestedPaste); } catch (error) { message(error.message); return; }
        }
        let requestedSkus = pasted.skus;
        if (source === 'available' && !requestedSkus.length) el('shipping-state').value = 'ready';
        showMain();
        const seq = ++requestSeq;
        loadedScope = null;
        el('shipping-replenish').hidden = false;
        invalidateTraceScope();
        rows = [];
        qcObserver?.disconnect();
        qcCache.clear();
        qcPending.clear();
        qcQueue.length = 0;
        render();
        el('shipping-ticket-list').replaceChildren();
        const headerOperator = window.getShippingOperator?.() || '';
        const selected = options.preserveOperator ? operator() : headerOperator;
        const shop = el('shipping-shop').value;
        setBusy(true);
        message(source === 'available' ? '正在核对当前库存、已核签收未入库及待处理计划…' : source === 'signed' ? '正在核对采购签收、已入库与未入库数量及店铺链接…' : '正在核对新品采购、到货库存、链接与已有计划…');
        try {
            const filters = await (await readResponse(await fetch('/api/new-product-shipping/filters'))).json();
            if (seq !== requestSeq) return;
            checkPermissions(filters);
            channelPrices = filters.channel_prices || [];
            channelPricesUnavailable = !!filters.channel_prices_unavailable;
            // Keep an explicitly selected operator even if it has no registered products.
            const names = [...new Set([...filters.operators, ...(selected ? [selected] : [])])];
            el('shipping-operator').innerHTML = '<option value="">全部运营</option>' + names.map(name => `<option value="${escape(name)}">${escape(name)}</option>`).join('');
            el('shipping-operator').value = selected;
            operatorSearch.sync();
            knownShops = filters.shops;
            updateShopChoices(selected, shop);
            if (priorDraftKey && priorDraftKey !== draftKey(selected, el('shipping-shop').value)) el('shipping-channel').value = '';
            paintDraftShops();
            shopSearch.sync();
            paintChannelPrices();

            const saved = drafts.get(draftKey(selected, el('shipping-shop').value));
            if (restoreStoreMode && saved) {
                [source, requestedSkus] = JSON.parse(saved.mode);
                requestedPaste = saved.rawPaste ?? requestedSkus.join('\n');
                el('shipping-skus').value = requestedPaste;
                pasted = parsePaste(requestedPaste);
            } else if (restoreStoreMode && priorDraftKey !== draftKey(selected, el('shipping-shop').value)) {
                source = 'available'; requestedSkus = [];
            }
            if (options.manual && !requestedSkus.length) throw new Error('请粘贴要凑货的SKU');
            if (requestedSkus.length > 500) throw new Error('单次最多输入500个SKU，请分批核对');
            if (requestedSkus.length && !el('shipping-shop').value) throw new Error('请先选择本次凑货的目标店铺');
            if (source === 'signed' && !el('shipping-shop').value) throw new Error('请先选择目标店铺，再查看签收到货采购');
            if (source === 'available' && !el('shipping-shop').value) throw new Error('请先选择本次发货的目标店铺，再点“查询可发产品”；一个运营负责多店时，每店分别核对。');
            const selectedShop = el('shipping-shop').value;
            const query = new URLSearchParams({operator:selected, shop_sid:selectedShop, source});
            const response = await readResponse(await (requestedSkus.length ? fetch('/api/new-product-shipping/lookup', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({operator:selected, shop_sid:selectedShop, skus:requestedSkus})
            }) : fetch(`/api/new-product-shipping/candidates?${query}`)));
            const data = await response.json();
            await preloadProductImages((data.items || []).map(row => row.image_url), AUTH.fetch.bind(AUTH));
            if (seq !== requestSeq || selected !== operator() || selectedShop !== el('shipping-shop').value || headerOperator !== (window.getShippingOperator?.() || '')) return;
            rows = data.items.map(row => ({...row, default_product_group:row.product_group}));
            loadedSkus = requestedSkus;
            loadedPaste = requestedSkus.length ? requestedPaste : '';
            loadedSource = source;
            loadedScope = scope();
            restoreDraft(source, requestedSkus, !options.resetSelection && priorScope !== null && priorScope === loadedScope);
            if (!options.resetSelection && priorScope === loadedScope && priorPermission === permissionFingerprint && priorPendingSelection.length) {
                const keys = new Set(priorPendingSelection);
                pendingDraftSelection = rows.filter(row => keys.has(row.key) && canEditPlan(row)).map(row => row.key);
            }
            applyPastedItems(pasted.items, options.applyPaste === true);
            if (options.applyPaste) pendingDraftSelection = [];
            paintResumeSelection();
            el('shipping-session-notice').textContent = sessionNotice;
            el('shipping-session-notice').hidden = !sessionNotice;
            render();
            saveDraft();
            const signedCount = rows.filter(row => row.signed_available > 0).length;
            const assemblyCount = rows.filter(row => (row.assembly_available || 0) > 0).length;
            const verificationCount = rows.filter(row => row.signed_pending_verification_quantity === null || row.signed_pending_verification_quantity > 0).length;
            el('shipping-message').title = `查询时间 ${data.queried_at}`;
            message(`${requestedSkus.length ? `手动凑货 ${requestedSkus.length} 个SKU · ` : source === 'available' ? '库存与签收未入库 · ' : source === 'signed' ? '采购到货记录 · ' : '新品采购备注 · '}${selected || '全部运营（权限范围内）'} · ${optionShopName(el('shipping-shop').selectedOptions[0])} · ${rows.length} 条 · 可新发 ${rows.filter(r => r.status === '可发货').length} 条 · 已核签收 ${signedCount} 条${assemblyCount ? ` · 齐套待组装 ${assemblyCount} 条` : ''} · 签收待核 ${verificationCount} 条${rows.length ? '' : source === 'new' ? '；未查到新品采购备注，可用“查询可发产品”查新老品库存' : '；当前范围没有可核实的库存或到货来源，可手动输入SKU或核查采购物流签收'}`);
        } catch (error) {
            if (seq === requestSeq) message(error.message);
        } finally {
            if (seq === requestSeq) setBusy(false);
        }
    };
    let validationActive = false;
    function formIssues(previewOnly = false) {
        const issues = [], channel = el('shipping-channel').value.trim();
        const add = (text, selector) => issues.push({text, selector});
        if (!el('shipping-attribute').value.trim()) add('请填写产品属性，例如不带电或带电', '#shipping-attribute');
        rows.forEach((row, index) => {
            if (!row.selected) return;
            const prefix = `#shipping-table-body tr[data-index="${index}"]`;
            allocations(row).forEach((item, allocation) => {
                if (!transportModes.includes(item.channel ?? channel)) {
                    add(`${row.sku}：请选择空派、海派或卡航，或设置批量发货方式`, `${prefix} [data-field="channel"][data-allocation="${allocation}"]${item.channel === undefined ? ", #shipping-channel" : ""}`);
                }
                if (!String(item.quantity).trim() || !Number.isInteger(Number(item.quantity)) || Number(item.quantity) <= 0) {
                    add(`${row.sku}：请填写每项分配的正整数本次件数；未填件数不能预览或下载`, `${prefix} input[type="number"][data-allocation="${allocation}"]`);
                }
            });
            if (!previewOnly && rowTotal(row) > row.quantity) add(`${row.sku}：各渠道分配合计超过可发上限 ${row.quantity}`, `${prefix} input[type="number"]`);
            if (!row.product_group.trim()) add(`${row.sku}：请填写合并品名`, `${prefix} [data-field="group"]`);
        });
        return issues;
    }
    function paintValidation(issues) {
        root.querySelector('.shipping-validation-head strong').textContent = '暂时无法预览或下载，请补全以下信息';
        root.querySelectorAll('.shipping-field-error').forEach(field => {
            field.classList.remove('shipping-field-error');
            field.setAttribute('aria-invalid', String(field.classList.contains('shipping-allocation-invalid')));
            field.removeAttribute('aria-describedby');
        });
        issues.forEach(issue => root.querySelectorAll(issue.selector).forEach(field => {
            field.classList.add('shipping-field-error');
            field.setAttribute('aria-invalid', 'true');
            field.setAttribute('aria-describedby', 'shipping-validation-list');
        }));
        el('shipping-validation').hidden = !issues.length;
        const grouped = new Map();
        issues.forEach(issue => {
            const separator = issue.text.indexOf('：');
            const text = separator < 0 ? issue.text : issue.text.slice(separator + 1);
            if (!grouped.has(text)) grouped.set(text, []);
            if (separator >= 0) grouped.get(text).push(issue.text.slice(0, separator));
        });
        el('shipping-validation-list').innerHTML = [...grouped].map(([text, skus]) =>
            `<li>${escape(text)}${skus.length ? `（${skus.length}项：${escape([...new Set(skus)].slice(0, 3).join('、'))}${skus.length > 3 ? '等' : ''}）` : ''}</li>`).join('');
        el('shipping-validation-locate').hidden = !issues.some(issue => issue.selector);
        el('shipping-manual-preview').hidden = !rows.some(row => row.selected && !needsLink(row) && (row.status !== '可发货' || rowTotal(row) > row.quantity));
    }
    function refreshValidation() {
        if (!validationActive) return;
        const issues = formIssues();
        paintValidation(issues);
        if (!issues.length) { validationActive = false; message('填写已补全，可以重新预览分票。'); }
    }
    function showValidation(text, title) {
        const issues = loadedScope !== null && loadedScope === scope() && rows.some(row => row.selected) ? formIssues(confirmedManualPreview()) : [];
        validationActive = issues.length > 0;
        paintValidation(issues.length ? issues : [{text, selector:null}]);
        if (title && !issues.length) root.querySelector('.shipping-validation-head strong').textContent = title;
        message(issues.length ? issues.map(issue => issue.text).join('；') : text);
        el('shipping-validation').scrollIntoView({block:'center'});
        el('shipping-validation').focus({preventScroll:true});
    }
    el('shipping-validation-locate').addEventListener('click', () => {
        const issue = formIssues()[0];
        if (!issue) return;
        if (!root.querySelector(issue.selector)) {
            resetFilters('all');
            showMain(); render();
        }
        const field = root.querySelector(issue.selector);
        field?.scrollIntoView({block:'center', inline:'center'});
        field?.focus({preventScroll:true});
    });
    // Checkbox input precedes change; keep its native state until the selection handler writes it back.
    root.addEventListener('input', event => { if (event.target.id !== 'shipping-select-all') refreshValidation(); });
    root.addEventListener('change', refreshValidation);
    el('shipping-manual-preview').addEventListener('click', () => submit('preview', true));
    function payload(previewOnly = false) {
        if (loadedScope === null || loadedScope !== scope()) throw new Error('运营或店铺范围已变化，请重新读取产品');
        const channel = el('shipping-channel').value.trim(), plan_date = el('shipping-date').value;
        const selectedRows = rows.filter(row => row.selected);
        if (!selectedRows.length) throw new Error('请选择本次发货产品');
        const issues = formIssues(previewOnly);
        if (issues.length) throw new Error(issues.map(issue => issue.text).join('；'));
        if (!previewOnly && selectedRows.some(row => row.status !== '可发货')) throw new Error('所选产品状态已变化，请重新核对');
        if (selectedRows.some(row => !validQuantities(row))) throw new Error('请填写每项分配的正整数本次件数；未填件数不能预览或下载');
        if (!previewOnly && selectedRows.some(row => rowTotal(row) > row.quantity)) throw new Error('同SKU各渠道分配合计超过最新可发上限，请核对本次件数');
        const selections = selectedRows.flatMap(row => allocations(row).map(item => ({
            key: row.key, sku: row.sku, quantity: Number(item.quantity),
            product_group: row.product_group.trim(), channel: (item.channel ?? channel).trim()
        })));
        if (!selections.length) throw new Error('请选择本次发货产品');
        if (selections.some(s => !Number.isInteger(s.quantity) || s.quantity <= 0 || !s.product_group)) throw new Error('请填写正整数数量和合并品名');
        if (selections.some(s => !s.channel)) throw new Error('请为所选SKU选择发货方式，或先设置批量发货方式');
        if (selections.length > 500) throw new Error('单次最多500项渠道分配，请分批准备');
        for (const row of selectedRows) {
            const channels = allocations(row).map(item => (item.channel ?? channel).trim());
            if (new Set(channels).size !== channels.length) throw new Error(`${row.sku} 同一发货方式重复分配，请合并件数或改为不同发货方式`);
        }
        if (!plan_date) throw new Error('请填写计划日期');
        return {...(previewOnly ? {preview_only:true} : {}), operator:operator(), shop_sid:el('shipping-shop').value, source:loadedSource, skus:loadedSkus, channel, plan_date, product_attribute:el('shipping-attribute').value.trim(), selections};
    }
    el('shipping-export-check').addEventListener('click', async () => {
        if (busy) return;
        if (loadedScope === null || loadedScope !== scope()) {
            message('运营或店铺范围已变化，请重新读取产品');
            return;
        }
        const seq = requestSeq;
        setBusy(true);
        message('正在核对本批全部产品并生成核对表…');
        try {
            const response = await readResponse(await fetch('/api/new-product-shipping/export-check', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body:JSON.stringify({operator:operator(),shop_sid:el('shipping-shop').value,source:loadedSource,skus:loadedSkus})
            }));
            const blob = await response.blob();
            if (seq !== requestSeq || loadedScope !== scope()) return;
            const encodedName = response.headers.get('Content-Disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
            let filename = '发货库存核对.xlsx';
            if (encodedName) { try { filename = decodeURIComponent(encodedName); } catch (_) { /* Keep fallback name. */ } }
            const url = URL.createObjectURL(blob), link = document.createElement('a');
            link.href = url; link.download = filename;
            link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
            message('已下载本批全部产品的核对表，含待核项及已有计划。');
        } catch (error) {
            if (seq === requestSeq) message(error.message);
        } finally {
            if (seq === requestSeq) setBusy(false);
        }
    });
    const formatKg = value => Number.isFinite(value) ? `${value.toFixed(3)} kg` : '待核对';
    function renderTickets(tickets) {
        const names = [...new Set(tickets.flatMap(ticket => ticket.groups))];
        const blockedCount = tickets.filter(ticket => ticket.dispatch_ready === false).length;
        const suggestions = `<div class="shipping-name-suggestions"><strong>最终合并品名：${names.length} 个（整批去重，可在下表修改）</strong><p>${names.map(escape).join('、')}</p></div>`;
        const splitReason = `<p class="shipping-note">按运营、店铺、出货仓和发货方式（空派、海派、卡航）分票，重货与抛货允许同票；具体线路由物流专员安排，实际打包由仓库处理。${tickets.some(t => /-UK$/i.test(t.shop)) ? 'UK每票最多12个品名，均衡凑票；不足10个也可成票。' : ''}</p>`;
        const assemblyCount = tickets.flatMap(ticket => ticket.items).reduce((total, item) => total + (item.requires_assembly ? item.assembly_quantity || 0 : 0), 0);
        el('shipping-ticket-list').innerHTML = (manualPreviewActive ? `<p class="shipping-ticket-warning"><strong>库存待核草稿 · 库存未满足</strong> · 按手填件数生成，${tickets.every(ticket => ticket.dispatch_ready !== false) ? '可下载草稿' : '需先达到起送条件再下载'}，不占用库存；执行前核对实物和已有计划。</p>` : '')
            + (assemblyCount ? `<p class="shipping-note shipping-assembly-notice"><strong>含待组装组合品 ${assemblyCount} 套</strong> · 可下载发货草稿；先按加工计划配比组装，装箱前由仓库核实实物、件数和包装规格。不占用库存。</p>` : '')
            + `<details class="shipping-preview-details" open><summary>分票预览 · ${tickets.length} 票 · 最终合并品名 ${names.length} 个${blockedCount ? ` · ${blockedCount} 票待凑货，不能下载` : ''}</summary><div class="shipping-preview-content">`
            + suggestions + splitReason + tickets.map(t => `<div class="shipping-ticket">
            <strong>${escape(t.ticket)} · ${escape(t.operator || '')} · ${escape(t.shop)} · ${escape(t.warehouse)} · ${escape(t.channel)} · ${escape(t.cargo_type)}（整票估算）</strong>
            <p class="shipping-ticket-metrics">${t.group_count} 个品名 · ${t.sku_count} 个SKU · ${t.quantity} 件 · 总重量 ${formatKg(t.weight_kg)} · 体积重 ${formatKg(t.volume_weight_kg)} · 计费重估算 ${formatKg(t.estimated_chargeable_weight_kg)}${t.group_count > 10 ? ' · 允许放宽至11–12个品名' : ''}</p>
            ${t.minimum_weight_kg ? `<p class="${t.dispatch_ready ? 'shipping-ticket-ready' : 'shipping-ticket-warning'}">${t.dispatch_ready ? '已达澳洲起送条件 · 实重估算≥10kg，最多8个品名' : `待凑货 · 不能下载：${escape(t.dispatch_note)}`}</p>` : ''}
            <p>${t.groups.map(escape).join('、')}</p></div>`).join('') + '</div></details>';
    }
    function resetManualPreview() {
        if (manualPreviewActive && !confirmedManualPreview()) {
            manualPreviewActive = false;
            manualPreviewKey = null;
            el('shipping-ticket-list').replaceChildren();
        }
        updateWeightSummary();
        setBusy(busy);
    }
    root.addEventListener('input', event => { if (event.target.id !== 'shipping-select-all') resetManualPreview(); });
    root.addEventListener('change', resetManualPreview);
    async function submit(action, previewOnly = false) {
        if (busy) return;
        let request;
        try { request = payload(action === 'preview' ? previewOnly : confirmedManualPreview()); } catch (error) { showValidation(error.message); return; }
        paintValidation([]); validationActive = false;
        if (action === 'export' && previewStillBlocked()) { showValidation(blockedPreview.message); return; }
        const seq = requestSeq;
        const signature = JSON.stringify(request);
        if (action === 'preview' || creationAttempt?.signature !== signature) {
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
            const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('');
            creationAttempt = {signature, key: `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`};
        }
        const recordWarning = el('shipping-record-warning');
        if (recordWarning) { recordWarning.textContent = ''; recordWarning.hidden = true; }
        const showRecordWarning = text => {
            if (recordWarning && text) { recordWarning.textContent = text; recordWarning.hidden = false; }
        };
        setBusy(true);
        message('正在重新核对库存和有效计划…');
        try {
            const rawResponse = await fetch(`/api/new-product-shipping/${action}`, {
                method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...request, record_key:creationAttempt.key})
            });
            if (seq === requestSeq && rawResponse.headers.get('X-Shipping-Record-Warning')) showRecordWarning('本次制作记录未能保存，请保留下载文件并稍后重试。');
            const response = await readResponse(rawResponse);
            if (seq !== requestSeq || loadedScope !== scope()) return;
            if (action === 'preview') {
                const data = await response.json();
                if (seq !== requestSeq) return;
                showRecordWarning(data.record_warning);
                manualPreviewActive = data.preview_only === true;
                manualPreviewKey = manualPreviewActive ? JSON.stringify(request) : null;
                const verifiedItems = new Map(data.tickets.flatMap(ticket => ticket.items).map(item => [item.key, item]));
                rows.forEach(row => {
                    const item = verifiedItems.get(row.key);
                    if (item && Object.hasOwn(item, 'unit_weight_g')) row.unit_weight_g = item.unit_weight_g;
                    allocations(row).forEach(allocation => {
                        allocation.resolved_channel = data.tickets.flatMap(ticket => ticket.items).find(item =>
                            item.key === row.key && item.transport_mode === (allocation.channel ?? el('shipping-channel').value))?.channel;
                    });
                });
                render();
                renderTickets(data.tickets);
                el('shipping-replenish').hidden = false;
                const blocked = data.tickets.filter(ticket => ticket.dispatch_ready === false);
                blockedPreview = blocked.length ? {key:JSON.stringify(request), message:`本批${blocked.length}票未达澳洲起送条件，暂不能下载。请查看下方每票重量差额，凑货或调整本次件数后重新预览。`} : null;
                updateWeightSummary(data.summary);
                if (blockedPreview) showValidation(blockedPreview.message, '分票未达起送条件，暂不能下载');
                else if (manualPreviewActive) message('已按手填件数生成预览；可下载库存待核发货计划草稿，执行前核对库存。');
                else message(`已生成 ${data.tickets.length} 票草稿；下载时重新核对库存。`);
            } else {
                const encodedName = response.headers.get('Content-Disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
                let filename = `新品到货发货计划-${request.plan_date}${request.preview_only ? '-库存待核草稿' : ''}.xlsx`;
                if (encodedName) {
                    try { filename = decodeURIComponent(encodedName); } catch (_) { /* Keep fallback name. */ }
                }
                const blob = await response.blob();
                if (seq !== requestSeq) return;
                const url = URL.createObjectURL(blob), link = document.createElement('a');
                link.href = url; link.download = filename;
                link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
                creationAttempt = null;
                message(request.preview_only ? '已下载库存待核发货计划草稿，按手填数量生成；执行前核对库存，下载不占用库存。' : '已下载发货计划草稿；下载不占用库存，请按现有流程正式提计划。');
            }
        } catch (error) {
            if (seq === requestSeq) showValidation(error.message);
        } finally {
            if (seq === requestSeq) setBusy(false);
        }
    }
    function makeSearchable(selectId, inputId, listId) {
        const select = el(selectId), input = el(inputId), list = el(listId);
        const toggle = input.parentElement.querySelector('.shipping-combobox-toggle');
        let active = 0, showingAll = false;
        const label = option => option?.dataset.shopName || option?.textContent || '';
        const options = () => [...select.options].filter(option => showingAll ||
            (option.dataset.search || `${option.textContent} ${option.value}`).toLocaleLowerCase().includes(input.value.trim().toLocaleLowerCase()));
        const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); };
        const paint = () => {
            const found = options();
            active = Math.min(active, Math.max(0, found.length - 1));
            list.innerHTML = found.length ? found.map((option, index) =>
                `<button id="${listId}-option-${index}" type="button" class="shipping-search-option" role="option" data-value="${escape(option.value)}" aria-selected="${index === active}">${escape(option.textContent)}</button>`
            ).join('') : '<span class="shipping-search-empty">没有匹配项，请换个关键词</span>';
            list.hidden = false;
            input.setAttribute('aria-expanded', 'true');
            if (found.length) input.setAttribute('aria-activedescendant', `${listId}-option-${active}`);
            else input.removeAttribute('aria-activedescendant');
        };
        const choose = value => {
            select.value = value;
            input.value = label(select.selectedOptions[0]);
            close();
            select.dispatchEvent(new Event('change', {bubbles:true}));
        };
        input.addEventListener('focus', () => { active = 0; showingAll = true; input.select(); paint(); });
        input.addEventListener('click', () => {
            if (list.hidden) { active = 0; showingAll = !!select.value; paint(); }
        });
        input.addEventListener('input', () => {
            saveDraft();
            showingAll = false;
            select.value = '';
            ++requestSeq;
            loadedScope = null;
            invalidateTraceScope();
            rows = [];
            qcObserver?.disconnect();
            render();
            el('shipping-ticket-list').replaceChildren();
            setBusy(false);
            message('筛选条件正在输入，请从搜索结果中选择，再重新读取产品。');
            active = 0;
            paint();
        });
        input.addEventListener('keydown', event => {
            if (event.key === 'Escape') { event.preventDefault(); close(); input.value = label(select.selectedOptions[0]); return; }
            if (!['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key)) return;
            event.preventDefault();
            if (list.hidden) { showingAll = true; paint(); }
            const found = options();
            if (!found.length) return;
            if (event.key === 'Enter') { choose(found[active].value); return; }
            active = (active + (event.key === 'ArrowDown' ? 1 : -1) + found.length) % found.length;
            paint();
            list.querySelectorAll('[role=option]')[active]?.scrollIntoView({block:'nearest'});
        });
        list.addEventListener('mousedown', event => event.preventDefault());
        list.addEventListener('click', event => {
            const button = event.target.closest('[data-value]');
            if (button) choose(button.dataset.value);
        });
        select.addEventListener('change', () => {
            input.value = label(select.selectedOptions[0]);
            close();
        });
        toggle.addEventListener('mousedown', event => event.preventDefault());
        toggle.addEventListener('click', () => {
            if (!list.hidden) { close(); return; }
            input.focus(); active = 0; showingAll = true; paint();
        });
        document.addEventListener('click', event => {
            if (!input.parentElement.contains(event.target)) close();
        });
        return {sync: () => { input.value = label(select.selectedOptions[0]); close(); }};
    }
    const operatorSearch = makeSearchable('shipping-operator', 'shipping-operator-search', 'shipping-operator-options');
    const shopSearch = makeSearchable('shipping-shop', 'shipping-shop-search', 'shipping-shop-options');
    el('shipping-usage-open').addEventListener('click', () => el('shipping-usage-dialog').showModal());
    el('shipping-usage-close').addEventListener('click', () => el('shipping-usage-dialog').close());
    el('shipping-help-open').addEventListener('click', () => el('shipping-help-dialog').showModal());
    el('shipping-help-close').addEventListener('click', () => el('shipping-help-dialog').close());
    ['shipping-usage-dialog', 'shipping-help-dialog'].forEach(id => {
        const dialog = el(id);
        dialog.addEventListener('click', event => {
            if (event.target !== dialog) return;
            const bounds = dialog.getBoundingClientRect();
            if (event.clientX < bounds.left || event.clientX > bounds.right ||
                event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
        });
    });
    const traceInputs = () => [...el('shipping-trace-orders').querySelectorAll('input[type=checkbox]:not(:disabled)')];
    const traceSelection = () => [...new Set(traceInputs().filter(input => input.checked).map(input => input.value))];
    const traceScopeCurrent = () => traceScopeSnapshot === scope() && (!traceRequiresLoadedScope || loadedScope === traceScopeSnapshot);
    function paintTraceSelection() {
        const available = new Set(traceInputs().map(input => input.value)).size;
        const selected = traceSelection().length;
        const locked = traceLoading || tracePreviewing || traceRunning || !traceScopeCurrent();
        el('shipping-trace-count').textContent = `${traceSkus.length ? `本批${traceSkus.length}个SKU` : '全店'} · 已选${selected}单 · 可选${available}单 · 自动分批，每批最多${TRACE_BATCH_SIZE}单`;
        el('shipping-trace-select-all').disabled = locked || !available;
        el('shipping-trace-clear').disabled = locked || !selected;
        el('shipping-trace-scope').disabled = locked;
        el('shipping-trace-preview').disabled = locked || !available;
        if (!traceScopeCurrent()) el('shipping-trace-run').disabled = true;
        el('shipping-trace-orders').inert = locked;
    }
    function invalidateTraceScope() {
        if (!el('shipping-trace-dialog').open || traceRunning || traceScopeCurrent()) return;
        ++traceVersion;
        traceAction = null; traceActions = [];
        traceLoading = false;
        tracePreviewing = false;
        el('shipping-trace-review').textContent = '范围已变化，请关闭弹窗后重新核查。';
        el('shipping-trace-run').disabled = true;
        paintTraceSelection();
    }
    function invalidateTraceSelection() {
        ++traceVersion;
        traceAction = null; traceActions = [];
        el('shipping-trace-run').disabled = true;
        const count = traceSelection().length;
        el('shipping-trace-review').textContent = count ? `已选${count}单，请预览后确认查询。` : '请勾选有运单的采购单。';
        paintTraceSelection();
    }
    function selectTraceBatch() {
        const inputs = traceInputs();
        const available = [...new Set(inputs.map(input => input.value))];
        const selected = new Set(available);
        for (const input of inputs) input.checked = selected.has(input.value);
        invalidateTraceSelection();
        inputs.find(input => selected.has(input.value))?.scrollIntoView({block:'nearest'});
    }
    el('shipping-trace-select-all').addEventListener('click', () => {
        if (!traceLoading && !tracePreviewing && !traceRunning) selectTraceBatch();
    });
    el('shipping-trace-clear').addEventListener('click', () => {
        if (traceLoading || tracePreviewing || traceRunning) return;
        for (const input of traceInputs()) input.checked = false;
        invalidateTraceSelection();
    });
    function traceQuantities() {
        const values = new Map(), seen = new Set();
        for (const row of rows) {
            const key = `${row.sku}|${row.wid || row.warehouse}`;
            if (seen.has(key)) continue;
            seen.add(key);
            const value = values.get(row.sku) || {available:0, signed:0, assembly:0, combo:row.is_combo, remaining:row.remaining,
                reserved:row.pending_reserved,
                planNumbers:[...new Set((row.shipping_plans || []).filter(plan => plan.counted_quantity > 0)
                    .map(plan => plan.serial_number).filter(Boolean))]};
            value.available = value.available === null || row.max_quantity == null ? null : value.available + row.max_quantity;
            value.signed += row.signed_available || 0;
            value.assembly = value.assembly === null || row.assembly_available === null ? null : value.assembly + (row.assembly_available || 0);
            values.set(row.sku, value);
        }
        for (const value of values.values()) if (value.available !== null && value.remaining != null) value.available = Math.min(value.available, value.remaining);
        return values;
    }
    function paintTraceReports() {
        const reports = [...traceReports].filter(([key, report]) => key.startsWith(`${scope()}|`) && !report.unchanged);
        el('shipping-trace-feedback').hidden = !reports.length;
        el('shipping-trace-feedback-body').innerHTML = reports.map(([, report]) => `<div title="${escape(`本次核查采购单：${report.order_sns.join('、')}`)}">${escape(report.sku)} · ${escape(report.text)}<br>采购单：${escape(report.order_sns.join('、'))}</div>`).join('');
    }
    async function refreshTraceResults(action) {
        if (!traceScopeCurrent()) return;
        const snapshot = traceScopeSnapshot;
        const checked = [];
        for (const order of traceOrders.filter(order => (action.payload.order_sns || traceSelection()).includes(order.order_sn))) {
            const indices = action.payload.tracks.map((track, index) => order.logistics.some(log =>
                String(log.tracking).trim().toUpperCase() === String(track.tracking).trim().toUpperCase()
                && String(log.company || '') === String(track.company || '')) ? index : -1).filter(index => index >= 0);
            const outcomes = indices.map(index => action.result?.[String(index)]);
            if (!outcomes.some(Boolean)) continue;
            const complete = outcomes.length === order.logistics.length && outcomes.every(outcome => outcome && !['error','failed','skipped'].includes(outcome.status));
            const success = outcomes.some(outcome => outcome && !['error','failed','skipped'].includes(outcome.status));
            const signed = complete && outcomes.every(outcome => outcome.status === 'signed');
            checked.push(...(order.products || []).map(product => ({sku:product.sku, complete, success, signed, order_sn:order.order_sn})));
        }
        if (traceReloadSkus.length) {
            el('shipping-skus').value = loadedPaste || traceReloadSkus.join('\n');
            el('shipping-state').value = 'all';
            await window.refreshNewProductShipping({manual:true,source:'new',preserveOperator:true});
        } else {
            await window.refreshNewProductShipping({manual:false,source:traceReloadSource === 'available' ? 'available' : 'signed',preserveOperator:true});
        }
        if (scope() !== snapshot || loadedScope !== snapshot || tracePermission !== permissionFingerprint) return;
        const after = traceQuantities();
        for (const sku of new Set(checked.map(item => item.sku))) {
            const before = traceBefore.get(sku), fresh = after.get(sku);
            const previous = traceReports.get(`${snapshot}|${sku}`)?.reports || [];
            const reports = [...new Map([...previous, ...checked.filter(item => item.sku === sku)].map(item => [item.order_sn, item])).values()];
            const order_sns = [...new Set(reports.map(item => item.order_sn))];
            const complete = !traceTruncated && reports.every(item => item.complete) && traceOrders.filter(order => !order.already_signed && order.products?.some(product => product.sku === sku)).every(order => order_sns.includes(order.order_sn));
            const signed = complete && reports.every(item => item.signed);
            const status = !reports.some(item => item.success) ? '物流查询失败'
                : complete ? signed ? '物流已核查' : '物流已核查 · 尚未确认签收' : '物流部分已查，仍待核实';
            const reservation = fresh?.reserved > 0
                ? ` · 本店待处理计划占用 ${fresh.reserved} 件${fresh.planNumbers.length ? `（计划 ${fresh.planNumbers.join('、')}）` : ''}` : '';
            const supplyChange = fresh?.combo ? `子件齐套待组装 ${before?.assembly ?? '待核'}→${fresh?.assembly ?? '待核'} 套`
                : `签收未入库 ${before?.signed ?? '待核'}→${fresh?.signed ?? '待核'}`;
            const rowText = `${status} · 已核查${order_sns.length}单 · ${supplyChange} · 新可发 ${before?.available ?? '待核'}→${fresh?.available ?? '待核'}${before?.available != null && fresh?.available != null ? `（${fresh.available - before.available >= 0 ? '+' : ''}${fresh.available - before.available}件）` : ''}`;
            const text = rowText + reservation;
            const unchanged = signed && before?.available != null && fresh?.available != null
                && before.available === fresh.available && before.signed === fresh.signed && before.assembly === fresh.assembly;
            traceReports.set(`${snapshot}|${sku}`, {sku,text,rowText,order_sns,reports,unchanged});
        }
        render();
        el('shipping-trace-feedback').open = true;
        el('shipping-replenish').hidden = false;
        paintValidation([]);
        message(el('shipping-trace-feedback').hidden ? '采购物流核查完成，数量无变化。'
            : '采购物流核查结果已更新。请核对变化后的可发量，更新本次件数后重新预览分票。');
    }
    async function openTrace(pendingSkus = null, automaticPreview = false) {
        if (traceRunning) return;
        const shop_sid = el('shipping-shop').value, selectedOperator = operator();
        if (!shop_sid) { message('请先选择目标店铺，再核查采购物流签收。'); return; }
        const dialog = el('shipping-trace-dialog');
        traceAction = null; traceActions = [];
        traceShop = shop_sid;
        traceOperator = selectedOperator;
        traceSkus = pendingSkus || (loadedScope !== null && loadedScope === scope() && loadedSkus.length ? [...loadedSkus] : []);
        traceRequiresLoadedScope = traceSkus.length > 0 && (!pendingSkus || loadedScope === scope());
        traceReloadSkus = loadedScope !== null && loadedScope === scope() ? [...loadedSkus] : [];
        traceReloadSource = loadedSource;
        traceBefore = traceQuantities();
        tracePermission = permissionFingerprint;
        traceOrders = [];
        traceScopeSnapshot = scope();
        traceLoading = true;
        tracePreviewing = false;
        const version = ++traceVersion;
        el('shipping-trace-run').disabled = true;
        el('shipping-trace-orders').textContent = '正在读取待入库采购单…';
        el('shipping-trace-review').textContent = '';
        paintTraceSelection();
        dialog.showModal();
        try {
            const collected = [];
            let offset = 0, data;
            do {
                const response = await readResponse(await fetch('/api/new-product-shipping/signed-trace/orders', {
                    method:'POST', headers:{'Content-Type':'application/json'},
                    body:JSON.stringify({operator:traceOperator,shop_sid,skus:traceSkus,offset})
                }));
                data = await response.json();
                if (version !== traceVersion || !dialog.open) return;
                if (!traceScopeCurrent()) { invalidateTraceScope(); return; }
                collected.push(...data.orders);
                offset = data.next_offset;
            } while (offset != null);
            data.orders = collected;
            traceOrders = collected;
            traceTruncated = !!data.truncated;
            el('shipping-trace-orders').innerHTML = data.orders.map(order =>
                `<label class="shipping-trace-order"><input type="checkbox" value="${escape(order.order_sn)}" ${order.logistics.length && !order.already_signed ? '' : 'disabled'}><span>采购单 ${escape(order.order_sn)}<br>${(order.products || []).map(item => escape(`${item.sku} · ${item.product_name || '品名待核对'} · 待入库 ${item.pending} 件`)).join('<br>') || 'SKU待核对'}<br>${order.already_signed ? '已核签收，复用记录 · ' : ''}${escape(order.logistics.map(log => `${log.company || '承运商待核'} ${log.tracking}`).join('；') || '无有效运单')}</span></label>`
            ).join('') || '该店铺没有待入库采购单。';
            el('shipping-trace-review').textContent = `${data.total ?? data.orders.length} 个待入库采购单 · 已核签收 ${data.orders.filter(order => order.already_signed).length} 单 · 无运单 ${data.orders.filter(order => !order.logistics.length).length} 单。确认后自动分批返回结果。`;
        } catch (error) { if (version === traceVersion) el('shipping-trace-orders').textContent = error.message; }
        finally { if (version === traceVersion) { traceLoading = false; paintTraceSelection(); } }
        if (automaticPreview && version === traceVersion && dialog.open && traceScopeCurrent()) {
            traceInputs().forEach(input => { input.checked = true; });
            paintTraceSelection();
            if (traceSelection().length) el('shipping-trace-preview').click();
        }
    }
    el('shipping-replenish').addEventListener('click', () => {
        root.querySelector('.shipping-query-more').open = false;
        const skus = [...new Set(rows.filter(row => row.selected).map(row => row.sku))];
        el('shipping-trace-scope').value = skus.length ? 'selected' : rows.some(lowStockDays) ? 'low' : 'shop';
        if (!skus.length && el('shipping-trace-scope').value === 'low') skus.push(...new Set(rows.filter(lowStockDays).map(row => row.sku)));
        void openTrace(skus, true);
    });
    el('shipping-trace-scope').addEventListener('change', () => {
        const range = el('shipping-trace-scope').value;
        const skus = range === 'shop' ? [] : [...new Set(rows.filter(row => range === 'low' ? lowStockDays(row) : row.selected).map(row => row.sku))];
        if (range !== 'shop' && !skus.length) {
            ++traceVersion;
            traceOrders = []; traceAction = null; traceActions = [];
            el('shipping-trace-orders').replaceChildren();
            el('shipping-trace-review').textContent = '当前范围没有产品，请勾选产品或更换补量范围。';
            el('shipping-trace-run').disabled = true;
            paintTraceSelection(); return;
        }
        void openTrace(skus, true);
    });
    el('shipping-trace-close').addEventListener('click', () => {
        if (!traceRunning) el('shipping-trace-dialog').close();
    });
    el('shipping-trace-dialog').addEventListener('cancel', event => {
        if (traceRunning) event.preventDefault();
    });
    el('shipping-trace-dialog').addEventListener('close', () => {
        ++traceVersion;
        traceAction = null; traceActions = [];
        tracePreviewing = false;
        traceLoading = false;
        el('shipping-trace-run').disabled = true;
        paintTraceSelection();
    });
    el('shipping-trace-orders').addEventListener('change', () => {
        if (!tracePreviewing && !traceRunning) invalidateTraceSelection();
    });
    el('shipping-trace-preview').addEventListener('click', async () => {
        if (traceLoading || tracePreviewing || traceRunning) return;
        if (!traceScopeCurrent()) { invalidateTraceScope(); return; }
        const order_sns = traceSelection();
        if (!order_sns.length) {
            invalidateTraceSelection(); return;
        }
        const version = ++traceVersion;
        traceAction = null; traceActions = [];
        tracePreviewing = true;
        el('shipping-trace-run').disabled = true;
        paintTraceSelection();
        el('shipping-trace-review').textContent = '正在预览去重运单及查询次数…';
        try {
            const actions = [];
            for (let start = 0; start < order_sns.length; start += 200) {
                const response = await readResponse(await fetch('/api/new-product-shipping/signed-trace/batches/preview', {
                    method:'POST', headers:{'Content-Type':'application/json'},
                    body:JSON.stringify({operator:traceOperator,shop_sid:traceShop,skus:traceSkus,order_sns:order_sns.slice(start,start+200)})
                }));
                const data = await response.json();
                if (version !== traceVersion || !el('shipping-trace-dialog').open || !traceScopeCurrent()) return;
                actions.push(...(data.actions || [data]));
            }
            traceActions = actions;
            traceAction = actions[0];
            const count = actions.reduce((sum, action) => sum + (action.payload.query_count || 0), 0);
            const tracks = actions.reduce((sum, action) => sum + action.payload.tracks.length, 0);
            el('shipping-trace-review').textContent = `${order_sns.length} 单 · 自动分 ${actions.length} 批 · ${tracks} 个运单；预计外部付费请求最多 ${count} 次。确认后逐批查询并更新可发量。`;
            el('shipping-trace-run').textContent = count ? `确认一键查询（最多 ${count} 次付费请求）` : '确认一键复用已有记录';
            el('shipping-trace-run').disabled = !tracks || actions.some(action => action.payload.query_count > 0 && !action.payload.enabled);
        } catch (error) {
            if (version === traceVersion) el('shipping-trace-review').textContent = error.message.includes('超过20个去重运单')
                ? `已选${order_sns.length}单，但去重运单超过20个；请减少采购单后重新预览。`
                : error.message;
        }
        finally { if (version === traceVersion) { tracePreviewing = false; paintTraceSelection(); } }
    });
    el('shipping-trace-run').addEventListener('click', async () => {
        if (!traceScopeCurrent()) { invalidateTraceScope(); return; }
        if (!traceAction || traceRunning) return;
        traceRunning = true;
        paintTraceSelection();
        const button = el('shipping-trace-run');
        button.disabled = true;
        el('shipping-trace-preview').disabled = true;
        let action = traceAction;
        try {
            const batches = [...traceActions];
            let signed = 0;
            for (let batch = 0; batch < batches.length; batch++) {
                action = batches[batch];
                for (let index = 0; index < action.payload.tracks.length; index++) {
                    if (!traceScopeCurrent()) throw new Error('范围已变化，请重新核查');
                    el('shipping-trace-review').textContent = `正在核查第 ${batch+1}/${batches.length} 批 · 运单 ${index+1}/${action.payload.tracks.length}…`;
                    const response = await readResponse(await fetch(`/api/new-product-shipping/signed-trace/${encodeURIComponent(action.id)}/execute?index=${index}`, {method:'POST'}));
                    action = await response.json();
                    if (action.result?.[String(index)]?.status === 'error') throw new Error('物流查询失败，请查看已保存结果');
                }
                if (!traceScopeCurrent()) throw new Error('范围已变化，请重新核查');
                signed += Object.values(action.result || {}).filter(item => item.status === 'signed').length;
                await refreshTraceResults(action);
                if (!traceScopeCurrent()) throw new Error('范围已变化，请重新核查');
                el('shipping-trace-review').textContent = `已完成 ${batch+1}/${batches.length} 批，已更新签收未入库及可发量。`;
            }
            el('shipping-trace-review').textContent = `全部核查完成：${batches.length} 批，物流签收 ${signed} 个运单；请核对新的可发量和本次件数。`;
            traceAction = null; traceActions = [];
        } catch (error) {
            el('shipping-trace-review').textContent = `本批已停止：${error.message}。已完成的结果会保留，请勿重复发起同一运单。`;
            traceAction = null; traceActions = [];
            if (traceScopeCurrent() && Object.keys(action.result || {}).length) {
                try { await refreshTraceResults(action); } catch (_) { /* Keep the original query failure visible. */ }
            }
        } finally {
            traceRunning = false;
            paintTraceSelection();
            setBusy(busy);
        }
    });
    el('shipping-refresh').addEventListener('click', () => {
        el('shipping-state').value = 'ready';
        window.refreshNewProductShipping({manual:false,source:'available',preserveOperator:true,resetSelection:true});
    });
    el('shipping-lookup').addEventListener('click', () => {
        el('shipping-state').value = 'all';
        window.refreshNewProductShipping({manual:true,applyPaste:true,source:'new',preserveOperator:true,resetSelection:true});
    });
    el('shipping-skus').addEventListener('input', () => {
        saveDraft();
        pendingDraftSelection = []; paintResumeSelection();
        ++requestSeq;
        loadedScope = null;
        invalidateTraceScope();
        rows = [];
        render();
        el('shipping-ticket-list').replaceChildren();
        setBusy(false);
        message('SKU清单已修改，请点击批量SKU输入右侧的“查询”重新核对。');
    });
    el('shipping-operator').addEventListener('change', () => {
        updateShopChoices(operator());
        loadedSource = 'available';
        loadedSkus = [];
        if (window.selectShippingOperator) window.selectShippingOperator(operator());
        else window.refreshNewProductShipping({preserveOperator:true});
    });
    el('shipping-shop').addEventListener('change', () => window.refreshNewProductShipping({restoreStore:true,preserveOperator:true}));
    el('shipping-channel-prices-search').addEventListener('input', paintChannelPrices);
    el('shipping-tracking-open').addEventListener('click', async () => {
        const snapshot = {operator:operator(), shop_sid:el('shipping-shop').value, source:loadedSource || 'available', skus:[...loadedSkus]};
        let plan = null;
        if (loadedScope !== null && loadedScope === scope() && rows.some(row => row.selected && canEditPlan(row) && validQuantities(row))) {
            try { plan = payload(confirmedManualPreview()); } catch (_) { /* Incomplete edits do not prevent viewing saved batches. */ }
        }
        try { await window.ShippingTracking.open({scope:snapshot, plan, request:fetch, root}); }
        catch (error) { message(error.message || '发货批次暂不可用，请稍后重试。'); }
    });
    el('shipping-records-open')?.addEventListener('click', () => window.ShippingRecords?.open({request:fetch, root}));
    el('shipping-preview').addEventListener('click', () => submit('preview'));
    el('shipping-export').addEventListener('click', () => submit('export'));
    let approvalRequestKey = '', approvalInputKey = '';
    el('shipping-approval-history').addEventListener('click', () => window.open('/#/embedded/shipping-approval', '_blank', 'noopener'));
    el('shipping-approval').addEventListener('click', async () => {
        if (busy || confirmedManualPreview()) return;
        let input;
        try { input = payload(false); } catch (error) { showValidation(error.message); return; }
        const serialized = JSON.stringify(input);
        if (!approvalRequestKey || approvalInputKey !== serialized) {
            const bytes = crypto.getRandomValues(new Uint8Array(16));
            bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
            const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
            approvalRequestKey = `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
            approvalInputKey = serialized;
        }
        const target = window.open('about:blank', '_blank');
        if (target) target.opener = null;
        setBusy(true);
        try {
            const response = await readResponse(await fetch('/api/shipping-approval/batches', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({request_id: approvalRequestKey, source: 'merchandising', source_input: input})
            }));
            const batch = await response.json();
            const url = '/#/embedded/shipping-approval?batch=' + encodeURIComponent(batch.id);
            if (target) target.location.replace(url);
            message('已保存本批计划输入，请在审批页核对日期、带电属性与每张附件。');
            const link = document.createElement('a');
            link.href = url; link.target = '_blank'; link.rel = 'noopener'; link.textContent = ' 打开本批审批页';
            el('shipping-message').append(link);
        } catch (error) {
            target?.close(); showValidation(error.message);
        } finally { setBusy(false); }
    });
    el('new-product-shipping-dashboard').addEventListener('error', event => {
        const image = event.target;
        if (!(image instanceof HTMLImageElement) || !image.classList.contains('shipping-product-image')) return;
        image.hidden = true;
        image.parentElement.querySelector('.shipping-image-empty').hidden = false;
    }, true);
    el('shipping-table-body').addEventListener('input', event => {
        const row = rows[Number(event.target.closest('tr')?.dataset.index)];
        if (row && event.target.dataset.field === 'group') row.product_group = event.target.value;
        if (row && event.target.dataset.field === 'channel') {
            const item = allocations(row)[Number(event.target.dataset.allocation || 0)];
            item.channel = event.target.value || undefined;
            delete item.suggested_channel; delete item.resolved_channel;
            paintQc(row.sku);
        }
        if (row && event.target.type === 'number') { allocations(row)[Number(event.target.dataset.allocation || 0)].quantity = event.target.value; paintAllocationTotal(row, event.target.closest('tr')); }
        updateWeightSummary();
        saveDraft();
        el('shipping-ticket-list').replaceChildren();
    });
    el('shipping-table-body').addEventListener('change', event => {
        const row = rows[Number(event.target.closest('tr')?.dataset.index)];
        if (event.target.type !== 'checkbox') return;
        if (row) row.selected = event.target.checked;
        pendingDraftSelection = []; paintResumeSelection();
        updateWeightSummary();
        saveDraft();
        el('shipping-ticket-list').replaceChildren();
        message(`本次已选 ${rows.filter(row => row.selected).length} 项，填写内容保留。`);
    });
    el('shipping-state').addEventListener('change', () => { showMain(); render(); el('shipping-ticket-list').replaceChildren(); });
    el('shipping-product-state').addEventListener('change', render);
    el('shipping-stock-days').addEventListener('change', render);
    el('shipping-filter-reset').addEventListener('click', () => { resetFilters(); showMain(); render(); });
    el('shipping-transit-days').addEventListener('change', render);
    el('shipping-fba-stock').addEventListener('change', render);
    el('shipping-dispatch-stock').addEventListener('change', render);
    el('shipping-product-search').addEventListener('input', render);
    el('shipping-channel').addEventListener('input', () => {
        for (const row of rows) {
            allocations(row).forEach(item => {
                if (item.suggested_channel && el('shipping-channel').value) {
                    item.channel = undefined;
                    delete item.suggested_channel;
                }
            });
            const inherited = allocations(row).filter(item => item.channel === undefined);
            const filled = inherited.every(item => /^\d+$/.test(String(item.quantity)) && Number(item.quantity) > 0);
            if (inherited.length > 1 && (filled || inherited.every(item => String(item.quantity).trim() === ''))) {
                const combined = {...inherited[0], quantity:filled
                    ? String(inherited.reduce((sum, item) => sum + Number(item.quantity), 0)) : ''};
                row.allocations = allocations(row).flatMap(item => item === inherited[0] ? [combined]
                    : inherited.includes(item) ? [] : [item]);
            }
        }
        for (const row of rows) {
            allocations(row).forEach(item => { if (item.channel === undefined) delete item.resolved_channel; });
            if (qcCache.has(row.sku)) paintQc(row.sku);
        }
        saveDraft();
        render();
        el('shipping-ticket-list').replaceChildren();
    });
    el('shipping-select-all').addEventListener('change', event => {
        if (busy) return;
        const checked = event.target.checked;
        const visible = visibleIndices();
        rows.forEach((row, index) => { row.selected = checked && visible.has(index) && canEditPlan(row); });
        pendingDraftSelection = []; paintResumeSelection();
        render();
        saveDraft();
        el('shipping-ticket-list').replaceChildren();
        message(checked ? `已选择当前显示的 ${rows.filter(row => row.selected).length} 项，隐藏旧勾选已取消。` : '已取消本次全部勾选，填写内容保留。');
    });
    el('shipping-resume-selection').addEventListener('click', () => {
        if (busy || loadedScope === null || loadedScope !== scope()) return;
        const keys = new Set(pendingDraftSelection);
        rows.forEach(row => { row.selected = keys.has(row.key) && canEditPlan(row); });
        pendingDraftSelection = []; paintResumeSelection();
        render(); saveDraft(); el('shipping-ticket-list').replaceChildren();
        message(`已继续上次 ${rows.filter(row => row.selected).length} 项勾选，请核对当前筛选和填写量。`);
    });
    el('shipping-clear-hidden-selection').addEventListener('click', () => {
        if (busy) return;
        const visible = visibleIndices();
        rows.forEach((row, index) => { if (!visible.has(index)) row.selected = false; });
        pendingDraftSelection = []; paintResumeSelection();
        render(); saveDraft(); el('shipping-ticket-list').replaceChildren();
        message(`已取消隐藏勾选，当前保留 ${rows.filter(row => row.selected).length} 项，填写内容保留。`);
    });
    el('shipping-apply-available').addEventListener('click', () => {
        if (busy || loadedScope === null || loadedScope !== scope()) return;
        const targets = selectedVisibleRows();
        const used = new Map(), limits = new Map(), sources = new Map();
        const demandKey = row => JSON.stringify([row.sid, row.sku]);
        const sourceKey = row => JSON.stringify([row.sid, row.sku, row.wid ?? row.warehouse]);
        for (const row of rows.filter(row => row.selected)) {
            const key = demandKey(row), source = sourceKey(row);
            used.set(key, (used.get(key) || 0) + rowTotal(row));
            limits.set(key, Math.min(limits.get(key) ?? Infinity, row.remaining ?? row.quantity));
            sources.set(source, (sources.get(source) || 0) + 1);
        }
        let applied = 0, skipped = 0;
        for (const row of targets) {
            const items = allocations(row), otherItems = items.slice(0, -1), key = demandKey(row);
            const other = otherItems.reduce((sum, item) => sum + Number(item.quantity), 0);
            const current = rowTotal(row);
            const cap = Math.min(row.quantity, limits.get(key) - used.get(key) + current);
            if (sources.get(sourceKey(row)) > 1) { skipped++; continue; }
            const suggested = suggestedQuantities(row, cap);
            if (suggested) row.allocations = suggested;
            else {
                if (otherItems.some(item => String(item.quantity).trim() === ''
                    || !Number.isInteger(Number(item.quantity)) || Number(item.quantity) <= 0)
                    || !Number.isInteger(cap - other) || cap <= other) { skipped++; continue; }
                items[items.length - 1].quantity = String(cap - other);
            }
            used.set(key, used.get(key) - current + cap);
            applied++;
        }
        render(); saveDraft(); el('shipping-ticket-list').replaceChildren();
        message(`已应用当前显示的 ${applied} 行可发量${skipped ? `；${skipped} 行分配或共享余量需核对，已保留原填写` : ''}`);
    });
    el('shipping-table-body').addEventListener('click', event => {
        if (busy || !(event.target instanceof Element) ||
            event.target.closest('details, button, input, select, textarea, a, label, [contenteditable]') ||
            window.getSelection()?.toString()) return;
        const tr = event.target.closest('tr[data-index]');
        const checkbox = tr?.querySelector('input[type=checkbox]');
        if (!checkbox || checkbox.disabled) return;
        checkbox.click();
        render();
    });
    el('shipping-table-body').addEventListener('click', event => {
        const button = event.target.closest('[data-action]');
        if (!button || busy) return;
        const row = rows[Number(button.closest('tr').dataset.index)];
        if (!row || !canEditPlan(row) || (button.dataset.action !== 'remove' && row.status !== '可发货')) return;
        const items = allocations(row);
        if (button.dataset.action === 'add') items.push({quantity:'',channel:undefined});
        if (button.dataset.action === 'remove') {
            const index = Number(button.dataset.allocation);
            if (items.length <= 1 || !Number.isInteger(index) || index < 0 || index >= items.length) return;
            items.splice(index, 1);
            items.forEach(item => { item.suggested_channel = false; });
        }
        if (button.dataset.action === 'fill') {
            const other = items.slice(0, -1).reduce((sum, item) => sum + (Number(item.quantity) > 0 ? Number(item.quantity) : 0), 0);
            if (other >= row.quantity) { message('其他渠道已经分配完可用量，请先核对或减少本次件数。'); return; }
            items[items.length - 1].quantity = String(row.quantity - other);
            row.selected = true;
            pendingDraftSelection = []; paintResumeSelection();
            message(`本次已选 ${rows.filter(row => row.selected).length} 项，已填写当前产品可发量。`);
        }
        render(); saveDraft(); el('shipping-ticket-list').replaceChildren();
    });
    const now = new Date();
    el('shipping-date').value = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}-${String(now.getDate()).padStart(2,'0')}`;
    setBusy(false);
})();
