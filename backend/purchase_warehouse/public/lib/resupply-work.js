/* Original workbench detail: real goods association and source facts, no new receipt or ERP calls. */
(function(root){
  'use strict';
  const BASE='/api/purchase-warehouse/qc';
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const modeLabel=mode=>mode==='lingxing_stock'?'已在领星的合格库存':'原批合格余料（尚未入库）';
  const actions={link:'核对并关联实物',unlink:'撤销补发归属',finish:'确认本条补发已办完',reopen:'撤销办完确认',save:'记录配套来源',remove:'更正撤销配套来源',restore:'恢复原配套来源',record_quantity:'补记更正使用数量'};
  let options={},dialog,state=null,serial=0;
  function configure(value){options=value;}
  function pendingKey(){return 'warehouse-resupply-request:'+state.kind+':'+state.id;}
  function remember(value){try{if(value)sessionStorage.setItem(pendingKey(),JSON.stringify(value));else sessionStorage.removeItem(pendingKey());}catch(_){}}
  function recalled(){try{return JSON.parse(sessionStorage.getItem(pendingKey())||'null');}catch(_){return null;}}
  async function api(path,method='GET',body){
    const response=await fetch(BASE+path,{method,credentials:'include',...(body?{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
    let data;try{data=await response.json();}catch(_){throw new Error('回包不完整，请核对原请求结果');}
    if(!response.ok){const error=new Error(typeof data.detail==='string'?data.detail:'资料暂时读取失败');error.status=response.status;throw error;}
    return data;
  }
  function element(){
    if(dialog)return dialog;
    dialog=document.createElement('dialog');dialog.className='resupply-work';dialog.setAttribute('aria-label','本批补发作业');document.body.appendChild(dialog);
    dialog.addEventListener('cancel',event=>{if(state?.busy||state?.pending)event.preventDefault();});
    return dialog;
  }
  function message(text,error=false){const node=dialog.querySelector('[data-message]');node.textContent=text;node.className=error?'rw-error':'rw-warning';}
  function lock(value){state.busy=value;dialog.querySelectorAll('button,input,select').forEach(node=>node.disabled=value);}
  function pendingControls(){
    let check=dialog.querySelector('[data-pending-check]');
    if(!check){check=document.createElement('button');check.setAttribute('data-pending-check','');check.textContent='核对原保存结果';check.onclick=()=>load();dialog.querySelector('[data-message]').after(check);}
    let retry=dialog.querySelector('[data-pending-retry]');
    if(state.canRetryPending&&!retry){retry=document.createElement('button');retry.setAttribute('data-pending-retry','');retry.textContent='按原内容重试';retry.onclick=()=>write(null,true);check.after(retry);}
    dialog.querySelectorAll('button,input,select').forEach(node=>node.disabled=node!==check&&node!==dialog.querySelector('[data-refresh]')&&!(state.canRetryPending&&node===retry));
  }
  function path(){return state.kind==='resolution'?'/resupply/'+state.id+(state.packageId?'?package_id='+state.packageId:''):'/units/'+state.id+'/resupply-materials';}
  function historyHtml(data){
    return '<details><summary>补记、更正记录'+(data.truncated?'（仅显示部分）':'')+'</summary>'+(data.history||[]).map(event=>{
      const after=event.after||{},before=event.before||{},lines=[];
      const goods=(data.links||[]).find(g=>g.id===after.link_id);
      if(goods)lines.push([goods.snapshot.order_sn,goods.snapshot.sku,goods.snapshot.logistics_no].filter(Boolean).join(' · '));
      if(after.sku)lines.push(after.sku);
      if(after.mode)lines.push(modeLabel(after.mode));
      if(Object.prototype.hasOwnProperty.call(after,'quantity')){
        const quantity=value=>value==null?'未记录':value+' 个采购单位';
        lines.push((Object.prototype.hasOwnProperty.call(before,'quantity')?'原使用数量：'+quantity(before.quantity)+'；更正为：':'使用数量：')+quantity(after.quantity));
      }
      if(after.completed===true)lines.push('本条补发已确认办完');
      if(after.completed===false)lines.push('已撤销办完确认');
      if(after.cancelled)lines.push('原关联已撤销，原作业历史保留');
      if(after.needs_review)lines.push('后续实物和领星记录需要核对');
      return '<section><b>'+esc(actions[event.action]||event.action)+'</b><p>'+esc(event.actor)+' · '+esc(event.at.replace('T',' ').slice(0,16))+'</p>'+lines.map(line=>'<p>'+esc(line)+'</p>').join('')+'</section>';
    }).join('')+'</details>';
  }

  function goodsHtml(link){
    const source=link.snapshot||{};
    return '<section><b>'+esc(source.logistics_no||'原箱号未记录')+'</b><p>'+esc(source.order_sn)+' · '+esc(source.sku)+'</p><p>实收：'+(link.received_quantity==null?'未点数／未记录':esc(link.received_quantity)+' 个采购单位')+'</p>'
      +(link.cancelled?'<p class="rw-muted">原关联已撤销，原质检及入库历史保留。</p>':link.needs_review?'<p class="rw-warning">原实物或采购归属已有更正，需核对。</p>':'')
      +(link.items||[]).map(i=>'<p>第 '+esc(i.inspection_round||'—')+' 批 · '+esc(i.status)+'</p>'+(link.cancelled||link.needs_review?'':'<button data-unit="'+esc(i.unit_id)+'" data-item="'+esc(i.qc_item_id)+'" data-primary>'+esc(i.can_continue?i.action_label:'查看本批记录')+'</button>')).join('')
      +(!link.cancelled?'<button data-unlink="'+link.id+'">关联错了，撤销此归属</button>':'')+'</section>';
  }
  function resolutionHtml(data){
    let html='<h2>这条补发，接着做</h2><p><b>'+esc(data.order_sn)+' · '+esc(data.sku)+'</b></p><p>'+esc(data.product_name)+' · 原异常 #'+esc(data.exception_id)+'</p>'
      +(data.exception_status==='已关闭'?'<p class="rw-warning">原异常已关闭；这里仅补记实际发生的情况，不自动重开原异常。</p>':'')
      +'<p class="rw-muted">实物按本批质检。数量选填，不点数也可部分提交。</p>';
    const active=(data.links||[]).filter(x=>!x.cancelled);
    html+='<section><h3>本批实物</h3>';
    if(state.packageId){
      const candidates=(data.candidates||[]).filter(c=>!active.some(l=>l.items.some(i=>i.qc_item_id===c.qc_item_id)));
      html+=candidates.length?'<label>选择本箱实际补来的货<select name="item"><option value="">请选择</option>'+candidates.map(c=>'<option value="'+c.qc_item_id+'">'+esc(c.sku)+' · '+esc(c.logistics_no)+' · '+esc(c.status)+'</option>').join('')+'</select></label>'
        +'<label>对应哪票物流（可暂不选）<select name="shipment"><option value="">单号未提供／暂不确定</option>'+(data.shipments||[]).map(s=>'<option value="'+s.id+'">'+esc(s.tracking_no||'尚无单号')+(s.cancelled?'（原物流已取消，仍可补记实物）':'')+'</option>').join('')+'</select></label>'
        +'<label><input type="checkbox" name="confirmLink">核对过了，选中的实物是这条异常的补发货</label><button data-link data-primary>保存补发归属</button>':'<p>'+(active.length?'本箱已有的补发归属见下方。':'本箱暂无相同采购单和SKU的货品，请先在原箱核对采购关联。')+'</p>';
    }
    html+='<label>原收货箱号／快递单号<input name="box" autocomplete="off" placeholder="实物已收货，输入原箱单号"></label><button data-box>核对这箱货</button><p class="rw-muted">未登记的货，仍从原扫码入口登记；不另造一箱。</p></section>';
    html+=(data.links||[]).map(goodsHtml).join('');
    html+='<section><h3>整条补发的结果</h3><p>'+(data.completed?'本条已确认办完。原异常仍按原流程收尾。':'本条尚未确认办完。一批通过不会把后续未到货一起算完。')+'</p><label><input type="checkbox" name="confirmFinish">'+(data.completed?'原确认有误，需要恢复为尚未办完':'实物已经补足，相关批次都已质检通过，这条补发确实办完了')+'</label><button data-finish>'+ (data.completed?'撤销办完确认':'确认本条补发已办完')+'</button></section>';
    return html+historyHtml(data);
  }
  function materialHtml(data){
    let html='<h2>本批用哪些配套原料</h2><p><b>'+esc(data.target_sku)+'</b> · '+esc(data.status)+'</p><p class="rw-muted">这里只记录实际使用来源。新补来的货仍要质检；原合格余料不用重复检，已在领星的库存不会再报一次采购入库。</p>';
    for(const m of data.materials||[]){html+='<section><b>'+esc(m.sku)+'</b><p>'+esc(modeLabel(m.mode))+' · '+(m.quantity==null?'数量未记录':esc(m.quantity)+' 个采购单位')+'</p><p>'+esc(m.actor)+' · '+esc(m.at.replace('T',' ').slice(0,16))+'</p>'+(m.cancelled?'<p class="rw-muted">已更正撤销，原记录保留。</p><button data-restore="'+m.id+'">撤销更正，恢复原来源</button>':'<button data-remove="'+m.id+'">来源记错了，更正撤销</button>')+(m.needs_review?'<p class="rw-warning">配套来源或使用数量需要核对；原作业和领星记录保留，不会重做原业务。</p>':'')+'<details><summary>补记／更正这份原料的使用数量</summary><label>本批使用数量（选填）<input name="quantity-'+m.id+'" type="number" min="1" step="1" value="'+esc(m.quantity??'')+'" placeholder="未点数可留空"></label><button data-quantity="'+m.id+'">保存使用数量</button></details></section>';}
    const used=new Set((data.materials||[]).filter(m=>!m.cancelled).map(m=>m.sku));
    const missing=(data.missing||[]).filter(c=>!used.has(c.sku));
    if(data.can_save&&missing.length){html+='<section><label>需要配套的子件<select name="sku"><option value="">请选择</option>'+missing.map(c=>'<option>'+esc(c.sku)+'</option>').join('')+'</select></label>'
      +'<label>真实来源<select name="mode"><option value="qualified_unstocked">原批留下的合格余料，尚未入库</option><option value="lingxing_stock">已在领星的合格库存</option></select></label>'
      +'<label data-source-field>原质检／预检记录<select name="source"><option value="">请选择实际留料的原记录</option>'+(data.candidates||[]).map(c=>'<option value="'+c.qc_item_id+'" data-sku="'+esc(c.sku)+'">'+esc(c.sku)+' · '+esc(c.logistics_no||'原记录')+' · #'+esc(c.unit_id)+(c.prechecked?'（原预检，仍需核实合格）':'（原质检通过）')+'</option>').join('')+'</select></label>'
      +'<label>本批实际使用数量（选填）<input name="quantity" type="number" min="1" step="1" inputmode="numeric" placeholder="没有点数可以留空"></label>'
      +'<label><input type="checkbox" name="confirmMaterial">我已核对：这些原料合格、尚未用掉，并且用于当前这批</label><button data-save data-primary>保存本批配套来源</button></section>';}
    if(!data.can_save)html+='<p class="rw-muted">本批已进入后续流程；原来源可更正留痕，不能替换已执行的实物或重新入库。</p>';
    return html+historyHtml(data);
  }
  function paint(){
    const data=state.data;
    dialog.innerHTML='<div class="rw-head"><b>质检工作台 · 本批作业</b><button data-close>返回</button></div><p data-message role="status"></p><div data-body>'+(state.kind==='resolution'?resolutionHtml(data):materialHtml(data))+'</div><button data-refresh>重新核对资料</button>';
    dialog.querySelector('[data-close]').onclick=()=>{if(!state.busy&&!state.pending)dialog.close();};
    dialog.querySelector('[data-refresh]').onclick=()=>load();
    const value=name=>dialog.querySelector('[name="'+name+'"]')?.value;
    const checked=name=>!!dialog.querySelector('[name="'+name+'"]')?.checked;
    function bind(key,fn){dialog.querySelector(key)?.addEventListener('click',fn);}
    bind('[data-link]',()=>write({action:'link',qc_item_id:Number(value('item'))||null,shipment_id:Number(value('shipment'))||null,confirmed:checked('confirmLink')}));
    bind('[data-finish]',()=>write({action:data.completed?'reopen':'finish',confirmed:checked('confirmFinish')}));
    bind('[data-save]',()=>{
      const raw=value('quantity');if(raw!==''&&(!/^\d+$/.test(raw)||Number(raw)<=0)){message('数量请填正整数，或者留空。',true);return;}
      write({action:'save',sku:value('sku'),mode:value('mode'),source_item_id:value('mode')==='qualified_unstocked'?(Number(value('source'))||null):null,quantity:raw===''?null:Number(raw),confirmed:checked('confirmMaterial')});
    });
    dialog.querySelectorAll('[data-unlink]').forEach(button=>button.onclick=()=>write({action:'unlink',link_id:Number(button.dataset.unlink)}));
    dialog.querySelectorAll('[data-remove]').forEach(button=>button.onclick=()=>write({action:'remove',material_id:Number(button.dataset.remove)}));
    dialog.querySelectorAll('[data-restore]').forEach(button=>button.onclick=()=>write({action:'restore',material_id:Number(button.dataset.restore)}));
    dialog.querySelectorAll('[data-quantity]').forEach(button=>button.onclick=()=>{const raw=value('quantity-'+button.dataset.quantity);if(raw!==''&&(!/^\d+$/.test(raw)||Number(raw)<=0)){message('数量请填正整数，或者留空。',true);return;}write({action:'record_quantity',material_id:Number(button.dataset.quantity),quantity:raw===''?null:Number(raw)});});
    dialog.querySelectorAll('[data-unit]').forEach(button=>button.onclick=async()=>{try{dialog.close();await options.openItem?.(Number(button.dataset.item),Number(button.dataset.unit));}catch(error){dialog.showModal();message(error.message,true);}});
    bind('[data-box]',async()=>{
      const no=String(value('box')||'').trim();if(!no){message('请填实物原箱的单号。',true);return;}
      lock(true);
      try{
        const pre=await api('/precheck','POST',{logistics_no:no});
        if(!pre.found){message('还没有这箱收货记录，请从原扫码入口登记，再回来关联。',true);return;}
        await options.loadPackage?.(pre);
        state.packageId=pre.package_id;await load();
      }catch(error){message(error.message,true);}finally{lock(false);}
    });
    const filterSources=()=>{
      const field=dialog.querySelector('[data-source-field]');if(!field)return;
      field.hidden=value('mode')==='lingxing_stock';
      field.querySelectorAll('option[data-sku]').forEach(o=>o.hidden=o.dataset.sku!==value('sku'));
      const selected=field.querySelector('option:checked');if(selected?.dataset.sku&&selected.dataset.sku!==value('sku'))field.querySelector('select').value='';
    };
    dialog.querySelector('[name=mode]')?.addEventListener('change',filterSources);
    dialog.querySelector('[name=sku]')?.addEventListener('change',filterSources);filterSources();
  }
  async function load(){
    const draft={};dialog.querySelectorAll('[name]').forEach(n=>draft[n.name]={value:n.value,checked:n.checked});
    state.draft=draft;
    const token=++serial;lock(true);
    try{
      if(state.pending){await resolvePending();if(state.pending)return;}
      const data=await api(path());if(token!==serial)return;state.data=data;paint();
      for(const [name,value] of Object.entries(state.draft||{})){const field=dialog.querySelector('[name="'+name+'"]');if(field){field.value=value.value;field.checked=value.checked;}}
    }catch(error){if(token===serial)message(error.message,true);}finally{if(token===serial){lock(false);if(state.pending)pendingControls();}}
  }
  async function resolvePending(){
    const pending=state.pending;if(!pending)return;
    const result=await api('/resupply-requests/'+state.kind+'/'+state.id+'/'+pending.request_id);
    if(result.found){state.pending=null;state.canRetryPending=false;remember(null);message('原操作已保存，正在核对最新记录。');}
    else{state.canRetryPending=true;message('暂未查到原保存结果。可按原内容重试，仍使用同一请求，不另记一笔。');}
  }
  async function write(fields,retry=false){
    if(state.busy||(retry?(!state.pending||!state.canRetryPending):state.pending))return;
    if(!retry&&(['link','finish','reopen','save'].includes(fields.action))&&!fields.confirmed){message('请先核对并勾选这次实际情况。',true);return;}
    const req=retry?state.pending:{request_id:crypto.randomUUID(),expected_revision:state.data.revision,...fields,
      ...(state.kind==='resolution'?{decision_token:state.data.decision_token}:{})};
    state.pending=req;state.canRetryPending=false;remember(req);lock(true);message('正在保存，请稍候…');
    try{
      const target=state.kind==='resolution'?'/resupply/'+state.id+'/actions':'/units/'+state.id+'/resupply-materials';
      await api(target,'POST',req);state.pending=null;remember(null);
      const data=await api(path());state.data=data;paint();message(actions[req.action]+'已保存。原收货和原质检历史保留。');
      await options.onChanged?.();
    }catch(error){
      if(error.status&&error.status<500){state.pending=null;remember(null);}
      message(error.message+(state.pending?'。保存结果尚未确认，请点“核对原保存结果”，不要重复办理。':''),true);
    }finally{lock(false);if(state.pending)pendingControls();}
  }
  async function open(kind,id,packageId){
    if(state?.busy||state?.pending)return;
    state={kind,id,packageId,busy:false,pending:null,data:null};state.pending=recalled();
    const modal=element();modal.innerHTML='<div class="rw-head"><b>本批作业</b><button data-close>返回</button></div><p data-message role="status">正在读取原记录…</p><button data-refresh>重试读取</button>';
    modal.querySelector('[data-close]').onclick=()=>{if(!state.pending)modal.close();};modal.querySelector('[data-refresh]').onclick=load;
    if(!modal.open)modal.showModal();await load();
  }
  function mount(node,unit){
    if(!unit){node.innerHTML='';return;}
    node.className='resupply-unit-controls';
    node.innerHTML=(unit.kind==='combo'?'<button data-materials>核对本批配套原料／更正来源</button>':'')+(unit.resupply_links||[]).map(r=>'<div><button data-resolution="'+r.resolution_id+'">'+(r.legacy_reference?'旧补发参考 #'+r.exception_id+' · 核对实际归属':'原异常 #'+r.exception_id+' · 查看补发进度／确认办完')+'</button></div>').join('');
    node.querySelector('[data-materials]')?.addEventListener('click',()=>open('unit',unit.id));
    node.querySelectorAll('[data-resolution]').forEach(button=>button.onclick=()=>open('resolution',Number(button.dataset.resolution),unit.package?.package_id));
  }
  root.WarehouseResupplyWork={configure,openResolution:(rid,pid)=>open('resolution',rid,pid),openMaterials:uid=>open('unit',uid),mount,esc,modeLabel};
})(typeof window!=='undefined'?window:globalThis);
