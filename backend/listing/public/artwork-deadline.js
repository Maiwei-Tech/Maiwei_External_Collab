(function (root) {
  'use strict';
  const noPurchaseDate = '尚无有效采购下单时间，暂不计时';
  function timestamp(value, empty = '待核实') {
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? new Intl.DateTimeFormat('sv-SE', {
      timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    }).format(new Date(parsed)) : empty;
  }
  function timingText(item) {
    const transferred = item.state === 'transferred' || !!item.transfer;
    const source = transferred ? item.transfer || {} : item;
    const purchased = timestamp(source.purchased_at, '未记录');
    const due = !transferred && !Number.isFinite(Date.parse(source.purchased_at))
      ? '暂不计时' : timestamp(source.deadline_at, transferred ? '未记录' : '待核实');
    return `首次有效采购下单 ${purchased} · 到期 ${due}`;
  }
  function countdown(item, clock) {
    if (item.state === 'transferred') return '已移交演示人员049';
    if (!Number.isFinite(Date.parse(item.purchased_at))) return noPurchaseDate;
    const due = Date.parse(item.deadline_at);
    if (!Number.isFinite(due)) return '确认期限待核实';
    const seconds = Math.ceil((due - clock) / 1000);
    if (seconds <= 0) return item.state === 'history' ? '历史逾期 · 待管理员确认' : '已到期 · 待处理';
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor(seconds % 86400 / 3600);
    const minutes = Math.floor(seconds % 3600 / 60);
    return `作图确认剩余 ${days}天 ${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
  }
  if (typeof module !== 'undefined') module.exports = { countdown, timestamp, timingText };
  if (!root.document) return;

  let api, refreshProducts, dialog, content, banner, tab = 'pending', page = 1, total = 0;
  let rows = [], currentSkus = [], selected = new Map(), sequence = 0, rowSequence = 0;
  let offset = 0, config, busy = false, timers = [], pendingAction = null, notice = '';
  const labels = { pending: '待确认', history: '历史逾期', transferred: '移交记录' };
  const clock = () => Date.now() + offset;
  const element = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  function button(text, action, cls) {
    const el = element('button', text, cls || 'btn-secondary');
    el.type = 'button'; el.addEventListener('click', action); return el;
  }
  function setConfig(data) {
    config = data;
    offset = Date.parse(data.server_now) - Date.now();
  }
  function ticker(el, item) {
    el._deadline = item; el.textContent = countdown(item, clock());
    el.className = 'artwork-deadline-clock';
    el.classList.toggle('urgent', item.state !== 'transferred' && Number.isFinite(Date.parse(item.purchased_at)) && Date.parse(item.deadline_at) - clock() <= 172800000);
  }
  function tick() {
    document.querySelectorAll('.artwork-deadline-clock').forEach(el => ticker(el, el._deadline));
  }
  async function loadBanner() {
    try {
      const data = await api('/artwork-deadlines?size=1');
      setConfig(data);
      banner.replaceChildren();
      const summary = element('div');
      summary.append(element('strong', `铺货作图确认 · ${data.total} 个待确认`));
      summary.append(element('span', data.activated_at ? `自首次有效采购单下达起${data.days}个自然日内未确认，将移交演示人员049并计入到期周补开。` : `自首次有效采购单下达起${data.days}个自然日内须确认。规则预览中，自动移交尚未启用。`));
      banner.append(summary, button('查看期限与记录', () => open()));
    } catch (e) {
      banner.replaceChildren(element('span', `作图期限读取失败：${e.message}`), button('重试', loadBanner));
    }
  }
  async function refreshRows(skus) {
    currentSkus = skus;
    if (!api || !skus.length) return;
    const ticket = ++rowSequence;
    try {
      const data = await api('/artwork-deadlines?size=200&skus=' + encodeURIComponent(skus.slice(0, 200).join(',')));
      if (ticket !== rowSequence) return;
      setConfig(data);
      const bySku = new Map(data.items.map(item => [item.sku, item]));
      document.querySelectorAll('[data-artwork-deadline-sku]').forEach(el => {
        const item = bySku.get(el.dataset.artworkDeadlineSku);
        el.replaceChildren();
        if (item) { const badge = element('strong'); ticker(badge, item); el.append(badge); }
      });
    } catch (_) { /* The persistent banner exposes source failures. */ }
  }
  async function load() {
    const ticket = ++sequence;
    selected.clear(); content.replaceChildren(element('p', '正在读取…'));
    try {
      const data = await api(`/artwork-deadlines?state=${tab}&page=${page}&size=20`);
      if (ticket !== sequence) return;
      setConfig(data); rows = data.items; total = data.total; render();
    } catch (e) {
      if (ticket === sequence) content.replaceChildren(element('p', e.message, 'deadline-error'), button('重试', load));
    }
  }
  async function activate() {
    if (busy) return;
    busy = true; render();
    try { await api('/artwork-deadlines/activate', { method: 'POST' }); await loadBanner(); await load(); }
    catch (e) { notice = e.message; }
    finally { busy = false; render(); }
  }
  async function transfer() {
    if (busy || !selected.size) return;
    const items = Array.from(selected.values()).map(({ sku, snapshot }) => ({ sku, snapshot }));
    busy = true; render();
    try {
      const data = await api('/artwork-deadlines/confirm-history', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items }) });
      const done = data.items.filter(item => item.status !== 'skipped').length;
      const skipped = data.items.filter(item => item.status === 'skipped');
      notice = `已处理 ${done} 个。${skipped.map(item => `${item.sku}：${item.reason}`).join('\n')}`;
      await loadBanner(); await load(); await refreshProducts();
    } catch (e) { notice = e.message + '。请刷新记录核对后再重试。'; }
    finally { busy = false; render(); }
  }
  function render() {
    content.replaceChildren();
    const rule = element('p', `仅铺货：作图确认须自首次有效采购单下达起${config.days}个自然日内完成，选择“要作图”或“不作图”即完成确认。尚无有效采购下单时间，暂不计时。精铺、已确认及已派单产品不处理。逾期移交只收回该产品操作权限，补开数量记在到期所在周。`, 'deadline-rules');
    content.append(rule);
    if (notice) {
      const result = element('p', notice, 'deadline-notice'); result.setAttribute('role', 'status'); content.append(result);
    }
    if (pendingAction) {
      const confirmation = element('section', null, 'deadline-confirm');
      confirmation.setAttribute('aria-label', '操作确认');
      confirmation.append(element('p', pendingAction === 'activate'
        ? '启用后，新到期的未确认铺货产品将自动移交给演示人员049；历史逾期仍须管理员逐项确认。'
        : `将所选 ${selected.size} 个产品移交给演示人员049，收回原运营的产品操作权限，每个SKU计入其到期周补开1个。`));
      confirmation.append(button('返回核对', () => { pendingAction = null; render(); }));
      confirmation.append(button('确认执行', () => {
        const action = pendingAction; pendingAction = null; notice = '';
        action === 'activate' ? activate() : transfer();
      }, 'btn-primary'));
      content.append(confirmation);
    }
    if (config.can_manage && !config.activated_at) {
      const enable = button('启用到期移交规则', () => { pendingAction = 'activate'; render(); }, 'btn-primary'); enable.disabled = busy || !!pendingAction;
      content.append(enable);
    }
    const tabs = element('div', null, 'deadline-tabs'); tabs.setAttribute('role', 'tablist');
    Object.entries(labels).forEach(([key, label]) => {
      const btn = button(label, () => { if (!busy) { tab = key; page = 1; load(); } });
      btn.setAttribute('role', 'tab'); btn.setAttribute('aria-selected', String(tab === key)); btn.disabled = busy || !!pendingAction; tabs.append(btn);
    });
    content.append(tabs, element('p', `共 ${total} 个 · ${config.activated_at ? '启用时间 ' + timestamp(config.activated_at) : '尚未启用'}`));
    if (tab === 'history' && config.can_manage) {
      const action = button(`确认移交 ${selected.size} 个`, () => { pendingAction = 'transfer'; render(); }, 'btn-primary');
      action.disabled = busy || !!pendingAction || !selected.size || !config.activated_at; content.append(action);
    }
    const list = element('div', null, 'deadline-list');
    if (!rows.length) list.append(element('p', '暂无匹配产品'));
    rows.forEach(item => {
      const row = element('div', null, 'deadline-row');
      if (tab === 'history' && config.can_manage) {
        const check = element('input'); check.type = 'checkbox'; check.checked = selected.has(item.sku); check.disabled = busy || !!pendingAction || !config.activated_at;
        check.setAttribute('aria-label', `选择 ${item.sku}`);
        check.addEventListener('change', () => { check.checked ? selected.set(item.sku, item) : selected.delete(item.sku); render(); }); row.append(check);
      }
      const detail = element('div', null, 'deadline-product');
      const link = element('a', item.sku); link.href = '/listing-app/products.html?openDetail=1&sku=' + encodeURIComponent(item.sku);
      detail.append(link, element('span', item.product_name || ''), element('span', `开发人 ${item.developer || '待核实'}`), element('span', timingText(item)));
      if (item.transfer) detail.append(element('span', `原开发人 ${item.transfer.original_developer} · 补开周 ${item.transfer.week_start} · +1 · 移交 ${timestamp(item.transfer.transferred_at)}`));
      const status = element('strong'); ticker(status, item); detail.append(status); row.append(detail); list.append(row);
    });
    content.append(list);
    const pager = element('div', null, 'deadline-pager');
    const previous = button('上一页', () => { page--; load(); }); previous.disabled = busy || !!pendingAction || page <= 1;
    const next = button('下一页', () => { page++; load(); }); next.disabled = busy || !!pendingAction || page * 20 >= total;
    pager.append(previous, element('span', `${page} / ${Math.max(1, Math.ceil(total / 20))}`), next); content.append(pager);
  }
  async function open() {
    pendingAction = null; notice = ''; dialog.showModal(); page = 1; await load();
  }
  function mount(options) {
    api = options.request; refreshProducts = options.refreshProducts;
    banner = document.getElementById('artworkDeadlineBanner');
    dialog = document.getElementById('artworkDeadlineDialog');
    content = dialog.querySelector('.deadline-content');
    dialog.querySelector('[data-close]').addEventListener('click', () => { if (!busy) dialog.close(); });
    dialog.addEventListener('cancel', e => { if (busy) e.preventDefault(); });
    loadBanner(); refreshRows(currentSkus);
    timers = [setInterval(tick, 1000), setInterval(() => {
      if (!document.hidden) { loadBanner(); refreshRows(currentSkus); }
    }, 60000)];
    root.addEventListener('pagehide', () => timers.forEach(clearInterval), { once: true });
  }
  root.ArtworkDeadlines = { mount, refreshRows, countdown };
})(typeof window !== 'undefined' ? window : globalThis);
