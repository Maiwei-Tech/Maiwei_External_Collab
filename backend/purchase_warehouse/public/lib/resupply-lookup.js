/* 只读补发资料，与现场实物分开；不会登记、关联、取件或推进质检。 */
(function (root) {
  'use strict';
  const BASE = '/api/purchase-warehouse/exception-center/resupply-lookup';
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }
  function time(value) { return value ? String(value).replace('T', ' ').slice(0, 16) : '时间未记录'; }
  function detailHref(row) {
    if (!row.can_view_detail || !Number.isSafeInteger(row.exception_id) || row.exception_id <= 0) return '';
    const path = '/#/warehouse-confirmation/index?tab=exception&id=' + row.exception_id;
    return row.detail_url === path ? path : '';
  }
  function complete(data) {
    return !!data && data.complete === true && !data.truncated
      && ['logistics','legacy','history','packages'].every(key => data.availability?.[key] === 'available')
      && !(data.warnings || []).length;
  }
  async function read(q, offset, signal) {
    const response = await fetch(BASE + '?q=' + encodeURIComponent(q) + '&limit=20&offset=' + (offset || 0), {credentials:'include', signal});
    let data;
    try { data = await response.json(); } catch (_) { throw new Error('补发资料回包不完整，请重试'); }
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '补发资料暂时读取失败，请重试');
    return data;
  }
  function packageHtml(pack, confirmed, goods = []) {
    const reviewed = goods.filter(g => g.package_id === pack.package_id && !g.needs_review).map(g => g.sku);
    return '<li><b>' + esc(pack.logistics_no || '箱号未记录') + '</b><span>'
      + esc(pack.status || '状态未记录') + ' · ' + esc(pack.staging_location || '位置未标')
      + ' · 收货 ' + esc(time(pack.received_at)) + '</span>'
      + (reviewed.length ? '<span>' + esc(reviewed.join('、')) + ' 已有补发归属；只确认所列货品，不代表整箱或全部数量。</span>' : pack.relation_label ? '<span>' + esc(pack.relation_label) + '</span>' : '')
      + (pack.matched_tracking_no ? '<span>号码依据：' + esc(pack.matched_tracking_no) + '</span>' : '')
      + ((!confirmed || pack.needs_review) && !reviewed.length ? '<span class="resupply-review">补发归属待核对，不据同号认定本票已到货。</span>' : '')
      + '</li>';
  }
  function recordHtml(row, canWork = false) {
    const old = row.matched_on === 'historical_tracking_no';
    const title = [row.order_sn || '采购单未记录', row.sku || 'SKU未记录'].join(' · ');
    let html = '<article class="resupply-record" data-resupply-key="' + esc(row.key) + '"><h4>' + esc(title) + '</h4>'
      + (row.product_name ? '<p>' + esc(row.product_name) + '</p>' : '')
      + '<p>异常 #' + esc(row.exception_id) + ' · ' + esc(row.exception_status || '状态未记录')
      + ' · 原意见 ' + esc(row.resolution_status || '状态未记录') + '</p>';
    if (old) html += '<p class="resupply-review">命中旧号码：' + esc((row.historical_tracking_nos || []).join(' / ')) + '。以下显示当前记录，不能按旧号自动关联。</p>';
    if (row.cancelled) html += '<p class="resupply-review">这票物流记录已取消，保留原资料供核对。</p>';
    if (row.resupply_decision === false) html += '<p class="resupply-review">当前意见未安排补发，原物流事实仍保留。</p>';
    html += '<p><b>' + (row.source === 'legacy_reference' ? '旧记录参考：' : '物流号码：') + esc(row.tracking_no || '单号待提供') + '</b></p>'
      + '<p>补发说明：' + esc(row.note || '未填写') + '</p>'
      + '<p>本票安排补发：' + (row.planned_quantity == null ? '数量未记录' : esc(row.planned_quantity) + ' 个采购单位') + '（计划量，不是实收或已检）</p>'
      + '<p class="resupply-muted">记录人 ' + esc(row.recorded_by || '未记录') + ' · ' + esc(time(row.recorded_at)) + '</p>';
    for (const note of row.notes || []) html += '<p class="resupply-muted">' + esc(note) + '</p>';
    const saved = row.confirmed_packages || [], candidates = row.same_number_candidates || [];
    const goods = row.confirmed_goods || [];
    if (goods.length) html += '<h5>已记录的补发实物归属</h5><ul>' + goods.map(g => '<li><b>' + esc(g.sku) + ' · ' + esc(g.logistics_no || '原箱号未记录') + '</b><span>' + (g.needs_review ? '原归属已有更正，需核对。' : '归属已核对；查看具体批次再继续，不用重复关联。') + '</span></li>').join('') + '</ul>';
    if (saved.length) html += '<h5>原意见已有收货关联</h5><p class="resupply-muted">不代表这张新物流票已到齐或本票范围已核对。</p><ul>' + saved.map(p => packageHtml(p, true)).join('') + '</ul>';
    if (candidates.length) html += '<h5>同号收货线索 · ' + (goods.some(g => !g.needs_review) ? '按货品核对' : '归属待核对') + '</h5><ul>' + candidates.map(p => packageHtml(p, false, goods)).join('') + '</ul>';
    if (!saved.length && !candidates.length) html += '<p class="resupply-muted">' + (row.package_lookup_complete ? '尚未匹配到收货记录；不能据此判断实物没有到仓。' : '收货关联本次未读全，请重试核对。') + '</p>';
    const href = detailHref(row);
    if (href) html += '<a class="resupply-link" href="' + esc(href) + '">查看原异常 →</a>';
    if (canWork) html += '<button type="button" class="resupply-link" data-resupply-work="' + esc(row.resolution_id) + '">接着处理这条补发 →</button>';
    return html + '</article>';
  }
  function create(options) {
    const element = options.element;
    const request = options.request || read;
    let serial = 0, controller = null, q = '', rows = [], data = null, error = '', loading = false, current = () => true;
    function render() {
      element.hidden = false;
      let html = '<section class="resupply-lookup" aria-label="采购补发资料"><h3>采购补发资料</h3>';
      html += '<p class="resupply-muted">' + (options.onWork ? '先核对采购单和货品；办理实物请点“接着处理这条补发”，已有归属不用重新关联。' : '先核对采购单和货品；这里只查看物流资料，不登记来货、取件或确认收货。') + '</p>';
      if (loading) html += '<p role="status">正在读取补发资料…</p>';
      if (error) html += '<p class="resupply-review" role="alert">' + esc(error) + '。尚未确认是否有补发资料，不代表没有补发。</p><button type="button" class="resupply-retry" data-resupply-retry>重试补发资料</button>';
      if (data) {
        const warnings = data.warnings || [];
        if (data.scope === 'mine') html += '<p class="resupply-muted">当前只显示权限范围内指派给你的补发资料。</p>';
        html += '<p>本次显示 ' + rows.length + ' 条补发资料' + (data.total_complete && data.total != null ? ' · 共匹配 ' + esc(data.total) + ' 条' : ' · 总量未确认') + '，不是到货箱数。</p>';
        if (!complete(data)) html += '<p class="resupply-review">本次资料未读全或尚未全部显示；已有记录保留，不能据此判断没有其它补发。</p>';
        for (const warning of warnings) html += '<p class="resupply-muted">' + esc(warning) + '</p>';
        if (!rows.length) html += '<p class="resupply-muted">' + (complete(data) ? '本次未查到相关补发资料；可核对完整单号，或改用采购单／SKU查询。' : '补发资料暂时无法完整确认，请重试或联系原异常负责人核对。') + '</p>';
        html += rows.map(row => recordHtml(row, !!options.onWork)).join('');
        if (data.more && !loading && !error) html += '<button type="button" class="resupply-retry" data-resupply-more>加载更多补发资料</button>';
      }
      element.innerHTML = html + '</section>';
      element.querySelector('[data-resupply-retry]')?.addEventListener('click', () => load(q));
      element.querySelector('[data-resupply-more]')?.addEventListener('click', () => load(q, {append:true}));
      element.querySelectorAll('[data-resupply-work]').forEach(button => button.addEventListener('click', () => options.onWork(Number(button.dataset.resupplyWork))));
    }
    async function load(query, settings) {
      const opts = settings || {}, append = !!opts.append, token = ++serial;
      if (controller) controller.abort();
      controller = new AbortController();
      q = String(query || '').trim(); current = opts.isCurrent || current;
      if (!append) { rows = []; data = null; }
      error = ''; loading = true; render();
      try {
        const got = await (opts.response || request(q, append ? rows.length : 0, controller.signal));
        if (token !== serial || !current()) return;
        data = got;
        rows = [...new Map((append ? rows.concat(got.records || []) : got.records || []).map(row => [row.key, row])).values()];
      } catch (e) {
        if (token !== serial || !current()) return;
        error = e && e.message || '补发资料读取失败';
      } finally {
        if (token === serial && current()) { loading = false; render(); }
      }
    }
    function clear() {
      serial++; if (controller) controller.abort();
      rows = []; data = null; q = ''; error = ''; loading = false; current = () => true;
      element.innerHTML = ''; element.hidden = true;
    }
    return {load, clear};
  }
  root.WarehouseResupplyLookup = {read, create, complete, recordHtml, detailHref};
})(typeof window !== 'undefined' ? window : globalThis);
