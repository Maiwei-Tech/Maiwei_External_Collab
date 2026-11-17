/* 采购商品进度与本批选填数量。只记录现场确认，不以采购参考数代填实收。 */
(function(global){
  'use strict';
  const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const known = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  const judgementLabels = {unknown:'暂不确定',likely_complete:'这批货应该已到齐',incomplete:'知道这款货还有没到的'};
  const amount = (value, unit) => known(value) ? `${value}${unit ? ' ' + unit : ''}` : '数量未记录';
  function progressHtml(rows,currentClosed=false){
    if(!Array.isArray(rows) || !rows.length) return '';
    return '<div class="pplain po-goods"><b>采购商品进度</b>' + rows.map(row => {
      const unit = row.unit_label || '采购单位';
      const received = known(row.received_quantity) ? amount(row.received_quantity, unit)
        : (row.received_known_quantity > 0 ? `已记录 ${amount(row.received_known_quantity, unit)}` : '数量未记录')
          + (row.unrecorded_arrivals ? `；另 ${row.unrecorded_arrivals} 次来货未记数量` : '');
      const checked = known(row.checked_quantity) ? amount(row.checked_quantity, unit)
        : (row.checked_known_quantity > 0 ? `已记录 ${amount(row.checked_known_quantity, unit)}` : '数量未记录')
          + (row.unrecorded_batches ? `；另 ${row.unrecorded_batches} 批未记数量` : '');
      return '<div class="po-goods-row"><b>' + esc(row.sku || row.product_name || '采购商品') + '</b>'
        + '<div class="small muted">' + esc(row.order_sn || '') + (row.product_name ? ' · ' + esc(row.product_name) : '') + '</div>'
        + '<div>' + (row.purchase_quantity_source === 'snapshot' ? '采购参考 ' : '采购 ') + esc(known(row.purchase_quantity) ? amount(row.purchase_quantity, unit) : '数量待核实')
        + ' · 已实收 ' + esc(received) + '</div><div>已记录质检 ' + esc(checked)
        + (known(row.pending_quantity) ? ' · '+(currentClosed?'数量记录差额 ':'已到待检 ') + esc(amount(row.pending_quantity, unit))+(currentClosed?'（当前质检事项已收尾）':'') : currentClosed?' · 数量记录差额暂无法确认（当前质检事项已收尾）':'')
        + (known(row.not_arrived_quantity) ? ' · 账面未到差额 ' + esc(amount(row.not_arrived_quantity, unit)) : ' · 账面差额暂无法确认')
        + '</div>' + (row.purchase_quantity_source === 'snapshot' ? '<div class="small muted">当前采购资料暂不可用，沿用历史采购数量。</div>' : '')
        + '<div class="small muted">到货判断：' + esc(judgementLabels[row.arrival_judgement] || judgementLabels.unknown) + '（本采购单的本款货品）</div>'
        + (known(row.purchase_quantity) && known(row.received_quantity) && row.received_quantity > row.purchase_quantity ? '<div class="small muted">实收超过采购参考 ' + esc(amount(row.received_quantity-row.purchase_quantity,unit)) + '，请核对；原数保留。</div>' : '')
        + (row.arrival_judgement==='incomplete'&&row.not_arrived_quantity===0?'<div class="small muted">账面已达采购参考，但现场判断仍有未到，二者待核对。</div>':'')
        + (row.quantity_note ? '<div class="small muted">' + esc(row.quantity_note) + '</div>' : '')
        + (known(row.exception_quantity) && row.exception_quantity > 0 ? '<div class="small muted">其中已报异常 ' + esc(amount(row.exception_quantity, unit)) + '，异常处理结果另看异常记录。</div>' : '')
        + '</div>';
    }).join('') + '<div class="small muted">按采购商品分别累计；质检记录不等于入库或整张采购单已结束。'+(currentClosed?'以上是整张采购单本款数量记录，其他批次仍按各自状态处理。':'')+'</div></div>';
  }
  let host = null, detail = null, options = null, request = null, busy = false, pending = null, storageFailed = false, generation = 0, judgementDirty=new Set(), correctionDirty=new Set();
  const nextRequests = new Map();
  const origins = new Map();
  function uuid(){
    if(global.crypto.randomUUID) return global.crypto.randomUUID();
    const bytes = global.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(value => value.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  const storageKey = () => 'warehouse-qc-quantity-pending:' + String(detail.id || detail.unit_id);
  const draftKey = () => 'warehouse-qc-quantity-draft:' + String(detail.id || detail.unit_id);
  const snapshot = () => ({key:detail?storageKey():null,unitId:detail&&(detail.id||detail.unit_id),generation,handlers:options});
  const isCurrent = ctx => !!ctx && !!detail && ctx.generation===generation && ctx.key===storageKey();
  const groupKey=row=>JSON.stringify([row.order_sn,String(row.item_id)]);
  const groupedRows=rows=>[...new Map(rows.map(row=>[groupKey(row),row])).values()];
  const groupRow=row=>groupedRows(detail.quantity_batch.rows.filter(value=>!value.work_closed)).find(value=>groupKey(value)===groupKey(row))||row;
  const judgementValue=row=>host.querySelector('[data-arrival-judgement="'+groupRow(row).qc_item_id+'"]:checked')?.value||row.arrival_judgement||'unknown';
  function judgementChange(row,sent){const key=groupKey(row);if(!judgementDirty.has(key)||sent.has(key))return {};sent.add(key);return {arrival_judgement:judgementValue(row),judgement_revision:row.judgement_revision??0};}
  const arrivalVersion=row=>row.arrival_revision>0?{arrival_revision:row.arrival_revision}:{};
  function completionScope(){
    const selected=host.querySelector('[data-quantity-scope]:checked');
    return selected?.value || (host.querySelector('[data-quantity-scope][type="checkbox"]') ? 'done' : null);
  }
  function restoreScope(value){
    host.querySelectorAll('[data-quantity-scope]').forEach(input=>{input.checked=input.value===value;});
    if(value==='remaining'){
      const section=host.querySelector('[data-completion-choice]');
      if(section)section.open=true;
    }
  }
  function completionHtml(batch,rows){
    const ids=new Set(rows.map(row=>row.qc_item_id));
    const arrivals=(detail.arrival_scope||[]).filter(row=>ids.has(row.qc_item_id));
    const partialArrival=arrivals.some(row=>row.arrival_status==='partial')
      || (!arrivals.some(row=>row.arrival_status!=null) && detail.package?.arrival_status==='partial');
    return '<details class="pplain po-quantity" data-completion-choice'+(partialArrival||batch.checked_scope==='remaining'?' open':'')+'><summary>'
      +(partialArrival?'本次质检完成情况（必选）':'本次部分完成（选填）')+'</summary>'
      +(partialArrival?'<p class="small muted">收货时标了部分到货，请按这次实际情况选择；现在已经到齐并检完，也可以选“本次已完成”。</p>':'')
      +'<fieldset class="po-scope">'+(partialArrival?'<legend>这次质检完成到哪一步？</legend>':'')
      +(partialArrival?'<label class="po-quantity-choice"><input type="radio" name="quantity-scope" data-quantity-scope value="done"'+(batch.checked_scope==='done'?' checked':'')+'>本次已完成</label>':'')
      +'<label class="po-quantity-choice"><input type="'+(partialArrival?'radio':'checkbox')+'" name="quantity-scope" data-quantity-scope value="remaining"'+(batch.checked_scope==='remaining'?' checked':'')+'>'
      +(partialArrival?'本次部分完成，后续继续':'本次部分完成')+'</label></fieldset>'
      +'<div data-partial-quantity'+(batch.checked_scope==='remaining'?'':' hidden')+'>'+rows.map(row=>'<label>'+esc(row.sku||'')+' · '+esc((detail.items||[]).find(item=>item.id===row.qc_item_id)?.logistics_no||'原来货')+' · 这次处理了多少（选填）<input type="text" inputmode="numeric" autocomplete="off" data-checked="'+esc(row.qc_item_id)+'" value="'+esc(row.draft_checked_quantity??'')+'" placeholder="没点数可留空"></label>').join('')
      +'<p class="small muted">不点数也能提交部分完成。填写的是本次结果适用的商品数，不是抽检样本数。</p></div></details>';
  }
  function judgementFields(rows){return groupedRows(rows).map(row=>'<fieldset class="po-arrival-choice"><legend>'+esc(row.sku||'采购商品')+' · 这款货还有没到的？</legend><div class="small muted">'+esc(row.order_sn||'')+'，仅判断这款货，不代替数字或组合配套。</div>'+Object.entries(judgementLabels).map(([value,label])=>'<label class="po-quantity-choice"><input type="radio" name="arrival-'+esc(row.qc_item_id)+'" data-arrival-judgement="'+esc(row.qc_item_id)+'" value="'+value+'"'+((row.arrival_judgement||'unknown')===value?' checked':'')+'>'+label+'</label>').join('')+'</fieldset>').join('');}
  function formDraft(){return {revision:detail.quantity_batch.revision,checked_scope:completionScope(),corrections:[...correctionDirty].map(key=>{const[kind,id]=key.split(':');return {kind,qc_item_id:Number(id),value:host.querySelector('[data-correct-'+kind+'="'+id+'"]')?.value};}),rows:detail.quantity_batch.rows.map(row=>({qc_item_id:row.qc_item_id,received:host.querySelector('[data-received="'+row.qc_item_id+'"]')?.value,checked:host.querySelector('[data-checked="'+row.qc_item_id+'"]')?.value,arrival_judgement:judgementValue(row),judgement_revision:row.judgement_revision,judgement_dirty:judgementDirty.has(groupKey(row))}))};}
  function rememberDraft(){if(!pending&&detail?.quantity_batch?.rows)global.sessionStorage.setItem(draftKey(),JSON.stringify(formDraft()));}
  function restoreCorrections(draft){for(const row of draft?.corrections||[]){const input=host.querySelector('[data-correct-'+row.kind+'="'+row.qc_item_id+'"]');if(input&&row.value!==undefined){input.value=row.value;correctionDirty.add(row.kind+':'+row.qc_item_id);input.closest('details').open=true;host.querySelector('.po-record-more').open=true;}}}
  function restoreDraft(){let draft;try{draft=JSON.parse(global.sessionStorage.getItem(draftKey())||'null');}catch(error){storageFailed=true;return;}if(!draft||draft.revision!==detail.quantity_batch.revision)return;for(const row of draft.rows||[]){for(const [attr,value]of [['received',row.received],['checked',row.checked]]){const input=host.querySelector('[data-'+attr+'="'+row.qc_item_id+'"]');if(input&&value!==undefined)input.value=value;}const current=detail.quantity_batch.rows.find(value=>value.qc_item_id===row.qc_item_id);const judgement=host.querySelector('[data-arrival-judgement="'+row.qc_item_id+'"][value="'+row.arrival_judgement+'"]');if(judgement&&current?.judgement_revision===row.judgement_revision){judgement.checked=true;if(row.judgement_dirty)judgementDirty.add(groupKey(current));}}restoreScope(draft.checked_scope);}
  function updateSummary(){
    const scope=completionScope(),partial=host.querySelector('[data-partial-quantity]');
    if(partial)partial.hidden=scope!=='remaining';
    const target=host.querySelector('[data-quantity-summary]');if(!target)return;
    const preview=input=>{const raw=input?.value.trim();return raw&&/^\d+$/.test(raw)?Number(raw):null;};
    target.innerHTML='<b>提交后将标记为</b><div>'+esc(scope==='done'?'本次质检已完成':scope==='remaining'?'本次质检部分完成，后续继续':'请选择本次已完成或本次部分完成')+'</div>'+detail.quantity_batch.rows.filter(row=>!row.work_closed).map(row=>{
      const receivedInput=host.querySelector('[data-received="'+row.qc_item_id+'"]'),received=receivedInput?preview(receivedInput):row.received_quantity;
      const goods=(detail.goods_progress||[]).find(g=>g.order_sn===row.order_sn&&g.item_id===row.item_id)||{},unit=goods.unit_label||row.unit_label;
      const judgement=judgementValue(row);
      const checked=scope==='remaining'?preview(host.querySelector('[data-checked="'+row.qc_item_id+'"]')):scope==='done'?(row.completion_quantity_unknown?null:known(row.remaining_quantity)?row.remaining_quantity:received):null;
      let note='';if(known(goods.received_quantity)&&known(goods.purchase_quantity)){const gap=goods.purchase_quantity-goods.received_quantity;note=gap>0?'；账面差额'+amount(gap,unit)+'待核对':gap<0?'；实收超过采购参考'+amount(-gap,unit)+'待核对':judgement==='incomplete'?'；账面已达参考，但现场判断仍有未到，二者待核对':'';}
      return '<p class="small">'+esc((row.sku||'')+' · '+judgementLabels[judgement]+note)+'</p><p class="small muted">'+esc('本次到货 '+amount(received,unit)+'；这次处理 '+(scope?amount(checked,unit):'范围尚未确认'))+'</p>';
    }).join('')+'<p class="small muted">判断不改变实收或处理数，不关闭采购单。没到的货不挂现场待检。</p>';
  }
  function moreHtml(batch){
    if(batch.available===false)return '';
    const recovery=batch.recovery||{};
    const actions=[['can_restore_remaining','restore_remaining','恢复原余货'],['can_finish_remaining','finish_remaining','手上原余货已处理完'],['can_void_arrival','void_arrival','撤销这次误登记来货'],['can_restore_arrival','restore_arrival','恢复这次原来货'],['can_restore_exception','restore_exception','由质检明确恢复原异常余货'],['can_mark_erp_handled','mark_erp_handled','当前质检环节已在领星处理'],['can_undo_erp_handled','undo_erp_handled','撤销本环节领星处理标记']];
    return '<details class="pplain po-quantity po-record-more"><summary>这条原记录 · 更多</summary>'
      +[['arrival','补记／更正到货判断'],['received','补记／更正本次到货数'],...(batch.submitted?[['checked','补记／更正原次处理数']]:[])].map(([kind,title])=>'<details><summary>'+title+'</summary>'+(kind==='arrival'?groupedRows(batch.rows):batch.rows).map(row=>'<div class="po-quantity-row"><b>'+esc(row.sku||'')+'</b><div class="small muted">'+esc(row.order_sn||'')+'</div>'+(kind==='arrival'?'<label>到货判断<select data-correct-arrival="'+esc(row.qc_item_id)+'">'+Object.entries(judgementLabels).map(([value,label])=>'<option value="'+value+'"'+((row.arrival_judgement||'unknown')===value?' selected':'')+'>'+label+'</option>').join('')+'</select></label>':'<label>'+title+'（选填）<input type="text" inputmode="numeric" data-correct-'+kind+'="'+esc(row.qc_item_id)+'" value="'+esc((kind==='received'?row.received_quantity:row.checked_quantity)??'')+'" placeholder="未点数可留空"></label>')+'</div>').join('')+'<button type="button" class="btn btn-ghost btn-block" data-quantity-correct="'+kind+'">保存原记录更正</button></details>').join('')
      +(batch.rows.length>1?'<p class="small muted">这次补救作用于哪些原货品？</p>'+batch.rows.map(row=>'<label class="po-quantity-choice"><input type="checkbox" data-recover-item="'+row.qc_item_id+'"><span>'+esc(row.order_sn+' · '+row.sku+' · '+((detail.items||[]).find(item=>item.id===row.qc_item_id)?.logistics_no||'原来货'))+(row.work_closed?'（已有收尾记录）':'')+'</span></label>').join(''):'')
      +actions.filter(([flag])=>recovery[flag]).map(([,action,label])=>'<button type="button" class="btn btn-ghost btn-block" data-quantity-recover="'+action+'">'+label+'</button>').join('')
      +(options.onProcurement?'<button type="button" class="btn btn-ghost btn-block" data-quantity-procurement>核对原来货采购归属／运单</button>':'')
      +'<p class="small muted">更正原记录，自动留痕，无需另写说明或审批；不会重复执行领星库存。</p></details>';
  }
  async function mutation(action,body,intent){
    if(busy||!options.onMutation)return false;
    if(storageFailed)throw new Error('浏览器未能保留操作资料，请恢复存储后重试');
    if(pending&&pending.action!==action)throw new Error('上次操作结果尚未确认，请先核对原操作');
    const ctx=snapshot(),localDraft=formDraft(),operation=pending||{action,body:{request_id:uuid(),expected_revision:detail.quantity_batch.revision??0,...body},intent};
    if(!pending)persist(operation);
    lock(true);
    try{const result=await ctx.handlers.onMutation(action,operation.body);completeAt(ctx.key);if(!isCurrent(ctx))return true;if(action==='correct'||action==='save'){for(const row of operation.body.rows||[]){const saved=localDraft.rows.find(value=>value.qc_item_id===row.qc_item_id);if(saved&&row.arrival_judgement!==undefined){saved.arrival_judgement=row.arrival_judgement;saved.judgement_dirty=false;saved.judgement_revision=result.quantity_batch?.rows?.find(value=>value.qc_item_id===row.qc_item_id)?.judgement_revision;}}global.sessionStorage.setItem(draftKey(),JSON.stringify({...localDraft,revision:result.quantity_batch?.revision}));}else global.sessionStorage.removeItem(draftKey());if(ctx.handlers.onChanged)await ctx.handlers.onChanged(result,intent);return true;}
    catch(error){if(!isCurrent(ctx))return false;failed(error,ctx);throw error;}
    finally{if(isCurrent(ctx))lock(false);}
  }
  async function save(intent='save',scopeIds){
    if(!detail?.quantity_batch||detail.quantity_batch.available===false)return true;
    if(pending&&pending.action!=='save')throw new Error('上次操作结果尚未确认，请先核对原操作');
    const batch=detail.quantity_batch,ids=(Array.isArray(scopeIds)?scopeIds:batch.rows.map(row=>row.qc_item_id)).filter(id=>batch.rows.some(row=>row.qc_item_id===id&&!row.work_closed));
    if(!ids.length)return true;
    const scope=completionScope();
    const sentJudgements=new Set();
    const rows=batch.rows.filter(row=>ids.includes(row.qc_item_id)).map(row=>{const input=host.querySelector('[data-received="'+row.qc_item_id+'"]'),value={qc_item_id:row.qc_item_id,...judgementChange(row,sentJudgements),...arrivalVersion(row)};if(input)value.received_quantity=read(input,'本次到货数');if(!options.precheck)value.checked_quantity=scope==='remaining'?read(host.querySelector('[data-checked="'+row.qc_item_id+'"]'),'这次处理了多少'):null;return value;});
    return mutation('save',{rows,checked_scope:scope,intent,...(options.draft?{draft:options.draft()}: {})},intent);
  }
  function persist(value){
    global.sessionStorage.setItem(storageKey(), JSON.stringify(value));
    pending = value;
  }
  function complete(ctx){
    if(ctx && !isCurrent(ctx)){ if(ctx.key) global.sessionStorage.removeItem(ctx.key); return; }
    if(detail) global.sessionStorage.removeItem(storageKey());
    pending = null; request = null;
  }
  function completeAt(key){
    global.sessionStorage.removeItem(key);
    if(detail && storageKey() === key){ pending = null; request = null; }
  }
  function mount(el, value, handlers){
    ++generation;
    judgementDirty=new Set();
    correctionDirty=new Set();
    host = el; detail = value; options = handlers || {}; request = null; busy = false;
    if(!host || !detail){
      pending = null;
      if(host){ host.innerHTML = ''; host.classList.add('hidden'); }
      return;
    }
    storageFailed = false;
    try{ pending = JSON.parse(global.sessionStorage.getItem(storageKey()) || 'null'); }
    catch(error){ pending = null; storageFailed = true; }
    const batch = detail && detail.quantity_batch;
    if(!batch || !Array.isArray(batch.rows)){
      host.innerHTML = progressHtml(detail && detail.goods_progress);
      host.classList.toggle('hidden', !host.innerHTML);
      return;
    }
    const submitted = !!batch.submitted;
    const workRows=batch.rows.filter(row=>!row.work_closed);
    const currentClosed=batch.rows.length>0&&!workRows.length;
    const finished = submitted || ['质检完成','待运营确认','已终止'].includes(detail.status);
    const origin = origins.get(String(detail.id || detail.unit_id)) || batch.kind;
    let html = progressHtml(detail.goods_progress,currentClosed);
    if(batch.submission_blocked_reason)html+='<div class="pplain"><b>先核对原记录处理范围</b><p>'+esc(batch.submission_blocked_reason)+'</p><p class="small muted">现场资料仍可保存。误标可在“更多”撤销；确实已在领星处理完的，只收尾对应环节，不重复库存。</p></div>';
    if(batch.available === false){
      html += '<div class="pplain">本批数量暂不可记录，原质检流程仍可使用。</div>';
    }else if(!submitted && workRows.length && ['待质检','质检中','运营驳回'].includes(detail.status)){
      html += (!options.precheck ? completionHtml(batch,workRows) : '')
        + '<details class="pplain po-quantity po-arrival-fields"><summary>到货判断（选填）</summary>' + judgementFields(workRows) + '</details>'
        + '<details class="pplain po-quantity"><summary>本次到货数（选填）</summary>'
        + '<p class="small muted">点清了就记录，没点数可以留空；开始、稍后或提交时保存。</p>'
        + (origin === 'remaining' ? '<p class="small muted">继续检查原来货，不增加实收到货数量。</p>' : '')
        + workRows.map(row => {
          const goods = (detail.goods_progress || []).find(g => g.order_sn === row.order_sn && g.item_id === row.item_id) || {};
          const unit = goods.unit_label || '采购单位';
          const readReceived = known(row.received_quantity);
          return '<div class="po-quantity-row" data-quantity-row="' + esc(row.qc_item_id) + '"><b>' + esc(row.sku || '') + '</b>'
            + '<div class="small muted">' + esc(row.order_sn || '') + ' · ' + esc(unit) + '</div>'
            + '<div class="small muted">'+esc((detail.items||[]).find(item=>item.id===row.qc_item_id)?.logistics_no||'原来货')+'</div>'
            + (readReceived ? '<div>' + (origin === 'remaining' ? '原来货已确认实收 ' : '本次已确认实收 ') + esc(amount(row.received_quantity, unit)) + '</div>'
              : origin === 'remaining' ? '<div class="small muted">原来货数量未记录，本次仍可继续检查。</div>'
              : '<label>本次到货数（选填）<input type="text" inputmode="numeric" autocomplete="off" data-received="' + esc(row.qc_item_id) + '" placeholder="未点数可留空"></label>')
            + (known(row.remaining_quantity) ? '<div class="small muted">' + (origin === 'remaining' ? '原来货可继续检查 ' : '本次来货尚可检查 ') + esc(amount(row.remaining_quantity, unit)) + '</div>' : '')
            + '</div>';
        }).join('')
        + '</details>' + (!options.precheck?'<div class="pplain" data-quantity-summary></div>':'')
        + '<button type="button" class="btn btn-ghost btn-block" data-quantity-save>保存，稍后再检</button>';
    }
    if(finished){
      const title = submitted
        ? (batch.checked_scope==='remaining' ? '本次质检部分完成，后续继续' : '本次质检已完成') + (batch.rows.some(row => !known(row.checked_quantity)) ? ' · 数量未记录' : '')
        : detail.status === '已终止' ? '原批已终止 · 原记录保留' : '原批结果保留 · 数量未记录';
      html += '<div class="pplain po-batch-receipt"><b>' + title + '</b>'
        + '<p class="small muted">'+(currentClosed?'本批结果保留，当前事项已收尾；误标可从原记录核对撤销。真实新来货仍按原流程登记。':'本批结果保留；后到货、同次来货未检部分仍可接着处理。')+'</p>';
      if(batch.can_continue || batch.can_add_arrival){
        if(batch.can_add_arrival || batch.rows.length > 1) html += '<div class="small muted">这次实际继续处理的原货品（新到其他款可取消勾选）</div>' + batch.rows.map(row => '<label class="po-quantity-partial"><input type="checkbox" data-next-item="' + esc(row.qc_item_id) + '" checked>' + esc(row.sku || '') + '</label>').join('');
        if(batch.can_continue) html += '<button type="button" class="btn btn-ghost btn-block" data-quantity-next="remaining">继续检查原来货</button>';
        if(batch.can_add_arrival) html += '<details class="po-quantity"><summary>后到货数量（选填）</summary>'
          + batch.rows.map(row => '<label>' + esc(row.sku || '') + ' · ' + esc(row.unit_label || '采购单位') + '<input type="text" inputmode="numeric" autocomplete="off" data-next-received="' + esc(row.qc_item_id) + '" placeholder="未点数可留空"></label>').join('')
          + '</details><button type="button" class="btn btn-ghost btn-block" data-quantity-next="arrival">后到货，继续质检</button><p class="small muted">沿用原采购单；现场确实新来了一批才点。同一运单也能接着登记，重复扫码不会增加数量。</p>';
        if(batch.can_add_arrival)html+='<details class="po-quantity"><summary>这次新货还包含其他采购货品</summary><label>PO／SKU／品名<input type="search" data-new-goods-query placeholder="只选这次实际到的货"></label><button type="button" class="btn btn-ghost btn-block" data-new-goods-search>查询采购货品</button><div data-new-goods-results></div><p class="small muted">采购候选不算到货；勾选后与上方实际新货一起登记。采购还不清楚的，保留原来货交采购核对，不假挂旧款。</p></details>';
      }
      html += '<p class="po-quantity-error hidden" role="alert"></p></div>';
    }
    html += moreHtml(batch) + '<p class="po-quantity-error hidden" role="alert"></p>';
    if(pending) html += '<div class="pplain"><button type="button" class="btn btn-ghost btn-block" data-quantity-resolve>核对上次操作结果</button>'
      + '<button type="button" class="btn btn-ghost btn-block" data-quantity-retry>用原内容重试上次操作</button></div>';
    host.innerHTML = html;
    host.classList.toggle('hidden', !html);
    const changed = event => {for(const kind of ['received','checked','arrival'])if(event?.target.hasAttribute('data-correct-'+kind))correctionDirty.add(kind+':'+event.target.getAttribute('data-correct-'+kind));if(event?.target.hasAttribute('data-arrival-judgement')){const row=batch.rows.find(row=>row.qc_item_id===Number(event.target.dataset.arrivalJudgement));if(row)judgementDirty.add(groupKey(row));} if(!pending) request = null; clearError(); updateSummary();try{rememberDraft();}catch(error){storageFailed=true;showError('浏览器未能保留当前草稿，请恢复存储后重试；输入仍在本页。');} };
    host.oninput = changed;
    host.onchange = changed;
    host.onclick = async event => {
      if(event.target.closest('[data-quantity-procurement]')){if(busy||pending)return;const unitId=detail.id||detail.unit_id,handler=options.onProcurement;try{if(!batch.submitted&&['待质检','质检中','运营驳回'].includes(detail.status))await save('save');if(detail&&(detail.id||detail.unit_id)===unitId&&handler)await handler();}catch(error){showError(error.message);}return;}
      if(event.target.closest('[data-quantity-refresh]')){if(busy||!pending?.rejected||!options.onRead)return;const ctx=snapshot(),draft=formDraft();lock(true);try{const current=await ctx.handlers.onRead();if(!isCurrent(ctx))return;completeAt(ctx.key);draft.revision=current.quantity_batch?.revision;for(const row of draft.rows){const latest=current.quantity_batch?.rows?.find(value=>value.qc_item_id===row.qc_item_id);if(latest){row.arrival_judgement=latest.arrival_judgement;row.judgement_revision=latest.judgement_revision;row.judgement_dirty=false;}}global.sessionStorage.setItem(draftKey(),JSON.stringify(draft));if(ctx.handlers.onChanged)await ctx.handlers.onChanged(current,'reload');}catch(error){if(isCurrent(ctx))showError('原记录未能重新读取，输入仍保留：'+error.message);}finally{if(isCurrent(ctx))lock(false);}return;}
      if(event.target.closest('[data-new-goods-search]')){const ctx=snapshot(),word=host.querySelector('[data-new-goods-query]').value.trim();if(word.length<2){showError('请输入至少两个字或字符');return;}if(!options.onCandidates)return;try{const data=await ctx.handlers.onCandidates(word);if(!isCurrent(ctx))return;host.querySelector('[data-new-goods-results]').innerHTML=(data.records||[]).map(row=>'<label class="po-quantity-choice"><input type="checkbox" data-new-goods="'+esc(JSON.stringify({order_sn:row.order_sn,item_id:row.item_id}))+'"><span>'+esc(row.order_sn+' · '+row.sku+' · '+(row.product_name||''))+'</span></label>').join('')||'<p class="small muted">未查到对应采购；原来货保留，不自动关联。</p>';}catch(error){if(isCurrent(ctx))showError(error.message);}return;}
      if(event.target.closest('[data-quantity-resolve]')){ await resolvePending(); return; }
      if(event.target.closest('[data-quantity-retry]')){ if(!busy){if(pending?.action==='submit'&&options.onRetry)await options.onRetry();else if(pending&&pending.action!=='continue')try{await mutation(pending.action,pending.body,pending.intent);}catch(error){showError(error.message);}} return; }
      if(event.target.closest('[data-quantity-save]')){try{await save('later');}catch(error){if(!pending)showError(error.message);}return;}
      const correction=event.target.closest('[data-quantity-correct]');
      if(correction){try{const kind=correction.dataset.quantityCorrect,rows=(kind==='arrival'?groupedRows(batch.rows):batch.rows).filter(row=>correctionDirty.has(kind+':'+row.qc_item_id)).map(row=>{const value={qc_item_id:row.qc_item_id,...arrivalVersion(row)};if(kind==='arrival'){value.arrival_judgement=host.querySelector('[data-correct-arrival="'+row.qc_item_id+'"]')?.value||'unknown';value.judgement_revision=row.judgement_revision??0;}else value[kind==='received'?'received_quantity':'checked_quantity']=read(host.querySelector('[data-correct-'+kind+'="'+row.qc_item_id+'"]'),'原记录数量');return value;});if(!rows.length){showError('请先修改要补记或更正的字段，原记录未改变。');return;}await mutation('correct',{rows});}catch(error){if(!pending)showError(error.message);}return;}
      const recovery=event.target.closest('[data-quantity-recover]');
      if(recovery){try{const unitId=detail.id||detail.unit_id,action=recovery.dataset.quantityRecover,ids=batch.rows.length>1?[...host.querySelectorAll('[data-recover-item]:checked')].map(input=>Number(input.dataset.recoverItem)):batch.rows.map(row=>row.qc_item_id);if(!ids.length){showError('请选择这次补救作用的原货品，不会连带其他事项。');return;}if(!batch.submitted&&['待质检','质检中','运营驳回'].includes(detail.status)){const saved=await save('save');if(saved===false||!detail||(detail.id||detail.unit_id)!==unitId)return;}await mutation('recover',{action,qc_item_ids:ids});}catch(error){if(!pending)showError(error.message);}return;}
      const button = event.target.closest('[data-quantity-next]');
      if(!button || busy || !options.onContinue) return;
      const selected = [...host.querySelectorAll('[data-next-item]:checked')].map(input => Number(input.dataset.nextItem));
      const ids = host.querySelector('[data-next-item]') ? selected : batch.rows.map(row => row.qc_item_id);
      const kind = button.dataset.quantityNext;
      const purchaseItems=kind==='arrival'?[...host.querySelectorAll('[data-new-goods]:checked')].map(input=>JSON.parse(input.dataset.newGoods)):[];
      if(!ids.length&&!purchaseItems.length){ showError('请选择这次继续处理的商品'); return; }
      let rows;
      if(kind === 'arrival' && !pending){
        try{ rows = ids.map(id => ({qc_item_id:id,received_quantity:read(host.querySelector('[data-next-received="' + id + '"]'), '后到货数量')})); }
        catch(error){ return; }
      }
      const key = JSON.stringify([detail.id || detail.unit_id,kind,ids,rows,purchaseItems]);
      if(!nextRequests.has(key)) nextRequests.set(key, uuid());
      const data = pending?.action === 'continue' ? pending.body : {request_id:nextRequests.get(key),kind,source_item_ids:ids,...(rows ? {rows} : {}),...(purchaseItems.length?{purchase_items:purchaseItems}:{}),...(options.packageId?{package_id:options.packageId}: {})};
      if(pending && pending.action !== 'continue'){ showError('上次提交结果尚未确认，请先重试本批提交'); return; }
      try{ persist({action:'continue',body:data}); }
      catch(error){ showError('浏览器未能保留本次请求，请重试'); return; }
      lock(true);
      const originalKey = storageKey(),ctx=snapshot();
      let accepted = false;
      try{
        const result = await ctx.handlers.onContinue(data);
        accepted = true;
        if(result) origins.set(String(result.unit_id), kind);
        if(result && isCurrent(ctx) && ctx.handlers.onOpen) await ctx.handlers.onOpen(result);
        completeAt(originalKey);
        nextRequests.delete(key);
      }catch(error){
        if(isCurrent(ctx)){if(accepted) showError('本次续接已保存，资料暂时未能打开；请核对上次操作结果或用原按钮重试。');else failed(error,ctx);}
      }
      finally{ if(isCurrent(ctx))lock(false); }
    };
    if(pending?.action === 'submit'){
      for(const row of pending.body.rows){
        const received = host.querySelector('[data-received="' + row.qc_item_id + '"]');
        const checked = host.querySelector('[data-checked="' + row.qc_item_id + '"]');
        if(received) received.value = row.received_quantity == null ? '' : row.received_quantity;
        if(checked) checked.value = row.checked_quantity == null ? '' : row.checked_quantity;
      }
      restoreScope(pending.body.checked_scope||(pending.body.partial?'remaining':'done'));
    }else if(pending?.action === 'continue'){
      for(const row of pending.body.rows || []){
        const input = host.querySelector('[data-next-received="' + row.qc_item_id + '"]');
        if(input){ input.value = row.received_quantity == null ? '' : row.received_quantity; input.closest('details').open = true; }
      }
      host.querySelectorAll('[data-next-item]').forEach(input => { input.checked = pending.body.source_item_ids.includes(Number(input.dataset.nextItem)); });
    }
    if(!pending){restoreDraft();try{const draft=JSON.parse(global.sessionStorage.getItem(draftKey())||'null');if(draft?.revision===batch.revision)restoreCorrections(draft);}catch(error){storageFailed=true;}}
    updateSummary();
    if(storageFailed){ showError('浏览器未能读取上次操作凭据，请恢复浏览器存储后重试；本次不会另起请求。'); lock(true); }
    else if(pending){ showError('上次操作结果尚未确认，原内容已保留；请用原按钮重试，不会重复记数。'); lock(false); resolvePending(); }
  }
  function clearError(){ const node = host && host.querySelector('.po-quantity-error'); if(node){ node.textContent = ''; node.classList.add('hidden'); } }
  function showError(message){ const node = host && host.querySelector('.po-quantity-error'); if(node){ node.textContent = message; node.classList.remove('hidden'); const section = node.closest('details'); if(section) section.open = true; }if(host&&pending&&!host.querySelector('[data-quantity-resolve]')){const actions=document.createElement('div');actions.className='pplain';actions.innerHTML='<button type="button" class="btn btn-ghost btn-block" data-quantity-resolve>核对上次操作结果</button><button type="button" class="btn btn-ghost btn-block" data-quantity-retry>用原内容重试上次操作</button>';host.appendChild(actions);}if(host&&pending?.rejected&&!host.querySelector('[data-quantity-refresh]')){const button=document.createElement('button');button.type='button';button.className='btn btn-ghost btn-block';button.dataset.quantityRefresh='';button.textContent='重新读取原记录，核对变化';host.appendChild(button);} }
  function read(input, label){
    if(!input) return null;
    const raw = input.value.trim();
    if(!raw) return null;
    if(!/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw))){
      showError(label + '请填写非负整数，未点数请留空');
      const section=input.closest('details');if(section)section.open = true; input.focus();
      throw new Error(label + '请填写非负整数，未点数请留空');
    }
    return Number(raw);
  }
  function payload(scopeIds){
    const batch = detail && detail.quantity_batch;
    if(storageFailed) throw new Error('浏览器未能读取上次操作凭据，请恢复浏览器存储后重试');
    if(pending?.action === 'submit') return pending.body;
    if(!host || !batch || batch.submitted || batch.available === false) return null;
    clearError();
    const availableRows=batch.rows.filter(row=>!row.work_closed),wantedIds=Array.isArray(scopeIds)?scopeIds.filter(id=>availableRows.some(row=>row.qc_item_id===id)):null;
    const scopeRows = wantedIds ? availableRows.filter(row => wantedIds.includes(row.qc_item_id)) : availableRows;
    if(!scopeRows.length || wantedIds && scopeRows.length !== new Set(wantedIds).size){
      showError('请核对本次已检货品范围，资料不完整时请重新读取本批资料');
      throw new Error('本次质检范围无效，未提交');
    }
    const checked_scope = completionScope();
    if(!checked_scope){
      const section=host.querySelector('[data-completion-choice]');if(section)section.open=true;
      showError('收货时标了部分到货，请选择“本次已完成”或“本次部分完成，后续继续”；具体数量仍可不填。');
      section?.querySelector('[data-quantity-scope]')?.focus();
      throw new Error('请选择本次质检完成情况');
    }
    const partial = checked_scope==='remaining';
    const sentJudgements=new Set();
    const rows = scopeRows.map(row => {
      const receivedInput = host.querySelector('[data-received="' + row.qc_item_id + '"]');
      const checkedInput = host.querySelector('[data-checked="' + row.qc_item_id + '"]');
      const received = read(receivedInput, '本次来货数量');
      const checked = partial?read(checkedInput, '这次处理了多少'):null;
      const ceiling = known(row.remaining_quantity) ? row.remaining_quantity : known(row.received_quantity) ? row.received_quantity : received;
      if(known(checked) && known(ceiling) && checked > ceiling){
        showError('本批检查覆盖数量超过本次已确认可处理数量，请核对；输入已保留');
        const section=checkedInput.closest('details');if(section)section.open = true; checkedInput.focus();
        throw new Error('请核对本批检查覆盖数量');
      }
      const value = {qc_item_id:row.qc_item_id,checked_quantity:checked,...judgementChange(row,sentJudgements),...arrivalVersion(row)};
      if(receivedInput) value.received_quantity = received;
      return value;
    });
    const contents = JSON.stringify({rows,partial,checked_scope,expected_revision:batch.revision??0});
    if(!request || request.contents !== contents) request = {contents,id:uuid()};
    return {request_id:request.id,rows,partial,checked_scope,expected_revision:batch.revision??0};
  }
  function beginSubmit(body,evidence){
    if(!body) return;
    if(pending && pending.action !== 'submit') throw new Error('上次续接结果尚未确认，请先重试原操作');
    if(!pending) persist({action:'submit',body,saved:{},evidence});
  }
  function saved(step,ctx){const operation=ctx&&!isCurrent(ctx)?JSON.parse(global.sessionStorage.getItem(ctx.key)||'null'):pending;return !!operation?.saved?.[step]; }
  function markSaved(step,ctx){
    if(ctx&&!isCurrent(ctx)){const operation=JSON.parse(global.sessionStorage.getItem(ctx.key)||'null');if(operation?.action==='submit')global.sessionStorage.setItem(ctx.key,JSON.stringify({...operation,saved:{...operation.saved,[step]:true}}));return;}
    if(pending?.action === 'submit') persist({...pending,saved:{...pending.saved,[step]:true}});
  }
  function failed(error,ctx){
    if(ctx&&!isCurrent(ctx))return;
    if(error.status===409&&pending){persist({...pending,rejected:true});showError((error.message||'原记录已经变化')+'；输入仍保留，请重新读取原记录核对后再操作。');return;}
    if(error.status >= 400 && error.status < 500 && error.status !== 408) complete();
    showError((error.message || '未能确认操作结果') + (pending ? '。原内容已保留，请用原按钮重试，不会重复记数。' : '；请核对后重试，输入已保留。'));
  }
  async function resolvePending(){
    if(!pending || busy || !options.onResolve) return;
    const original = pending;
    const originalKey = storageKey(),ctx=snapshot();
    lock(true);
    try{
      const result = await ctx.handlers.onResolve(original.body.request_id);
      if(result.found){
        if(original.action === 'continue') origins.set(String(result.unit_id), original.body.kind);
        else completeAt(originalKey);
        if(isCurrent(ctx)&&ctx.handlers.onResolved) await ctx.handlers.onResolved(result, original.action);
        if(original.action === 'continue') completeAt(originalKey);
      }else if(isCurrent(ctx))showError('尚未查到上次操作回执，原内容仍保留；请用原按钮重试，不要另填一笔。');
    }catch(error){ if(isCurrent(ctx))showError('暂时无法核对上次操作结果，原内容仍保留；请稍后重试。'); }
    finally{ if(isCurrent(ctx))lock(false); }
  }
  function lock(on){
    busy = !!on;
    if(host) host.querySelectorAll('input,button,select').forEach(input => {
      const retry = input.hasAttribute('data-quantity-resolve') || input.hasAttribute('data-quantity-retry')
        || input.hasAttribute('data-quantity-refresh')
        || pending?.action === 'continue' && input.dataset.quantityNext === pending.body.kind;
      input.disabled = !!on || !!pending && !retry;
    });
  }
  global.WarehouseQcQuantity = {mount,payload,save,lock,progressHtml,beginSubmit,saved,markSaved,complete,failed,snapshot,isCurrent,leave:()=>{++generation;},submissionEvidence:()=>pending?.evidence,isPending:() => !!pending};
})(window);
