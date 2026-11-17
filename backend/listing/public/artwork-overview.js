(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const number = value => Number(value).toLocaleString('zh-CN');
  const iso = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
  const stages = {
    unsubmitted: {title:'已开发 · 未提交作图', role:'运营确认是否需要作图', date:'产品开发日期', next:'确认作图需求 / 无需作图', step:'01'},
    unassigned: {title:'已提交 · 未分配', role:'分配负责人安排美工', date:'作图确认日期', next:'联系分配负责人安排美工', step:'02'},
    pending: {title:'已分配 · 未完成', role:'美工制作与交付', date:'分配日期', next:'跟进制作与交付', step:'03'},
    returned: {title:'退回 · 待补资料', role:'运营补全资料再提交', date:'退回日期', next:'补齐作图资料', step:'↩'},
    submitted_all: {title:'当前已提交作图 SKU', role:'当前有效需求，含待分配、制作中、退回和已交付', date:'最近确认日期', next:'按当前进度跟进', history:true},
    done: {title:'当前已交付 SKU', role:'按当前已出图状态统计，不等于绩效套数', date:'完成日期', next:'已交付', history:true},
    submitted: {title:'期间提交作图 SKU', role:'按最近确认日期归入所选周 / 月', date:'确认日期', next:'按当前进度跟进', history:true},
    completed: {title:'期间交付 SKU', role:'按完成日期归入所选周 / 月，包含往期提交', date:'完成日期', next:'已交付', history:true}
  };
  let data=null, request=null, sequence=0, detailRequest=null, detailSequence=0;
  let detail={state:'',person:'',dimension:'requesters',page:1};
  const requestedScope=new URLSearchParams(location.search).get('scope');
  let initialScope=true;
  const submittedTotal=p=>p.unassigned+p.pending+p.returned+p.done;
  function element(tag,text,className) { const el=document.createElement(tag); if(text!==undefined) el.textContent=text; if(className) el.className=className; return el; }
  function cell(row,text,className) { const el=element('td',text,className); row.append(el); return el; }
  function setAnchor(d) { $('anchor').value=$('period').value==='month'?iso(d).slice(0,7):iso(d); }
  function anchorDate() { const v=$('anchor').value; return new Date(`${v.length===7?v+'-01':v}T12:00:00`); }
  async function api(path, signal) {
    const cookie=document.cookie.split('; ').find(c=>c.startsWith('authorized-token='));
    const token=cookie?JSON.parse(decodeURIComponent(cookie.slice(cookie.indexOf('=')+1))).accessToken:null;
    const response=await fetch(`/api/listing/${path}`,{headers:token?{Authorization:`Bearer ${token}`}:{},signal});
    if(!response.ok) {
      const messages={401:'登录已过期，请返回门户重新登录。',403:'无权查看当前范围，请切换“我的需求”或联系管理员确认运营工作台及组长权限。',404:'当前后端尚未加载看板接口，请联系管理员更新服务。',422:'筛选参数无效，请检查日期后重试。'};
      throw new Error(messages[response.status]||'统计加载失败，请点击刷新重试。');
    }
    return response.json();
  }
  function closeDetails() { detailSequence++; detailRequest?.abort(); detail.state=''; $('detailPanel').hidden=true; document.querySelectorAll('.stage').forEach(el=>el.setAttribute('aria-pressed','false')); }
  function renderFlow() {
    $('flow').replaceChildren();
    for(const key of ['returned','unsubmitted','unassigned','pending']) {
      const s=stages[key];
      const button=element('button',undefined,'stage'); button.type='button'; button.dataset.state=key; button.setAttribute('aria-pressed','false');
      const top=element('span',undefined,'stage-top'); top.append(element('span',s.title),element('span',s.step,'stage-index'));
      const num=element('span',number(data.totals[key]),'stage-number'); num.append(element('small','SKU'));
      const aging=data.aging[key];
      const foot=aging.aged?`等待 ≥7 天 ${number(aging.aged)} · 最长 ${aging.maxDays} 天`:aging.unknown?`${number(aging.unknown)} 项等待日期未记录`:'暂无等待 ≥7 天的任务';
      button.append(top,num,element('span',s.role,'stage-role'),element('span',foot,`stage-foot${aging.aged?' attention':''}`));
      button.addEventListener('click',()=>openDetails(key)); $('flow').append(button);
    }
    $('actionNote').textContent=`优先补齐退回资料，再跟进等待较久的需求：${number(data.totals.unassigned)} 个 SKU 等待分配，${number(data.totals.returned)} 个需运营补资料；已分配任务中 ${number(data.aging.pending.aged)} 个已等待至少 7 天。未提交范围：${data.intakeScope==='year'?'今年开发':'全部历史'}。`;
  }
  function renderPeople() {
    if(!data) return;
    if(data.scope==='team') $('peopleDistribution').before($('peopleTable'));
    else $('peopleDistribution').after($('peopleTable'));
    const rows=data.requesters.filter(p=>p.name.includes($('search').value.trim()));
    const sort=$('sort').value;
    const backlog=p=>p.unassigned+p.pending+p.returned;
    rows.sort((a,b)=>(sort==='backlog'?backlog(b)-backlog(a):b[sort]-a[sort])||a.name.localeCompare(b.name,'zh-CN'));
    const columns=data.scope==='team'
      ? [['submitted_all','已提交合计'],['unassigned','待安排美工'],['pending','制作中'],['returned','需补资料'],['done','当前已交付'],['submitted','期间提交 SKU'],['completed','期间交付 SKU']]
      : [['returned','需补资料'],['unsubmitted','未提交作图'],['unassigned','待安排美工'],['pending','制作中'],['aged','等待 ≥7 天'],['submitted','期间提交 SKU'],['completed','期间交付 SKU']];
    const header=element('tr');
    for(const text of ['运营需求人（在职）',...columns.map(c=>c[1])]) { const th=element('th',text); th.scope='col'; header.append(th); }
    $('peopleHead').replaceChildren(header); $('people').replaceChildren();
    for(const p of rows) {
      const tr=element('tr'),nameCell=cell(tr,p.name);
      if(p.teams?.length) nameCell.append(element('span',p.teams.join('、'),'product-name'));
      for(const [key] of columns) {
        const value=key==='submitted_all'?submittedTotal(p):p[key];
        const td=cell(tr,undefined,value===0?'zero':key==='aged'?'waiting':'');
        if(stages[key]&&value) { const button=element('button',number(value),'count'); button.type='button'; button.setAttribute('aria-label',`${p.name}，${stages[key].title} ${value} 个 SKU，查看明细`); button.addEventListener('click',()=>openDetails(key,p.name)); td.append(button); }
        else td.textContent=number(value);
      }
      $('people').append(tr);
    }
    if(!rows.length) { const tr=element('tr'); const text=$('search').value.trim()?'没有匹配的成员，请清空人员搜索。':data.scope==='team'?'本组暂无可匹配的在职成员，请核对组长、成员及姓名设置。':'当前范围没有匹配的需求人，可切换“全部运营”查看。'; const td=cell(tr,text,'empty'); td.colSpan=columns.length+1; $('people').append(tr); }
    $('peopleTitle').textContent=data.scope==='team'?'本组成员作图 SKU 汇总':'运营需求分布';
    $('peopleCaption').textContent=`${data.scope==='team'?'本组在职成员（无提交的成员显示 0）':'当前待处理'} · 期间列：${data.start} ～ ${data.end}`;
    $('peopleSummary').textContent=`当前展示 ${rows.length} 人${data.scope==='team'?' · 已提交合计 '+number(rows.reduce((n,p)=>n+submittedTotal(p),0))+' SKU':''} · 已提交待跟进 ${number(rows.reduce((n,p)=>n+backlog(p),0))} SKU · 期间交付 ${number(rows.reduce((n,p)=>n+p.completed,0))} SKU`;
    $('peopleNote').textContent=data.scope==='team'
      ? '本组按需求人的当前在职归属汇总有效作图需求，包含精铺和铺货，不把未提交、已取消或无需作图的产品计入“已提交合计”。共享图的不同 SKU 各计 1，重提不重复累计，不等于作图套数；期间提交按最近确认日期计算。'
      : '人员表合计只含所展示的在职人员；工作流还含未登记及历史归属任务。未提交产品需先由运营确认是否要作图，并非全部都应交给美工。';
    const chartRows=[...rows].sort((a,b)=>backlog(b)-backlog(a)||a.name.localeCompare(b.name,'zh-CN')).slice(0,12);
    $('distributionNote').textContent=`按已提交待跟进量排列${rows.length>12?'，显示前 12 人，完整数据见下表':''}；未提交产品单列，交付量按顶部所选期间统计。`;
    window.ArtworkOverviewCharts?.distribution($('distribution'),chartRows,(state,person)=>openDetails(state,person));
    $('intakeLeaders').replaceChildren();
    const intake=rows.filter(p=>p.unsubmitted>0).sort((a,b)=>b.unsubmitted-a.unsubmitted).slice(0,5);
    if(!intake.length) $('intakeLeaders').append(element('p','当前人员范围暂无未提交产品。','note'));
    else for(const p of intake) { const row=element('button',undefined,'intake-person'); row.type='button'; row.append(element('span',p.name),element('strong',number(p.unsubmitted))); row.addEventListener('click',()=>openDetails('unsubmitted',p.name)); $('intakeLeaders').append(row); }
  }
  function renderDelivery() {
    const t=data.totals; $('metrics').replaceChildren();
    const periodLabel=data.period==='month'?`${data.start.slice(0,4)}年${data.start.slice(5,7)}月`:`${data.start} ～ ${data.end}`;
    $('deliveryTitle').textContent=`提交与交付趋势 · ${periodLabel}`;
    for(const [label,value,note] of [['期间提交',t.submitted,'最近一次确认作图'],['期间交付',t.completed,'包含往期提交、本期交付'],['当前待交付',t.unassigned+t.pending+t.returned,'全部历史已提交任务，含退回补资料']]) {
      const metric=element('div',undefined,'metric'); metric.append(element('span',label),element('strong',number(value)),element('span','SKU'),element('small',label==='当前待交付'?note:`${periodLabel} · ${note}`)); $('metrics').append(metric);
    }
    $('trendNote').textContent=`${data.period==='month'?'近 12 个月':'近 12 周'} · ${data.end>=iso(new Date())?'当前期间尚未结束，请勿直接与完整往期比较。':'各期按现有留存记录统计。'}提交和完成不是同一批需求，不计算完成率。`;
    $('historyTitle').textContent=data.period==='month'?'近 12 个月提交与完成':'近 12 周提交与完成';
    $('history').replaceChildren();
    for(const p of data.periods) { const tr=element('tr'); cell(tr,`${p.start} ～ ${p.end}`); cell(tr,number(p.submitted)); cell(tr,number(p.completed)); $('history').append(tr); }
    $('missingDates').textContent=`缺失确认日期 ${number(data.missingDates.submitted)} 个 SKU；已出图但缺完成日期 ${number(data.missingDates.completed)} 个；未提交但缺产品开发日期 ${number(data.unsubmittedUnknownDates)} 个（只计入“全部历史”）。缺日期不计入相应期间或等待天数。`;
    if(window.ArtworkOverviewCharts) window.ArtworkOverviewCharts.render($('trend'),data.periods,data.period);
    else $('trend').textContent='趋势图暂不可用，可展开下方历史数据表查看。';
  }
  function renderPrecision() {
    const fine=data.precision;
    $('fineTeams').replaceChildren(); $('fineRows').replaceChildren();
    $('finePeriod').textContent='';
    if(!fine) { $('fineStatus').textContent='精铺接口尚未更新，请更新后端服务'; return; }
    $('fineStatus').textContent=`已接入 · 已提交待跟进 ${number(fine.totals.unassigned+fine.totals.pending+fine.totals.returned)} SKU`;
    $('finePeriod').textContent=`期间：${fine.start} ～ ${fine.end} · 当前范围：${data.scope==='mine'?'我的需求':'全部运营'}`;
    for(const team of fine.teams) $('fineTeams').append(element('span',`${team.name} · 制作中 ${number(team.pending)} · 期间交付 ${number(team.completed)}`));
    for(const person of fine.requesters) {
      const tr=element('tr'); cell(tr,person.name);
      cell(tr,person.designers.join('、')||'未分配');
      for(const key of ['unsubmitted','unassigned','pending','returned','submitted','completed']) {
        const td=cell(tr);
        if(stages[key]&&person[key]) { const button=element('button',number(person[key]),'count'); button.type='button'; button.setAttribute('aria-label',`${person.name} 精铺 ${stages[key].title}，查看明细`); button.addEventListener('click',()=>openDetails(key,person.name,'requesters','precision')); td.append(button); }
        else td.textContent=number(person[key]);
      }
      $('fineRows').append(tr);
    }
    if(!fine.requesters.length) { const tr=element('tr'); cell(tr,'当前范围暂无精铺作图数据，可切换“全部运营”查看。','empty').colSpan=8; $('fineRows').append(tr); }
  }
  function openDetails(state,person='',dimension='requesters',business='bulk') {
    detail={state,person,dimension,business,page:1}; $('agedOnly').checked=false;
    $('detailPanel').hidden=false; $('detailTitle').textContent=stages[state].title;
    $('detailSubtitle').textContent=`${person||data.scopeName||'全部运营'} · ${stages[state].role}${['submitted','completed'].includes(state)?' · '+data.start+' ～ '+data.end:''}`;
    $('stageDateLabel').textContent=stages[state].date;
    $('waitingFilter').hidden=!!stages[state].history;
    $('elapsedLabel').textContent=stages[state].history?'距今日天数':'等待天数';
    document.querySelectorAll('.stage').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.state===state)));
    $('detailPanel').scrollIntoView({behavior:'smooth',block:'start'}); loadDetails();
  }
  async function loadDetails() {
    const version=++detailSequence; detailRequest?.abort(); const controller=detailRequest=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),30000); $('detailBody').hidden=true; $('detailStatus').className='note'; $('detailStatus').textContent='正在加载任务明细…';
    try {
      const params=new URLSearchParams({...detail,intakeScope:data.intakeScope,scope:data.scope,teamId:$('teamId').value,
        period:data.period,date:data.start,agedOnly:String($('agedOnly').checked)});
      const result=await api(`artwork-public-details?${params}`,controller.signal); if(version!==detailSequence) return;
      $('detailRows').replaceChildren();
      for(const item of result.items) {
        const tr=element('tr'),sku=cell(tr,item.sku); sku.append(element('span',item.productName,'product-name'));
        const label={unsubmitted:'未提交',unassigned:'待分配',pending:'制作中',returned:'待补资料',done:'已交付'}[item.state];
        const next=stages[item.state]?.next||stages[detail.state].next;
        cell(tr,item.requester); cell(tr,item.designer); cell(tr,item.stageDate||'未记录'); cell(tr,item.waitingDays===null?'未记录':`${item.waitingDays} 天`,!stages[detail.state].history&&item.waitingDays>=7?'waiting':''); cell(tr,label&&label!==next?`${label} · ${next}`:next); $('detailRows').append(tr);
      }
      if(!result.items.length) { const tr=element('tr'); const td=cell(tr,'当前条件下没有匹配的 SKU','empty'); td.colSpan=6; $('detailRows').append(tr); }
      $('detailStatus').textContent=`共 ${number(result.total)} 个 SKU · ${stages[detail.state].history?'日期缺失的记录排在最后':'按等待时间从长到短排列'} · 业务操作请进入相应工作台`;
      $('detailPage').textContent=`${detail.page} / ${Math.max(1,Math.ceil(result.total/result.pageSize))}`;
      $('detailPrevious').disabled=detail.page<=1; $('detailNext').disabled=detail.page*result.pageSize>=result.total; $('detailBody').hidden=false;
    } catch(error) { if(version===detailSequence) { $('detailStatus').className='note error'; $('detailStatus').textContent=error.name==='AbortError'?'明细加载超时，请重新点击环节重试。':error.message; } }
    finally { clearTimeout(timeout); }
  }
  async function load() {
    if(!$('filters').reportValidity()) return;
    const version=++sequence; request?.abort(); const controller=request=new AbortController(); const timeout=setTimeout(()=>controller.abort(),30000);
    data=null;
    for(const id of ['people','fineRows','fineTeams','detailRows','metrics','history','flow']) $(id).replaceChildren();
    closeDetails(); $('results').hidden=true; $('deliveryResults').hidden=true; $('deliveryPanel').hidden=true; $('finePanel').hidden=true; $('status').className='note'; $('status').textContent='正在加载运营需求…';
    try {
      const params=new URLSearchParams({period:$('period').value,date:iso(anchorDate()),intakeScope:$('intakeScope').value,scope:$('scope').value,teamId:$('scope').value==='team'?$('teamId').value:'0'});
      const result=await api(`artwork-public-overview?${params}`,controller.signal); if(version!==sequence) return;
      $('teamScope').hidden=!result.canViewTeam; $('teamScope').disabled=!result.canViewTeam;
      const teamId=$('teamId').value;
      $('teamId').replaceChildren(element('option','全部负责小组')); $('teamId').firstChild.value='0';
      for(const team of result.teamOptions||[]) { const option=element('option',team.name); option.value=String(team.id); $('teamId').append(option); }
      $('teamId').value=[...(result.teamOptions||[])].some(team=>String(team.id)===teamId)?teamId:'0';
      if(initialScope) {
        initialScope=false;
        if(!requestedScope&&result.canViewTeam) { $('scope').value='team'; return load(); }
      }
      data=result; $('teamFilter').hidden=data.scope!=='team'||(data.teamOptions||[]).length<2;
      $('scopeDescription').textContent=data.scope==='team'
        ? '按本人负责的小组汇总在职成员提交作图的 SKU，精铺与铺货统一展示；只读查看，派单和验收仍走原流程。'
        : '从需求准备到出图交付，先处理需要你推进的事。仅运营开发可访问 · 铺货统计含 PH 的 SKU，精铺在下方独立展示。';
      $('results').hidden=false; $('deliveryResults').hidden=false; $('deliveryPanel').hidden=false; $('finePanel').hidden=data.scope==='team'; renderFlow(); renderPeople(); renderDelivery(); if(data.scope!=='team') renderPrecision();
      $('status').textContent=`${data.scopeName||'未登记姓名'} · 更新于 ${data.updatedAt.replace('T',' ')}（北京时间） · 单位：SKU${data.excludedMembers?.length?' · 同名账号暂未统计：'+data.excludedMembers.join('、')+'，请联系管理员核对':''}${data.unnamedMembers?' · '+data.unnamedMembers+' 名成员未登记姓名，暂无法归属 SKU':''}`;
    } catch(error) { if(version===sequence) { $('status').className='note error'; $('status').textContent=error.name==='AbortError'?'统计加载超时，请点击刷新重试。':error.message; } }
    finally { clearTimeout(timeout); }
  }
  $('filters').addEventListener('submit',event=>{event.preventDefault();load();});
  $('period').addEventListener('change',()=>{const d=anchorDate(); const month=$('period').value==='month'; $('anchor').type=month?'month':'date'; $('anchor').min=month?'2000-01':'2000-01-01'; $('anchor').max=month?'2100-12':'2100-12-31'; $('dateLabel').textContent=month?'月份':'周内日期';setAnchor(d);load();});
  $('anchor').addEventListener('change',load); $('intakeScope').addEventListener('change',load);
  $('scope').addEventListener('change',load); $('search').addEventListener('input',renderPeople); $('sort').addEventListener('change',renderPeople);
  $('teamId').addEventListener('change',load);
  for(const [id,step] of [['previous',-1],['next',1]]) $(id).addEventListener('click',()=>{if(!$('filters').reportValidity()) return; const d=anchorDate(); if($('period').value==='month') d.setMonth(d.getMonth()+step,1);else d.setDate(d.getDate()+step*7);setAnchor(d);load();});
  $('current').addEventListener('click',()=>{setAnchor(new Date());load();});
  $('closeDetails').addEventListener('click',closeDetails); $('agedOnly').addEventListener('change',()=>{detail.page=1;loadDetails();});
  for(const [id,step] of [['detailPrevious',-1],['detailNext',1]]) $(id).addEventListener('click',()=>{detail.page+=step;loadDetails();});
  if(['mine','all','team'].includes(requestedScope)) $('scope').value=requestedScope;
  setAnchor(new Date());load();
})();
