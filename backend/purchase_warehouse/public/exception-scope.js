/* 采购只定处理范围和意见；仓库按当前原单及本轮全部实物核对。 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const params = new URLSearchParams(location.search), eid = Number(params.get('exception')), uid = Number(params.get('unit'));
  const base = '/api/purchase-warehouse/exception-center';
  const embedded = params.get('embedded') === '1';
  let context = null, busy = false, pending = null, actor = null, storageKey = null, storageBlocked = false, evidence = null, readFailed = true;
  const drafts = new Map();
  const opinionDrafts = new Map();
  if(embedded){
    document.documentElement.classList.add('embedded');
    try{
      const sync = () => document.documentElement.classList.toggle('dark',parent.document.documentElement.classList.contains('dark'));
      sync(); new MutationObserver(sync).observe(parent.document.documentElement,{attributes:true,attributeFilter:['class']});
    }catch(e){}
  }
  if(uid) $('backLink').href = './qc-workbench.html?unit=' + uid;
  const message = (id,text) => {$(id).textContent=text;$(id).hidden=!text;};
  const quantity = n => n == null ? '未记录' : n + ' 件';
  const time = s => s ? String(s).replace('T',' ').slice(0,16) : '未记录';
  function uuid(){
    if(crypto.randomUUID) return crypto.randomUUID();
    const a=crypto.getRandomValues(new Uint8Array(16));a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128;
    const h=[...a].map(v=>v.toString(16).padStart(2,'0')).join('');
    return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20);
  }
  async function api(path,body){
    const response=await AUTH.fetch(base+path,body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
    const result=await response.json().catch(()=>({}));
    if(!response.ok){const e=new Error(typeof result.detail==='string'?result.detail:'读取或保存失败，请保留本页重试');e.status=response.status;throw e;}
    return result;
  }
  function persist(){
    try{sessionStorage.setItem(storageKey,JSON.stringify({pending,drafts:[...drafts],opinionDrafts:[...opinionDrafts]}));storageBlocked=false;return true;}
    catch(e){storageBlocked=true;message('operationMessage','本页暂时无法保留操作内容，尚未发送。请保持本页，存储恢复后重试。');return false;}
  }
  function restore(user){
    if(!user?.id) throw new Error('当前账号身份未核实，暂不允许保存');
    if(actor===user.id) return;
    const key=`warehouse-exception-work:${uid?'unit:'+uid:'exception:'+eid}:user:${user.id}`;
    let saved;
    try{
      saved=JSON.parse(sessionStorage.getItem(key)||'null');
      if(saved && (!Array.isArray(saved.drafts) || !Array.isArray(saved.opinionDrafts) ||
          (saved.pending && (!saved.pending.body?.request_id || typeof saved.pending.path!=='string'))))throw new Error();
    }catch(cause){const e=new Error('浏览器未能读取该账号的原草稿，请先核对原记录，当前暂不发送');e.identityUnavailable=true;throw e;}
    actor=user.id;storageKey=key;
    drafts.clear();for(const [id,value] of saved?.drafts||[])drafts.set(id,value);
    opinionDrafts.clear();for(const [id,value] of saved?.opinionDrafts||[])opinionDrafts.set(id,value);
    pending=saved?.pending||null;storageBlocked=false;
  }
  function parentMessage(type,extra={}){
    if(embedded && parent!==window) parent.postMessage({type,exception_id:eid,unit_id:uid,...extra},location.origin);
  }
  function controls(){
    $('scopeRows').inert=busy||!!pending||storageBlocked||readFailed;
    $('opinionScopeRows').inert=busy||!!pending||storageBlocked||readFailed;
    $('confirmControls').inert=$('restoreControls').inert=busy||!!pending||storageBlocked||readFailed;
    $('pendingActions').hidden=!pending;
    $('checkPending').disabled=$('retryPending').disabled=busy;
    $('reload').disabled=busy;
    $('confirmRound').disabled=!$('confirmAll').checked||!context?.can_confirm;
    $('restoreRound').disabled=!$('restoreAll').checked;
  }
  function rowHtml(r){
    return `<div class="scope-row"><strong>${esc(r.sku)} · ${esc(r.order_sn||'采购单未记录')}</strong>`
      + `<p>箱 ${esc(r.logistics_no||r.package_id||'未记录')} · 暂存位 ${esc(r.location||'未记录')}</p>`
      + `<p>本轮实物：${quantity(r.quantity)}；原报异常：${quantity(r.reported_quantity)}；另含处理范围：${quantity(r.additional_quantity)}</p>`
      + `<p class="scope-original">${r.exception_id?'原异常 #'+r.exception_id+' · '+esc(r.owner_name||'处理人未记录'):'尚未关联原异常'}</p>`;
  }
  function renderScope(){
    $('scopeSection').hidden=false;
    $('scopeTitle').textContent=`原异常 ${context.reported_quantity} 件 · 已确认处理范围 ${context.handling_quantity} 件`;
    $('scopeHint').textContent='例如原报不良2件，后来整批10件都要退，在对应来货行补记其余8件；原不良数仍是2。这里只补范围，具体退补意见在原单分条记录。';
    $('scopeRows').innerHTML=context.rows.map(r=>{
      const draft=drafts.get(r.qc_item_id);
      const value=draft?.value ?? r.additional_quantity;
      const stale=draft?.baseEventId!==undefined && draft.baseEventId!==r.scope_event_id;
      return rowHtml(r)+`<p>第 ${r.inspection_round||1} 轮 · ${esc(r.unit_status)}</p>`
        + (r.can_edit?`<form class="scope-form" data-scope="${r.qc_item_id}"><label for="extra${r.qc_item_id}">另含处理数量（件）</label><input id="extra${r.qc_item_id}" data-extra="${r.qc_item_id}" type="number" inputmode="numeric" min="0" step="1" required value="${esc(value)}">${stale?`<p class="hint">当前范围已变化，原填写保留。先核对上方当前范围，再继续修改。</p><button type="button" data-rebase="${r.qc_item_id}">已核对当前范围，继续修改</button>`:''}<button type="submit"${stale?' disabled':''}>保存处理范围</button></form>`:'')
        + (context.can_check_round?`<div class="scope-actions"><a class="button" href="./exception-scope.html?unit=${r.unit_id}" target="${embedded?'_blank':'_self'}" rel="noopener">核对本轮全部实物</a></div>`:'<p class="hint">采购／运营定处理意见，仓库核对本轮全部实物后收尾。</p>')+'</div>';
    }).join('') || '<p class="hint">未关联明确的质检来货行，原异常与处理意见保留，不推断本轮实物。</p>';
    $('scopeRows').querySelectorAll('[data-extra]').forEach(input=>input.oninput=()=>{
      const id=Number(input.dataset.extra),r=context.rows.find(x=>x.qc_item_id===id),old=drafts.get(id);
      drafts.set(id,{value:input.value,baseEventId:old?.baseEventId!==undefined?old.baseEventId:r.scope_event_id});persist();
    });
    $('scopeRows').querySelectorAll('[data-rebase]').forEach(button=>button.onclick=()=>{
      const id=Number(button.dataset.rebase),r=context.rows.find(x=>x.qc_item_id===id);
      drafts.set(id,{value:$('extra'+id).value,baseEventId:r.scope_event_id});persist();renderScope();controls();
    });
    $('scopeRows').querySelectorAll('[data-scope]').forEach(form=>form.onsubmit=e=>{
      e.preventDefault();const id=Number(form.dataset.scope),r=context.rows.find(x=>x.qc_item_id===id),raw=$('extra'+id).value;
      const draft=drafts.get(id),version=draft?.baseEventId!==undefined?draft.baseEventId:r.scope_event_id;
      if(version!==r.scope_event_id)return message('operationMessage','请先核对当前范围，再继续修改，原输入保留。');
      if(raw===''||!Number.isInteger(Number(raw))||Number(raw)<0)return message('operationMessage','额外处理数量请填0或正整数；原不良数量保留。');
      send(`/${eid}/qc-scope`,{request_id:uuid(),qc_item_id:id,additional_quantity:Number(raw),expected_event_id:version});
    });
    renderOpinionScopes();
  }
  function renderOpinionScopes(){
    const records=context.resolution_sources||[];
    $('opinionScopeSection').hidden=!records.length;
    $('opinionScopeRows').innerHTML=records.map(r=>{
      const saved=(r.allocations||[]).map(a=>{
        const source=r.sources.find(s=>s.qc_item_id===a.qc_item_id);
        return (source?.logistics_no||'原来货 #'+a.qc_item_id)+' · '+a.quantity+' 件';
      }).join('；');
      const d=opinionDrafts.get(r.id),stale=d&&(d.eventId!==r.scope_event_id||d.decisionRevision!==r.decision_revision);
      return `<div class="scope-row"><strong>意见 #${r.id} · ${r.quantity} 件</strong><p>${esc(saved||'来货范围待核对，暂不把整条数量算给某一批')}</p>`
        +(context.can_decide&&r.sources.length?`<button type="button" data-source-open="${r.id}">核对／更正本条来货</button>`:'')
        +(d?`<form data-opinion-scope="${r.id}">${r.sources.map(s=>`<label class="field" for="source-${r.id}-${s.qc_item_id}">${esc(s.logistics_no||'箱号未记录')} · ${esc(s.sku)} · 本条数量</label><input id="source-${r.id}-${s.qc_item_id}" data-source-input="${r.id}" data-source-row="${s.qc_item_id}" type="number" min="0" step="1" inputmode="numeric" value="${esc(d.values[s.qc_item_id]??'')}" placeholder="不属于这批可留空">`).join('')}${stale?`<p class="hint">原意见或来货关联已更新，原输入保留。核对当前记录后再继续。</p><button type="button" data-source-rebase="${r.id}">已核对当前意见，继续修改</button>`:''}<p class="hint">各批合计须为本条 ${r.quantity} 件；只记录人工核对的来源，不代表实际业务已完成。</p><button type="submit"${stale?' disabled':''}>保存本条来货关联</button></form>`:'')+'</div>';
    }).join('');
    $('opinionScopeRows').querySelectorAll('[data-source-open]').forEach(b=>b.onclick=()=>{
      const id=Number(b.dataset.sourceOpen),r=records.find(x=>x.id===id);
      if(!opinionDrafts.has(id))opinionDrafts.set(id,{values:Object.fromEntries((r.allocations||[]).map(a=>[a.qc_item_id,String(a.quantity)])),eventId:r.scope_event_id,decisionRevision:r.decision_revision});
      persist();renderOpinionScopes();controls();
    });
    $('opinionScopeRows').querySelectorAll('[data-source-input]').forEach(input=>input.oninput=()=>{
      opinionDrafts.get(Number(input.dataset.sourceInput)).values[input.dataset.sourceRow]=input.value;persist();
    });
    $('opinionScopeRows').querySelectorAll('[data-source-rebase]').forEach(b=>b.onclick=()=>{
      const id=Number(b.dataset.sourceRebase),r=records.find(x=>x.id===id),d=opinionDrafts.get(id);
      d.eventId=r.scope_event_id;d.decisionRevision=r.decision_revision;persist();renderOpinionScopes();controls();
    });
    $('opinionScopeRows').querySelectorAll('[data-opinion-scope]').forEach(form=>form.onsubmit=e=>{
      e.preventDefault();const id=Number(form.dataset.opinionScope),r=records.find(x=>x.id===id),d=opinionDrafts.get(id);
      if(d.eventId!==r.scope_event_id||d.decisionRevision!==r.decision_revision)return message('operationMessage','请先核对当前意见，原填写内容保留。');
      const supplied=r.sources.map(s=>({qc_item_id:s.qc_item_id,quantity:Number(d.values[s.qc_item_id]||0)}));
      if(supplied.some(s=>!Number.isInteger(s.quantity)||s.quantity<0)||supplied.reduce((n,s)=>n+s.quantity,0)!==r.quantity)return message('operationMessage',`各批分配须为非负整数，合计 ${r.quantity} 件；未确认先保留。`);
      send(`/resolutions/${id}/source-scope`,{request_id:uuid(),allocations:supplied.filter(s=>s.quantity>0),expected_event_id:d.eventId,expected_decision_revision:d.decisionRevision});
    });
  }
  function renderRound(){
    $('roundSection').hidden=false;
    $('roundTitle').textContent=`${context.target_sku} · 第 ${context.inspection_round||1} 轮 · ${context.status}`;
    $('roundRows').innerHTML=context.rows.map(r=>rowHtml(r)+'</div>').join('');
    $('opinions').innerHTML=context.opinions.map(r=>`<div class="scope-row"><strong>${r.quantity} 件 · ${r.return_decision?'退货':esc(r.goods_disposition||'去向待定')} · ${r.resupply_decision?'补发':'不补'}</strong><p>原异常 #${r.exception_id} · 意见 #${r.id}</p>${r.warehouse_instruction?`<p>${esc(r.warehouse_instruction)}</p>`:''}<a href="./exception-qc.html?resolution=${r.id}">查看或反馈原处理意见</a></div>`).join('')||'<p class="hint">尚未记录处理意见，原质检任务保留。</p>';
    $('confirmAll').checked=$('restoreAll').checked=false;
    $('confirmControls').hidden=!!context.confirmation||!context.can_confirm;
    $('restoreControls').hidden=!context.confirmation||!context.can_restore;
    message('blocked',context.confirmation ? context.confirmation.message+(context.restore_blocked_reason?'；'+context.restore_blocked_reason:'') : context.blocked_reasons.join('；'));
    $('nextActions').innerHTML='<a class="button" href="./qc-workbench.html?unit='+uid+'">返回原质检记录</a>'
      +(context.restored_unit_id?'<a class="button" href="./qc-workbench.html?unit='+context.restored_unit_id+'">继续恢复后的原货质检</a>':'');
  }
  function renderHistory(){
    const records=context.history||[];$('historySection').hidden=!records.length;
    $('history').innerHTML=records.map(e=>`<div class="history-row">${esc(e.action==='round_confirm'?'仓库核对整轮实物':e.action==='round_restore'?'恢复原货质检':e.action==='opinion_scope'?'核对处理意见的来货':'补记／更正处理范围')} · ${esc(e.by)} · ${time(e.at)}<p>${e.additional_quantity!=null?'另含处理范围 '+e.additional_quantity+' 件':esc(e.receipt?.message||'')}</p></div>`).join('');
  }
  async function load(){
    if(busy)return;busy=true;controls();
    try{
      if(storageBlocked && storageKey && !persist())return;
      if(!uid&&!eid)throw new Error('缺少原异常或质检轮次，未加载任何处理资料');
      const result=await api(uid?`/qc-rounds/${uid}/work`:`/${eid}/qc-work`);
      restore(result.actor);context=result;readFailed=false;
      uid?renderRound():renderScope();renderHistory();
      message('pageMessage',pending?'上次结果待核对，原内容保留；不会自动重发。':'');
      parentMessage('warehouse-exception-work-ready');
    }catch(e){
      readFailed=true;
      if([401,403].includes(e.status)||e.identityUnavailable){
        context=null;pending=null;actor=null;storageKey=null;drafts.clear();opinionDrafts.clear();
        ['scopeSection','roundSection','historySection','opinionScopeSection'].forEach(id=>$(id).hidden=true);
      }
      message('pageMessage',e.message+'；未读取到的资料不视为无异常。');
    }
    finally{busy=false;controls();resize();}
  }
  async function accepted(receipt){
    const finished=pending;pending=null;
    if(finished?.body.qc_item_id)drafts.delete(finished.body.qc_item_id);
    if(finished?.path.includes('/source-scope'))opinionDrafts.delete(Number(finished.path.split('/')[2]));
    const stored=persist();message('operationMessage',(receipt.message||'处理范围已保存，原异常事实保留。')+(stored?'':'；浏览器暂不能清理旧回执，请保持本页后重新读取。'));
    parentMessage('warehouse-exception-work-updated');await load();
  }
  async function send(path,body){
    if(busy||storageBlocked||pending||readFailed)return;
    pending={path,body};if(!persist())return;await retry();
  }
  async function retry(){
    if(busy||!pending)return;if(!persist())return;
    busy=true;controls();
    try{const receipt=await api(pending.path,pending.body);busy=false;await accepted(receipt);}
    catch(e){
      if(e.status&&e.status<500&&![408,429].includes(e.status)){
        pending=null;persist();message('operationMessage',e.message+'；未修改原记录，填写内容保留，请重新读取核对后再保存。');
      }else message('operationMessage',e.message+'；结果暂不明确，原凭据和内容保留，请核对上次结果或按原内容重试。');
    }finally{busy=false;controls();resize();}
  }
  $('checkPending').onclick=async()=>{
    if(busy||!pending)return;busy=true;controls();
    try{const result=await api('/work-requests/'+pending.body.request_id);busy=false;if(result.found)await accepted(result.receipt);else message('operationMessage','暂未读到原回执，可以按原内容重试；同一请求不会重复记一笔。');}
    catch(e){message('operationMessage',e.message+'；保留原内容，暂不改发新请求。');}
    finally{busy=false;controls();}
  };
  $('retryPending').onclick=retry;$('reload').onclick=load;
  $('confirmAll').onchange=$('restoreAll').onchange=controls;
  $('confirmRound').onclick=()=>send(`/qc-rounds/${uid}/confirm`,{request_id:uuid(),expected_version:context.version,confirmed_all_goods:$('confirmAll').checked,...(evidence||{})});
  $('restoreRound').onclick=()=>send(`/qc-rounds/${uid}/restore`,{request_id:uuid(),expected_version:context.version,confirmed_all_goods:$('restoreAll').checked});
  let lastHeight=0;
  function resize(){const h=document.querySelector('main').scrollHeight+20;if(h!==lastHeight){lastHeight=h;parentMessage('warehouse-exception-work-height',{height:h});}}
  new ResizeObserver(resize).observe(document.querySelector('main'));
  window.addEventListener('message',event=>{
    if(event.origin===location.origin && event.source===parent && event.data?.type==='warehouse-exception-work-draft' && event.data.unit_id===uid){
      evidence=event.data.evidence;
    }
  });
  load();
})();
