/* 采购意见下的质检回复与实际结果。收到意见不代替实际办理，不触发领星库存操作。 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const params = new URLSearchParams(location.search), rid = Number(params.get('resolution'));
  if(params.get('embedded') === '1') document.documentElement.classList.add('embedded');
  if(params.get('embedded') === '1' && window.parent !== window) {
    try {
      const syncTheme = () => document.documentElement.classList.toggle('dark',window.parent.document.documentElement.classList.contains('dark'));
      syncTheme(); new MutationObserver(syncTheme).observe(window.parent.document.documentElement,{attributes:true,attributeFilter:['class']});
    } catch(e) {}
  }
  const base = `/api/purchase-warehouse/exception-center/resolutions/${rid}/warehouse`;
  let key = null, recordingUser = null, otherAccountPending = false;
  const ownerKey = `warehouse-opinion:${rid}:pending-owner`;
  const actionNames = {receive:'已收到意见',blocked:'暂时处理不了',result:'记录处理结果',assign:'办理人变更',undo:'撤销记录',correct:'更正记录'};
  let context = null, busy = false, loading = false, generation = 0, storageFailed = false, storageReadFailed = false, readFailed = false, requestedDomainConsumed = false;
  const freshDraft = () => ({scope:'',quantity:'',badQuantity:false,handler:'',at:'',note:'',mode:null,target:null,source:'warehouse',domain:'warehouse',assignee:'',pending:null,actualDraft:null});
  let draft = freshDraft();
  const show = (id, visible) => {$(id).hidden = !visible;};
  const time = value => value ? String(value).replace('T',' ').slice(0,16) : '未记录';
  const facts = rows => rows.map(([label,value]) => `<dt>${esc(label)}</dt><dd>${esc(value ?? '未记录')}</dd>`).join('');
  function message(id, text, tone = '') {$(id).textContent = text; $(id).className = 'notice' + (tone ? ' ' + tone : ''); show(id,!!text);}
  function uuid() {
    if(crypto.randomUUID) return crypto.randomUUID();
    const data = crypto.getRandomValues(new Uint8Array(16)); data[6] = (data[6]&15)|64; data[8] = (data[8]&63)|128;
    const h = [...data].map(x => x.toString(16).padStart(2,'0')).join('');
    return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
  }
  function persist() {
    try {
      if(!key) return false;
      sessionStorage.setItem(key,JSON.stringify(draft));
      if(draft.pending) sessionStorage.setItem(ownerKey,String(recordingUser));
      else if(sessionStorage.getItem(ownerKey) === String(recordingUser)) sessionStorage.removeItem(ownerKey);
      storageFailed = false; return true;
    }
    catch(e) {storageFailed = true; message('operationMessage','浏览器暂时无法保留本次内容，尚未发送。请保持本页，恢复浏览器存储后再试。','error'); return false;}
  }
  function restoreForUser(user) {
    if(recordingUser === user.user_id && !storageReadFailed) return;
    recordingUser = user.user_id; key = `warehouse-opinion:${rid}:user:${recordingUser}`; draft = freshDraft();
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) || 'null');
      if(saved && typeof saved === 'object') draft={...draft,...saved};
      const owner = sessionStorage.getItem(ownerKey);
      storageFailed=false;storageReadFailed=false;
      otherAccountPending = !!owner && owner !== String(recordingUser);
      if(otherAccountPending) message('operationMessage','本设备其他账号还有一次结果未核对。请切回原账号核对；本账号不会显示或重发原账号填写的内容。','warning');
      else if(draft.pending) message('operationMessage','这次操作的结果尚未核对，原内容保留。请先核对上次结果。','warning');
    } catch(e) {storageFailed=true;storageReadFailed=true;message('operationMessage','无法读取本账号保留的操作，请先恢复浏览器存储，再办理。','error');}
  }
  function readFields(fromInput = false) {
    draft.scope = $('resultChoice').value; draft.quantity = $('resultQuantity').value;
    draft.badQuantity = !!$('resultQuantity').validity?.badInput || (!fromInput && draft.badQuantity);
    draft.handler = $('actualHandler').value; draft.at = $('actualTime').value; draft.note = $('resultNote').value;
    if(draft.source === 'lingxing_manual') draft.domain = $('manualDomain').value;
  }
  function fillFields() {
    $('resultChoice').value = draft.scope; $('resultQuantity').value = draft.quantity;
    $('actualHandler').value = draft.handler; $('actualTime').value = draft.at; $('resultNote').value = draft.note;
  }
  function locked() {return busy || loading || storageFailed || readFailed || otherAccountPending || !!draft.pending;}
  function editorAllowed() {
    if(!context || !draft.mode) return false;
    if(draft.mode === 'correct') return !!context.history?.find(event=>event.id === draft.target && event.can_undo);
    if(draft.mode === 'assign') return !!context.capabilities.can_assign;
    if(draft.mode === 'blocked') return !!context.capabilities.can_reply;
    return draft.source === 'lingxing_manual' ? manualDomains().length > 0 : !!context.capabilities.can_result;
  }
  function updateLocks() {
    $('resultFields').disabled = locked() || !editorAllowed();
    document.querySelectorAll('[data-action]').forEach(button => button.disabled = locked());
    $('cancelResult').disabled = locked(); $('saveResult').disabled = locked() || !editorAllowed();
    $('manualDomain').disabled = draft.mode === 'correct';
    $('reloadContext').disabled = busy; $('lookupRequest').disabled = busy || loading || otherAccountPending || readFailed;
    $('retryRequest').disabled = busy; $('refreshConflict').disabled = busy;
    show('pendingActions',!!draft.pending);
    show('retryRequest',draft.pending?.phase === 'retryable');
    show('refreshConflict',draft.pending?.phase === 'conflict_verified');
    show('storageActions',storageFailed); $('retryStorage').disabled=busy || loading;
  }
  function errorText(body,status) {
    if(status === 401) return '登录已过期，填写内容仍保留。请重新登录后回到原记录。';
    if(status === 403) return '当前账号无权办理这条意见，原记录与填写内容保留。';
    if(typeof body?.detail === 'string') return body.detail;
    if(Array.isArray(body?.detail)) return body.detail.map(x => x.msg || '内容格式有误').slice(0,3).join('；');
    return `读取或保存失败（${status}）`;
  }
  async function request(method,path,body) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(),20000);
    const headers = {}, token = typeof AUTH !== 'undefined' ? AUTH.getToken() : '';
    if(token) headers.Authorization = 'Bearer ' + token;
    if(body !== undefined) headers['Content-Type'] = 'application/json';
    try {
      const response = await fetch(new URL(path,location.origin),{method,headers,credentials:'include',signal:controller.signal,...(body === undefined ? {} : {body:JSON.stringify(body)})});
      let data = null; try {data = await response.json();} catch(e) {}
      if(!response.ok) {const error = new Error(errorText(data,response.status)); error.status = response.status; throw error;}
      if(!data) throw new Error('未收到可确认的回执');
      return data;
    } finally {clearTimeout(timer);}
  }
  function summaryOf(r) {
    const ret = r.return_decision ? `退货${r.return_method ? '（' + r.return_method + '）' : ''}` : '不退货';
    return [ret,r.resupply_decision ? '供应商补发' : '不补发',r.goods_disposition || '实物去向未记录'].join(' · ');
  }
  function addAction(container,action,label,extra = {}) {
    const b = document.createElement('button'); b.type = 'button'; b.dataset.action = action; b.textContent = label;
    if(extra.primary) b.className = 'primary'; b.onclick = () => onAction(action,extra); container.append(b);
  }
  function manualDomains() {
    return (context?.capabilities.allowed_manual_domains || []).filter(domain => draft.mode === 'correct' || context.handoff.domain_results?.[domain] !== 'done');
  }
  function render() {
    if(!context) return;
    const e = context.exception, r = context.resolution, h = context.handoff, c = context.capabilities;
    $('goodsTitle').textContent = [e.sku,e.product_name].filter(Boolean).join(' · ') || '原异常货品';
    const decision = h.decision || {}, scopeQuantity = Object.prototype.hasOwnProperty.call(decision,'scope_quantity') ? decision.scope_quantity : r.quantity;
    $('goodsFacts').innerHTML = facts([['原异常',`#${e.id} · ${e.status}`],['采购单',e.order_sn],[decision.scope_is_remaining ? '本次意见对应余货' : '本条意见范围',scopeQuantity == null ? '数量未确认，按当前意见核对实物' : `${scopeQuantity} 个原采购单位`]]);
    $('opinionText').textContent = summaryOf(r) + (r.warehouse_instruction ? '\n现场办理说明：' + r.warehouse_instruction : '');
    $('opinionTime').textContent = '采购意见记录时间：' + time(h.decision_updated_at || r.created_at);
    $('peopleFacts').innerHTML = facts([['原登记质检',e.reporter_name],['当前办理人',h.assignee?.name || '尚未接手']]);
    const reply = h.reply_status === 'received' ? '已收到意见' : h.reply_status === 'blocked' ? '暂时处理不了' : '尚未回复收到';
    const result = h.needs_scope_review ? '已保留现场记录，范围待与采购核对' : h.result_status === 'done' ? '本条仓库现场事项已记录' : h.result_status === 'partial' ? '已记部分处理，仍有事项待继续' : h.result_status === 'waiting_decision' ? '待重新明确处理意见' : '实际处理尚未完成';
    $('workSummary').textContent = (h.needs_scope_review ? result : h.result_status === 'done' ? `${result}${h.reply_status === 'received' ? ' · 曾记录收到意见' : '，不需要再补点收到'}` : `${reply} · ${result}`) + (h.completed_quantity == null ? '；实际已处理数量未记录。' : `；已记录实际处理 ${h.completed_quantity} 个采购单位。`);
    if(h.result_status === 'done' && (r.return_decision || r.resupply_decision)) $('workSummary').textContent += '退货、补发状态分别列于下方，不代表整张异常已结案。';
    message('scopeMessage',h.needs_scope_review ? '数量超出本条意见范围，已保留，待与采购核对' : h.legacy ? '这是历史处理意见，原结果保留；未补造收到或实际办理记录。' : c.read_only_reason || '',h.needs_scope_review || !h.legacy ? 'warning' : '');
    show('returnMessage',r.return_decision); show('returnTask',r.return_decision);
    $('returnMessage').textContent = r.warehouse_manual_completion?.return ? '原退货事项已人工补记在领星处理，网站不再催办这条退货；不代表网站接口已核验。原退货记录保留。' : r.return_done ? '原退货环节已办理，退货结果沿原记录查看。这里的回复不重复退货。' : '退货员按原办理链直接办理，不需要等质检先点“已收到意见”；这里不会代记实物已退回。';
    $('returnTask').href = `./return-task.html?resolution=${rid}`;
    show('resupplyMessage',r.resupply_decision);
    $('resupplyMessage').textContent = r.warehouse_manual_completion?.resupply ? '补发货已人工补记质检通过，网站对应事项已收尾；不重复执行领星库存，也不冒充接口核验。' : r.resupply_done ? '原补发记录已标记质检通过；实际结果沿原记录查看，不另造确认人和时间。' : '补发货尚未记录质检通过；到货与后续质检分开，不把“已到货”当成已质检。';
    const actions = $('currentActions'); actions.replaceChildren();
    if(c.can_takeover) addAction(actions,'takeover','我来接手');
    if(c.can_reply && h.result_status !== 'done' && h.reply_status !== 'received') addAction(actions,'receive','已收到意见');
    if(c.can_reply && h.result_status !== 'done') addAction(actions,'blocked','暂时处理不了');
    if(c.can_result && h.result_status !== 'done') addAction(actions,'result','记录处理结果',{primary:true});
    if(manualDomains().length) addAction(actions,'lingxing','已直接在领星处理');
    if(c.can_assign && (h.result_status !== 'done' || ['return','resupply'].some(domain=>h.domain_results?.[domain] === 'pending' || h.domain_results?.[domain] === 'partial'))) addAction(actions,'assign','转给其他质检');
    renderHistory(); fillFields(); show('contextSection',true); show('historySection',true);
    show('resultSection',!!draft.mode); renderEditor(); updateLocks();
  }
  function renderEditor() {
    const mode = draft.mode;
    $('resultTitle').textContent = mode === 'blocked' ? '暂时处理不了' : mode === 'correct' ? '更正原处理记录' : mode === 'assign' ? '转给其他质检' : draft.source === 'lingxing_manual' ? '补记已直接在领星处理' : '记录处理结果';
    $('resultHint').textContent = mode === 'blocked' ? '说明可留空；本条仍待处理，不会当作已办完。' : draft.source === 'lingxing_manual' ? '仅补记本条实物事项，不代办或重复执行领星库存；记录本身也不代表接口已核验。' : mode === 'assign' ? '原登记质检员保留，只更换当前办理人。' : '按本条采购意见对应的实际实物范围记录；已经办完可以直接补记，不必先点收到。';
    const blocked = mode === 'blocked', assign = mode === 'assign';
    if($('assigneeField')) $('assigneeField').hidden = !assign;
    const manual = !blocked && !assign && draft.source === 'lingxing_manual';
    $('manualDomain').previousElementSibling.hidden = !manual; show('manualDomain',manual); show('manualDomainHint',manual);
    const domains = manualDomains();
    $('manualDomain').innerHTML = '<option value="">请选择实际已办的事项</option>' + domains.map(domain => `<option value="${esc(domain)}">${esc({warehouse:'本条现场处理',return:'原退货事项',resupply:'补发货已质检通过（人工补记）'}[domain])}</option>`).join('');
    $('manualDomain').value = draft.domain;
    $('manualDomainHint').textContent = draft.domain === 'resupply' ? '只有补发货已经实际质检通过才补记；仅到货不算质检完成。' : draft.domain === 'return' ? '只收尾这条退货网站待办，不替代或重复执行领星退货。' : '只收尾本条现场事项，退货和补发仍分别跟进。';
    const scopeLabels = manual && draft.domain === 'return' ? ['本条退货剩余货已全部交接','只交接其中一部分，仍有退货待办'] : manual && draft.domain === 'resupply' ? ['本条补发剩余货已全部质检通过','只有部分补发货质检通过，仍需继续'] : ['本条意见对应的剩余实物已办完','只办完其中一部分，仍需继续处理'];
    const onHold = context.resolution.goods_disposition === '留仓待定' && draft.domain === 'warehouse';
    $('resultChoice').innerHTML = '<option value="">请选择实际处理范围</option>' + ['all_remaining','partial'].map((value,index)=>`<option value="${value}"${onHold && value === 'all_remaining' ? ' disabled' : ''}>${esc(onHold && value === 'all_remaining' ? '剩余事项待采购明确，暂不能办完' : scopeLabels[index])}</option>`).join('');
    $('resultChoice').value = draft.scope;
    if(onHold) $('resultHint').textContent = '留仓待定仍需明确后续意见。可以记录部分现场事实或暂时处理不了，不能把本条剩余事项直接办完。';
    $('resultChoice').previousElementSibling.hidden = blocked || assign; $('resultChoice').hidden = blocked || assign;
    $('resultMore').open = blocked;
    $('resultQuantity').previousElementSibling.hidden = blocked || assign; $('resultQuantity').hidden = blocked || assign;
    $('actualHandler').previousElementSibling.hidden = blocked || assign; $('actualHandler').hidden = blocked || assign;
    $('actualTime').previousElementSibling.hidden = blocked || assign; $('actualTime').hidden = blocked || assign;
    $('saveResult').textContent = blocked ? '记录暂时处理不了' : assign ? '保存办理人' : '保存处理结果';
  }
  function renderHistory() {
    $('historyList').replaceChildren();
    for(const ev of context.history || []) {
      const row = document.createElement('div'); row.className = 'history-row';
      const p = ev.payload || {}, source = p.source === 'lingxing_manual' ? ' · 领星人工补记' : '';
      if(ev.action === 'decision') {
        row.innerHTML = `<b>采购处理意见${p.before ? '已更改' : '已记录'}</b><div class="hint">记录人 ${esc(ev.actor?.name || '未记录')} · ${esc(time(ev.recorded_at))}</div>${p.before ? `<p>原意见：${esc(summaryOf(p.before))}</p>` : ''}<p>本次意见：${esc(summaryOf(p.decision || {}))}</p>`;
        $('historyList').append(row);continue;
      }
      row.innerHTML = `<b>${esc(actionNames[ev.action] || '处理记录')}${source}${ev.voided ? ' · 已撤销' : ''}</b><div class="hint">记录人 ${esc(ev.actor?.name || '未记录')} · ${esc(time(ev.recorded_at))}</div><p>${esc(({warehouse:'现场处理',return:'原退货事项',resupply:'补发质检'}[p.domain || 'warehouse']) + (p.result_scope === 'all_remaining' ? '：当时对应事项已办完' : p.result_scope === 'partial' ? '：只处理了部分' : ''))}${p.quantity == null ? '' : ' · ' + esc(p.quantity) + ' 个采购单位'}</p><p>${esc(p.note || '')}</p>`;
      if(['result','correct'].includes(ev.action)) row.insertAdjacentHTML('beforeend',`<p class="hint">实际办理人 ${esc(p.actual_handler || '未确认')} · 实际办理时间 ${esc(p.actual_at ? time(p.actual_at) : '未确认')}</p>`);
      if(ev.can_undo) {
        const actions = document.createElement('div'); actions.className = 'actions';
        if(['result','correct'].includes(ev.action)) addAction(actions,'correct','更正记录',{event:ev});
        addAction(actions,'undo','撤销这条误记',{event:ev}); row.append(actions);
      }
      $('historyList').append(row);
    }
    if(!context.history?.length) $('historyList').textContent = '尚无质检回复或实际办理记录。';
  }
  async function load() {
    const token = ++generation; loading = true; updateLocks();
    message('pageMessage',context ? '正在重新核对原意见，填写内容保留…' : '正在读取原处理意见…');
    try {
      const data = await request('GET',base); if(token !== generation) return;
      context = data; restoreForUser(data.current_user); readFailed=false; message('pageMessage',''); show('readActions',false); render();
      const requestedDomain=params.get('domain');
      if(!requestedDomainConsumed&&!draft.mode&&!draft.pending&&requestedDomain&&(data.capabilities.allowed_manual_domains||[]).includes(requestedDomain)) {requestedDomainConsumed=true;draft.domain=requestedDomain;draft.mode='result';draft.source='lingxing_manual';persist();render();}
    } catch(e) {if(token === generation) {readFailed=true;if([401,403].includes(e.status)) {context=null;show('contextSection',false);show('resultSection',false);show('historySection',false);}message('pageMessage',e.message,'error'); show('readActions',true);}}
    finally {if(token === generation) {loading = false; updateLocks();}}
  }
  function startEditor(mode,source = 'warehouse',ev = null) {
    if(locked()) return;
    if(['assign','blocked'].includes(mode) && ['result','correct'].includes(draft.mode)) {
      readFields();
      draft.actualDraft = Object.fromEntries(['mode','target','scope','quantity','badQuantity','handler','at','note','source','domain'].map(key=>[key,draft[key]]));
    }
    draft.mode = mode; draft.source = source; draft.target = ev?.id || null;
    if(source === 'warehouse') draft.domain='warehouse';
    else if(!manualDomains().includes(draft.domain)) draft.domain='';
    if(ev) {const p = ev.payload || {}; Object.assign(draft,{scope:p.result_scope || '',quantity:p.quantity ?? '',handler:p.actual_handler || '',at:p.actual_at ? String(p.actual_at).slice(0,16) : '',note:p.note || '',source:p.source || 'warehouse',domain:p.domain || 'warehouse'});}
    persist(); render(); $('resultSection').scrollIntoView({block:'nearest'});
  }
  async function onAction(action,extra) {
    if(locked()) return;
    if(action === 'receive') return send({action:'receive'});
    if(action === 'undo') return send({action:'undo',target_event_id:extra.event.id});
    if(action === 'takeover') return send({action:'assign',assignee_user_id:context.current_user?.user_id});
    if(action === 'assign') {await openAssignees(); return;}
    if(action === 'blocked') return startEditor('blocked');
    if(action === 'correct') return startEditor('correct','warehouse',extra.event);
    startEditor('result',action === 'lingxing' ? 'lingxing_manual' : 'warehouse');
  }
  async function openAssignees() {
    busy = true; updateLocks();
    try {
      const data = await request('GET','/api/purchase-warehouse/exception-center/warehouse-opinions/assignees');
      let box = $('assigneeField');
      if(!box) {box = document.createElement('label'); box.id='assigneeField'; box.className='field'; box.innerHTML='交给哪位质检<select id="assigneeSelect"></select>'; $('resultFields').prepend(box); $('assigneeSelect').onchange = () => {draft.assignee=$('assigneeSelect').value; persist();};}
      $('assigneeSelect').innerHTML='<option value="">请选择质检人员</option>' + data.records.map(x=>`<option value="${esc(x.user_id)}">${esc(x.name)}</option>`).join('');
      $('assigneeSelect').value=draft.assignee;
      busy=false; startEditor('assign');
    } catch(e) {message('operationMessage',e.message,'error');} finally {busy=false;updateLocks();}
  }
  async function submitForm() {
    if(locked() || !editorAllowed()) return; readFields();
    const action = draft.mode;
    if(action === 'assign') {if(!draft.assignee) return message('operationMessage','请选择当前办理质检。','error'); return send({action:'assign',assignee_user_id:Number(draft.assignee)});}
    if(action === 'blocked') return send({action:'blocked',note:draft.note});
    if(!draft.scope) return message('operationMessage','请明确是本条剩余实物已办完，还是只处理了其中一部分；数字可以留空。','error');
    if(context.resolution.goods_disposition === '留仓待定' && draft.domain === 'warehouse' && draft.scope === 'all_remaining') return message('operationMessage','留仓待定还需要后续意见，可以记部分现场事实或暂时处理不了，不能直接办完。','error');
    if(draft.source === 'lingxing_manual' && !manualDomains().includes(draft.domain)) return message('operationMessage','请选择实际已办的事项；已办完的记录请从原记录更正。','error');
    const raw = String(draft.quantity).trim();
    if(draft.badQuantity || (raw && (!/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)) || Number(raw) <= 0))) return message('operationMessage','实际处理数量请填正整数；不知道就留空。','error');
    const body = {action,result_scope:draft.scope,quantity:raw ? Number(raw) : null,source:draft.source,domain:draft.domain,note:draft.note,actual_handler:draft.handler || null,actual_at:draft.at ? new Date(draft.at).toISOString() : null};
    if(action === 'correct') body.target_event_id=draft.target;
    return send(body);
  }
  async function send(fields,retry = false) {
    if(busy || loading || (!retry && draft.pending)) return;
    if(!retry) {readFields(); draft.pending={body:{request_id:uuid(),expected_decision_revision:context.handoff.decision_revision,expected_revision:context.handoff.revision,...fields},phase:'pending',errorStatus:null};}
    if(!persist()) {if(!retry) draft.pending=null;updateLocks();return;}
    busy=true;updateLocks();message('operationMessage','正在保存，先不要重复操作。');
    try {const receipt=await request('POST',base+'/actions',draft.pending.body); if(receipt?.ok && receipt.request_id === draft.pending.body.request_id) await complete(receipt); else throw new Error('回执尚不明确');}
    catch(e) {
      if(e.status && e.status < 500 && ![408,429].includes(e.status) && e.status !== 409) {draft.pending=null; message('operationMessage',e.message+'；填写内容仍保留。','error');}
      else {draft.pending.phase='uncertain';draft.pending.errorStatus=e.status||null;message('operationMessage',e.status===409 ? e.message+'。填写内容保留，请先核对上次结果，再读取当前意见。' : '结果暂时不明确，原内容已保留。请先核对上次结果，不要另报一次。','warning');}
      persist();
    } finally {busy=false;updateLocks();}
  }
  async function complete(receipt) {
    const action = draft.pending?.body.action;
    draft.pending=null;
    if(['result','correct'].includes(action)) {
      draft.mode=null;draft.target=null;draft.scope='';draft.quantity='';draft.handler='';draft.at='';draft.note='';draft.source='warehouse';draft.actualDraft=null;
    } else if(['assign','blocked'].includes(action) && ['assign','blocked'].includes(draft.mode)) {
      if(draft.actualDraft) {Object.assign(draft,draft.actualDraft);draft.actualDraft=null;}
      else {draft.mode=null;draft.target=null;draft.note='';}
    }
    persist();
    message('operationMessage','记录已保存；收到意见与实际办理分别留痕。','success');
    if(window.parent !== window) window.parent.postMessage({type:'warehouse-opinion-updated',resolution_id:rid},location.origin);
    await load();
  }
  async function lookup() {
    if(busy || !draft.pending) return;busy=true;updateLocks();
    try {
      const data=await request('GET',base+'/requests/'+encodeURIComponent(draft.pending.body.request_id));
      if(data.found && data.receipt?.request_id === draft.pending.body.request_id) await complete(data.receipt);
      else if(data.found) throw new Error('暂时无法确认原回执');
      else {draft.pending.phase=draft.pending.errorStatus===409 ? 'conflict_verified' : 'retryable';persist();message('operationMessage',draft.pending.errorStatus===409 ? '这次未保存。可以重新读取当前意见，保留填写内容后再核对保存。' : '尚未查到已保存的记录。需要重试时将沿用这一次原内容，不另增一笔。','warning');}
    } catch(e) {message('operationMessage',e.message+'；原内容仍锁定，请稍后再核对。','warning');}
    finally {busy=false;updateLocks();}
  }
  for(const id of ['resultChoice','resultQuantity','actualHandler','actualTime','resultNote','manualDomain']) $(id).addEventListener('input',()=>{if(!locked()) {readFields(true);persist();updateLocks();if(id==='manualDomain')renderEditor();}});
  $('cancelResult').onclick=()=>{if(!locked()) {readFields();if(draft.actualDraft) {Object.assign(draft,draft.actualDraft);draft.actualDraft=null;persist();render();}else{draft.mode=null;persist();show('resultSection',false);}}};
  $('saveResult').onclick=submitForm; $('lookupRequest').onclick=lookup; $('retryRequest').onclick=()=>send(null,true);
  $('reloadContext').onclick=()=>{if(!busy) load();};
  $('refreshConflict').onclick=()=>{if(draft.pending?.phase!=='conflict_verified'||busy)return;draft.pending=null;persist();load();};
  $('retryStorage').onclick=()=>{
    if(busy||loading||!context)return;
    if(storageReadFailed) restoreForUser(context.current_user);
    if(storageReadFailed)return;
    if(persist()) {message('operationMessage',draft.pending ? '本次原内容已保留，请核对上次结果。' : '本页填写内容已保留，可以继续办理。','success');render();}
    updateLocks();
  };
  if(!Number.isSafeInteger(rid)||rid<=0) {message('pageMessage','缺少原处理意见，请从质检工作台或原异常单打开。','error');show('readActions',true);}
  else {fillFields();load();}
})();
