/* Reward evidence shares the target workbench, without an ERP read on page GET. */
(function(){
    'use strict';
    let controller,sequence=0,context,data,busy=false;
    const amount=value=>value==null?'—':'¥'+Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2});
    const node=(parent,tag,text,cls)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;parent.appendChild(el);return el;};
    const button=(parent,text,action,primary=false)=>{const el=node(parent,'button',text,primary?'mt-primary':'');el.type='button';el.onclick=action;return el;};
    const field=(parent,label,type,value)=>{const wrap=node(parent,'label',null,'mt-field');node(wrap,'span',label);const input=node(wrap,'input');input.type=type;input.value=value;return input;};
    const defaultMonth=()=>{const now=new Date();return new Date(now.getFullYear(),now.getMonth()-1,1).toLocaleDateString('sv-SE').slice(0,7);};
    let selectedMonth=defaultMonth(),status,content;
    async function request(path,options={}){
        const response=await fetch('/api/monthly-targets'+path,{...options,signal:options.signal||controller.signal,headers:{'Content-Type':'application/json'}});
        if(!response.ok){let reason='绩效资料读取失败，请重试';try{const body=await response.json();if(typeof body.detail==='string')reason=body.detail;}catch(_){}throw new Error(reason);}
        return response.json();
    }
    function personId(){
        if(context.management)return null;
        if(context.who==='all')return context.actor_id;
        // The target API already resolves aliases and filters the chosen person.
        const ids=[...new Set(context.rows.map(r=>r.user_id))];
        return ids.length===1?ids[0]:context.actor_id;
    }
    function query(){return new URLSearchParams({month:selectedMonth,...(context.management?{leader:context.who}:{user_id:personId()})});}
    async function load(){
        controller?.abort();controller=new AbortController();const seq=++sequence;
        busy=true;status.textContent='正在读取BI利润和周转快照…';content.inert=true;
        try{const response=await request('/performance?'+query());if(seq!==sequence)return false;data=response;render();status.textContent='';return true;}
        catch(error){if(seq===sequence&&error.name!=='AbortError'){status.textContent=(data?'上次已加载结果 · ':'')+error.message;if(!data)button(content,'重试读取',load);}return false;}
        finally{if(seq===sequence){busy=false;content.inert=false;}}
    }
    async function sync(userId=null){
        if(busy||(!userId&&!data?.can_manage))return;
        const seq=sequence;busy=true;content.inert=true;
        status.textContent=userId?'正在同步该运营的领星订单利润…':`正在同步当前范围 ${data.rows.length} 位运营的领星订单利润…`;
        try{
            const result=await request(`/performance/${selectedMonth}/sync`,{method:'POST',body:JSON.stringify({user_id:userId,leader:context.management?context.who:null})});
            if(seq!==sequence)return;
            const loaded=await load();
            if(loaded&&seq+1===sequence)status.textContent=result.cached?'刚刚已同步，展示该次读取结果；30秒后可再次刷新。':'领星订单利润已更新。';
        }catch(error){if(seq===sequence&&error.name!=='AbortError')status.textContent=error.message;}
        finally{if(seq===sequence){busy=false;content.inert=false;}}
    }
    function renderRules(parent,toolbar){
        const rules=data.rules;
        node(toolbar,'span',`订单利润 ≥ ${amount(rules.min_profit)}，周转 ≤ ${rules.max_turnover_days} 天，奖励 ${amount(rules.reward)}。`,'mt-performance-rule');
        if(!data.can_configure||!context.management)return;
        const details=node(parent,'details');node(details,'summary','维护绩效奖励规则');
        const form=node(details,'form',null,'mt-performance-rule-form');form.onsubmit=e=>e.preventDefault();
        const inputs={};
        for(const [key,label] of [['min_profit','利润门槛（元）'],['turnover_days','周转基准（天）'],['tolerance_percent','允许浮动（%）'],['reward','奖励（元）']]){
            const input=field(form,label,'number',rules[key]);input.min=key==='turnover_days'?'0.01':'0';input.max=key==='tolerance_percent'?'100':key==='turnover_days'?'10000':key==='reward'?'100000':'100000000';input.step='0.01';input.required=true;inputs[key]=input;
        }
        const approverField=node(form,'label',null,'mt-field');node(approverField,'span','停用店铺奖励确认人');
        const approver=node(approverField,'select');node(approver,'option','未配置').value='';
        for(const person of data.approver_candidates||[])node(approver,'option',person.name).value=String(person.id);
        approver.value=rules.suspension_approver_id==null?'':String(rules.suspension_approver_id);
        button(form,'保存规则',async()=>{
            if(busy||!form.reportValidity())return;
            const seq=sequence;
            busy=true;content.inert=true;
            try{await request('/performance/rules',{method:'PUT',body:JSON.stringify({version:rules.version,...Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.value])),suspension_approver_id:approver.value?Number(approver.value):null})});if(seq===sequence)await load();}
            catch(error){if(seq===sequence&&error.name!=='AbortError')status.textContent=error.message;}
            finally{if(seq===sequence){busy=false;content.inert=false;}}
        });
    }
    function renderTurnover(parent,person){
        node(parent,'strong',person.turnover?Number(person.turnover.days).toFixed(1)+' 天':'无有效周转数据',person.inventory_met==null?'mt-note':person.inventory_met?'mt-good':'mt-bad');
        if(person.turnover){
            node(parent,'small','库存日期 '+(person.turnover.inventory_date||'未提供'));
            node(parent,'small',`月中库存 ${person.turnover.inventory.toLocaleString('zh-CN')} · 日均单量 ${person.turnover.avg_daily_sales.toFixed(2)}`);
            if(person.turnover.stale)node(parent,'small','周转数据待更新');
            if(person.turnover.adjustment_state==='applied')node(parent,'small',`剔除停用 ${person.turnover.excluded_days} 店铺天 · 原周转 ${person.turnover.original_days.toFixed(1)} 天`);
            else if(person.turnover.adjustment_state)node(parent,'small',person.turnover.adjustment_state==='source_changed'?'停用调整未生效：日销量与月汇总不一致':'停用调整未生效：资料不完整','mt-warn');
        }
    }
    function renderBI(parent,person){
        const value=person.bi_profit??person.bi_known_profit;
        node(parent,'strong',amount(value),value>0?'mt-good':value<0?'mt-bad':'');if(person.bi_profit==null&&person.bi_known_profit!=null)node(parent,'small',`已知小计 ${person.bi_known_sites}/${person.bi_total_sites} 站`);if(person.bi_as_of)node(parent,'small','截至 '+person.bi_as_of);
        if(person.bi_empty_shops)node(parent,'small',`${person.bi_empty_shops} 店无本月利润记录，不计入利润汇总`);
    }
    function renderERP(parent,person){
        const value=person.lingxing?.profit;
        node(parent,'strong',value==null?(person.lingxing?.state==='empty'?'无订单利润':'未同步'):amount(value),value==null||person.profit_met==null?'mt-note':person.profit_met?'mt-good':'mt-bad');
        if(!context.management&&person.lingxing?.queried_at)node(parent,'small','刷新时间 '+person.lingxing.queried_at.replace('T',' '));
        if(person.lingxing?.empty_shops?.length)node(parent,'small',`${person.lingxing.empty_shops.length} 店无本月利润记录，不计入利润汇总`);
        if(person.lingxing&&!['available','empty'].includes(person.lingxing.state)){node(parent,'small',person.lingxing.profit!=null?'上次成功结果':'未取得完整利润');node(parent,'small',person.lingxing.state==='no_rows'?'请重新同步店铺利润':'最近同步失败');}
    }
    function noRewardReason(person){
        const review=person.award_review;
        if(review?.state==='rejected')return `${review.approver_name}已确认不发放`;
        if(person.criteria_met===true&&review?.state==='pending')return `须${review.approver_name||'指定确认人'}确认后才有奖励`;
        if(person.profit_met===false)return '订单利润未达到门槛';
        if(person.inventory_met===false)return '库存周转超过门槛';
        if(person.profit_met==null)return person.lingxing?'未取得有效订单利润，请同步':'尚未同步订单利润';
        if(person.inventory_met==null)return '未取得有效库存周转';
        return '未满足联合条件';
    }
    function renderReward(parent,person){
        node(parent,'strong',person.eligible===true?'有奖励 '+amount(person.reward):'无奖励 '+amount(0),person.eligible===true?'mt-good':'mt-bad');
        const review=person.award_review;
        node(parent,'small',person.eligible===true?(review?.state==='approved'?`${review.approver_name}已确认`:'符合参评条件'):noRewardReason(person),review?.state==='pending'&&person.criteria_met===true?'mt-warn':'');
    }
    async function saveAwardDecision(payload,message){
        if(busy)return;
        const seq=sequence;busy=true;content.inert=true;
        try{
            await request(`/performance/${selectedMonth}/award-decision`,{method:'POST',body:JSON.stringify(payload)});
            if(seq!==sequence)return;
            if(await load()&&sequence===seq+1)status.textContent=message;
        }catch(error){if(seq===sequence&&error.name!=='AbortError')status.textContent=error.message;}
        finally{if(seq===sequence){busy=false;content.inert=false;}}
    }
    function renderAwardDecision(parent,person){
        if(!data.can_decide_suspension||!person.suspension||!person.award_review)return;
        const details=node(parent,'details');node(details,'summary','奖励确认');
        const form=node(details,'form',null,'mt-performance-decision');form.onsubmit=e=>e.preventDefault();
        const reason=field(form,'奖励确认说明','text','');reason.required=true;reason.maxLength=1000;
        const decide=approve=>{if(form.reportValidity())return saveAwardDecision({user_id:person.user_id,version:person.award_review.version,evidence_token:person.award_review.evidence_token,approve,reason:reason.value},approve?'已确认该停用店铺的奖励资格。':'已确认不发放该停用店铺奖励。');};
        const approve=button(form,'确认奖励 '+amount(data.rules.reward),()=>decide(true),true);approve.disabled=person.criteria_met!==true||person.suspension.scope_changed;
        button(form,'不予奖励',()=>decide(false));
    }
    function renderDailyPanel(parent,person,daily){
        parent.replaceChildren();
        node(parent,'h4',person.name+' · 日销量');
        for(const shop of daily.shops){
            const section=node(parent,'section',null,'mt-performance-daily-shop');
            node(section,'h4',shop.name);
            const wrap=node(section,'div',null,'mt-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',shop.name+'日销量，可横向滚动');
            const table=node(wrap,'table',null,'mt-performance-daily-table');const header=node(node(table,'thead'),'tr');
            for(const label of ['日期','销量（件）','数据状态'])node(header,'th',label).scope='col';
            const body=node(table,'tbody');
            for(const day of shop.days){
                const row=node(body,'tr');
                node(row,'td',day.date);node(row,'td',day.sales==null?'—':day.sales.toLocaleString('zh-CN'),'mt-number');
                node(row,'td',day.state==='missing'?'无销量记录':day.state==='unknown'?'销量资料不完整':day.state==='zero'?'已记录为0':'有销量记录','mt-note');
            }
        }
    }
    function dailyToggle(parent,person){
        let pending,loaded=false,attempt=0;
        return async function toggle(open){
            ++attempt;pending?.abort();
            if(!open||loaded)return;
            const seq=sequence,current=attempt,signal=controller.signal,read=new AbortController();pending=read;
            const abort=()=>read.abort();signal.addEventListener('abort',abort,{once:true});
            parent.replaceChildren();node(parent,'p','正在读取日销量…','mt-note');
            try{
                const daily=await request(`/performance/${selectedMonth}/daily?`+new URLSearchParams({user_id:person.user_id}),{signal:read.signal});
                if(seq!==sequence||current!==attempt)return;
                renderDailyPanel(parent,person,daily);loaded=true;
            }catch(error){if(seq===sequence&&current===attempt&&error.name!=='AbortError'){parent.replaceChildren();node(parent,'p',error.message,'mt-warn');button(parent,'重试读取',()=>toggle(true));}}
            finally{signal.removeEventListener('abort',abort);}
        };
    }
    function rewardSummary(people){
        const qualified=people.filter(person=>person.eligible===true);
        return {qualified,failed:people.length-qualified.length,
            reviewPending:people.filter(person=>person.criteria_met===true&&person.award_review?.state==='pending').length,
            reward:people.filter(person=>person.eligible===true).reduce((sum,person)=>sum+Math.round(person.reward*100),0)/100};
    }
    function renderSummaryTable(parent,title,groups,bySite=false){
        const section=node(parent,'section');node(section,'h4',title);
        const wrap=node(section,'div',null,'mt-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',title+'，可横向滚动');
        const table=node(wrap,'table',null,'mt-performance-summary-table');
        const header=node(node(table,'thead'),'tr');
        for(const [index,label] of [bySite?'站点':'小组','有奖励',bySite?'关联可发奖励':'可发奖励','奖励人员'].entries())node(header,'th',label,index===2?'mt-number':'').scope='col';
        const body=node(table,'tbody');
        for(const [group,people] of groups){
            const stats=rewardSummary(people),row=node(body,'tr');
            const identity=node(row,'th');identity.scope='row';
            if(bySite)node(identity,'strong',group);
            else{
                row.dataset.team=group;
                const label=node(identity,'div',null,'mt-performance-identity');
                node(label,'i',null,'bi-rank-group-mark');node(label,'strong',group);
            }
            const counts=node(row,'td');
            node(counts,'strong',`${stats.qualified.length} / ${people.length} 人`,stats.qualified.length?'mt-good':'');
            if(stats.failed)node(counts,'small',`无奖励 ${stats.failed} 人`,'mt-bad');
            node(node(row,'td',null,'mt-number'),'strong',amount(stats.reward),stats.qualified.length?'mt-good':'');
            node(row,'td',stats.qualified.length?stats.qualified.map(person=>person.name).join('、'):'暂无奖励人员',stats.qualified.length?'mt-performance-names':'mt-note');
        }
        if(!groups.size)node(node(body,'tr'),'td','当前范围暂无参评人员').colSpan=4;
    }
    function renderManagementSummary(groups){
        const stats=rewardSummary(data.rows);
        const section=node(content,'section',null,'mt-performance-summary');section.setAttribute('aria-label','绩效达标汇总');
        node(section,'h4',`${data.month} 绩效达标汇总`);
        const facts=node(section,'dl',null,'mt-performance-summary-facts');
        for(const [label,value,tone] of [['参评人数',data.rows.length+' 人',''],['有奖励人数',stats.qualified.length+' 人','mt-good'],['可发奖励合计',amount(stats.reward),'mt-good'],['无奖励人数',stats.failed+' 人','mt-bad']]){
            const fact=node(facts,'div');node(fact,'dt',label);node(fact,'dd',value,tone);
        }
        const roster=node(section,'div',null,'mt-performance-qualified');node(roster,'span','奖励名单','mt-note');
        if(!stats.qualified.length)node(roster,'span','暂无奖励人员');
        for(const person of stats.qualified){
            const item=node(roster,'span',null,'mt-performance-qualified-person');
            node(item,'strong',person.name);node(item,'span',person.eligible===true?amount(person.reward):person.award_review?.state==='rejected'?'不予奖励':`待${person.award_review?.approver_name||'指定确认人'}确认`,person.eligible===true?'mt-good':'mt-warn');
        }
        if(stats.reviewPending)node(section,'p',`${stats.reviewPending} 人满足数值条件，须指定确认人确认后才有奖励，当前不计入奖励名单与金额。`,'mt-warn');
        const sites=new Map();
        for(const person of data.rows){
            const memberships=new Set(person.shops.map(shop=>{
                const code=String(shop.site||shop.name.split('-').at(-1)).trim().toUpperCase();
                return ['AU','UK','DE','FR'].includes(code)?code:'未标站点';
            }));
            if(!memberships.size)memberships.add('未标站点');
            for(const site of memberships){if(!sites.has(site))sites.set(site,[]);sites.get(site).push(person);}
        }
        const grid=node(section,'div',null,'mt-performance-summary-grid');
        renderSummaryTable(grid,'各小组达标情况',groups);
        renderSummaryTable(grid,'各站点达标情况',new Map([...sites].sort(([a],[b])=>a.localeCompare(b))),true);
        node(section,'p','仅统计档案正常的店铺，按个人联合条件判定；跨站人员在各站名单重复展示，站点关联奖励不可相加，总额按人计算。','mt-note');
    }
    function renderPersonal(person){
        const section=node(content,'section',null,'mt-performance-person');section.setAttribute('aria-label',person.name+'的绩效奖励');
        section.dataset.team=person.team;
        const head=node(section,'div',null,'mt-performance-person-head');
        const identity=node(head,'div',null,'mt-performance-identity');node(identity,'i',null,'bi-rank-group-mark');node(identity,'strong',person.name);node(identity,'span',person.team,'mt-note');identity.title=person.shops.map(shop=>shop.name).join('、');
        const conditions=node(head,'div',null,'mt-performance-conditions');
        for(const [label,met] of [['利润条件',person.profit_met],['库存条件',person.inventory_met]]){
            const item=node(conditions,'span',null,'mt-performance-condition');node(item,'span',label,'mt-note');node(item,'strong',met===true?'符合':'不符合',met===true?'mt-good':'mt-bad');
        }
        const metrics=node(section,'div',null,'mt-performance-metrics');
        for(const [label,draw] of [['库存周转',renderTurnover],['BI月利润',renderBI],['领星订单利润',renderERP],['绩效奖励',renderReward]]){
            const item=node(metrics,'div');node(item,'span',label,'mt-note');draw(item,person);
        }
        renderAwardDecision(section,person);
        const details=node(section,'details');node(details,'summary','日销量明细');const panel=node(details,'div',null,'mt-performance-daily-panel');
        const toggle=dailyToggle(panel,person);details.ontoggle=()=>toggle(details.open);
    }
    function render(){
        content.replaceChildren();
        const toolbar=node(content,'div',null,'mt-performance-toolbar');
        const month=field(toolbar,'考核月份','month',selectedMonth);month.max=defaultMonth();month.onchange=()=>{if(!month.value||!month.reportValidity())return;selectedMonth=month.value;data=null;content.replaceChildren();load();};
        button(toolbar,'刷新BI与周转',load);
        if(context.management&&data.can_manage)button(toolbar,'刷新全部领星利润',()=>sync(),true);
        if(!context.management&&data.rows.length===1){
            const person=data.rows[0];button(toolbar,'同步领星利润',()=>sync(person.user_id),true);
        }
        renderRules(content,toolbar);
        const sourceDates=data.rows.flatMap(person=>[person.turnover?.queried_at,person.lingxing?.queried_at])
            .filter(value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}(?:[T ]|$)/.test(value)).map(value=>value.slice(0,10)).sort();
        const updated=node(toolbar,'span',null,'mt-performance-updated');
        node(updated,'span','更新日期','mt-note');node(updated,'strong',sourceDates.at(-1)||'暂无更新');
        updated.title='库存与领星资料最近更新时间；各项以各自时间为准';
        if(!context.management){
            for(const person of data.rows)renderPersonal(person);
            if(!data.rows.length)node(content,'p','当前范围暂无完整授权的参评资料');
            return;
        }
        const groups=new Map();
        for(const person of data.rows){const team=person.team||'未标小组';if(!groups.has(team))groups.set(team,[]);groups.get(team).push(person);}
        renderManagementSummary(groups);
        const wrap=node(content,'div',null,'mt-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label','绩效奖励资料，可横向滚动');
        const table=node(wrap,'table',null,'mt-performance-table'),header=node(node(table,'thead'),'tr');
        for(const [index,title] of ['运营','库存周转','BI月利润','领星订单利润','利润参评','库存参评','奖励','领星更新时间','操作'].entries())node(header,'th',title,[1,2,3,6].includes(index)?'mt-number':'').scope='col';
        const body=node(table,'tbody');
        for(const [team,people] of groups){
            const groupRow=node(body,'tr',null,'mt-team-row');groupRow.dataset.team=team;
            const cell=node(groupRow,'td');cell.colSpan=9;
            const group=node(cell,'div',null,'bi-rank-group');
            node(group,'i',null,'bi-rank-group-mark');node(group,'strong',team);node(group,'span',`${people.length}人`,'mt-note');
            for(const person of people){
            const row=node(body,'tr',null,'mt-performance-row');row.dataset.team=team;
            const identity=node(row,'th');identity.scope='row';node(identity,'strong',person.name);
            identity.title=person.shops.map(shop=>shop.name).join('、');
            renderTurnover(node(row,'td',null,'mt-number'),person);
            renderBI(node(row,'td',null,'mt-number'),person);
            renderERP(node(row,'td',null,'mt-number'),person);
            for(const met of [person.profit_met,person.inventory_met])node(row,'td',met===true?'符合':'不符合',met===true?'mt-good':'mt-bad');
            renderReward(node(row,'td',null,'mt-number'),person);
            node(row,'td',person.lingxing?.queried_at?.replace('T',' ') || '未同步','mt-note');
            const action=node(row,'td');button(action,'同步领星利润',()=>sync(person.user_id));
            renderAwardDecision(action,person);
            const detailRow=node(body,'tr',null,'mt-performance-daily-row');detailRow.hidden=true;
            const detailCell=node(detailRow,'td');detailCell.colSpan=9;
            const panel=node(detailCell,'div',null,'mt-performance-daily-panel'),toggle=dailyToggle(panel,person);
            const expand=button(action,'日销量明细',()=>{detailRow.hidden=!detailRow.hidden;expand.textContent=detailRow.hidden?'日销量明细':'收起明细';return toggle(!detailRow.hidden);});expand.className='mt-row-action';
            }
        }
        if(!data.rows.length)node(node(body,'tr'),'td','当前范围暂无完整授权的参评资料').colSpan=9;
    }
    window.MonthlyPerformance={
        open(parent,options){
            controller?.abort();++sequence;context=options;data=null;parent.replaceChildren();
            status=node(parent,'p',null,'mt-performance-status');status.setAttribute('role','status');content=node(parent,'div');load();
        },
        close(){controller?.abort();++sequence;busy=false;}
    };
    window.addEventListener('pagehide',()=>window.MonthlyPerformance.close());
})();
