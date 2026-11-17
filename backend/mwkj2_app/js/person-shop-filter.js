/* Explicit shop selection: an empty selection is never an implicit "all". */
(function (root) {
    function scopedUrl(input, shops, person, origin) {
        const url = new URL(input, origin);
        url.searchParams.delete('shop');
        url.searchParams.set('dashboard_shops', JSON.stringify([...shops].sort()));
        url.searchParams.set('dashboard_person', person || 'all');
        return url.pathname + url.search;
    }
    function mount(element, { person, ownName, apply }) {
        let options = [], operators = {}, selected = [], draft = [];
        const summary = element.querySelector('summary');
        const list = element.querySelector('[data-shops]');
        const search = element.querySelector('input[type=search]');
        function render() {
            summary.textContent = !options.length ? '未选择店铺' : selected.length === options.length
                ? `全部店铺 (${options.length})` : `已选 ${selected.length}/${options.length} 店铺`;
            list.replaceChildren();
            const query = search.value.trim().toLowerCase();
            options.filter(shop => `${shop} ${operators[shop] || ''}`.toLowerCase().includes(query)).forEach(shop => {
                const label = document.createElement('label');
                const check = document.createElement('input');
                check.type = 'checkbox';
                check.checked = draft.includes(shop);
                check.addEventListener('change', () => {
                    draft = check.checked ? [...draft, shop] : draft.filter(v => v !== shop);
                });
                label.append(check, document.createTextNode(`${shop} · ${operators[shop] || '未分配'}`));
                list.append(label);
            });
            element.querySelector('[data-exclude]').disabled = !ownName()
                || !options.some(shop => (operators[shop] || '').trim() === ownName());
        }
        element.querySelector('[data-all]').onclick = () => { draft = [...options]; render(); };
        element.querySelector('[data-clear]').onclick = () => { draft = []; render(); };
        element.querySelector('[data-exclude]').onclick = () => {
            draft = draft.filter(shop => (operators[shop] || '').trim() !== ownName());
            render();
        };
        element.querySelector('[data-apply]').onclick = () => {
            selected = [...draft]; element.open = false; render(); apply();
        };
        summary.addEventListener('click', event => {
            event.preventDefault();
            event.stopPropagation();
            element.open = !element.open;
            if (element.open) { draft = [...selected]; render(); }
        });
        element.addEventListener('keydown', event => { if (event.key === 'Escape') element.open = false; });
        search.addEventListener('input', render);
        document.addEventListener('click', event => { if (!event.composedPath().includes(element)) element.open = false; });
        return {
            setOptions(shops, mapping = {}) {
                options = [...new Set((shops || []).filter(shop => typeof shop === 'string' && shop.trim()))]; operators = mapping;
                options.sort((a, b) => {
                    const operatorA = String(operators[a] || '').trim();
                    const operatorB = String(operators[b] || '').trim();
                    return Number(!operatorA) - Number(!operatorB)
                        || operatorA.localeCompare(operatorB, 'zh-CN')
                        || a.localeCompare(b, 'zh-CN', { numeric: true });
                });
                selected = [...options]; draft = [...options]; search.value = ''; render();
            },
            url(input) { return scopedUrl(input, selected, person(), location.origin); },
            key() { return JSON.stringify([person(), [...selected].sort()]); },
            isAll() { return options.length > 0 && selected.length === options.length; }
        };
    }
    root.PersonShopFilter = { mount, scopedUrl };
    if (typeof module !== 'undefined') module.exports = { scopedUrl };
})(typeof window === 'undefined' ? globalThis : window);
