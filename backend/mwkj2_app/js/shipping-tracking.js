/* Internal shipment reference ledger. Saving never reserves ERP inventory or dispatches goods. */
(() => {
    const prefix = '/api/new-product-shipping/tracking';
    const node = (tag, attrs = {}, children = []) => {
        const element = document.createElement(tag);
        for (const [name, value] of Object.entries(attrs)) {
            if (name === 'text') element.textContent = String(value ?? '');
            else if (name === 'class') element.className = value;
            else if (name === 'value') element.value = String(value ?? '');
            else if (name === 'disabled') element.disabled = !!value;
            else element.setAttribute(name, String(value));
        }
        for (const child of children) element.append(typeof child === 'string' ? document.createTextNode(child) : child);
        return element;
    };
    const button = (text, action, handler, disabled = false) => {
        const element = node('button', {type: 'button', text, 'data-action': action, disabled});
        element.addEventListener('click', handler);
        return element;
    };
    const note = text => node('p', {class: 'shipping-tracking-note', text});
    const quantity = value => /^\d+$/.test(String(value ?? '').trim()) && Number.isSafeInteger(Number(value)) ? Number(value) : null;
    const day = value => /^\d{4}-\d{2}-\d{2}/.test(String(value || '')) ? String(value).slice(0, 10) : '';
    const shown = value => value == null || value === '' ? '待核' : String(value);
    const stageLabel = stage => ({planned: '待审批', packed: '已打包', approved: '已审批', canceled: '已取消', rejected: '已驳回'}[stage] || '状态待核');
    function requestKey() {
        if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
        const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('');
        return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }
    const sourceName = source => ({warehouse: '仓库库存', signed: '签收未入库', pending: '待核来源'}[source.kind] || '未知来源')
        + (source.order_sn ? ` · ${source.order_sn} / 行 ${shown(source.item_id)}` : '');
    let dialog, body, message, tabs, epoch = 0, state = {}, attempt = null;

    function tell(text, error = false) {
        message.textContent = text;
        message.classList.toggle('shipping-tracking-error', error);
    }
    function clearSensitive() {
        state.preview = []; state.batches = []; state.batch = null; state.evidence = [];
        state.selected = null; state.plan = null; attempt = null;
    }
    async function request(path, payload, method = payload === undefined ? 'GET' : 'POST') {
        const options = {method};
        if (payload !== undefined) {
            options.headers = {'Content-Type': 'application/json'};
            options.body = JSON.stringify(payload);
        }
        const response = await state.request.call(window, prefix + path, options);
        if (typeof response?.json !== 'function') return response;
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(typeof data.detail === 'string' ? data.detail : `请求失败（${response.status}），请重试`);
            error.status = response.status;
            throw error;
        }
        return data;
    }
    async function run(operation, apply) {
        if (state.busy) return;
        const current = epoch;
        state.busy = true;
        tell('正在查询或保存…');
        body.inert = true;
        tabs.querySelectorAll('button').forEach(item => { item.disabled = true; });
        try {
            const data = await operation();
            if (current !== epoch || !dialog.open) return;
            apply(data);
        } catch (error) {
            if (current !== epoch || !dialog.open) return;
            if ([401, 403].includes(error.status)) { clearSensitive(); render(); }
            tell(error.message || '服务暂不可用，请重试', true);
        } finally {
            if (current === epoch) {
                state.busy = false;
                body.inert = false;
                tabs.querySelectorAll('button').forEach(item => { item.disabled = false; });
            }
        }
    }
    function ready(data) {
        if (data?.ready === false) {
            state.ready = false;
            tell('批次存储尚未升级，无法保存本次清单。' + (data.message || '请联系管理员按正常发版流程升级。'), true);
            return false;
        }
        state.ready = true;
        return true;
    }
    function table(headings) {
        const wrapper = node('div', {class: 'shipping-tracking-table-wrap'});
        const element = node('table', {class: 'shipping-tracking-table'});
        element.append(node('thead', {}, [node('tr', {}, headings.map(text => node('th', {text})))]));
        const tbody = node('tbody'); element.append(tbody); wrapper.append(element);
        return {wrapper, tbody};
    }
    function previewError() {
        const used = new Map();
        for (const item of state.preview) {
            let total = 0;
            for (const source of item.sources) {
                const amount = quantity(source.quantity);
                if (amount === null) return `${item.sku}：来源数量须填非负整数`;
                if (amount > 0 && source.kind !== 'pending' && (quantity(source.available_quantity) === null || amount > Number(source.available_quantity)))
                    return `${item.sku}：${sourceName(source)}超出可关联数量或数量待核`;
                if (source.kind !== 'pending') {
                    const key = JSON.stringify([item.sku, item.wid, source.kind, source.order_sn || '', String(source.item_id ?? '')]);
                    const assigned = (used.get(key) || 0) + amount;
                    used.set(key, assigned);
                    if (assigned > Number(source.available_quantity)) return `${item.sku}：同一来源在本清单重复分配超出可关联数量`;
                }
                total += amount;
            }
            if (total !== item.quantity) return `${item.sku}：来源合计 ${total} 件，须等于本次 ${item.quantity} 件`;
        }
        return '';
    }
    function renderPreview() {
        if (!state.plan?.selections?.length) {
            body.append(note('本次未选产品；可在“已保存批次”查看和跟踪已有清单。'));
            return;
        }
        if (!state.preview.length) {
            body.append(button('核对当前清单来源', 'preview', loadPreview));
            return;
        }
        body.append(note('这里保存本次选货清单的计划来源，请核对后确认；不能据此推定具体采购行已耗用。待核来源不代表现有库存，也不占用ERP库存。'));
        const input = node('input', {type: 'text', maxlength: '100', value: state.name, 'aria-label': '批次名称'});
        input.addEventListener('input', () => { state.name = input.value; });
        body.append(node('label', {class: 'shipping-tracking-field'}, ['批次名称', input]));
        const view = table(['SKU / 最终品名', '方式 / 本次件数', '来源关联']);
        for (const item of state.preview) {
            const sources = node('div', {class: 'shipping-tracking-sources'});
            for (const source of item.sources) {
                const input = node('input', {type: 'number', min: '0', step: '1', value: source.quantity,
                    'aria-label': `${item.sku} ${sourceName(source)}关联数量`});
                input.addEventListener('input', () => { source.quantity = input.value; updateSave(); });
                sources.append(node('label', {class: 'shipping-tracking-source'}, [node('span', {text: sourceName(source)}), input,
                    node('span', {text: source.kind === 'pending' ? '待核' : `可关联 ${shown(source.available_quantity)} 件`})]));
            }
            view.tbody.append(node('tr', {'data-key': item.key}, [node('td', {text: `${item.sku} · ${item.product_group}`}),
                node('td', {text: `${item.channel} · ${item.quantity} 件`}), node('td', {}, [sources])]));
        }
        body.append(view.wrapper);
        const confirmation = node('input', {type: 'checkbox', 'data-action': 'source-confirm'});
        confirmation.addEventListener('change', updateSave);
        const validation = note(''); validation.setAttribute('data-role', 'source-validation');
        const save = button('确认来源并保存批次', 'save-batch', saveBatch, true);
        function updateSave() {
            const error = previewError(); validation.textContent = error;
            validation.classList.toggle('shipping-tracking-error', !!error);
            save.disabled = !state.ready || !!error || !confirmation.checked;
        }
        body.append(node('label', {class: 'shipping-tracking-field'}, [confirmation, '我已核对本次来源关联，待核数量仍需核实']), validation,
            node('div', {class: 'shipping-tracking-actions'}, [save, button('重新核对来源', 'preview', loadPreview)]));
        updateSave();
    }
    function loadPreview() {
        return run(() => request('/preview', state.plan), data => {
            ready(data);
            state.preview = JSON.parse(JSON.stringify(data.items || []));
            if (state.ready) tell('核对来源后保存；没有创建正式发货计划。');
            render();
        });
    }
    function saveBatch() {
        const error = previewError();
        if (error || !state.name.trim()) { tell(error || '请填写批次名称', true); return; }
        const payload = {...state.plan, name: state.name.trim(), items: state.preview.map(item => ({key: item.key,
            sources: item.sources.map(source => ({kind: source.kind, order_sn: source.order_sn || '', item_id: String(source.item_id ?? ''),
                quantity: Number(source.quantity)}))}))};
        const signature = JSON.stringify(payload);
        if (!attempt || attempt.signature !== signature) attempt = {signature, key: requestKey()};
        payload.request_key = attempt.key;
        return run(async () => {
            const data = await request('/batches', payload);
            if (data?.ready !== false && data?.id) attempt = null;
            return data;
        }, data => {
            if (!ready(data)) { render(); return; }
            state.batch = data; state.evidence = []; state.selected = null; state.tab = 'saved';
            tell('内部批次已保存；还未关联正式计划，也未扣减库存。'); render();
        });
    }
    function batchDetail(id) {
        return run(() => request(`/batches/${encodeURIComponent(id)}`), data => {
            if (!ready(data)) { render(); return; }
            state.batch = data; state.evidence = []; state.selected = null;
            tell('已保存内部清单；查询执行记录后关联正式计划。'); render();
        });
    }
    function listBatches() {
        state.tab = 'saved'; state.batch = null; state.evidence = []; state.selected = null; render();
        if (!state.scope.shop_sid) { tell('请先选择目标店铺，再查看或保存发货批次。', true); return; }
        const query = new URLSearchParams({operator: state.scope.operator || '', shop_sid: state.scope.shop_sid || ''});
        return run(() => request(`/batches?${query}`), data => {
            state.batches = ready(data) ? data.items || [] : [];
            if (state.ready) tell(`已保存 ${state.batches.length} 个批次`);
            render();
        });
    }
    function queryEvidence() {
        return run(() => request(`/batches/${encodeURIComponent(state.batch.id)}/evidence`, {days: state.days}), data => {
            state.evidence = data.items || []; state.selected = null;
            if (data.batch) state.batch = data.batch;
            tell(data.available === false ? '执行记录暂不可用或证据不足；保留已有批次，请重试。'
                : `已查 ${state.evidence.length} 条正式计划明细；请选择并确认关联。`, data.available === false);
            render();
        });
    }
    function renderAllocation() {
        const formal = state.selected;
        if (!formal) return;
        body.append(note(`关联 ${formal.serial_number} · ${formal.sku}；确认该计划使用了本批次，不按日期自动推断。`));
        const matching = state.batch.items.filter(item => item.sku === formal.sku && Number(item.remaining_quantity) > 0);
        const edits = matching.map(item => ({item, input: node('input', {type: 'number', min: '0', step: '1', value: '0',
            'aria-label': `${item.sku} ${item.channel}正式关联数量`})}));
        const container = node('div', {class: 'shipping-tracking-fields'});
        for (const edit of edits) container.append(node('label', {class: 'shipping-tracking-field'},
            [`${edit.item.channel} · 未安排 ${edit.item.remaining_quantity} 件`, edit.input]));
        const bind = button('确认关联正式计划', 'link-plan', () => {
            const allocations = [];
            for (const edit of edits) {
                const amount = quantity(edit.input.value);
                if (amount === null || amount > Number(edit.item.remaining_quantity)) {
                    tell('关联件数须为非负整数，且不能超过本批次未安排量', true); return;
                }
                if (amount) allocations.push({key: edit.item.key, quantity: amount});
            }
            const total = allocations.reduce((sum, entry) => sum + entry.quantity, 0);
            if (!total || quantity(formal.plan_qty) === null || total > Number(formal.plan_qty)) {
                tell('请填写关联件数，合计不能超过正式计划量', true); return;
            }
            run(() => request(`/batches/${encodeURIComponent(state.batch.id)}/links`, {version: state.batch.version,
                source_line_id: formal.source_line_id, allocations}), data => {
                if (!ready(data)) { render(); return; }
                state.batch = data; state.selected = null;
                state.evidence = state.evidence.map(record => record.source_line_id === formal.source_line_id ? {...record, linked: true} : record);
                tell('已记录明确关联；计划安排量和实际处理量分别核对。'); render();
            });
        }, !edits.length || quantity(formal.plan_qty) === null);
        body.append(container, node('div', {class: 'shipping-tracking-actions'}, [bind]));
    }
    function evidenceFor(link) {
        return link.evidence || state.evidence.find(record => String(record.source_line_id) === String(link.source_line_id)) || link;
    }
    function etaFor(link, evidence) {
        const packed = day(evidence.packed_at);
        if (link.eta_days != null && packed && quantity(link.eta_days) !== null) {
            const date = new Date(packed + 'T00:00:00Z'); date.setUTCDate(date.getUTCDate() + Number(link.eta_days));
            return `${date.toISOString().slice(0, 10)}（人工估算：打包完成 + ${link.eta_days} 天）`;
        }
        if (evidence.eta && evidence.eta_basis) return `${day(evidence.eta)}（${evidence.eta_basis.label || '来源估算，非实际到货'}）`;
        return '待核（需打包完成时间及明确估算依据）';
    }
    function renderLink(link) {
        const evidence = evidenceFor(link);
        const details = node('details', {class: 'shipping-tracking-link'});
        details.append(node('summary', {text: `${link.serial_number} · ${link.sku} · 关联 ${link.allocations.reduce((sum, entry) => sum + entry.quantity, 0)} 件`}));
        details.append(note(`计划 ${shown(evidence.plan_qty)} / 实际处理 ${shown(evidence.actual_qty)} 件 · ${stageLabel(evidence.stage)} · 节点 ${evidence.current_node || '待核'}`),
            note(`打包完成 ${shown(evidence.packed_at)} · 审批结束 ${shown(evidence.completed_at)}（不代表交运）`),
            note(`交运 ${link.dispatch_date ? link.dispatch_date + '（人工登记）' : shown(evidence.dispatch_at)} · 实际到货 ${link.arrived_date ? link.arrived_date + '（人工登记）' : shown(evidence.arrived_at)}`),
            note(`预计到货 ${etaFor(link, evidence)}`));
        if (evidence.shipment_ids?.length) details.append(note(`FBA货件 ${evidence.shipment_ids.join('、')}`));
        if (evidence.notes?.length) details.append(note(evidence.notes.join('；')));
        const dispatch = node('input', {type: 'date', value: link.dispatch_date, 'aria-label': `${link.serial_number}交运日期`});
        const arrived = node('input', {type: 'date', value: link.arrived_date, 'aria-label': `${link.serial_number}到货日期`});
        const days = node('input', {type: 'number', min: '1', max: '365', step: '1', value: link.eta_days, 'aria-label': `${link.serial_number}打包后预计天数`});
        const remarks = node('input', {type: 'text', maxlength: '1000', value: link.note, 'aria-label': `${link.serial_number}跟踪备注`});
        details.append(node('div', {class: 'shipping-tracking-fields'}, [node('label', {class: 'shipping-tracking-field'}, ['交运日期（人工）', dispatch]),
            node('label', {class: 'shipping-tracking-field'}, ['实际到货（人工）', arrived]),
            node('label', {class: 'shipping-tracking-field'}, ['打包后预计天数', days]), node('label', {class: 'shipping-tracking-field'}, ['备注', remarks])]));
        details.append(button('保存跟踪记录', 'save-tracking', () => {
            const estimate = days.value.trim() === '' ? null : quantity(days.value);
            if (days.value.trim() && (estimate === null || estimate < 1 || estimate > 365)) { tell('预计天数须为1至365的整数，留空可清除', true); return; }
            run(() => request(`/links/${encodeURIComponent(link.id)}`, {version: link.version, dispatch_date: dispatch.value || null,
                arrived_date: arrived.value || null, eta_days: estimate, note: remarks.value.trim()}, 'PATCH'), data => {
                if (!ready(data)) { render(); return; }
                state.batch = data; tell('跟踪记录已保存；人工日期保留来源标识。'); render();
            });
        }));
        const unlink = button('解除本批关联', 'unlink-plan', () => {
            run(() => request(`/links/${encodeURIComponent(link.id)}`, {version: link.version}, 'DELETE'), data => {
                if (!ready(data)) { render(); return; }
                state.batch = data; state.selected = null;
                state.evidence = state.evidence.map(record => String(record.source_line_id) === String(link.source_line_id) ? {...record, linked: false} : record);
                tell('已解除本批关联；只撤销内部登记，没有修改ERP或正式发货计划。'); render();
            });
        });
        unlink.title = '仅撤销本批次的内部关联并释放本清单未安排量；不修改ERP库存或正式发货计划。';
        details.append(unlink);
        return details;
    }
    function renderSaved() {
        if (!state.batch) {
            if (!state.batches.length) body.append(note(!state.scope.shop_sid ? '批次按所选店铺查看，请先选择店铺。'
                : state.ready === false ? '批次服务未就绪，请先完成升级。' : '当前范围还没有保存批次。'));
            for (const batch of state.batches) body.append(button(`${batch.name} · ${batch.shop} · ${batch.plan_date}`, 'open-batch', () => batchDetail(batch.id)));
            return;
        }
        const batch = state.batch;
        body.append(node('h3', {text: `${batch.name} · ${batch.shop} · ${batch.plan_date}`}),
            note('已安排 / 未安排仅是本次选货清单的关联余额，不能推定采购行实际耗用；审批完成不代表交运，也不扣减ERP库存。'));
        const view = table(['SKU / 最终品名', '方式', '本批件数', '已安排', '未安排']);
        for (const item of batch.items) view.tbody.append(node('tr', {'data-key': item.key}, [node('td', {text: `${item.sku} · ${item.product_group}`}),
            node('td', {text: item.channel}), ...[item.quantity, item.planned_quantity, item.remaining_quantity].map(value => node('td', {text: shown(value)}))]));
        body.append(view.wrapper);
        const period = node('select', {'aria-label': '查询执行记录时间范围'}, [node('option', {value: '90', text: '最近90天'}), node('option', {value: '365', text: '最近一年'})]);
        period.value = String(state.days); period.addEventListener('change', () => { state.days = Number(period.value); });
        body.append(node('div', {class: 'shipping-tracking-actions'}, [period, button('查询执行记录', 'evidence', queryEvidence),
            button('返回批次列表', 'list', listBatches)]));
        for (const record of state.evidence) {
            const row = node('div', {class: 'shipping-tracking-record'});
            row.append(node('span', {text: `${record.serial_number} · ${record.sku} · 计划 ${shown(record.plan_qty)} / 实际处理 ${shown(record.actual_qty)} 件 · ${stageLabel(record.stage)}${record.current_node ? ` · ${record.current_node}` : ''}`}),
                button(record.linked ? '已关联' : '关联到本批次', 'choose-evidence', () => { state.selected = record; render(); },
                    !!record.linked || ['canceled', 'rejected'].includes(record.stage) || !batch.items.some(item => item.sku === record.sku && Number(item.remaining_quantity) > 0)));
            body.append(row);
        }
        renderAllocation();
        for (const link of batch.links) body.append(renderLink(link));
    }
    function render() {
        body.replaceChildren();
        tabs.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item.dataset.action === state.tab)));
        if (state.tab === 'current') renderPreview(); else renderSaved();
    }
    function ensureDialog() {
        if (dialog) return true;
        const root = document.getElementById('new-product-shipping-dashboard');
        if (!root) return false;
        dialog = node('dialog', {class: 'shipping-tracking-dialog', 'aria-labelledby': 'shipping-tracking-title'});
        message = node('p', {class: 'shipping-tracking-note', role: 'status', 'data-role': 'message'});
        tabs = node('div', {class: 'shipping-tracking-actions'}, [button('当前清单', 'current', () => { state.tab = 'current'; render(); if (!state.preview.length && state.plan?.selections?.length) loadPreview(); }),
            button('已保存批次', 'saved', listBatches)]);
        body = node('div', {class: 'shipping-tracking-body'});
        dialog.append(node('div', {class: 'shipping-tracking-head'}, [node('h3', {id: 'shipping-tracking-title', text: '发货批次与跟踪'}), button('关闭', 'close', () => dialog.close())]), tabs, message, body);
        dialog.addEventListener('close', () => { if (!dialog.open) { ++epoch; state.busy = false; body.inert = false; } });
        dialog.addEventListener('click', event => {
            if (event.target !== dialog) return;
            const bounds = dialog.getBoundingClientRect();
            if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
        });
        root.append(dialog);
        return true;
    }
    window.ShippingTracking = {
        open(config = {}) {
            if (!ensureDialog()) return;
            ++epoch;
            const caller = config.request || window.apiRequest || (typeof AUTH !== 'undefined' ? AUTH.fetch.bind(AUTH) : window.fetch.bind(window));
            state = {scope: {...config.scope}, plan: config.plan ? JSON.parse(JSON.stringify(config.plan)) : null, request: caller,
                tab: config.plan?.selections?.length ? 'current' : 'saved', preview: [], batches: [], batch: null, evidence: [], selected: null,
                busy: false, ready: true, days: 90, name: `${config.plan?.plan_date || new Date().toISOString().slice(0, 10)} 发货清单`};
            body.inert = false;
            tabs.querySelectorAll('button').forEach(item => { item.disabled = false; });
            if (!state.scope.shop_sid) { state.plan = null; state.tab = 'saved'; }
            render(); tell('只保存内部来源关联与跟踪记录，不创建审批或修改ERP库存。');
            if (!dialog.open) dialog.showModal();
            return state.tab === 'current' ? loadPreview() : listBatches();
        },
        close() { if (dialog?.open) dialog.close(); }
    };
})();
