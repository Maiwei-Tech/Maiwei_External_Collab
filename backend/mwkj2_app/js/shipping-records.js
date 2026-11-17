/* Read-only creation history. Downloads return the saved draft, never create an ERP plan. */
(() => {
    const prefix = '/api/new-product-shipping/records';
    const labels = {processing: '未完成', prepared: '已预览 · 未生成文件', failed: '制作失败', completed: '已生成草稿'};
    const node = (tag, attrs = {}, children = []) => {
        const element = document.createElement(tag);
        for (const [name, value] of Object.entries(attrs)) {
            if (name === 'text') element.textContent = String(value ?? '');
            else if (name === 'disabled') element.disabled = !!value;
            else element.setAttribute(name, String(value));
        }
        element.append(...children);
        return element;
    };
    const button = (text, action, handler, disabled = false) => {
        const element = node('button', {type: 'button', text, 'data-action': action, disabled});
        element.addEventListener('click', handler);
        return element;
    };
    const note = text => node('p', {class: 'shipping-tracking-note', text});
    const shown = value => value == null || value === '' ? '—' : String(value);
    const joined = values => Array.isArray(values) && values.length ? values.join('、') : '—';
    const identity = () => {
        if (typeof AUTH === 'undefined') return 'isolated';
        AUTH.getToken?.();
        const user = AUTH.getUser?.();
        return JSON.stringify([user?.id, user?.role]);
    };
    let dialog, body, message, state = {}, epoch = 0, controller;

    function clear() {
        ++epoch; controller?.abort(); controller = null;
        state = {}; body?.replaceChildren();
        if (message) message.textContent = '';
    }
    function close() { clear(); if (dialog?.open) dialog.close(); }
    function current(version) {
        if (version !== epoch || !dialog?.open) return false;
        if (state.identity !== identity()) { close(); return false; }
        return true;
    }
    function tell(text, error = false) {
        message.textContent = text;
        message.classList.toggle('shipping-tracking-error', error);
    }
    async function run(operation, apply) {
        if (state.busy || !current(epoch)) return;
        const version = epoch;
        controller = new AbortController();
        state.busy = true; body.inert = true;
        tell('正在读取制作记录…');
        try {
            const result = await operation(controller.signal);
            if (current(version)) apply(result);
        } catch (error) {
            if (!current(version) || error.name === 'AbortError') return;
            if ([401, 403, 404].includes(error.status)) { state.items = []; state.detail = null; body.replaceChildren(); }
            tell(error.message || '制作记录暂不可用，请重试。', true);
        } finally {
            if (current(version)) { state.busy = false; body.inert = false; }
        }
    }
    async function request(path, signal, binary = false) {
        const response = await state.request.call(window, prefix + path, {signal});
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            const error = new Error(typeof data.detail === 'string' ? data.detail : `制作记录读取失败（${response.status}），请稍后重试。`);
            error.status = response.status; throw error;
        }
        if (!binary) return response.json();
        const blob = await response.blob();
        return {blob, disposition: response.headers.get('Content-Disposition')};
    }
    function table(headings, rows) {
        return node('div', {class: 'shipping-tracking-table-wrap', tabindex: '0'}, [node('table', {class: 'shipping-tracking-table'}, [
            node('thead', {}, [node('tr', {}, headings.map(text => node('th', {text, scope: 'col'})))]),
            node('tbody', {}, rows.map(cells => node('tr', {}, cells.map(value => node('td', {}, [value instanceof Node ? value : document.createTextNode(shown(value))])))))
        ])]);
    }
    function download(record) {
        if (!record.can_download) return;
        return run(signal => request(`/${encodeURIComponent(record.id)}/download`, signal, true), data => {
            let filename = record.filename || `发货计划-${record.plan_date || record.id}.xlsx`;
            const encoded = data.disposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
            if (encoded) { try { filename = decodeURIComponent(encoded); } catch (_) { /* Use the saved filename. */ } }
            const url = URL.createObjectURL(data.blob), link = document.createElement('a');
            link.href = url; link.download = filename.replace(/[\\/\u0000-\u001f]/g, '_'); link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            tell('已下载保存的草稿；文件内容对应当时制作结果，执行前请重新核对库存。');
        });
    }
    function detail(id) {
        return run(signal => request(`/${encodeURIComponent(id)}`, signal), data => {
            state.detail = data; renderDetail(); tell('已读取制作时保存的商品与分票结果。');
        });
    }
    function renderList() {
        body.replaceChildren();
        body.append(node('div', {class: 'shipping-tracking-actions'}, [button('刷新记录', 'refresh-records', () => list(0))]));
        if (!state.items.length) { body.append(note('还没有制作记录；预览分票或下载草稿后会自动保存。')); return; }
        body.append(table(['制作时间 / 制作人', '店铺 / 仓库', '商品 / 件数', '运输方式', '结果', '操作'], state.items.map(record => [
            `${shown(record.created_at).replace('T', ' ')} · ${shown(record.creator_name)}`,
            `${joined(record.shops)} / ${joined(record.warehouses)}`,
            `${record.sku_count ? `${record.sku_count} 个SKU` : record.item_count ? 'SKU待核对' : '0 个SKU'} · ${shown(record.quantity)} 件`, joined(record.channels),
            `${labels[record.status] || '状态待核'} · ${shown(record.ticket_count)} 票`,
            node('div', {class: 'shipping-tracking-actions'}, [button('查看明细', 'record-detail', () => detail(record.id)),
                button('再次下载', 'record-download', () => download(record), !record.can_download)])
        ])));
        body.append(node('div', {class: 'shipping-tracking-actions'}, [
            button('上一页', 'records-prev', () => list(Math.max(0, state.offset - 20)), state.offset === 0),
            node('span', {text: `${state.offset + 1}–${state.offset + state.items.length} / ${state.total} 条`}),
            button('下一页', 'records-next', () => list(state.offset + 20), state.offset + state.items.length >= state.total)
        ]));
    }
    function renderDetail() {
        const record = state.detail;
        body.replaceChildren(node('div', {class: 'shipping-tracking-actions'}, [
            button('返回记录列表', 'records-back', () => { state.detail = null; renderList(); tell(scopeNote()); }),
            button('再次下载', 'record-download', () => download(record), !record.can_download)
        ]));
        body.append(node('h3', {text: `${labels[record.status] || '状态待核'} · ${shown(record.ticket_count)} 票`}),
            note(`制作人：${shown(record.creator_name)} · 制作时间：${shown(record.created_at).replace('T', ' ')} · 计划日期：${shown(record.plan_date)}`),
            note(`店铺：${joined(record.shops)} · 仓库：${joined(record.warehouses)} · 运输方式：${joined(record.channels)}`));
        if (record.error_message) body.append(node('p', {class: 'shipping-tracking-error', role: 'alert', text: record.error_message}));
        if (!record.sku_count && record.requested_skus?.length) body.append(note(`请求SKU（未核对）：${joined(record.requested_skus)}`));
        if (record.preview_only) body.append(note('库存待核草稿：按手填数量制作，执行前核对实物和已有计划。'));
        if ((record.items || []).length) body.append(table(['SKU', '品名 / 合并品名', '件数', '店铺 / 仓库', '运输方式'], record.items.map(item => [
            item.sku, `${shown(item.product_name)} / ${shown(item.product_group)}`, item.quantity,
            `${shown(item.shop)} / ${shown(item.warehouse)}`, item.channel
        ])));
        for (const ticket of record.tickets || []) {
            const content = node('details', {class: 'shipping-tracking-link'}, [
                node('summary', {text: `${shown(ticket.ticket)} · ${shown(ticket.shop)} · ${shown(ticket.warehouse)} · ${shown(ticket.channel)} · ${shown(ticket.quantity)} 件`}),
                note(`最终合并品名：${joined(ticket.groups)}`)
            ]);
            if (ticket.dispatch_ready === false) content.append(node('p', {class: 'shipping-tracking-error', text: ticket.dispatch_note || '未达到起送条件'}));
            content.append(table(['SKU', '品名', '件数'], (ticket.items || []).map(item => [item.sku, item.product_group || item.product_name, item.quantity])));
            body.append(content);
        }
        if (!(record.items || []).length && !(record.tickets || []).length) body.append(note('本次制作尚未完成商品核对或分票，暂无完整结果。'));
    }
    const scopeNote = () => state.scope === 'all' ? '管理员可查看所有人的制作记录。再次下载保留当时的草稿内容。' : '仅显示本人制作记录。再次下载保留当时的草稿内容。';
    function list(offset = 0) {
        return run(signal => request(`?offset=${offset}&limit=20`, signal), data => {
            state.items = data.items || []; state.offset = offset; state.total = data.total || 0; state.scope = data.scope; state.detail = null;
            if (data.ready === false) { body.replaceChildren(button('重试', 'refresh-records', () => list(0))); tell(data.message || '制作记录存储尚未升级，请联系管理员。', true); return; }
            renderList(); tell(scopeNote());
        });
    }
    function ensureDialog(root) {
        if (dialog) return;
        dialog = node('dialog', {class: 'shipping-tracking-dialog shipping-records-dialog', 'aria-labelledby': 'shipping-records-title'});
        message = node('p', {class: 'shipping-tracking-note', role: 'status', 'data-role': 'records-message'});
        body = node('div', {class: 'shipping-records-body'});
        dialog.append(node('div', {class: 'shipping-tracking-head'}, [node('h3', {id: 'shipping-records-title', text: '发货计划制作记录'}), button('关闭', 'records-close', close)]), message, body);
        dialog.addEventListener('close', () => { if (!dialog.open) clear(); });
        root.append(dialog);
    }
    window.ShippingRecords = {
        open(config = {}) {
            const root = config.root || document.getElementById('new-product-shipping-dashboard');
            if (!root) return;
            ensureDialog(root); clear(); body.inert = false;
            state = {request: config.request || window.fetch.bind(window), identity: identity(), items: [], offset: 0, total: 0};
            if (!dialog.open) dialog.showModal();
            return list();
        },
        close
    };
    window.addEventListener('storage', event => { if (!event.key || ['user-info', 'mwkj_user', 'mwkj_token'].includes(event.key)) close(); });
    window.addEventListener('focus', () => { if (dialog?.open) current(epoch); });
    document.addEventListener('visibilitychange', () => { if (!document.hidden && dialog?.open) current(epoch); });
})();
