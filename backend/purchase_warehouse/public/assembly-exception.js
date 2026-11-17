/* 组装后补报与旧质检中的实点差额表单独立；只写独立补报接口。 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const params = new URLSearchParams(location.search);
  const positive = value => /^\d+$/.test(String(value || '')) && Number(value) > 0 ? Number(value) : null;
  const unitId = positive(params.get('unit'));
  const readonlyReportId = positive(params.get('report'));
  let requestedRound = positive(params.get('round'));
  const base = `/api/purchase-warehouse/qc/units/${unitId}/assembly-exceptions`;
  const roleNames = {qc:'质检复核',purchase:'采购跟进',ops:'运营跟进'};
  let context = null, draft = null, storageKey = '', photoSlots = [], ownerOptions = [], busy = false, contextLoading = false, loadingToken = 0;
  const show = (id, visible) => {$(id).hidden = !visible;};
  const message = (id, text, tone = '') => {$(id).textContent = text; $(id).className = 'notice' + (tone ? ' ' + tone : ''); show(id, !!text);};
  const facts = rows => rows.map(([key,value]) => `<dt>${esc(key)}</dt><dd>${esc(value ?? '未记录')}</dd>`).join('');
  const time = value => value ? String(value).replace('T',' ').slice(0,16) : '时间未记录';
  const keyOf = item => JSON.stringify([item.order_sn,Number(item.item_id)]);
  const selectedChild = () => (context?.children || []).find(c => c.sku === draft?.child);
  const selectedPurchase = () => (selectedChild()?.purchase_items || []).find(p => keyOf(p) === draft?.purchase);
  const locked = () => busy || contextLoading || ['pending','uncertain','retryable'].includes(draft?.phase);
  function errorText(data, status) {
    if(status === 401) return '登录已过期，输入仍保留。请重新登录后回到本页。';
    if(status === 403) return '当前账号无权办理这笔登记。异常须由有质检权限的人员核对登记，输入仍保留。';
    const detail = data?.detail;
    if(typeof detail === 'string') return detail;
    if(detail?.message) return detail.message;
    if(Array.isArray(detail)) return detail.slice(0,3).map(x => x.msg || '字段格式有误').join('；');
    return `读取或保存失败（${status}），请稍后重试。`;
  }
  async function request(method, path, body) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(),20000);
    const headers = {}, token = typeof AUTH !== 'undefined' ? AUTH.getToken() : '';
    if(token) headers.Authorization = 'Bearer ' + token;
    if(body !== undefined) headers['Content-Type'] = 'application/json';
    try {
      // URL 对象避开旧 helper 的401自动跳页，明确显示错误并保留本页草稿。
      const response = await fetch(new URL(path,location.origin),{method,credentials:'include',headers,signal:controller.signal,...(body === undefined ? {} : {body:JSON.stringify(body)})});
      let data = null; try {data = await response.json();} catch(e) {}
      if(!response.ok) {const error = new Error(errorText(data,response.status)); error.status = response.status; error.detail = data?.detail; throw error;}
      if(!data) throw new Error('未收到可确认的登记回执，请先查询这次结果。');
      return data;
    } finally {clearTimeout(timer);}
  }
  function freshDraft() {
    return {unit_id:unitId,inspection_round:context.unit.inspection_round,assembly_round_id:context.assembly_round_id,
      child:'',purchase:'',qty:'',sets:'',owner:'',role:'',detail:'',photos:[],request_id:null,body:null,phase:'draft'};
  }
  function persist() {
    if(!draft || !storageKey) return false;
    if(readonlyReportId) return true;
    draft.photos = photoSlots.filter(p => p.url).map(p => p.url);
    try {sessionStorage.setItem(storageKey,JSON.stringify(draft)); return true;}
    catch(e) {message('formMessage','浏览器无法保留登记凭据。请启用本站会话存储后再登记，当前输入请先保留。','error'); return false;}
  }
  function uuid() {
    if(crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(x => x.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  function fieldValues() {
    if(!draft) return;
    draft.qty = $('missingQuantity').value; draft.sets = $('affectedSets').value;
    draft.owner = $('ownerSelect').value; draft.role = $('ownerRole').value; draft.detail = $('detail').value;
  }
  function sameScope(report) {
    const purchase = selectedPurchase();
    // context已按已核实轮次取报告；未关联组装的旧报告也必须让质检核对，不能再次滤掉。
    return purchase && report.child_sku === draft.child && report.order_sn === purchase.order_sn && Number(report.item_id) === Number(purchase.item_id);
  }
  function selectedLegacy(item) {
    const purchase = selectedPurchase();
    return purchase && item.sku === draft.child && item.order_sn === purchase.order_sn && Number(item.item_id) === Number(purchase.item_id);
  }
  function renderLegacy(target, entries) {
    $(target).innerHTML = entries.map(item => `<div class="report-row"><b>原质检异常 #${esc(item.exception_id)} · ${esc(item.sku)}</b><div>${esc(item.quantity_label || '旧单数量仅供核对，不代表本次短缺')}</div><button type="button" data-legacy="${esc(item.exception_id)}">查看原质检异常</button></div>`).join('');
    $(target).querySelectorAll('[data-legacy]').forEach(button => button.onclick = () => {
      const item = (context.related_legacy_exceptions || []).find(r => String(r.exception_id) === button.dataset.legacy);
      if(!item) return;
      $('receiptTitle').textContent = '查看原质检异常（历史）';
      $('receiptFacts').innerHTML = facts([['异常单',`#${item.exception_id}`],['原货品',item.sku],['采购单',item.order_sn],['原单数量',item.quantity_label || '旧单数量仅供核对'],['异常类型',item.exception_type || '未记录'],['原单说明',item.exception_detail || '未记录'],['登记人',item.reported_by_name || item.reported_by_label || '未记录'],['登记时间',time(item.reported_at)],['处理负责人',item.owner_name || '未记录'],['状态',item.status || '未记录']]);
      message('notificationMessage','这是原质检异常，只供核对。旧单累计数量可能包含其他类型或发现范围，不能直接当成本次已报短缺。','warning');
      show('reportForm',false); show('receiptSection',true); $('originalUnit').href = `./qc-workbench.html?unit=${unitId}`;
      $('receiptSection').scrollIntoView({block:'start'});
    });
  }
  function renderReports(target, reports) {
    $(target).innerHTML = reports.map(r => `<div class="report-row"><b>异常 #${esc(r.exception_id)} · ${esc(r.child_sku)}</b><div>${r.assembly_round_id ? '原组装记录 #' + esc(r.assembly_round_id) : '组装记录未关联，先核对发现范围'} · 已报短缺 ${esc(r.missing_quantity)} 个采购单位 · 登记人 ${esc(r.reported_by_name || '未记录')} · 处理负责人 ${esc(r.owner_name || '未记录')}</div><button type="button" data-report="${esc(r.report_id)}">查看这次登记</button></div>`).join('');
    $(target).querySelectorAll('[data-report]').forEach(button => button.onclick = () => {
      const report = (context.reports || []).find(r => String(r.report_id) === button.dataset.report);
      if(report) displayReceipt(report,false);
    });
  }
  function renderOwners() {
    const role = draft.role;
    $('ownerRole').innerHTML = '<option value="">请选择处理分工</option>' + (context.owner_roles || []).map(r => `<option value="${esc(r)}">${esc(roleNames[r] || r)}</option>`).join('');
    $('ownerRole').value = role;
    const options = [...ownerOptions], kept = draft.owner_candidate;
    if(kept && String(kept.user_id) === String(draft.owner) && !options.some(o => o.user_id === kept.user_id && o.role === kept.role)) options.push({...kept,from:'上次已选，登记时重新核验'});
    const choices = options.filter(o => !role || !o.role || o.role === role);
    $('ownerSelect').innerHTML = '<option value="">请选择具体处理人</option>' + choices.map(o => `<option value="${esc(o.user_id)}" data-role="${esc(o.role || '')}">${esc(o.name)}${o.role ? ' · ' + esc(roleNames[o.role] || o.role) : ''}${o.from ? ' · ' + esc(o.from) : ''}</option>`).join('');
    $('ownerSelect').value = draft.owner;
    if(!$('ownerSelect').value) draft.owner = '';
  }
  function renderScope() {
    $('childOptions').innerHTML = (context.children || []).map(c => `<label class="check"><input type="radio" name="child" value="${esc(c.sku)}"${draft.child === c.sku ? ' checked' : ''}${!c.can_report ? ' disabled' : ''}><span><b>${esc(c.sku)} · ${esc(c.product_name || '')}</b><small>${c.rate ? '每套需 ' + esc(c.rate) + ' 个采购单位' : '配比未确认'}${c.order_sns?.length ? ' · ' + c.order_sns.map(esc).join('／') : ''}</small>${c.blocked_reason ? `<small>${esc(c.blocked_reason)}</small>` : ''}</span></label>`).join('');
    $('childOptions').querySelectorAll('input').forEach(input => input.onchange = () => {
      if(locked()) return;
      fieldValues(); draft.child = input.value; draft.purchase = ''; draft.qty = ''; draft.sets = ''; draft.owner = ''; draft.role = ''; draft.owner_candidate = null;
      $('additional').checked = false; message('formMessage',''); renderForm(); persist();
    });
    const child = selectedChild(), purchases = child?.purchase_items || [];
    if(purchases.length === 1 && !draft.purchase) draft.purchase = keyOf(purchases[0]);
    $('purchaseSelect').innerHTML = '<option value="">请核对该子件的采购明细</option>' + purchases.map(p => `<option value="${esc(keyOf(p))}">${esc(p.order_sn)} · ${esc(p.sku)}${p.product_name ? ' · ' + esc(p.product_name) : ''}</option>`).join('');
    $('purchaseSelect').value = draft.purchase;
    show('purchaseBox',!!child); message('childMessage',child && !child.can_report ? child.blocked_reason || '该子件采购资料尚未确认，请先核对。' : '','warning');
    const reports = (context.reports || []).filter(sameScope), legacy = (context.related_legacy_exceptions || []).filter(selectedLegacy);
    show('existingBox',reports.length > 0 || legacy.length > 0); renderReports('existingList',reports); renderLegacy('existingLegacy',legacy);
    if(!reports.length && !legacy.length) $('additional').checked = false;
  }
  function refreshControls() {
    const held = locked(), reports = (context?.reports || []).filter(sameScope), legacy = (context?.related_legacy_exceptions || []).filter(selectedLegacy);
    $('fields').disabled = held; $('roundSelect').disabled = held || !!readonlyReportId;
    const pendingPhotos = photoSlots.some(p => !p.url);
    const retryable = draft?.phase === 'retryable' && !!draft.body;
    $('submitReport').disabled = !!readonlyReportId || busy || (!retryable && (held || !context?.can_report || pendingPhotos || ((reports.length > 0 || legacy.length > 0) && !$('additional').checked)));
    $('submitReport').textContent = busy ? '正在登记…' : retryable ? '重试本次登记' : held ? '先查询这次登记结果' : '登记补报';
    show('lookupRequest',['pending','uncertain','retryable'].includes(draft?.phase)); $('lookupRequest').disabled = busy;
    const child = selectedChild(), n = Number($('missingQuantity').value);
    $('setsHint').textContent = child?.rate && n > 0 ? `按每套 ${child.rate} 个采购单位核对；短缺 ${n} 个。影响套数须按实际组装情况确认，不能把不足一组四舍五入。` : '数量未核实就先核对，不用采购总量反推本次短缺。';
  }
  function renderForm() {
    $('registrar').textContent = `${context.registrar.name || '当前登录质检员'}（当前账号）`;
    renderScope(); renderOwners();
    $('missingQuantity').value = draft.qty; $('affectedSets').value = draft.sets; $('detail').value = draft.detail;
    renderPhotos(); refreshControls();
  }
  async function loadContext(round = requestedRound, restore = false) {
    const token = ++loadingToken;
    contextLoading = true;
    show('reportForm',false); show('contextSection',false); show('receiptSection',false); refreshControls();
    message('pageMessage','正在核对原货品和组装记录…'); show('pageActions',false);
    try {
      const search = new URLSearchParams(); if(round) search.set('assembly_round_id',String(round));
      const got = await request('GET',base + '/context' + (search.size ? '?' + search : ''));
      if(token !== loadingToken) return;
      context = got; requestedRound = round;
      if(!context.registrar?.user_id || !context.unit?.id) throw new Error('原货品或登记人资料不完整，请重新读取。');
      storageKey = `warehouse.assembly-exception.v1:${context.registrar.user_id}:${unitId}`;
      let previous = null; if(restore && !readonlyReportId) {try {previous = JSON.parse(sessionStorage.getItem(storageKey) || 'null');} catch(e) {}}
      if(previous && (previous.unit_id !== unitId || previous.inspection_round !== context.unit.inspection_round)) previous = null;
      const recovering = previous?.request_id && ['pending','uncertain','retryable'].includes(previous.phase);
      if(previous && !recovering && previous.assembly_round_id !== context.assembly_round_id) {
        if(previous.assembly_round_id && !round) {await loadContext(previous.assembly_round_id,true); return;}
        if(round && round !== previous.assembly_round_id) previous = null;
        else {context.can_report = false; context.blocked_reason = '原草稿的组装关联尚未核实，内容仍保留。请先核对原记录，不自动改挂其它轮次。';}
      }
      // 待确认凭据优先于当前轮次资料：即使旧轮已无法还原，也先查原请求，绝不换UUID。
      draft = previous || freshDraft();
      if(context.assembly_round_id) {const url = new URL(location.href); url.searchParams.set('round',String(context.assembly_round_id)); history.replaceState(null,'',url);}
      photoSlots = (draft.photos || []).map(url => ({url}));
      ownerOptions = [...(context.owner_options?.suggested || []),...(context.owner_options?.matches || [])];
      $('unitTitle').textContent = `${context.unit.target_sku || '原货品'} · ${context.unit.target_product_name || ''}`;
      $('unitFacts').innerHTML = facts([['原质检单元',`#${context.unit.id} · 质检第 ${context.unit.inspection_round} 轮`],['采购计划',context.unit.plan_sn || '未记录'],['原质检状态',context.unit.status],['原入库',context.unit.inbound_quantity == null ? '未记录' : `${context.unit.inbound_quantity} 套`],['原记录','已有质检、组装和入库结果保持不变']]);
      $('roundSelect').innerHTML = '<option value="">请核对并选择原组装记录</option>' + (context.assembly_rounds || []).map(r => `<option value="${esc(r.id)}">${esc(r.board_no)} · ${esc(time(r.started_at || r.finished_at))} · ${esc(r.status || '')}</option>`).join('');
      $('roundSelect').value = String(context.assembly_round_id || '');
      $('roundSelect').parentElement.hidden = !!context.assembly_round_unlinked;
      $('roundHint').textContent = context.assembly_round_unlinked ? '组装记录未关联：本次保留原质检记录，不要求补组装打卡，也不编造当前板号或组装轮次。' : context.assembly_round_id ? '已按原货品核对这次组装。换一轮须重新核对，不能默认最新记录。' : '请对照原组装纸选择本次记录；资料不完整时先核对，不猜第一轮或最新一轮。';
      renderReports('roundReports',context.reports || []); renderLegacy('legacyReports',context.related_legacy_exceptions || []); show('contextSection',true); show('receiptSection',false);
      show('reportForm',!!context.can_report || !!recovering); renderForm();
      message('pageMessage',context.can_report ? '由质检核对后登记；只记录本次新发现的实际短缺。' : context.blocked_reason || '请先核对原组装记录及子件采购资料。',context.can_report ? '' : 'warning');
      if(readonlyReportId) {
        show('reportForm',false); show('backToForm',false);
        const report = (context.reports || []).find(r => Number(r.report_id) === readonlyReportId);
        if(report) displayReceipt(report,false);
        else message('pageMessage','未找到属于本轮货品的这次登记，请从原记录核对异常链接。','warning');
        return;
      }
      if(['pending','uncertain','retryable','saved'].includes(draft.phase) && draft.request_id) {draft.phase = 'uncertain'; refreshControls(); await lookup();}
      else persist();
    } catch(error) {
      if(token !== loadingToken) return;
      message('pageMessage',error.message || '读取失败，请重试。','error'); show('pageActions',true); show('reportForm',false); show('contextSection',false); show('receiptSection',false);
    } finally {if(token === loadingToken) {contextLoading = false; refreshControls();}}
  }
  function receiptValid(report) {return report && positive(report.report_id) && positive(report.exception_id) && report.unit_id === unitId;}
  function displayReceipt(report, saved) {
    if(!receiptValid(report)) throw new Error('回执信息不完整，请先查询这次登记结果。');
    $('receiptTitle').textContent = saved ? '补报已登记' : '查看原登记';
    const round = (context.assembly_rounds || []).find(r => Number(r.id) === Number(report.assembly_round_id));
    $('receiptFacts').innerHTML = facts([['异常单',`#${report.exception_id}`],['原货品',context.unit.target_sku],['组装记录',round ? `${round.board_no} · ${time(round.started_at || round.finished_at)}` : report.assembly_round_id ? `原组装记录 #${report.assembly_round_id}` : '未关联组装记录（保留原质检记录）'],['短缺子件',report.child_sku],['采购单',report.order_sn],['本次短缺',`${report.missing_quantity} 个采购单位`],['影响组装',report.affected_sets ? `${report.affected_sets} 套（核对记录）` : '未另行记录'],['登记人',report.reported_by_name || '未记录'],['登记时间',time(report.reported_at)],['处理负责人',report.owner_name || '未记录'],['处理分工',roleNames[report.owner_role] || report.owner_role || '未记录']]);
    message('notificationMessage',report.notification_status === 'created' ? '已建立跟进通知；实际送达以通知记录为准。' : '跟进通知尚未建立，请联系管理员核查。异常已经登记，不要重复补报。',report.notification_status === 'created' ? '' : 'warning');
    $('originalUnit').href = `./qc-workbench.html?unit=${unitId}`;
    show('reportForm',false); show('receiptSection',true); message('pageMessage',saved ? `异常 #${report.exception_id} 已登记，原记录保持不变。` : '正在查看原登记，登记人保留当时记录。',saved ? 'success' : '');
    if(saved) {draft.phase = 'saved'; if(!(context.reports || []).some(r => r.report_id === report.report_id)) context.reports = [...(context.reports || []),report]; persist(); renderReports('roundReports',context.reports);}
    $('receiptSection').scrollIntoView({block:'start'});
  }
  async function lookup() {
    if(busy || !draft?.request_id) return;
    busy = true; refreshControls(); message('formMessage','正在查询这次登记结果…');
    try {
      const got = await request('GET',base + '/requests/' + encodeURIComponent(draft.request_id));
      if(!got.found || !receiptValid(got.report)) throw new Error('结果尚未确认，请稍后继续查询，不要重新登记。');
      displayReceipt(got.report,true); message('formMessage','');
    } catch(error) {
      if(error.status === 404 && error.detail?.code === 'not_found') {
        draft.phase = 'retryable';
        message('formMessage','暂未查到这次登记。原凭据和内容保持不变，可继续查询，或仅重试本次登记；不另报一笔。','warning');
      }
      else {draft.phase = 'uncertain'; message('formMessage',error.message || '暂时查不到结果，请稍后再查，不要重新登记。','warning'); show('pageActions',error.status === 401 || error.status === 403);}
      persist();
    } finally {busy = false; refreshControls();}
  }
  async function submit() {
    if(!busy && !readonlyReportId && draft?.phase === 'retryable' && draft.body) {await sendDraft(); return;}
    if(locked() || readonlyReportId) return;
    fieldValues(); const purchase = selectedPurchase(), child = selectedChild();
    const matching = (context.reports || []).filter(sameScope), legacy = (context.related_legacy_exceptions || []).filter(selectedLegacy);
    let invalid = '';
    if(!context.can_report) invalid = '请先核对本次原组装记录或原质检货品。';
    else if(!child?.can_report) invalid = '请选择已核对的实际短缺子件。';
    else if(!purchase) invalid = '请核对并选择该子件对应的采购明细，不能默认第一张采购单。';
    else if(!Number.isInteger(Number(draft.qty)) || Number(draft.qty) <= 0) invalid = '请填写大于 0 的短缺数量，按该子件采购单位填写。';
    else if(draft.sets && (!Number.isInteger(Number(draft.sets)) || Number(draft.sets) <= 0)) invalid = '影响套数需为正整数；不能确定可以留空。';
    else if(!draft.owner || !draft.role) invalid = '请选择后续处理分工和具体处理负责人。';
    else if(photoSlots.some(p => !p.url)) invalid = '尚有照片未上传成功，请重试上传，或移除该照片后登记。';
    else if((matching.length || legacy.length) && !$('additional').checked) invalid = '原货品已有相关异常，请先查看。确认另有新增短缺后，只登记本次新增数。';
    if(invalid) {message('formMessage',invalid,'error'); return;}
    draft.request_id ||= uuid();
    draft.body = {request_id:draft.request_id,inspection_round:context.unit.inspection_round,assembly_round_id:context.assembly_round_id,
      child_sku:child.sku,order_sn:purchase.order_sn,item_id:purchase.item_id,missing_quantity:Number(draft.qty),
      owner_user_id:Number(draft.owner),owner_role:draft.role,photos:photoSlots.map(p => p.url),
      ...(draft.sets ? {affected_sets:Number(draft.sets)} : {}),...(draft.detail.trim() ? {exception_detail:draft.detail.trim()} : {}),
      confirmed_additional:(matching.length > 0 || legacy.length > 0) && $('additional').checked,known_report_ids:matching.map(r => r.report_id),known_legacy_exception_ids:[...new Set(legacy.map(item => item.exception_id))]};
    await sendDraft();
  }
  async function sendDraft() {
    const priorPhase = draft.phase;
    draft.phase = 'pending'; if(!persist()) {draft.phase = priorPhase; return;}
    busy = true; refreshControls(); message('formMessage','正在登记，请勿重复点击…');
    try {const got = await request('POST',base,draft.body); displayReceipt(got,true); message('formMessage','');}
    catch(error) {
      if(error.status === 409 && error.detail?.code === 'existing_reports') {context.reports = [...(context.reports || []).filter(r => !sameScope(r)),...(error.detail.reports || [])]; context.related_legacy_exceptions = [...(context.related_legacy_exceptions || []).filter(item => !selectedLegacy(item)),...(error.detail.related_legacy_exceptions || [])]; draft.phase = 'failed'; $('additional').checked = false; renderScope(); renderReports('roundReports',context.reports); renderLegacy('legacyReports',context.related_legacy_exceptions); message('formMessage','原货品已有相关异常。请先查看；确认为原已报之外的新短缺后，再填新增数量。','warning');}
      else if(error.status && error.status >= 400 && error.status < 500 && error.status !== 408 && error.detail?.code !== 'request_conflict') {draft.phase = 'failed'; message('formMessage',error.message,'error'); show('pageActions',error.status === 401 || error.status === 403);}
      else {draft.phase = 'uncertain'; message('formMessage','未确认保存结果，输入和登记凭据已保留。请先查询这次结果，不要重新登记。','warning');}
      persist();
    } finally {busy = false; refreshControls();}
  }
  function renderPhotos() {
    $('photos').innerHTML = photoSlots.map((p,i) => `<div class="photo">${p.url || p.preview ? `<img src="${esc(typeof window.localProductImage === 'function' ? window.localProductImage(p.url || p.preview,true) : p.url || p.preview)}" alt="补报现场照片">` : ''}<p>${esc(p.error || (p.url ? '已上传' : '正在上传…'))}</p>${p.error && p.file ? `<button type="button" data-photo-retry="${i}">重试上传</button>` : ''}<button type="button" data-photo-remove="${i}">移除</button></div>`).join('');
    $('photos').querySelectorAll('[data-photo-remove]').forEach(button => button.onclick = () => {if(locked()) return; const [removed] = photoSlots.splice(Number(button.dataset.photoRemove),1); if(removed.preview) URL.revokeObjectURL(removed.preview); renderPhotos(); persist(); refreshControls();});
    $('photos').querySelectorAll('[data-photo-retry]').forEach(button => button.onclick = () => uploadPhoto(photoSlots[Number(button.dataset.photoRetry)]));
  }
  async function uploadPhoto(slot) {
    if(locked() || slot.uploading) return;
    slot.uploading = true; slot.error = ''; renderPhotos(); refreshControls();
    try {
      const form = new FormData(); form.append('file',slot.file,slot.file.name || 'photo.jpg');
      const token = typeof AUTH !== 'undefined' ? AUTH.getToken() : '';
      const response = await fetch(new URL('/api/purchase-warehouse/upload',location.origin),{method:'POST',credentials:'include',headers:token ? {Authorization:'Bearer ' + token} : {},body:form});
      let data = null; try {data = await response.json();} catch(e) {}
      if(!response.ok || !data?.url) throw new Error(errorText(data,response.status));
      const photoUrl = new URL(data.url,location.origin); if(!['http:','https:'].includes(photoUrl.protocol)) throw new Error('照片地址无效，请重新上传。');
      slot.url = data.url;
    } catch(error) {slot.error = error.message || '照片上传失败，文件仍保留，可重试。';}
    finally {slot.uploading = false; renderPhotos(); persist(); refreshControls();}
  }
  async function searchOwners() {
    const q = $('ownerSearch').value.trim(); if(!q || locked()) return;
    $('searchOwner').disabled = true; $('ownerMessage').textContent = '正在查询…';
    try {
      const got = await request('GET',`/api/purchase-warehouse/qc/units/${unitId}/exception-assignees?q=${encodeURIComponent(q)}`);
      const entries = [...(context.owner_options?.suggested || []),...(got.suggested || []),...(got.matches || [])];
      ownerOptions = entries.filter((o,i) => entries.findIndex(v => v.user_id === o.user_id && v.role === o.role) === i);
      renderOwners(); $('ownerMessage').textContent = got.matches?.length ? '请核对姓名及处理分工后选择。' : '未找到匹配人员，请换姓名查询。';
    } catch(error) {$('ownerMessage').textContent = error.message;}
    finally {$('searchOwner').disabled = false;}
  }
  $('submitReport').onclick = submit; $('lookupRequest').onclick = lookup;
  $('reloadContext').onclick = () => loadContext(requestedRound,true);
  $('roundSelect').onchange = async () => {
    if(locked() || readonlyReportId) return;
    const value = positive($('roundSelect').value);
    if(draft && (draft.child || draft.qty || draft.owner || photoSlots.length) && !confirm('切换组装记录将清除当前未登记内容。请先确认原组装纸；是否切换？')) {$('roundSelect').value = String(context.assembly_round_id || ''); return;}
    draft = null; photoSlots = []; await loadContext(value,false);
  };
  $('purchaseSelect').onchange = () => {if(locked()) return; draft.purchase = $('purchaseSelect').value; $('additional').checked = false; renderScope(); persist(); refreshControls();};
  ['missingQuantity','affectedSets','detail'].forEach(id => $(id).oninput = () => {fieldValues(); persist(); refreshControls();});
  $('ownerRole').onchange = () => {fieldValues(); draft.owner = ''; draft.owner_candidate = null; renderOwners(); persist();};
  $('ownerSelect').onchange = () => {const option = $('ownerSelect').selectedOptions[0]; draft.owner = $('ownerSelect').value; if(option?.dataset.role) draft.role = option.dataset.role; const chosen = ownerOptions.find(o => String(o.user_id) === draft.owner && (!o.role || o.role === draft.role)) || (String(draft.owner_candidate?.user_id) === draft.owner ? draft.owner_candidate : null); draft.owner_candidate = chosen ? {...chosen} : null; renderOwners(); persist();};
  $('searchOwner').onclick = searchOwners; $('ownerSearch').onkeydown = event => {if(event.key === 'Enter') {event.preventDefault(); searchOwners();}};
  $('additional').onchange = () => {if($('additional').checked) {draft.qty = ''; $('missingQuantity').value = ''; draft.request_id = null; draft.body = null; draft.phase = 'draft';} persist(); refreshControls();};
  $('backToForm').onclick = () => {show('receiptSection',false); if(draft.phase === 'saved') {draft = freshDraft(); photoSlots = []; $('additional').checked = false; renderForm(); persist();} show('reportForm',!!context.can_report);};
  $('cameraPhoto').onclick = () => $('cameraInput').click(); $('choosePhoto').onclick = () => $('photoInput').click();
  ['cameraInput','photoInput'].forEach(id => $(id).onchange = () => {
    if(locked()) return;
    const files = [...($(id).files || [])];
    if(photoSlots.length + files.length > 10) {message('formMessage','现场照片最多 10 张，已选照片仍保留，请减少本次选择。','warning'); $(id).value = ''; return;}
    for(const file of files) {const slot = {file,preview:URL.createObjectURL(file),url:'',error:''}; photoSlots.push(slot); uploadPhoto(slot);}
    $(id).value = '';
  });
  if(params.get('from') === 'assembly') {$('backLink').href = '/#/warehouse-admin/assembly-records'; $('backLink').textContent = '‹ 返回组装记录';}
  else if(params.get('from') === 'records') {$('backLink').href = '/#/warehouse-qc/records'; $('backLink').textContent = '‹ 返回质检记录';}
  if(unitId) loadContext(requestedRound,true);
  else {message('pageMessage','缺少可核实的原货品，请从质检记录、组装记录的具体货品，或扫码后的原任务进入。','warning'); show('pageActions',true);}
})();
