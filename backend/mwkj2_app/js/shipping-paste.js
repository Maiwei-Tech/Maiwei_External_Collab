/* Parse pasted SKU lists or Excel SKU/name/quantity cells without changing product data. */
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    else root.ShippingPaste = api;
})(typeof globalThis === 'object' ? globalThis : this, function () {
    'use strict';

    const quantityHeaders = new Set(['数量', '件数', '发货件数', '发货量', '发货数量']);
    const nameHeaders = new Set(['品名', '产品名称', '商品名称']);
    const separators = /[\s,，;；|]+/;
    const numericCell = /^[+-]?(?:\d[\d,，.\s]*|\.\d+)(?:e[+-]?\d+)?$/i;
    const skuToken = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
    const header = cells => {
        if (cells[0].trim().toUpperCase() !== 'SKU') return false;
        return cells.length === 2 && quantityHeaders.has(cells[1].trim()) ||
            cells.length === 3 && nameHeaders.has(cells[1].trim()) && quantityHeaders.has(cells[2].trim());
    };
    const ignored = token => !token || /^-+$/.test(token) || token.toUpperCase() === 'SKU';

    // Errors retain valid partial items for feedback; callers must reject the batch before querying.
    function parse(raw) {
        const lines = String(raw ?? '').split(/\r\n|\n|\r/);
        const tableMode = lines.some(line => header(line.trim().split(/\s+/)) ||
            line.trim() && line.includes('\t') && (line.split('\t').length === 3 || header(line.split('\t'))));
        const items = [], errors = [], seen = new Map();
        const fail = (line, message) => errors.push({ line, message });
        const add = (sku, name, quantity, line) => {
            const key = sku.toUpperCase();
            const previous = seen.get(key);
            if (previous) {
                if (quantity !== null && previous.item.quantity !== null && quantity !== previous.item.quantity) {
                    fail(line, `${sku} 重复，件数与第 ${previous.quantityLine} 行不一致`);
                    return;
                }
                if (previous.item.quantity === null && quantity !== null) {
                    previous.item.quantity = quantity;
                    previous.quantityLine = line;
                }
                if (!previous.item.name && name) previous.item.name = name;
                return;
            }
            const item = { sku, name, quantity };
            seen.set(key, { item, quantityLine: line });
            items.push(item);
            if (items.length === 501) fail(line, '单次最多输入500个去重SKU，请分批核对');
        };

        lines.forEach((line, index) => {
            const lineNumber = index + 1;
            if (!line.trim()) return;
            let cells = line.split('\t');
            if (cells.length === 1 && !/[,，;；|]/.test(line)) {
                const tokens = line.trim().split(/\s+/);
                if (header(tokens)) return;
                if (tokens.length === 2 && (numericCell.test(tokens[1]) || tableMode)) cells = tokens;
                else if (tokens.length >= 3 && (numericCell.test(tokens.at(-1)) ||
                    tokens.slice(1).some(token => !skuToken.test(token))))
                    cells = [tokens[0], tokens.slice(1, -1).join(' '), tokens.at(-1)];
            }
            if (cells.length === 1) {
                cells[0].split(separators).filter(token => !ignored(token)).forEach(sku => add(sku, '', null, lineNumber));
                return;
            }
            if (header(cells)) return;
            if (cells.length !== 2 && cells.length !== 3) {
                fail(lineNumber, '仅支持SKU/件数两列，或SKU/品名/件数三列');
                return;
            }
            const sku = cells[0].trim(), quantityText = cells.at(-1).trim();
            if (sku.toUpperCase() === 'SKU' && cells.slice(1).some(cell =>
                nameHeaders.has(cell.trim()) || quantityHeaders.has(cell.trim()))) {
                fail(lineNumber, '表头应为SKU/数量，或SKU/品名/数量');
                return;
            }
            if (!tableMode && cells.length === 2 && quantityText && !numericCell.test(quantityText)) {
                // Without table evidence, English SKU cells retain the original Tab-list behavior.
                const tokens = line.split(separators).filter(token => !ignored(token));
                if (tokens.every(token => skuToken.test(token))) {
                    tokens.forEach(token => add(token, '', null, lineNumber));
                } else fail(lineNumber, '两列格式不明确，请粘贴SKU/品名/件数三列');
                return;
            }
            if (ignored(sku) || separators.test(sku)) {
                fail(lineNumber, 'SKU列须填写一个完整SKU');
                return;
            }
            const quantity = quantityText ? Number(quantityText) : null;
            if (quantityText && (!/^\d+$/.test(quantityText) || !Number.isSafeInteger(quantity) || quantity <= 0)) {
                fail(lineNumber, `${sku} 的件数须为正整数`);
                return;
            }
            add(sku, cells.length === 3 ? cells[1] : '', quantity, lineNumber);
        });
        return { skus: items.map(item => item.sku), items, errors };
    }

    return { parse };
});
