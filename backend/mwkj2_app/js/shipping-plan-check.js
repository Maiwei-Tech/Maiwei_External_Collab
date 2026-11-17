/* Query the original plan through the same engine used by operational approvals. */
(() => {
    const fileInput = document.getElementById('shipping-plan-check-file');
    if (!fileInput) return;
    const run = document.getElementById('shipping-plan-check-run');
    const download = document.getElementById('shipping-plan-check-download');
    const message = document.getElementById('shipping-plan-check-message');
    let running = false, result = null;
    fileInput.addEventListener('change', () => {
        result = null;
        download.disabled = true;
        run.disabled = !fileInput.files.length;
        message.textContent = '按原表店铺、发货人及数量核对库存。';
    });
    run.addEventListener('click', async () => {
        const file = fileInput.files[0];
        if (!file || running) return;
        if (!/\.xlsx?$/i.test(file.name) || file.size > 20 * 1024 * 1024 || !file.size) {
            message.textContent = '请选择不超过20MB的 .xls 或 .xlsx 发货计划表。';
            return;
        }
        running = true;
        result = null;
        run.disabled = download.disabled = fileInput.disabled = true;
        message.textContent = '正在按运营审批口径核对，通常需要十几秒到两分钟…';
        const payload = new FormData();
        payload.append('file', file);
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 15 * 60 * 1000);
        try {
            const response = await fetch('/api/stock-check/plan', {method: 'POST', body: payload, signal: controller.signal});
            const body = await response.json();
            if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : '原计划库存查询失败，请稍后重试。');
            result = body;
            const items = body.items || [];
            message.textContent = `${body.store || '店铺待核'} · ${body.shipper || '发货人待核'} · ${items.length} 个SKU${body.note ? ` · ${body.note}` : ''}${body.file_b64 ? ' · 可下载含库存结果的原表' : ' · 查询未返回可下载的原表'}`;
        } catch (error) {
            message.textContent = error.name === 'AbortError' ? '等待15分钟未返回，查询结果未知，请稍后核对，避免连续重试。' : error.message || '查询结果未知，请稍后核对，避免连续重试。';
        } finally {
            clearTimeout(timeout);
            running = false;
            fileInput.disabled = false;
            run.disabled = !fileInput.files.length;
            download.disabled = !result?.file_b64;
        }
    });
    download.addEventListener('click', () => {
        if (!result?.file_b64 || running) return;
        try {
            const bytes = Uint8Array.from(atob(result.file_b64), char => char.charCodeAt(0));
            const url = URL.createObjectURL(new Blob([bytes], {type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
            const link = document.createElement('a');
            link.href = url;
            link.download = result.file_name || '发货计划-库存核对.xlsx';
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (_) {
            message.textContent = '返回的表格无法下载，请重新核对原计划。';
        }
    });
})();
