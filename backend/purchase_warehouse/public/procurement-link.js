/* 真实工作台的采购关联页。请求只经调用方提供的登录 fetch；示例数据不进入此文件。 */
window.WarehouseProcurementLink = (() => {
  let ui, context = null, box = null, selected = new Map(), records = [], loading = false, saving = false, uncertain = false, generation = 0;
  let queryGeneration = 0, images = {}, correctionRequest = null, correctionRejected=false, correctionPath='/purchase-reconciliation';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const key = item => JSON.stringify([item.order_sn, String(item.item_id)]);
  const selection = () => [...selected.values()].map(({order_sn,item_id}) => ({order_sn,item_id}));
  const same = (a,b) => JSON.stringify(a.map(key).sort()) === JSON.stringify(b.map(key).sort());
  const draftKey = () => 'warehouse-purchase-link-pending-'+box.package_id;
  function pendingDraft(){return JSON.parse(sessionStorage.getItem(draftKey()) || 'null');}
  function clearDraft(){try{sessionStorage.removeItem(draftKey());}catch(e){}}
  function keepDraft(){sessionStorage.setItem(draftKey(),JSON.stringify({logistics_no:box.logistics_no,selected_items:[...selected.values()],revision:context.revision ?? null,correctionRequest,correctionRejected,correctionPath}));}
  const editable = () => !!(context?.can_edit || context?.can_correct);
  let goodsFacts=[],goodsBusy=false,goodsPending=null,goodsStorageFailed=false;
  const goodsKey = () => 'warehouse-goods-fact-pending:'+box.package_id;
  const goodsPath = () => '/packages/'+box.package_id+'/goods-facts';
  function goodsError(message){const node=$('procureGoodsFacts').querySelector('[data-fact-message]');if(node)node.textContent=message;}
  function factNumber(input){const raw=input?.value.trim()||'';if(!raw)return null;if(!/^\d+$/.test(raw)||!Number.isSafeInteger(Number(raw)))throw new Error('数量选填；填写时请用非负整数，输入仍保留。');return Number(raw);}
  function factControls(){const section=$('procureGoodsFacts');section.querySelectorAll('input,button,select').forEach(node=>node.disabled=goodsBusy||goodsStorageFailed||!!goodsPending&&!node.hasAttribute('data-fact-resolve')&&!node.hasAttribute('data-fact-retry')&&!(node.hasAttribute('data-fact-refresh')&&goodsPending.rejected&&goodsPending.confirmed_absent));}
  function factHtml(fact){
    if(fact.assignment_status==='superseded')return '<p class="procure-hint">原先未记数的记录已由原实物资料接替，仅保留操作经过，不代表另一批来货。</p>';
    const raw=fact.raw_received_quantity??fact.received_quantity;
    if(fact.voided)return '<div class="procure-fact-row"><b>'+esc(fact.product_name||'原实物记录')+' · 已撤销误记</b><p>'+esc(fact.unit_label||'现场单位未记录')+' · '+esc(raw==null?'数量未记录':'原实物数 '+raw)+'（保留原记录）</p>'+(!fact.qc_item_id?'<button type="button" class="btn btn-ghost btn-block" data-fact-void="'+fact.arrival_id+'" data-void-value="false">恢复这条原实物记录</button>':'')+'</div>';
    return '<div class="procure-fact-row"><b>'+esc(fact.product_name||'实物描述未记录')+'</b><p>'+esc(fact.unit_label||'现场单位未记录')+' · '+esc(raw==null?'数量未记录':'原实物数 '+raw)+'</p><p class="procure-hint">'+esc(fact.qc_item_id?(fact.raw_received_quantity!=null&&fact.received_quantity==null?'已关联采购货品；采购单位尚未确认，原实物数字保留，不充采购实收。':'已关联采购货品，采购数量按原质检记录核对。'):'采购货品待核实；未提前计入某张采购单')+'</p>'
      +(!fact.qc_item_id?'<details><summary>补记／更正这条原实物数量</summary><label class="lbl">原实物数量（选填）<input type="text" inputmode="numeric" data-fact-count="'+fact.arrival_id+'" value="'+esc(fact.received_quantity??'')+'"></label><button type="button" class="btn btn-ghost btn-block" data-fact-edit="'+fact.arrival_id+'">保存原实物数量</button><button type="button" class="btn btn-ghost btn-block" data-fact-void="'+fact.arrival_id+'" data-void-value="true">撤销这条误记实物</button></details><button type="button" class="btn btn-ghost btn-block" data-fact-choose="'+fact.arrival_id+'">把这条原实物关联到已核对的采购货品</button><div data-fact-assignment="'+fact.arrival_id+'"></div>':'<button type="button" class="btn btn-ghost btn-block" data-fact-open-qc="'+fact.qc_item_id+'">打开原质检记录，核对采购数量</button>')+'</div>';
  }
  function renderGoodsFacts(){
    const section=$('procureGoodsFacts');
    section.innerHTML='<details class="procure-facts"><summary>先记手上实物，采购可以后核对</summary><p class="procure-hint">已经登记的来货直接复用。下面只在需要补记实物时填写，不要求收货员拆箱点数；采购未知也能保留原实物和数字。</p>'
      +goodsFacts.map(factHtml).join('')
      +'<details><summary>需要补记另一条实际货品</summary><label class="lbl">实物描述（选填）<input type="text" data-fact-name placeholder="例如手上这款货的名称"></label><label class="lbl">现场单位（选填）<input type="text" data-fact-unit placeholder="未确认可留空，不按箱数代替商品数"></label><label class="lbl">本次实物数量（选填）<input type="text" inputmode="numeric" data-fact-new-count placeholder="未点数可留空"></label><button type="button" class="btn btn-ghost btn-block" data-fact-create>保存这条实际货品信息</button><p class="procure-hint">只记录确实在手的实物。重扫和查看不会另加一条；已记过的实物请补改原记录。</p></details><p class="procure-error" data-fact-message role="status"></p>'
      +(goodsPending?'<button type="button" class="btn btn-ghost btn-block" data-fact-resolve>查询原实物保存结果</button><button type="button" class="btn btn-ghost btn-block" data-fact-retry>用原内容重试实物保存</button>'+(goodsPending.rejected&&goodsPending.confirmed_absent?'<button type="button" class="btn btn-ghost btn-block" data-fact-refresh>重新读取原实物，核对变化</button>':''):'')+'</details>';
    if(goodsPending)section.querySelector('details').open=true;
    if(goodsPending){const row=goodsPending.body.rows?.[0];if(row){if(row.arrival_id){const input=section.querySelector('[data-fact-count="'+row.arrival_id+'"]');if(input){input.value=row.received_quantity??'';input.closest('details').open=true;}}else{for(const [selector,value]of [['data-fact-name',row.product_name],['data-fact-unit',row.unit_label],['data-fact-new-count',row.received_quantity]]){const input=section.querySelector('['+selector+']');if(input)input.value=value??'';}section.querySelector('[data-fact-new-count]').closest('details').open=true;}}}
    factControls();
  }
  async function loadGoodsFacts(token){
    if(!ui.goodsRequest)return;
    const section=$('procureGoodsFacts');section.textContent='正在读取已记录的实物…';goodsFacts=[];goodsBusy=false;goodsStorageFailed=false;goodsPending=null;
    try{goodsPending=JSON.parse(sessionStorage.getItem(goodsKey())||'null');}catch(error){goodsStorageFailed=true;}
    try{const data=await ui.goodsRequest('GET',goodsPath());if(token!==generation)return;goodsFacts=data.goods_facts||[];renderGoodsFacts();if(goodsStorageFailed)goodsError('浏览器未能读取上次操作凭据，先恢复存储；本次不会另登记。');else if(goodsPending)goodsError('上次实物保存结果未确认，原内容保留；请查询结果或用原内容重试。');}
    catch(error){if(token!==generation)return;section.innerHTML='<p class="procure-error">原实物记录未能读取；不代表没有来货。请重试读取。</p><button type="button" class="btn btn-ghost btn-block" data-fact-reload>重试读取原实物</button>';}
  }
  async function sendFact(operation){
    if(goodsBusy||goodsStorageFailed)return;
    const token=generation,key=goodsKey(),path=goodsPath();
    if(!goodsPending){try{sessionStorage.setItem(key,JSON.stringify(operation));goodsPending=operation;}catch(error){throw new Error('浏览器未能保留这次实物操作凭据，本次没有发送；输入仍在本页。');}}
    goodsBusy=true;factControls();
    try{await ui.goodsRequest('POST',goodsPending.path,goodsPending.body);sessionStorage.removeItem(key);if(token!==generation)return;goodsPending=null;const data=await ui.goodsRequest('GET',path);if(token!==generation)return;goodsFacts=data.goods_facts||[];goodsBusy=false;renderGoodsFacts();$('procureGoodsFacts').querySelector('details').open=true;goodsError('原实物信息已保存；没有重复登记或改动库存。');}
    catch(error){if(token!==generation)return;goodsBusy=false;if(error.status>=400&&error.status<500&&![408,409].includes(error.status)){sessionStorage.removeItem(key);goodsPending=null;factControls();goodsError(error.message+'；输入保留，原实物未被另登记。');}else{if(error.status===409){goodsPending={...goodsPending,rejected:true,confirmed_absent:false};try{sessionStorage.setItem(key,JSON.stringify(goodsPending));}catch(storageError){goodsStorageFailed=true;}}renderGoodsFacts();goodsError(error.message+'；原请求内容已保留，请先查询原保存结果。');}}
    finally{if(token===generation){goodsBusy=false;factControls();}}
  }
  async function factsClick(event){
    const section=$('procureGoodsFacts');if(event.target.closest('[data-fact-reload]')){await loadGoodsFacts(generation);return;}
    if(event.target.closest('[data-fact-resolve]')){if(goodsBusy||!goodsPending)return;const token=generation,key=goodsKey();goodsBusy=true;factControls();try{const data=await ui.goodsRequest('GET',goodsPath()+'/requests/'+encodeURIComponent(goodsPending.body.request_id));if(token!==generation)return;if(data.found){sessionStorage.removeItem(key);await loadGoodsFacts(token);$('procureGoodsFacts').querySelector('details').open=true;goodsError('已查到原保存结果，没有另登记。');}else if(goodsPending.rejected){goodsPending={...goodsPending,confirmed_absent:true};sessionStorage.setItem(key,JSON.stringify(goodsPending));renderGoodsFacts();goodsError('上次更正没有保存；可重新读取原实物核对变化，原数量输入保留。');}else goodsError('暂未查到原结果，原内容仍保留；可以用原内容重试。');}catch(error){if(token===generation)goodsError('原结果暂时查不到，原内容保留：'+error.message);}finally{if(token===generation){goodsBusy=false;factControls();}}return;}
    if(event.target.closest('[data-fact-refresh]')){if(goodsBusy||!goodsPending?.rejected||!goodsPending.confirmed_absent)return;const token=generation,key=goodsKey(),original=goodsPending;goodsBusy=true;factControls();try{const data=await ui.goodsRequest('GET',goodsPath());if(token!==generation)return;sessionStorage.removeItem(key);goodsPending=null;goodsFacts=data.goods_facts||[];renderGoodsFacts();const row=original.body.rows?.[0],input=row?.arrival_id?section.querySelector('[data-fact-count="'+row.arrival_id+'"]'):null;if(input&&Object.hasOwn(row,'received_quantity')){input.value=row.received_quantity??'';input.closest('details').open=true;}section.querySelector('details').open=true;goodsError('已读取原实物最新记录；原数量输入保留，请核对后再保存。');}catch(error){if(token===generation)goodsError('原实物未能重新读取，原请求和输入仍保留：'+error.message);}finally{if(token===generation){goodsBusy=false;factControls();}}return;}
    if(event.target.closest('[data-fact-retry]')){if(goodsPending)await sendFact(goodsPending);return;}
    if(goodsBusy||goodsPending||goodsStorageFailed)return;
    try{
      const open=event.target.closest('[data-fact-open-qc]');if(open){if(ui.openQcItem)await ui.openQcItem(Number(open.dataset.factOpenQc));return;}
      const voidAction=event.target.closest('[data-fact-void]');if(voidAction){const fact=goodsFacts.find(row=>String(row.arrival_id)===voidAction.dataset.factVoid);await sendFact({path:goodsPath(),body:{request_id:uuid(),rows:[{arrival_id:fact.arrival_id,arrival_revision:fact.arrival_revision,is_void:voidAction.dataset.voidValue==='true'}]}});return;}
      if(event.target.closest('[data-fact-create]')){await sendFact({path:goodsPath(),body:{request_id:uuid(),rows:[{product_name:section.querySelector('[data-fact-name]').value.trim()||null,unit_label:section.querySelector('[data-fact-unit]').value.trim()||null,received_quantity:factNumber(section.querySelector('[data-fact-new-count]'))}]}});return;}
      const edit=event.target.closest('[data-fact-edit]');if(edit){const fact=goodsFacts.find(row=>String(row.arrival_id)===edit.dataset.factEdit);await sendFact({path:goodsPath(),body:{request_id:uuid(),rows:[{arrival_id:fact.arrival_id,arrival_revision:fact.arrival_revision,received_quantity:factNumber(section.querySelector('[data-fact-count="'+fact.arrival_id+'"]'))}]}});return;}
      const choose=event.target.closest('[data-fact-choose]');if(choose){const token=generation,factId=choose.dataset.factChoose;goodsBusy=true;factControls();try{const data=await ui.goodsRequest('GET',goodsPath());if(token!==generation)return;const candidates=(data.assignment_candidates||[]).filter(row=>row.can_assign_goods_fact);section.querySelector('[data-fact-assignment="'+factId+'"]').innerHTML=candidates.length?candidates.map(row=>'<label class="procure-row"><input type="radio" name="fact-purchase-'+factId+'" data-fact-purchase="'+factId+'" value="'+row.qc_item_id+'"><span>'+esc(row.order_sn+' · '+row.sku+' · '+(row.product_name||''))+'</span></label>').join('')+'<label class="procure-row"><input type="checkbox" data-fact-unit-confirm="'+factId+'"><span>已核对：原实物数字使用的就是所选采购货品的单位</span></label><p class="procure-hint">不勾也可保存关联，原始数字保留待核，不当作采购实收，不自动换算。</p><button type="button" class="btn btn-ghost btn-block" data-fact-assign="'+factId+'">保存这条原实物的采购关联</button>':'<p class="procure-hint">暂无可核对的采购货品。先补充正确采购归属；已有真实数量或检查结果的，从原记录核对，不移用结论。</p>';}finally{if(token===generation){goodsBusy=false;factControls();}}return;}
      const assign=event.target.closest('[data-fact-assign]');if(assign){const fact=goodsFacts.find(row=>String(row.arrival_id)===assign.dataset.factAssign),selected=section.querySelector('[data-fact-purchase="'+fact.arrival_id+'"]:checked');if(!selected){goodsError('请选择已核对的实际采购货品，原实物仍保留。');return;}await sendFact({path:goodsPath()+'/'+fact.arrival_id+'/assignment',body:{request_id:uuid(),arrival_revision:fact.arrival_revision,qc_item_id:Number(selected.value),confirm_purchase_unit:!!section.querySelector('[data-fact-unit-confirm="'+fact.arrival_id+'"]').checked}});}
    }catch(error){goodsError(error.message);factControls();}
  }
  function uuid(){if(crypto.randomUUID)return crypto.randomUUID();const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;const hex=[...bytes].map(value=>value.toString(16).padStart(2,'0')).join('');return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');}
  function feedback(message, error = false){$('procureFeedback').className = message ? (error ? 'procure-error' : 'procure-hint') : ''; $('procureFeedback').textContent = message;}
  function controls(){
    $('procureSave').disabled = loading || saving || uncertain || !editable() || !selected.size&&!context?.can_correct;
    $('procureCancel').disabled = saving;
    $('procureQuery').disabled = saving || uncertain || !!correctionRequest || !editable();
    $('procureQ').disabled = saving || uncertain || !!correctionRequest || !editable();
    $('procureResults').inert = saving || uncertain || !!correctionRequest || !editable();
    $('procureSelection').inert = saving || uncertain || !!correctionRequest || !editable();
    $('procureSave').textContent = context?.can_correct ? '保存原采购归属更正' : '确认关联本箱货品';
  }
  function renderSelected(){
    $('procureSelection').innerHTML = '<b>'+(selected.size?'本次实物已选 '+selected.size+' 条采购明细':'采购归属待核实')+'</b>' + [...selected.values()].map(item => '<p>' + esc(item.order_sn) + ' · ' + esc(item.sku || ('采购明细 ' + item.item_id)) + (item.product_name ? ' · ' + esc(item.product_name) : '') + '</p>').join('')+(context?.can_correct?'<button type="button" class="btn btn-ghost" data-procure-unverified>采购归属待核实，先取消当前选择</button><p class="procure-hint">更正原记录，不重新登记来货；原照片、数量和已有检查经过保留。已有结论只标待核对，不移给另一款货。</p>':'');
    $('procureSelection').querySelector('[data-procure-unverified]')?.addEventListener('click',()=>{if(saving||uncertain||correctionRequest)return;selected.clear();renderSelected();feedback('当前选择已清空；点击保存后标记采购归属待核实。原实物、照片和数量保留。');});
    if(context?.can_correct)$('procureSelection').insertAdjacentHTML('beforeend','<details class="procure-registration"><summary>原来货的运单与误登记补救</summary><p class="procure-hint">原实物、照片和收货时间保留；核实新号仍找到同一条原记录。</p><label class="lbl">核实后的运单号<input type="text" data-registration-waybill placeholder="真实运单号，不生成假号"></label><button type="button" class="btn btn-ghost btn-block" data-registration-action="waybill">保存原运单更正</button>'+(context.can_cancel?'<button type="button" class="btn btn-ghost btn-block" data-registration-action="cancel">撤销这次误登记来货</button>':'')+(context.can_restore?'<button type="button" class="btn btn-ghost btn-block" data-registration-action="restore">恢复这条原来货记录</button>':'')+(context.verified_logistics_numbers?.length?'<p class="procure-hint">已核实运单：'+esc(context.verified_logistics_numbers.join('、'))+'</p>':'')+'</details>');
    const registration=$('procureSelection').querySelector('.procure-registration');
    if(registration)(context.verified_logistics_numbers||[]).filter(no=>no!==box.logistics_no).forEach(no=>{const row=document.createElement('p');row.className='procure-hint';row.innerHTML=esc(no)+' <button type="button" class="btn btn-ghost" data-registration-action="remove_waybill" data-verified-no="'+esc(no)+'">撤销此误录核实号</button>';registration.appendChild(row);});
    $('procureSelection').querySelectorAll('[data-registration-action]').forEach(button=>button.onclick=()=>{if(saving||uncertain||correctionRequest)return;const action=button.dataset.registrationAction,logistics=button.dataset.verifiedNo||$('procureSelection').querySelector('[data-registration-waybill]')?.value.trim();if(action==='waybill'&&!logistics){feedback('请填写核实后的真实运单号，原记录尚未修改。',true);return;}correctionPath='/registration-correction';correctionRequest={request_id:uuid(),expected_revision:context.revision??null,action,...(['waybill','remove_waybill'].includes(action)?{logistics_no:logistics}:{})};save();});
    controls();
  }
  function renderRecords(){
    $('procureResults').innerHTML = records.map((item,i) => '<label class="procure-row"><input type="checkbox" data-index="' + i + '"' + (selected.has(key(item)) ? ' checked' : '') + '><span><b>' + esc(item.product_name || '未提供品名') + '</b><small>' + esc(item.sku || '未提供 SKU') + '</small><small>' + esc(item.order_sn) + ' · ' + esc(item.supplier_name || '供应商未提供') + '</small><small>' + esc(item.warehouse_name || '目的仓未提供') + (item.plan_sn ? ' · ' + esc(item.plan_sn) : '') + '</small><span class="procure-image" data-image-index="'+i+'"></span></span></label>').join('');
    $('procureResults').querySelectorAll('input').forEach(input => input.onchange = () => {
      const item = records[Number(input.dataset.index)];
      if(input.checked) selected.set(key(item),item); else selected.delete(key(item));
      renderSelected();
    });
    renderSelected();
    renderImages();
  }
  function renderImages(){
    $('procureResults').querySelectorAll('[data-image-index]').forEach(host => {
      const value = images[records[Number(host.dataset.imageIndex)]?.sku];
      let url; try{url = value && new URL(value,location.href);}catch(e){}
      host.replaceChildren();
      if(!url || !['http:','https:'].includes(url.protocol)) return;
      const image = document.createElement('img'); image.src = typeof window.localProductImage==='function'?window.localProductImage(url.href,true):url.href; image.alt = '货品参考图'; image.loading = 'lazy';
      image.onerror = () => {host.textContent = '参考图暂时不可用，请核对品名、SKU 和供应商。';};
      host.appendChild(image);
    });
  }
  async function search(){
    const word = $('procureQ').value.trim();
    if(word.length < 2){feedback('请输入至少两个字或字符。不知道 PO 时，可输入 SKU、品名或供应商。'); return;}
    const token = generation, queryToken = ++queryGeneration;
    loading = true; controls(); feedback('正在查询采购资料…'); $('procureResults').inert = true;
    try{
      const data = await ui.request('GET','/purchase-candidates?q='+encodeURIComponent(word));
      if(token !== generation || queryToken !== queryGeneration) return;
      records = data.records || [];
      // 查询只补充可辨认资料，不改变员工跨查询已选的范围。
      records.forEach(item => {if(selected.has(key(item))) selected.set(key(item),item);});
      renderRecords();
      feedback(!records.length ? '没有查到对应采购。请核对关键词，或暂不关联，保留这一箱交采购／主管核对。' : data.has_more ? '匹配较多，请补充更准确的 PO、SKU 或品名再查；未显示的结果不会自动关联。' : '核对品名、SKU、供应商和采购单，只勾选这箱实际有的货。不确定时暂不关联。');
      if(ui.images && records.length) ui.images(records.map(item=>item.sku)).then(values => {
        if(token !== generation || queryToken !== queryGeneration) return;
        images = values || {}; renderImages();
      }).catch(()=>{});
    }catch(error){if(token === generation && queryToken === queryGeneration) feedback('采购资料暂时查不到：'+error.message+'。原箱和已选货品保留，可重试查询。',true);}
    finally{if(token === generation && queryToken === queryGeneration){loading = false; controls();}}
  }
  async function open(pkg){
    box = {...pkg}; context = null; selected = new Map(); records = []; images = {}; loading = true; saving = false; uncertain = false; correctionRequest=null;correctionRejected=false;correctionPath='/purchase-reconciliation';
    const token = ++generation; ++queryGeneration;
    $('procureBox').textContent = pkg.logistics_no;
    $('procureQ').value = ''; $('procureResults').innerHTML = ''; $('procureVerify').hidden = true;
    $('procureRefresh').hidden=true;
    ui.show(); feedback('正在核对这箱已有采购关联…'); renderSelected();
    try{
      const data = await ui.request('GET','/packages/'+pkg.package_id+'/purchase-link');
      if(token !== generation) return;
      context = data; selected = new Map((data.selected_items || []).map(item => [key(item),item]));
      $('procureBox').textContent=pkg.logistics_no+(data.review_required?' · 原有结果待核对':'');
      loading = false; renderSelected();
      loadGoodsFacts(token);
      if(!editable()){feedback(data.blocked_reason || '这箱已进入后续作业，请由主管核对已有任务后更正。',true); return;}
      const pending = pendingDraft();
      if(pending?.logistics_no === box.logistics_no){
        correctionRequest=pending.correctionRequest||null;
        correctionRejected=!!pending.correctionRejected;
        correctionPath=pending.correctionPath||'/purchase-reconciliation';
        if(correctionRequest){selected=new Map((pending.selected_items||[]).map(item=>[key(item),item]));uncertain=true;$('procureVerify').hidden=false;renderSelected();feedback('上次采购更正结果尚未确认，请先查询原操作结果，原内容保留。',true);return;}
        if(same(pending.selected_items || [],data.selected_items || [])){clearDraft(); feedback('上次选择已经保存，请返回原箱核对后继续质检。'); return;}
        if((pending.revision ?? null) === (data.revision ?? null)){
          selected = new Map((pending.selected_items || []).map(item=>[key(item),item]));
          uncertain = true; $('procureVerify').hidden = false; renderSelected();
          feedback('已恢复上次待确认的选择，请先查询保存结果，不要重新登记。',true); return;
        }
        clearDraft(); feedback('采购关联已被更新，当前显示原箱最新结果；请重新查询和核对货品后操作。',true); return;
      }
      const orders = data.order_sns || [];
      if(orders.length === 1){$('procureQ').value = orders[0]; await search();}
      else feedback('输入 PO、SKU、品名或供应商查找；不能确定时可返回原箱，原收货记录保留。');
    }catch(error){if(token === generation){context=null;feedback('这箱的关联资料或上次操作凭据未能取得：'+error.message+'。请保留本页，恢复后重试。',true); loading = false; controls();}}
  }
  async function verify(){
    if(saving) return;
    saving = true; controls(); const token = generation;
    feedback('正在核对上次保存结果…');
    try{
      if(correctionRequest){const result=await ui.request('GET','/packages/'+box.package_id+'/purchase-reconciliation/'+encodeURIComponent(correctionRequest.request_id));if(token!==generation)return;if(result.found){clearDraft();await ui.saved(box.logistics_no);return;}if(correctionRejected){$('procureRefresh').hidden=false;feedback('原记录已经变化，上次更正未保存。请重新读取原采购归属再核对；你的原选择保留。',true);}else{feedback('尚未查到原操作结果，原选择和凭据保留；可以使用原内容重试。',true);uncertain=false;}return;}
      const data = await ui.request('GET','/packages/'+box.package_id+'/purchase-link');
      if(token !== generation) return;
      if(same(data.selected_items || [],selection())){clearDraft(); await ui.saved(box.logistics_no); return;}
      if((data.revision ?? null) !== (context.revision ?? null)){
        clearDraft(); context.can_edit = false;
        feedback('这箱的采购关联已经变化，请返回原箱重新核对。当前已选范围没有再次提交。',true); return;
      }
      context = data; uncertain = false; clearDraft(); $('procureVerify').hidden = true;
      feedback('上次选择尚未保存，可以核对后重新确认；仍是原来这一箱。');
    }catch(error){if(token === generation) feedback('暂时无法核对结果：'+error.message+'。请保留本页，网络恢复后再查询，不要重新登记。',true);}
    finally{if(token === generation){saving = false; controls();}}
  }
  async function save(){
    if(saving || uncertain || !editable() || !selected.size&&!context?.can_correct) return;
    saving = true; controls(); const token = generation;
    feedback('正在保存本箱采购关联，请勿重复操作…');
    try{
      if(context.can_correct&&!correctionRequest)correctionRequest={request_id:uuid(),selected_items:selection(),expected_revision:context.revision??null};
      try{keepDraft();}catch(storageError){feedback('浏览器未能保留本次操作凭据；本次没有发送，请恢复存储后重试。',true);return;}
      const result=await ui.request('POST','/packages/'+box.package_id+(correctionRequest?correctionPath:'/purchase-link'),correctionRequest||{selected_items:selection(),expected_revision:context.revision ?? null});
      if(token !== generation) return;
      clearDraft();
      await ui.saved(box.logistics_no,result);
    }catch(error){
      if(token !== generation) return;
      if(error.status && error.status < 500 && error.status!==408 && error.status!==409){clearDraft();correctionRequest=null; feedback(error.message+'。原箱和选择保留，请核对后再操作。',true);}
      else {uncertain = true;correctionRejected=error.status===409;if(correctionRejected)try{keepDraft();}catch(storageError){} $('procureVerify').hidden = false; feedback((correctionRejected?error.message+'；':'')+'暂未确认保存结果，原箱与选择保留。请先“查询保存结果”，不要重复登记或改选。',true);}
    }finally{if(token === generation){saving = false; controls();}}
  }
  function init(options){
    ui = options;
    $('procureGoodsFacts').onclick=factsClick;
    const refresh=document.createElement('button');refresh.type='button';refresh.id='procureRefresh';refresh.className='btn btn-ghost btn-block';refresh.textContent='重新读取原采购归属';refresh.hidden=true;$('procureVerify').after(refresh);
    refresh.onclick=async()=>{if(saving||!correctionRejected)return;const token=generation;saving=true;controls();try{const data=await ui.request('GET','/packages/'+box.package_id+'/purchase-link');if(token!==generation)return;context=data;clearDraft();correctionRequest=null;correctionRejected=false;uncertain=false;refresh.hidden=true;$('procureVerify').hidden=true;renderSelected();feedback('已读取原记录最新关联：'+(data.selected_items||[]).map(row=>row.order_sn+' '+(row.sku||row.item_id)).join('；')+'。你的原选择仍保留，请重新核对后再保存。');}catch(error){if(token===generation)feedback('原采购归属未能读取，原选择保留：'+error.message,true);}finally{if(token===generation){saving=false;controls();}}};
    $('procureForm').onsubmit = e => {e.preventDefault(); if(!saving && !uncertain) search();};
    $('procureSave').onclick = save;
    $('procureVerify').onclick = verify;
    $('procureCancel').onclick = () => {if(saving) return; ++generation; ++queryGeneration; ui.cancel(box.logistics_no);};
  }
  return {init,open};
})();
