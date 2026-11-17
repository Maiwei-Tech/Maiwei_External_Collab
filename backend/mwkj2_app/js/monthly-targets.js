/* Shared target editor: one API and one formal version in both BI pages. */
(function () {
    'use strict';
    const root = document.getElementById('monthly-targets');
    if (!root) return;
    const management = root.dataset.mode === 'management';
    const standalone = root.dataset.standalone === 'true';
    let result, sequence = 0, controller, currentKey = '', busy = false;
    const selected = new Set(), edited = new Map(), reviewReasons = new Map();
    const reviewEvidence = new Map();
    const profitViews = new Map();
    const initialParams = new URLSearchParams(location.search);
    let activeReviewKey = '', reviewEditorHost, updateReviewEditor, updatePublishAll;
    const managementColumns = 10;
    const statusNames = {missing:'未填写',draft:'草稿',submitted:'待审核',returned:'已退回',reviewed:'已审核待下发',published:'已下发'};
    const amount = value => value == null ? '—' : '¥' + Number(value).toLocaleString('zh-CN', {maximumFractionDigits:2});
    const confirmationName = c => ({pending:'待运营确认',confirmed:'运营已确认',automatic:'超时自动确认',default_confirmed:'默认已确认'})[c.state];
    const confirmationTime = value => value ? value.replace('T',' ').replace(/\.\d+/,'').replace('+08:00','') : '';
    const targetLocked = r => r.target_locked===true || r.formal!=null&&['confirmed','automatic','default_confirmed'].includes(r.confirmation?.state);
    const targetLockReason = '目标已下发且已确认，申报、措施及审核目标已锁定，不能修改或重新下发';
    const progressText = row => row.rate == null ? (row.met == null ? '—' : row.met ? '已达成' : '尚未达成') : (row.rate * 100).toFixed(1) + '%';
    const historicalRewardText = (reward,met) => reward!=null?'奖励'+amount(reward):met===false?'无奖励':'奖励待核';
    function historicalAwardReason(original) {
        const parts=original?.reported_reward_parts,reasons=[];
        if(parts?.attainment>0)reasons.push('达成奖'+amount(parts.attainment));
        if(parts?.ranking>0)reasons.push('排名奖'+amount(parts.ranking));
        return reasons.join('＋');
    }
    const historicalReview = row => !row.id && row.reviewed == null && row.formal == null
        && row.historical_result?.scope_matches === true && row.historical_result.target != null ? row.historical_result : null;
    function el(parent, tag, text, cls) {
        const node = document.createElement(tag);
        if (text != null) node.textContent = text;
        if (cls) node.className = cls;
        parent.appendChild(node); return node;
    }
    function button(parent, label, action, primary=false) {
        const node = el(parent, 'button', label, primary ? 'mt-primary' : '');
        node.type = 'button'; node.onclick = action; return node;
    }
    function field(parent, label, type='text', value='') {
        const wrap = el(parent, 'label', null, 'mt-field'); el(wrap,'span',label);
        const input = el(wrap, type === 'textarea' ? 'textarea' : 'input');
        if (type !== 'textarea') input.type = type;
        input.value = value ?? ''; return input;
    }
    function scope() {
        return management ? (typeof currentPerson === 'string' ? currentPerson : 'all')
            : (typeof currentMerchandising === 'string' ? currentMerchandising : 'all');
    }
    const canEditReview = () => result?.can_edit_review ?? result?.can_review;
    const canPublish = () => result?.can_publish ?? result?.can_review;
    const canReturn = () => result?.can_return ?? result?.can_review;
    async function request(path, options={}) {
        const response = await fetch('/api/monthly-targets' + path, {...options, signal:options.signal ?? controller?.signal,
            headers:{'Content-Type':'application/json', ...options.headers}});
        if (!response.ok) {
            let message = '目标读取失败，请重试';
            let code = '';
            try { const data = await response.json(); message = typeof data.detail === 'string' ? data.detail : '请检查填写金额、月份和必填内容'; code = data.code || ''; } catch (_) { /* non-JSON server response */ }
            if(response.status===404)message='月度目标接口尚未加载，请更新并重启开发后端';
            const error=new Error(message);
            error.setupRequired=response.status===404||code==='monthly_targets_migration_pending';
            throw error;
        }
        return response.json();
    }
    const head = el(root,'header',null,'mt-head');
    const title=el(head,'div',null,'mt-title');
    const pageTitle=el(title,'h3',management ? '月度目标审核' : '我的月度目标');
    const accessNote=el(title,'span',null,'mt-note mt-review-access');
    const controls = el(head,'div',null,'mt-controls');
    const requestedMonth=initialParams.get('month');
    const month = field(controls,'目标月份','month',/^\d{4}-\d{2}$/.test(requestedMonth || '')?requestedMonth:new Date().toLocaleDateString('sv-SE').slice(0,7));
    button(controls,'刷新',()=>load(true));
    button(controls,'导出核对表',async()=>{
        try {
            const response = await fetch(`/api/monthly-targets/${month.value}/export`,{signal:controller?.signal});
            if (!response.ok) throw new Error('导出失败，请刷新重试');
            const url=URL.createObjectURL(await response.blob()), a=document.createElement('a');
            a.href=url; a.download=`月度目标-${month.value}.csv`; a.click(); URL.revokeObjectURL(url);
        } catch(e) { if(e.name!=='AbortError') message.textContent=e.message; }
    });
    const publishControls=management?el(controls,'div',null,'mt-publish-all'):null;
    const message = el(root,'p',null,'mt-message'); message.setAttribute('role','status');
    const featureTabs=standalone&&window.MonthlyPerformance?el(root,'div',null,'mt-feature-tabs'):null;
    let activeFeature=initialParams.get('feature')==='performance'&&featureTabs?'performance':'targets', targetTab, performanceTab;
    if(featureTabs){
        featureTabs.setAttribute('aria-label','目标与绩效');
        targetTab=button(featureTabs,'月度目标',()=>{if(busy)return;activeFeature='targets';window.MonthlyPerformance.close();render();});
        performanceTab=button(featureTabs,'绩效奖励',()=>{if(!result||busy)return;clearReviewEvidence();activeFeature='performance';render();});performanceTab.disabled=true;
    }
    const body = el(root,'div');
    const performanceHost=featureTabs?el(root,'section',null,'mt-performance-host'):null;
    if(performanceHost)performanceHost.hidden=true;
    function rows() {
        const who=scope();
        return (result?.rows || []).filter(r=>who==='all' ? (management || r.user_id===result.actor_id) : (management ? r.leader===who : true));
    }
    async function mutate(path, payload, method='POST', preserveOtherDrafts=false) {
        if (busy) return;
        const changed=new Set((payload.items || []).map(item=>item.id));
        const untouched=new Set(rows().filter(r=>r.id&&!changed.has(r.id)).map(r=>`${r.id}:${r.version}`));
        const drafts=preserveOtherDrafts?{keys:untouched,edited:new Map(edited),reasons:new Map(reviewReasons),selected:new Set(selected)}:null;
        busy=true; body.inert=true; controls.inert=true; message.textContent='正在保存…';
        updatePublishAll?.();
        const seq=sequence;
        try {
            await request(path,{method,body:JSON.stringify(payload)});
            if (seq!==sequence) return;
            edited.clear(); selected.clear();
            await load(true,drafts);
            if (!management) window.syncWeeklyAssessment?.();
            else if(typeof updatePuhuoWatchlist==='function') updatePuhuoWatchlist(true);
        } catch(e) {
            if (seq===sequence && e.name!=='AbortError') message.textContent=e.message+'；尚未确认成功，请刷新核对后再操作。';
        } finally {
            busy=false;
            if(seq===sequence || !body.inert) { body.inert=false; controls.inert=false; }
            updatePublishAll?.();
        }
    }
    async function syncTargetProfit(r) {
        if(busy)return;
        const seq=sequence, period=month.value;
        busy=true;body.inert=true;controls.inert=true;updatePublishAll?.();
        message.textContent='正在同步领星订单利润…';
        try {
            const response=await request(`/${period}/profit-sync`,{method:'POST',body:JSON.stringify({user_id:r.user_id})});
            if(seq!==sequence)return;
            for(const item of response.rows || []){
                const row=result.rows.find(row=>row.user_id===item.user_id&&row.site===item.site);
                if(row)row.lingxing_profit=item.lingxing_profit;
            }
            for(const view of profitViews.values())if(view.host.isConnected)view.draw();
            message.textContent=response.cached?'已显示最近一次同步结果。':'领星订单利润已更新。';
        } catch(e) {
            if(seq===sequence&&e.name!=='AbortError'){
                for(const row of result.rows.filter(row=>row.user_id===r.user_id)){
                    row.lingxing_profit={...row.lingxing_profit,state:'stale'};
                }
                for(const view of profitViews.values())if(view.host.isConnected)view.draw();
                message.textContent=e.message;
            }
        } finally {
            busy=false;
            if(seq===sequence){body.inert=false;controls.inert=false;}
            updatePublishAll?.();
        }
    }
    function renderTargetProfit(parent,r) {
        const host=el(parent,'div',null,'mt-target-profit');
        host.setAttribute('aria-label',`${r.name} · ${r.site} · 领星订单利润`);
        const draw=()=>{
            host.replaceChildren();
            const source=r.lingxing_profit, original=r.historical_result?.scope_matches?r.historical_result:null;
            const goal=r.formal??original?.target;
            const valid=source?.profit!=null&&Number.isFinite(Number(source.profit));
            const fresh=source?.state==='available', met=valid&&goal!=null?Number(source.profit)>=Number(goal):null;
            el(host,'span','领星订单利润','mt-note');
            el(host,'strong',valid?amount(source.profit):source?.state==='empty'?'无利润记录':'未同步',
                fresh&&met!=null?met?'mt-good':'mt-bad':'');
            if(valid&&goal!=null){
                el(host,'span',`${fresh?'领星':'上次'}${met?'已达成':'未达成'}${goal>0?' · '+(Number(source.profit)/goal*100).toFixed(1)+'%':''}`,
                    fresh?(met?'mt-good':'mt-bad'):'mt-note');
            }
            if(valid&&original?.reported_actual!=null){
                const delta=Math.round((Number(source.profit)-Number(original.reported_actual))*100)/100;
                el(host,'span',`较原表 ${delta>0?'+':''}${amount(delta)}`,'mt-note');
            }
            el(host,'span',source?.queried_at?'刷新时间 '+confirmationTime(source.queried_at):'尚未同步领星','mt-note');
            if(source?.end)el(host,'span',`统计至 ${source.end}`,'mt-note');
            if(source?.state==='stale')el(host,'span',valid?'本次同步失败，保留上次成功结果':'同步未成功，请重试','mt-warn');
            if(r.user_id===result.actor_id||result.can_inspect||result.can_review||result.can_configure){
                const sync=button(host,'同步领星利润',()=>syncTargetProfit(r));
                const future=month.value>new Date().toLocaleDateString('sv-SE').slice(0,7);
                sync.disabled=future||r.historical_result?.scope_matches===false;
                sync.title=future?'目标月份尚未开始':r.historical_result?.scope_matches===false?'请先核对原表与目标店铺范围':'按所选月份同步该运营目标范围内的领星订单利润';
            }
        };
        profitViews.set(`${r.user_id}:${r.site}`,{host,draw});draw();
    }
    function showProfit(parent,r,compact=false) {
        el(parent,'strong',amount(r.actual),r.actual==null?'':Number(r.actual)>0?'mt-good':Number(r.actual)<0?'mt-bad':'');
        if(compact)parent.title=[r.as_of?'截至 '+r.as_of:'利润待更新',r.source_complete?'数据覆盖月末':'',r.source_reason || ''].filter(Boolean).join('；');
        else {
            el(parent,'small',r.as_of ? `截至 ${r.as_of}${r.source_complete?' · 覆盖月末':''}` : '利润待更新');
            if(r.source_reason)el(parent,'small',r.source_reason);
        }
    }
    function renderCurrentRanking(parent,r) {
        const ranking=r.current_ranking;
        if(!ranking)return;
        const ranked=Number.isInteger(ranking.rank)&&ranking.rank>0&&['full_site','authorized_comparable'].includes(ranking.scope);
        const label=ranked?`${r.site}${ranking.tied?'并列':'暂排'}第${ranking.rank}名`
            :ranking.reason==='本站未参与本月排名'?'本站不参与排名':r.formal==null?'下发后排名':'暂不排名';
        const line=el(parent,'small',label,'mt-current-rank');
        line.title=[`${ranking.month} · BI利润减正式目标`,ranking.as_of?'截至 '+ranking.as_of:'',ranking.excess==null?'':`差额 ${amount(ranking.excess)}`,ranking.reason || ''].filter(Boolean).join('；');
        if(ranked&&ranking.scope==='authorized_comparable')el(parent,'small',`可见可比${ranking.comparable_count}人`,'mt-note mt-current-rank');
    }
    function referenceText(r) {
        return r.reference ? `${amount(r.reference.low)}–${amount(r.reference.high)}（${r.reference.months}个月基线）` : '完整月数据不足，暂不提供参考';
    }
    function assessmentText(r) {
        const assessment=r.assessment;
        return assessment?.status==='ready'&&assessment.month!=null ? `M${assessment.month}`
            : assessment?.status==='not_started' ? '考核前观察期' : '考核月待核';
    }
    function assessmentCell(parent,r) {
        const assessment=r.assessment;
        if(assessment?.status!=='ready')parent.classList.add('mt-assessment-pending');
        el(parent,'strong',assessmentText(r));
        el(parent,'small',assessment?.status==='ready'&&assessment.minimum!=null
            ? ` / ${amount(assessment.minimum)}` : assessment?.reason || '首次可售资料待核');
        parent.title=[`按${result.month}对应考核月显示`,assessment?.first_available?'首次可售 '+assessment.first_available:'',
            assessment?.calc_start?'考核起算 '+assessment.calc_start:'',
            '最低考核线与个人拔高目标分别核对'].filter(Boolean).join('；');
    }
    function assessmentDetails(parent,r) {
        const assessment=r.assessment;
        el(parent,'p',`当前考核月：${assessmentText(r)}${assessment?.status==='ready'
            ? ` · 最低 ${amount(assessment.minimum)} · 可培养 ${amount(assessment.cultivate)}${assessment.month>=4?' · 头部 '+amount(assessment.head):' · M1–M3最高可培养'}`
            : ' · '+(assessment?.reason || '首次可售资料待核')}`);
        if(assessment?.status==='ready')el(parent,'p',`目标月份 ${result.month}${assessment.first_available?' · 首次可售 '+assessment.first_available:''}${assessment.calc_start?' · 考核起算 '+assessment.calc_start:''}；沿用BI月龄标准，最低线与拔高目标分别核对。`,'mt-note');
        if(assessment?.status==='ready'&&assessment.reason)el(parent,'p',assessment.reason,'mt-note');
    }
    async function showHistory(parent,r) {
        const seq=sequence;
        try {
            const history=await request(`/${month.value}/history?target_id=${r.id}`);
            if(seq!==sequence || !parent.isConnected)return;
            parent.replaceChildren();
            for(const item of history) el(parent,'p',`${item.at.replace('T',' ')} · ${item.action} · 操作账号${item.actor_id} · ${item.payload.reason || item.payload.measures || item.payload.feedback || ''} · ${JSON.stringify(item.payload.after || {申报:item.payload.proposed})}`);
            if(!history.length) el(parent,'p','暂无变更记录');
        } catch(e) { if(seq===sequence && e.name!=='AbortError') parent.textContent=e.message; }
    }
    function historyBlock(parent,r,includeMetrics=true) {
        if(!includeMetrics&&!r.id)return;
        const details=el(parent,'details');el(details,'summary',includeMetrics?'历史实际与目标变更':'申报与审核变更记录');
        if(includeMetrics)for(const [m,h] of Object.entries(r.history || {})) el(details,'p',`${m}：${amount(h.actual)} · ${h.complete?'覆盖月末':h.reason || '尚未覆盖月末'}`);
        if(r.id) { const log=el(details,'div'); button(details,'查看变更记录',()=>showHistory(log,r)); }
    }
    function clearReviewEvidence() {
        for(const item of reviewEvidence.values()) item.controller?.abort();
        reviewEvidence.clear();
    }
    function evidenceValue(value,format) {
        if(value==null || value==='')return '待核';
        if(format==='text' || !format)return String(value);
        const number=Number(value);
        if(!Number.isFinite(number))return '待核';
        if(format==='cny')return amount(number);
        if(format==='percent')return (number*100).toFixed(1)+'%';
        return number.toLocaleString('zh-CN',{maximumFractionDigits:2});
    }
    function lastMonthCell(parent,r) {
        const last=r.last_month, comparison=last?.historical_comparison, original=comparison?.scope_matches===true?comparison:null;
        const target=last?.target??(original?.scope_matches?original.target:null);
        const met=last?.target!=null?(last.result==='达成'?true:last.result==='未达成'?false:null)
            :original?.scope_matches&&typeof original.reported_met==='boolean'?original.reported_met:null;
        const facts=el(parent,'div',null,'mt-last-facts');
        el(facts,'span',target==null?(comparison?.reason?'范围待核':'目标待核'):`目标${amount(target)}`,'mt-note');
        el(facts,'strong',last?.actual==null?'利润待核':amount(last.actual));
        const resultLine=el(parent,'div',null,'mt-last-result');
        el(resultLine,'span',met==null?'达成待核':met?'已达成':'未达成',met==null?'mt-note':met?'mt-good':'mt-bad');
        const reward=original?.scope_matches?original.reported_reward:null;
        const rank=original?.reported_rank;
        el(resultLine,'span',historicalRewardText(reward,met)+(rank!=null?` · ${r.site}第${rank}`:''),`mt-last-reward ${reward>0?'mt-good':'mt-note'}`);
        const reason=historicalAwardReason(original);
        if(reason)el(parent,'div',reason,'mt-last-award-reason mt-note');
        parent.title=[last?.month?last.month+' BI实际利润':'上月利润待核',last?.as_of?'截至 '+last.as_of:'日期待核',original?'历史目标、达成及奖励按原表记录，奖励不代表已发放':'',comparison?.reason || ''].filter(Boolean).join('；');
    }
    function priorReview(parent,r,data) {
        const last=data?.last_month || r.last_month, comparison=last?.historical_comparison, original=comparison?.scope_matches===true?comparison:null;
        parent.className='mt-prior-review';
        const heading=el(parent,'div',null,'mt-evidence-heading');
        el(heading,'h4','上月表现');el(heading,'span',last?.month || '月份待核','mt-note');
        const facts=el(parent,'dl',null,'mt-result-metrics');
        const fact=(label,value,detail='',cls='')=>{
            const group=el(facts,'div');el(group,'dt',label);
            const valueWrap=el(group,'dd');el(valueWrap,'strong',value,cls);
            if(detail)el(valueWrap,'span',detail,'mt-note');
        };
        const reward=original?.scope_matches?original.reported_reward:null;
        const met=last?.target!=null?(last.result==='达成'?true:last.result==='未达成'?false:null):original?.reported_met;
        const rewardText=[historicalRewardText(reward,met),historicalAwardReason(original),original?.reported_rank!=null?`${r.site}超额第${original.reported_rank}名`:''].filter(Boolean).join(' · ');
        if(last?.target!=null){
            fact('正式目标',amount(last.target));fact('BI实际利润',amount(last.actual),'','bi-val-profit');
            fact('达成情况',last.rate!=null?evidenceValue(last.rate,'percent'):last.result || '待核',`${last.rate!=null?last.result+' · ':''}${rewardText}`,last.result==='达成'?'mt-good':last.result==='未达成'?'mt-bad':'');
        } else if(original?.scope_matches){
            const met=original.reported_met?'已达成':'未达成';
            fact('历史目标',amount(original.target));fact('原表核实利润',amount(original.reported_actual),'','bi-val-profit');
            fact('达成情况',original.target>0?evidenceValue(original.reported_actual/original.target,'percent'):met,`${original.target>0?met+' · ':''}${rewardText}`,original.reported_met?'mt-good':'mt-bad');
        } else {
            fact('历史目标','待核');fact('BI实际利润',amount(last?.actual),'','bi-val-profit');fact('达成情况','待核',rewardText);
        }
        if(original?.scope_matches&&original.bi_difference){
            const comparison=last?.target!=null?`原表核实 ${amount(original.reported_actual)} · BI较核实值`:`BI回算 ${amount(last?.actual)} · 较核实值`;
            el(parent,'p',`${comparison} ${(original.bi_difference>0?'+':'')+amount(original.bi_difference)}，差额待核`,'mt-note mt-prior-check');
        }
        if(original?.reported_note)el(parent,'p',original.reported_note,'mt-note');
        if(!last?.complete)el(parent,'p','上月BI利润尚未覆盖月末。','mt-note');
        if(comparison?.scope_matches===false)el(parent,'p','历史店铺范围有变化，目标与达成待核。','mt-note');
        const priorPanel=data?.panels?.find(p=>p.key==='last_month');
        if(priorPanel?.notes?.some(note=>note.startsWith('上月按原下发店铺范围')))el(parent,'p','上月按当时负责的店铺范围核对。','mt-note');
    }
    function productReview(parent,data) {
        const heading=el(parent,'div',null,'mt-evidence-heading');el(heading,'h4','产品经营');el(heading,'span','近28天 · 当前货盘','mt-note');
        const distribution=data?.panels?.find(p=>p.key==='distribution'), seasonal=data?.panels?.find(p=>p.key==='seasonal');
        if(!distribution){el(parent,'p',data?'产品分布暂无可用数据。':'产品分布正在读取…','mt-note');return;}
        const states=(distribution.rows || []).filter(r=>r.kind==='盈利状态');
        const counts=el(parent,'dl',null,'mt-portfolio-counts');
        for(const row of states){
            const group=el(counts,'div');el(group,'dt',row.label==='利润未知／未匹配'?'待核链接':row.label+'链接');
            el(group,'dd',evidenceValue(row.offers,'number'),row.label==='盈利'?'mt-good':row.label==='亏损'?'mt-bad':'');
        }
        if(!states.length)el(parent,'p','盈亏分布待核','mt-note');
        const categories=(distribution.rows || []).filter(r=>r.kind==='当前品类').slice(0,3);
        if(categories.length){
            const table=el(parent,'table',null,'mt-category-table');table.setAttribute('aria-label','主要品类经营分布');
            const header=el(el(table,'thead'),'tr');el(header,'th','主要品类');el(header,'th','链接数','mt-number');el(header,'th','已匹配利润','mt-number');
            const lines=el(table,'tbody');
            for(const row of categories){
                const line=el(lines,'tr');el(line,'td',row.label);el(line,'td',evidenceValue(row.offers,'number'),'mt-number');
                const profit=el(line,'td',null,'mt-number');
                const hasKnown=Object.prototype.hasOwnProperty.call(row,'known_profit_cny');
                const value=hasKnown?row.known_profit_cny:row.profit_cny;
                el(profit,'strong',data.coverage?.truncated?'数据未齐':value==null?(hasKnown?'暂无可用利润':'待核'):amount(value));
                if(!data.coverage?.truncated&&Number.isInteger(row.known_offers)&&Number.isInteger(row.offers)&&row.known_offers<row.offers)
                    el(profit,'small',`${row.known_offers}/${row.offers}条已匹配`,'mt-note');
            }
        }
        const unmatched=(distribution.rows || []).find(r=>r.kind==='历史财务');
        if(unmatched?.offers)el(parent,'p',`${unmatched.offers}条财务记录未匹配当前货盘，待核。`,'mt-note');
        const note=(seasonal?.notes || []).find(n=>n.includes('目标月节点：'));
        const calendar=el(parent,'div',null,'mt-seasonal-calendar');
        el(calendar,'strong','节日与季节');
        if(note){
            const nodes=note.split('。节点仅供审核背景')[0].split('目标月节点：')[1].split('；').map(node=>node.replace(/（[^）]*）/g,'')
                .replace(/消费窗口|消费节点/g,'').replace(/(\d{4})-(\d{2})-(\d{2})/g,(date,year,m,d)=>year===month.value.slice(0,4)?m+'/'+d:date).replace(/至/g,'–'));
            el(calendar,'span',nodes.join(' · '));
        } else el(calendar,'span','消费节点待核','mt-note');
        const candidates=seasonal?.rows || [];
        if(candidates.length){
            el(parent,'p','候选商品：'+candidates.slice(0,2).map(row=>`${row.sku}（${row.event.replace(/（[^）]*）/g,'')}）`).join('、'),'mt-seasonal-candidate');
        }
        el(parent,'p',candidates.length?'消费背景参考，候选商品及备货待确认。':'消费背景参考，关键词未匹配商品，待运营确认。','mt-note');
    }
    function opportunityReview(parent,data) {
        const heading=el(parent,'div',null,'mt-evidence-heading');el(heading,'h4','利润提升');el(heading,'span','28天条件情景','mt-note');
        const panel=data?.panels?.find(p=>p.key==='opportunities');
        if(!panel){el(parent,'p',data?'暂无可计算的改善线索。':'正在比较近两段28天经营表现…','mt-note');return;}
        for(const row of (panel.rows || []).slice(0,2)){
            const line=el(parent,'div',null,'mt-opportunity');
            const heading=el(line,'div',null,'mt-opportunity-title');el(heading,'strong',row.sku);el(heading,'strong',amount(row.scenario_space_cny));
            el(line,'p',row.scenario,'mt-opportunity-scenario');
            el(line,'small',row.scenario.includes('销量')?`销量 ${evidenceValue(row.units,'number')} → ${evidenceValue(row.prior_units,'number')}，每件利润不变`:row.scenario.includes('恢复至0')?`亏损 ${amount(row.loss_drag_cny)} → ¥0，销量不变`:`每件利润 ${amount(row.unit_profit_cny)} → ${amount(row.prior_unit_profit_cny)}，销量不变`);
            line.title=row.product || row.sku;
        }
        if(!panel.rows?.length)el(parent,'p','数据覆盖或经营变化不足，暂无可计算的改善线索。','mt-note');
        if(panel.rows?.length)el(parent,'p','各项为条件改善额，不累加作收益预测。','mt-note');
    }
    function renderEvidence(item,r) {
        const parent=item.view;
        if(!parent?.isConnected)return;
        parent.replaceChildren();
        if(item.canInspect){
            const data=item.data || (item.loading?null:{panels:[]});
            priorReview(el(parent,'section'),r,data);
            const grid=el(parent,'div',null,'mt-review-grid');
            productReview(el(grid,'section'),data);
            opportunityReview(el(grid,'section'),data);
            const foot=el(parent,'div',null,'mt-evidence-foot');
            const status=el(foot,'p',null,'mt-note');status.setAttribute('role','status');
            if(item.loading){status.textContent='正在读取该运营的产品与利润依据…';parent.setAttribute('aria-busy','true');}
            else {parent.removeAttribute('aria-busy');status.textContent=item.data?.period?`产品数据截至 ${item.data.as_of}`:'';}
            if(item.error){status.textContent=item.error;button(parent,'重新读取经营依据',()=>loadEvidence(item,r));}
            if(item.data?.unavailable||item.data?.available===false)status.textContent='产品经营数据暂不可用，请稍后重试。';
        }
        if(r.scope_changed)el(parent,'p','店铺归属有变化，审核前请核对。','mt-note');
    }
    async function loadEvidence(item,r) {
        if(item.loading)return;
        item.loading=true;item.error='';item.controller=new AbortController();
        const activeController=item.controller, seq=sequence, targetMonth=month.value, who=scope();
        renderEvidence(item,r);
        try {
            const data=await request(`/${targetMonth}/review-evidence?`+new URLSearchParams({user_id:r.user_id,site:r.site}),{signal:activeController.signal});
            if(seq!==sequence||targetMonth!==month.value||who!==scope()||item.controller!==activeController||activeController.signal.aborted)return;
            item.data=data;
        } catch(e) {
            if(seq!==sequence||item.controller!==activeController||activeController.signal.aborted)return;
            item.error=e.message || '审核依据读取失败';
        } finally {
            if(seq===sequence&&item.controller===activeController){item.loading=false;renderEvidence(item,r);}
        }
    }
    function evidenceBlock(parent,tbody,r) {
        const key=`${r.user_id}:${r.site}`;
        const closedLabel=r.confirmation?'审核／确认反馈':'展开审核';
        let item=reviewEvidence.get(key);
        if(!item){item={id:`mt-review-evidence-${sequence}-${reviewEvidence.size}`,canInspect:standalone&&result.can_inspect,open:key===activeReviewKey,loading:false,data:null,error:'',controller:null,view:null};reviewEvidence.set(key,item);}
        const row=el(tbody,'tr',null,'mt-evidence-row');row.hidden=!item.open;
        const cell=el(row,'td');cell.colSpan=managementColumns;
        const detail=el(cell,'section',null,'mt-row-details');detail.id=item.id;
        detail.setAttribute('aria-label',`${r.name}${r.site}目标审核`);
        const renderOpen=()=>{
            detail.replaceChildren();
            const heading=el(detail,'div',null,'mt-inline-review-heading');el(heading,'h4',`${r.name} · ${r.site} · 目标审核`);
            el(heading,'span',`${assessmentText(r)} · 申报 ${amount(r.proposed)}`,'mt-note');
            reviewEditorHost=el(detail,'div',null,'mt-review-editor');renderReviewEditor(r);
            item.view=el(detail,'div',null,'mt-evidence');item.view.setAttribute('aria-label',`${r.name}${r.site}目标审核依据`);
            renderEvidence(item,r);
            if(item.canInspect&&!item.data&&!item.loading&&!item.error)loadEvidence(item,r);
        };
        item.close=()=>{
            item.open=false;row.hidden=true;
            if(item.loading){item.controller?.abort();item.controller=null;item.loading=false;}
            toggle.textContent=closedLabel;toggle.setAttribute('aria-expanded','false');
        };
        const toggle=button(parent,item.open?'收起审核':closedLabel,()=>{
            if(item.open){item.close();activeReviewKey='';reviewEditorHost=null;updateReviewEditor=null;}
            else {
                reviewEvidence.get(activeReviewKey)?.close?.();
                activeReviewKey=key;item.open=true;row.hidden=false;
                toggle.textContent='收起审核';toggle.setAttribute('aria-expanded','true');renderOpen();
                tbody.closest('.mt-table-wrap')?.scrollTo({left:0,behavior:'instant'});
                detail.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
            }
            for(const target of body.querySelectorAll('.mt-target-row'))target.classList.toggle('mt-review-selected',target.dataset.reviewKey===activeReviewKey);
        });
        toggle.className='mt-row-action'+(r.confirmation?' mt-confirmation-action':'');
        toggle.textContent=item.open?'收起审核':closedLabel;
        if(r.confirmation)toggle.title='展开本人的目标审核、运营确认状态与反馈内容';
        toggle.setAttribute('aria-expanded',String(item.open));toggle.setAttribute('aria-controls',detail.id);
        if(item.open)renderOpen();
    }
    function syncReviewProfit(r,input) {
        const key=`${r.id}:${r.version}`;
        edited.set(key,input.value);
        for(const other of body.querySelectorAll('.mt-review-profit'))if(other!==input&&other.dataset.reviewKey===key)other.value=input.value;
        if(activeReviewKey===`${r.user_id}:${r.site}`)updateReviewEditor?.();
        updatePublishAll?.();
    }
    function unsavedReviewRows(list) {
        return list.filter(r=>{
            if(targetLocked(r))return false;
            const key=`${r.id}:${r.version}`, value=edited.get(key), saved=r.reviewed??r.formal??r.proposed;
            const changed=edited.has(key)&&(value.trim()===''||saved==null||!Number.isFinite(Number(value))||Number(value)!==Number(saved));
            return changed || Boolean(reviewReasons.get(key)?.trim());
        });
    }
    function renderReviewEditor(r,host=reviewEditorHost) {
        const mainEditor=host===reviewEditorHost;
        host.replaceChildren();if(mainEditor)updateReviewEditor=null;
        renderTargetProfit(host,r);
        const historical=historicalReview(r);
        if(historical){el(host,'p','原表审核目标 '+amount(historical.target),'mt-historical-review-note');return;}
        renderConfirmation(host,r);
        if(targetLocked(r)){el(host,'p',targetLockReason,'mt-note');return;}
        if(!canEditReview())return;
        if(result.period_status==='settled'){el(host,'p','该月已月结，最终目标已锁定。','mt-note');return;}
        if(!r.id||r.state==='draft'||r.state==='returned'){el(host,'p','提交申报后可填写审核目标。','mt-note');return;}
        const form=el(host,'form',null,'mt-final-review');form.onsubmit=e=>e.preventDefault();
        const input=field(form,'最终审核目标（元）','number',edited.get(`${r.id}:${r.version}`)??r.reviewed??r.formal??r.proposed);
        input.min='-100000000';input.max='100000000';input.step='0.01';input.required=true;
        input.className='mt-review-profit';input.dataset.reviewKey=`${r.id}:${r.version}`;
        const reason=field(form,'审核说明','text',reviewReasons.get(`${r.id}:${r.version}`));reason.maxLength=1000;reason.placeholder='保存审核时必填';
        reason.oninput=()=>{reviewReasons.set(`${r.id}:${r.version}`,reason.value);updatePublishAll?.();};
        const save=button(form,'保存审核',()=>send('review'));
        const publish=canPublish()?button(form,'下发此目标',()=>send('publish'),true):null;
        const hint=el(host,'p',null,'mt-note mt-review-hint');hint.setAttribute('role','status');
        const updateEditor=()=>{
            const saved=r.state==='reviewed'&&r.reviewed!=null&&input.value!==''&&input.validity.valid&&Number(input.value)===Number(r.reviewed);
            if(publish)publish.disabled=!saved;
            const reviewer=result.reviewers?.map(item=>item.name).join('、') || '审核人';
            hint.textContent=saved?`已保存审核 ${amount(r.reviewed)}，${canPublish()?'可下发为正式个人目标。':`待${reviewer}下发。`}`
                :r.formal!=null?`当前正式目标 ${amount(r.formal)}；调整金额后先保存审核，再下发新版本。`
                :r.reviewed!=null?'金额已修改，请先保存审核，再下发。':'预填金额来自运营申报；填写最终金额后先保存审核，再下发。';
        };
        if(mainEditor)updateReviewEditor=updateEditor;
        input.oninput=()=>{syncReviewProfit(r,input);updateEditor();};
        function send(action){
            if(action==='review'?!canEditReview():!canPublish())return;
            reason.required=action==='review';
            if(!form.reportValidity())return;
            if(action==='review'&&!reason.value.trim()){message.textContent='请填写审核说明';reason.focus();return;}
            if(action==='publish'&&publish?.disabled)return;
            mutate(`/${month.value}/review`,{action,reason:reason.value.trim() || '按本次已保存审核值下发个人目标',
                items:[{id:r.id,version:r.version,profit:input.value}]},'POST',true);
        }
        save.title='保存审核金额，正式个人目标在下发后生效';
        updateEditor();
    }
    function renderOperatorHistory(parent,r) {
        const records=new Map(Object.entries(r.history || {}).map(([month,data])=>[month,{month,actual:data.actual,complete:data.complete,as_of:data.as_of}]));
        const last=r.last_month;
        if(last)records.set(last.month,{...last,original:last.historical_comparison});
        if(r.historical_result)records.set(result.month,{month:result.month,actual:r.actual,complete:r.source_complete,as_of:r.as_of,target:r.formal,
            result:r.source_complete&&r.met!=null?(r.met?'达成':'未达成'):'待核对',rate:r.source_complete?r.rate:null,original:r.historical_result});
        if(!records.size)return [];
        const history=el(parent,'section',null,'mt-operator-history');el(history,'h4','历史目标与达成');
        const wrap=el(history,'div',null,'mt-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',`${r.name}${r.site}历史目标与达成，可横向滚动`);
        const table=el(wrap,'table',null,'mt-history-table'), header=el(el(table,'thead'),'tr');
        for(const [index,label] of ['月份','历史目标','原表核实利润','达成情况','奖励及排名','BI回算利润','回算差异'].entries()){
            const th=el(header,'th',label);th.scope='col';if([1,2,4,5,6].includes(index))th.className='mt-number';
        }
        const tbody=el(table,'tbody');
        for(const record of [...records.values()].sort((a,b)=>b.month.localeCompare(a.month))){
            const row=el(tbody,'tr'), original=record.original?.scope_matches===true?record.original:null;
            el(row,'td',record.month);
            const target=el(row,'td',null,'mt-number');
            el(target,'strong',amount(record.target??original?.target));
            target.title=record.target!=null?'正式下发目标':original?'历史原表目标':'未提供该月目标';
            if(record.target!=null&&original&&record.target!==original.target)el(target,'small','原表 '+amount(original.target));
            el(el(row,'td',null,'mt-number'),'strong',amount(original?.reported_actual));
            const achievement=el(row,'td');
            if(record.target!=null){
                el(achievement,'strong',record.result || '待核对',record.result==='达成'?'mt-good':record.result==='未达成'?'mt-bad':'mt-note');
                if(record.rate!=null)el(achievement,'small',(record.rate*100).toFixed(1)+'% · 按正式目标');
            } else if(original){
                el(achievement,'strong',(original.reported_met?'已达成':'未达成')+(original.target>0?' · '+(original.reported_actual/original.target*100).toFixed(1)+'%':''),original.reported_met?'mt-good':'mt-bad');
                el(achievement,'small',original.reported_note || '原表差额 '+amount(original.reported_excess));
            } else el(achievement,'span',record.original?.reason?'历史范围待核':'达成待核','mt-note');
            const reward=el(row,'td',null,'mt-number mt-history-reward');
            const met=record.target!=null?(record.result==='达成'?true:record.result==='未达成'?false:null):original?.reported_met;
            el(reward,'strong',original?.reported_reward==null&&met===false?'无奖励':amount(original?.reported_reward),original?.reported_reward>0?'mt-good':'mt-note');
            const parts=original?.reported_reward_parts,rank=original?.reported_rank;
            if(parts){
                const reasons=[];
                if(parts.attainment>0)reasons.push('目标达成奖 '+amount(parts.attainment));
                if(parts.ranking>0)reasons.push('排名追加奖 '+amount(parts.ranking));
                el(reward,'small',reasons.join(' ＋ ') || '无达成奖或排名奖','mt-note');
            } else if(original?.reported_reward!=null||rank!=null)el(reward,'small',original?.reported_reward===0?'原表奖励为0':'奖励构成待核','mt-note');
            if(rank!=null)el(reward,'small',`${r.site}超额利润第${rank}名`,'mt-note');
            reward.title=original?.reported_reward==null?(met===false?'目标未达成，无奖励':'未提供历史奖励金额'):'历史原表奖励，不代表已发放';
            const actual=el(row,'td',null,'mt-number');el(actual,'strong',amount(record.actual));
            if(!record.complete)el(actual,'small',record.as_of?'截至 '+record.as_of:'数据待核');
            const difference=el(row,'td',null,'mt-number');
            el(difference,'strong',original?.bi_difference==null?'—':(original.bi_difference>0?'+':'')+amount(original.bi_difference));
            if(original?.bi_difference)el(difference,'small','费用差异待核');
            row.title=original?`${original.source.file} · ${original.source.sheet} 第${original.source.row}行；原表核实值与当前BI回算分别保留。`:record.original?.reason || '未提供该月原表目标；BI利润沿用现有口径。';
        }
        return [...records.values()].filter(r=>r.original?.scope_matches===true).map(r=>`${r.month}：${r.original.source.file}（${r.original.source.sheet} 第${r.original.source.row}行）`);
    }
    function renderOperatorProposal(parent,r) {
        const section=el(parent,'section',null,'mt-operator-proposal');
        if(r.historical_result?.scope_matches&&!r.id&&result.month<new Date().toLocaleDateString('sv-SE').slice(0,7)){
            el(section,'p','该月目标与达成已按原表留存，记录见下方历史表。','mt-note');
            button(section,'填写本月目标',()=>{month.value=new Date().toLocaleDateString('sv-SE').slice(0,7);month.dispatchEvent(new Event('change',{bubbles:true}));});return;
        }
        const heading=el(section,'div',null,'mt-proposal-heading');el(heading,'h4','运营申报');
        if(r.can_edit&&!targetLocked(r)){
            const correction=r.formal!=null||r.reviewed!=null||['reviewed','published'].includes(r.state);
            if(correction)el(heading,'span','仅改申报，审核及正式目标不变','mt-note');
            const form=el(section,'form',null,'mt-operator-form'+(correction?' mt-proposal-correction':''));form.onsubmit=e=>e.preventDefault();
            const input=field(form,'申报利润目标（人民币元）','number',r.proposed);input.min='-100000000';input.max='100000000';input.step='0.01';input.required=true;
            const measures=field(form,'达成措施／目标依据','textarea',r.measures);measures.rows=1;measures.required=true;measures.maxLength=2000;
            const actions=el(form,'div',null,'mt-operator-actions');
            const save=submit=>{if(!form.reportValidity())return;mutate(`/${month.value}/proposal`,{user_id:r.user_id,site:r.site,version:r.version,profit:input.value,measures:measures.value,submit});};
            if(correction)button(actions,'保存申报修改',()=>save(false),true);
            else {
                if(r.reference)button(actions,'采用参考下沿',()=>{input.value=r.reference.low;});
                button(actions,'保存草稿',()=>save(false));button(actions,r.state==='submitted'?'更新并提交审核':'提交审核',()=>save(true),true);
            }
        } else {
            const fallback=r.user_id!==result.actor_id?`当前正在查看${r.name}的目标，请由运营本人账号填写申报。`
                :result.period_status!=='open'?'该月已锁定，不能修改申报。':r.formal!=null||r.reviewed!=null||r.state==='reviewed'?'申报已审核或下发，修改申报请联系管理员。'
                :'人员及店铺归属待核，请联系管理员。';
            const reason=targetLocked(r)?targetLockReason:result.period_status!=='open'?'该月申报已锁定。':r.edit_reason || fallback;
            el(section,'p',reason,'mt-note mt-operator-readonly');
            if(r.measures)el(section,'p',r.measures,'mt-operator-measures');
        }
    }
    function renderConfirmation(parent,r) {
        const c=r.confirmation;
        if(!c)return;
        const section=el(parent,'section',null,'mt-confirmation');
        section.setAttribute('aria-label',`${r.name}${r.site}目标确认与反馈`);
        const heading=el(section,'div',null,'mt-confirmation-heading');
        el(heading,'h4','目标确认与反馈');
        el(heading,'strong',confirmationName(c),['confirmed','default_confirmed'].includes(c.state)?'mt-good':'mt-note');
        el(heading,'span',`本次正式目标 ${amount(r.formal)}`,'mt-note');
        el(section,'p',c.state==='pending'?(c.due_at?`请于 ${confirmationTime(c.due_at)} 前确认并反馈；满24小时自动确认。`
            :'此目标在确认环节启用前已下发，可直接确认并反馈，不追溯超时。')
            :c.state==='default_confirmed'?'本月目标默认已确认，可补充反馈，无需再次确认。'
            :`${confirmationTime(c.confirmed_at)} ${c.state==='automatic'?'自动确认':'确认'}`,'mt-note');
        if(c.feedback){
            el(section,'p',c.feedback,'mt-feedback-content');
            el(section,'small','反馈时间 '+confirmationTime(c.feedback_at));
        }else if(c.state==='automatic')el(section,'p','尚未反馈，可补交反馈内容。','mt-note');
        if(!c.can_confirm||r.user_id!==result.actor_id){
            el(section,'p',c.state==='default_confirmed'?`当前账号仅可查看，由${r.name}本人补充反馈。`:`请由${r.name}本人登录后确认并反馈，当前账号仅可查看确认状态。`,'mt-note');return;
        }
        const editor=c.feedback?el(section,'details'):section;
        if(c.feedback)el(editor,'summary','修改反馈');
        const form=el(editor,'form',null,'mt-confirmation-form');form.onsubmit=e=>e.preventDefault();
        const feedback=field(form,'目标反馈','textarea',c.feedback);feedback.rows=2;feedback.maxLength=2000;feedback.required=true;
        feedback.placeholder='请反馈目标达成计划、困难或需要的支持，负责人可查看';
        button(form,c.state==='pending'?'确认目标并反馈':c.feedback?'保存反馈':c.state==='default_confirmed'?'提交反馈':'补交反馈',()=>{
            if(!form.reportValidity())return;
            if(!feedback.value.trim()){message.textContent='请填写目标反馈内容';feedback.focus();return;}
            mutate(`/${month.value}/confirmation`,{target_id:r.id,publication_id:c.publication_id,
                feedback_version:c.feedback_version,feedback:feedback.value.trim()});
        },true);
    }
    function operatorOverview(parent,r,historical) {
        const metrics=el(parent,'div',null,'mt-operator-overview');
        const metric=(label,value,detail='',cls='')=>{
            const cell=el(metrics,'div');el(cell,'span',label,'mt-note');el(cell,'strong',value,cls);
            if(detail)el(cell,'small',detail);return cell;
        };
        metric('本月BI利润',r.actual==null?'利润待核':amount(r.actual),r.as_of?'截至 '+r.as_of:'数据日期待核','bi-val-profit');
        if(historical){
            metric('历史目标',amount(historical.target));
            metric('原表核实利润',amount(historical.reported_actual));
            metric('原表达成',(historical.reported_met?'已达成':'未达成')+(historical.target>0?' · '+(historical.reported_actual/historical.target*100).toFixed(1)+'%':''),
                historicalRewardText(historical.reported_reward,historical.reported_met),historical.reported_met?'mt-good':'mt-bad');
            return;
        }
        metric('运营申报',r.proposed==null?'待申报':amount(r.proposed));
        metric('审核目标',r.reviewed==null?'待审核':amount(r.reviewed),r.state==='reviewed'?'已保存，待下发':'');
        metric('正式目标',r.formal==null?'待下发':amount(r.formal),r.formal==null?'下发后显示完成进度':'');
    }
    function renderOperatorProgress(parent,r,historical) {
        if(historical||r.formal==null)return;
        const section=el(parent,'section',null,'mt-operator-progress');section.setAttribute('aria-label',`${r.name}${r.site}目标进度与预测`);
        if(!Number.isFinite(r.actual)){el(section,'p','BI利润待核，暂不计算进度和预测。','mt-note');return;}
        const [year,mo]=result.month.split('-').map(Number),days=new Date(year,mo,0).getDate();
        const day=Number(r.as_of?.slice(8,10));
        const elapsed=/^\d{4}-\d{2}-\d{2}$/.test(r.as_of || '')&&r.as_of.slice(0,7)===result.month&&day>0&&day<=days?day:null;
        const ended=elapsed===days,past=result.month<new Date().toLocaleDateString('sv-SE').slice(0,7);
        const incomplete=past&&!ended,rate=r.formal>0&&Number.isFinite(r.rate)?r.rate:null;
        let status='节奏待核',tone='neutral';
        if(r.met===true){status='已达成';tone='good';}
        else if(ended){status='未达成';tone='bad';}
        else if(incomplete)status='数据未齐';
        else if(r.formal<=0){status='尚未达成';tone='bad';}
        else if(elapsed!=null&&rate!=null){
            const delta=rate-elapsed/days;
            status=Math.abs(delta)<1e-9?'按进度':delta>0?'领先':'落后';tone=delta>=-1e-9?'good':'bad';
        }
        section.dataset.tone=tone;
        section.title=elapsed==null?'利润截至日待核，暂不推算节奏。':`按截至${r.as_of}的累计利润日均平推，预测仅供跟进，不用于发奖。`;
        const current=el(section,'div',null,'mt-pace-current'),head=el(current,'div',null,'mt-pace-heading');
        el(head,'h4','当月达成');if(rate!=null)el(head,'strong',(rate*100).toFixed(1)+'%');
        el(head,'span',status,`mt-pace-status mt-pace-${tone}`);
        if(rate!=null){
            const progress=el(current,'progress');progress.max=1;progress.value=Math.max(0,Math.min(1,rate));
            progress.setAttribute('aria-label',`${r.name}${r.site}当前完成率 ${(rate*100).toFixed(1)}%`);
        }
        el(current,'small',elapsed==null?'数据截至日待核':'时间进度 '+(elapsed/days*100).toFixed(1)+'%'+(incomplete?' · 历史数据未覆盖月末':''),'mt-note');
        const facts=el(section,'dl',null,'mt-pace-facts');
        const fact=(label,value,cls='',detail='')=>{const item=el(facts,'div');el(item,'dt',label);el(el(item,'dd'),'strong',value,cls);if(detail)el(item,'small',detail,'mt-note');};
        fact(r.gap<0?'超额':'缺口',Number.isFinite(r.gap)?amount(Math.abs(r.gap)):'待核',r.gap>0?'mt-bad':r.gap!=null?'mt-good':'');
        if(ended)fact('全月实际',amount(r.actual));
        else {
            const forecast=elapsed!=null&&!incomplete&&Number.isFinite(r.forecast)?r.forecast:null;
            fact('节奏预估',forecast==null?'待核':amount(forecast),forecast!=null&&r.formal>0?(forecast>=r.formal?'mt-good':'mt-bad'):'',
                forecast!=null&&r.formal>0?'预测完成 '+(forecast/r.formal*100).toFixed(1)+'%':'');
            if(elapsed!=null&&!past)fact('剩余日均需',Number.isFinite(r.required_daily)?amount(r.required_daily):'待核');
        }
    }
    function renderOperator(list) {
        const other=list.some(r=>r.user_id!==result.actor_id);
        pageTitle.textContent=other?'个人月度目标':'我的月度目标';
        accessNote.textContent=result.can_configure?'管理员 · '+(list.some(r=>r.can_edit&&!targetLocked(r))?'可修改申报':'申报只读'):list.some(r=>r.can_edit&&!targetLocked(r))?'填写申报':other?'只读':'';
        for(const r of list) {
            const section=el(body,'section',null,'mt-person');section.dataset.team=r.team;
            const heading=el(section,'div',null,'mt-operator-heading');
            const identity=el(heading,'div',null,'mt-operator-identity');
            el(identity,'i',null,'bi-rank-group-mark');el(identity,'h4',`${r.name} · ${r.site}`);el(identity,'span',r.team,'mt-note');
            el(identity,'span',targetLocked(r)?'已确认锁定':r.historical_result?.scope_matches&&!r.id?'历史已留存':statusNames[r.state] || r.state,`mt-state mt-state-${targetLocked(r)?'published':r.state}`);
            el(heading,'span',`${assessmentText(r)}${r.assessment?.minimum!=null?' · 最低考核线 '+amount(r.assessment.minimum):''}`,'mt-note');
            const historical=r.historical_result?.scope_matches&&r.formal==null?r.historical_result:null;
            operatorOverview(section,r,historical);
            renderTargetProfit(section,r);
            renderConfirmation(section,r);
            renderOperatorProgress(section,r,historical);
            const editor=el(section,'div',null,'mt-operator-editor');
            renderOperatorProposal(el(editor,'div',null,'mt-proposal-pane'),r);
            const sources=renderOperatorHistory(section,r);
            const footer=el(section,'div',null,'mt-operator-footer');
            const reference=el(footer,'details',null,'mt-operator-reference');el(reference,'summary','目标参考与数据说明');
            assessmentDetails(reference,r);
            el(reference,'p',`系统参考：${referenceText(r)}`,'mt-note');
            if(r.reference)el(reference,'p',r.reference.basis,'mt-note');
            el(reference,'p',`整月预测 ${amount(r.forecast)} · 剩余每日需实现 ${amount(r.required_daily)}；按已覆盖日期日均平推，预测不用于发奖。`,'mt-note');
            if(sources.length)el(reference,'p','历史来源 '+sources.join('；'),'mt-note');
            el(reference,'p','原表核实利润与BI回算分别保留；存在差异时核对成本、退款、物流费及打包费。','mt-note');
            if(r.scope_changed) el(section,'p','当前店铺归属与记录不同，请先核对归属；历史正式目标继续按留存范围展示。','mt-note');
            historyBlock(footer,r,false);
        }
    }
    function historicalRewardSummary(list,previous=false) {
        const people=new Map(),seen=new Set();
        for(const row of list){
            const original=previous?row.last_month?.historical_comparison:row.historical_result;
            if(original?.scope_matches!==true)continue;
            const key=`${row.user_id}:${row.site}`;
            if(seen.has(key))continue;
            seen.add(key);
            const person=people.get(row.user_id)||{name:row.name,team:row.team,total:0,known:true,reasons:[]};
            people.set(row.user_id,person);
            const value=original.reported_reward;
            if(typeof value==='number'&&Number.isFinite(value)&&value>=0){
                person.total+=Math.round(value*100);
                if(value>0)person.reasons.push(row.site+' '+(historicalAwardReason(original)||'原表奖励')
                    +(original.reported_rank!=null?`（第${original.reported_rank}名）`:''));
            }else if(original.reported_met!==false)person.known=false;
        }
        return [...people.values()].map(person=>({...person,total:person.total/100}));
    }
    function renderMonthlyRewardSummary(list) {
        if(!standalone||!result.can_inspect)return;
        const finite=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0;
        const section=el(body,'section',null,'mt-performance-summary mt-monthly-reward-summary');
        section.setAttribute('aria-label','月度目标奖励汇总');
        const settled=result.period_status==='settled';
        const historical=!settled&&!result.settlement&&!list.some(row=>row.formal!=null)
            &&list.some(row=>row.historical_result?.scope_matches===true);
        const source=settled?result.settlement:result.reward;
        const label=historical?'原表记录':settled?'已月结':'预计';
        el(section,'h4',`${result.month} 月度目标奖励汇总 · ${label}`);
        if(!historical&&!source){el(section,'p','本月暂无完整奖励结果，请刷新核对。','mt-note');return;}
        let people=[],teams=[];
        if(historical)people=historicalRewardSummary(list);
        else if(source){
            const visible=new Set(list.map(row=>`${row.user_id}:${row.site}`));
            const ids=new Set(list.map(row=>row.user_id));
            const participating=result.rules?.sites||['UK','AU'];
            const completePerson=uid=>(result.rows||[]).filter(row=>row.user_id===uid&&participating.includes(row.site))
                .every(row=>visible.has(`${row.user_id}:${row.site}`));
            people=(source.people||[]).filter(person=>ids.has(person.user_id)).map(person=>{
                const known=result.complete_scope===true&&completePerson(person.user_id)&&finite(person.total);
                const reasons=[];
                if(person.attainment>0)reasons.push('达成奖'+amount(person.attainment));
                if(person.extra>0)reasons.push('排名奖'+amount(person.extra)
                    +((person.sites||[]).length?'（'+person.sites.map(site=>`${site.site}第${site.rank}名`).join('、')+'；跨站取最高）':''));
                return {name:person.name,team:list.find(row=>row.user_id===person.user_id)?.team,
                    total:known?person.total:0,known,reasons:known?reasons:[]};
            });
            if(result.complete_scope===true)teams=(source.teams||[]).filter(team=>{
                const members=(result.rows||[]).filter(row=>row.team===team.team&&row.leader===team.leader&&participating.includes(row.site));
                return members.length&&members.every(row=>visible.has(`${row.user_id}:${row.site}`));
            });
        }
        const winners=people.filter(person=>person.total>0),without=people.filter(person=>person.known&&person.total===0);
        const unknown=people.filter(person=>!person.known).length;
        const positiveTeams=teams.filter(team=>finite(team.reward)&&team.reward>0);
        const partial=unknown>0||teams.some(team=>!finite(team.reward));
        const hasAmount=people.some(person=>person.known||person.total>0)||teams.some(team=>finite(team.reward));
        const personalTotal=people.reduce((sum,person)=>sum+Math.round(person.total*100),0)/100;
        const teamTotal=teams.reduce((sum,team)=>sum+(finite(team.reward)?Math.round(team.reward*100):0),0)/100;
        const facts=hasAmount?el(section,'dl',null,'mt-performance-summary-facts'):null;
        for(const [title,value,tone] of [['参评运营',people.length+' 人',''],['有奖励运营',winners.length+' 人','mt-good'],
            [historical?'原表个人奖励'+(partial?'已知小计':'合计'):(partial?'已知奖励小计':settled?'月结奖励合计':'预计奖励合计'),hasAmount?amount(personalTotal+teamTotal):'—','mt-good'],
            ['无奖励运营',without.length+' 人','mt-bad']]){
            if(facts){const fact=el(facts,'div');el(fact,'dt',title);el(fact,'dd',value,tone);}
        }
        const roster=(parent,entries,empty)=>{
            const line=el(parent,'div',null,'mt-performance-qualified');el(line,'span','奖励名单','mt-note');
            if(!entries.length)el(line,'span',empty,'mt-note');
            for(const person of entries){
                const item=el(line,'span',null,'mt-performance-qualified-person mt-monthly-reward-person');item.dataset.team=person.team;
                const identity=el(item,'span',null,'mt-performance-identity');el(identity,'i',null,'bi-rank-group-mark');el(identity,'strong',person.name);
                el(item,'span',amount(person.total),'mt-good');
                if(person.reasons.length)el(item,'span','（'+person.reasons.join('＋')+'）','mt-note');
            }
        };
        if(hasAmount)roster(section,[...winners,...positiveTeams.map(team=>({name:team.leader,team:team.team,total:team.reward,reasons:[team.team+'组长达成奖']}))],
            '当前范围暂无有奖励人员');
        if(!historical&&hasAmount)el(section,'p',`个人${unknown?'已知小计':'奖励'} ${amount(personalTotal)} · 组长奖励 ${result.complete_scope===true&&teams.every(team=>finite(team.reward))?amount(teamTotal):'—'}${settled?'；按已月结结果展示，不代表已发放。':'；按当前利润预计，最终以月结复核为准。'}`,'mt-note');
        else if(historical)el(section,'p','按本月已留存原表个人奖励汇总，不代表已发放；组长奖励未包含在个人原表记录中。','mt-note');
        if(!people.length&&!teams.length)el(section,'p','当前范围暂无参与奖励的运营。','mt-note');
        const notes=!historical&&!hasAmount?el(section,'details'):section;
        if(notes!==section)el(notes,'summary','本月奖励尚未具备完整计算条件');
        if(unknown)el(notes,'p',historical?`${unknown} 人未提供完整原表奖励金额，名单及小计只包含已知奖励。`
            :`${unknown} 人尚未具备完整奖励计算条件${hasAmount?'，名单及小计只包含已知奖励':'，本月金额暂不显示'}。`,'mt-note');
        if(!historical&&result.complete_scope!==true)el(notes,'p','当前范围未满足完整排名条件，整体奖励金额不作推算。','mt-note');
        if(!historical&&source?.ties?.length)el(notes,'p',source.ties.join('、')+' 前三名存在并列，排名奖尚未确认。','mt-note');
        if(!historical){
            const [year,mo]=result.month.split('-').map(Number),priorMonth=new Date(year,mo-2,1).toLocaleDateString('sv-SE').slice(0,7);
            const prior=list.filter(row=>row.last_month?.month===priorMonth&&row.last_month.historical_comparison?.scope_matches===true);
            if(prior.length){
                const previous=historicalRewardSummary(prior,true);
                const awarded=previous.filter(person=>person.total>0),missing=previous.filter(person=>!person.known).length;
                const value=previous.reduce((sum,person)=>sum+Math.round(person.total*100),0)/100;
                const old=el(section,'div',null,'mt-monthly-reward-previous');
                el(old,'strong',`${priorMonth} 上月原表个人奖励 · ${awarded.length} 人有奖励 · ${missing?'已知小计':'合计'} ${amount(value)}`);
                if(!hasAmount){
                    const oldFacts=el(old,'dl',null,'mt-performance-summary-facts');
                    for(const [title,text,tone] of [['原表运营',previous.length+' 人',''],['有奖励人数',awarded.length+' 人','mt-good'],
                        [missing?'原表奖励已知小计':'原表奖励合计',amount(value),'mt-good'],['无奖励人数',previous.filter(person=>person.known&&person.total===0).length+' 人','mt-bad']]){
                        const fact=el(oldFacts,'div');el(fact,'dt',title);el(fact,'dd',text,tone);
                    }
                }
                roster(old,awarded,'原表暂无有奖励人员');
                if(missing)el(old,'p',`${missing} 人未提供完整原表奖励金额；不将缺失金额当作0。`,'mt-note');
            }
        }
    }
    function renderManagementOverview() {
        if(!standalone||!result.can_inspect)return;
        const overview=result.management_target_overview;
        const section=el(body,'section',null,'mt-management-overview');section.setAttribute('aria-label','站点与小组拔高目标汇总');
        const heading=el(section,'div',null,'mt-overview-heading');el(heading,'h4','拔高目标汇总');
        el(heading,'span','正式目标 · 人民币','mt-note').title='本月为已下发正式目标，上月含已留存原表目标；BI实际利润按目标店铺已有记录汇总';
        if(!overview||overview.scope!=='authorized_targets'||overview.month!==result.month||overview.leader!==scope()){
            el(section,'p','拔高目标汇总暂不可用，请刷新重试。','mt-note');return;
        }
        const finite=value=>typeof value==='number'&&Number.isFinite(value);
        const grid=el(section,'div',null,'mt-overview-grid');
        for(const [key,label,fieldName] of [['sites','站点拔高目标','site'],['teams','小组拔高目标','team']]){
            const group=el(grid,'section',null,'mt-overview-group');el(group,'h4',label);
            const compactWrap=el(group,'div',null,'mt-table-wrap');compactWrap.tabIndex=0;compactWrap.setAttribute('role','region');compactWrap.setAttribute('aria-label',label+'，可横向滚动');
            const compact=el(compactWrap,'table',null,'mt-overview-table mt-overview-compact-table');
            const compactHead=el(el(compact,'thead'),'tr');
            for(const [index,text] of [fieldName==='site'?'站点':'小组','本月目标','上月目标','目标较上月','当月实际利润','本月进度','上月完成率'].entries()){
                const th=el(compactHead,'th',text);th.scope='col';if(index)th.className='mt-number';
            }
            const compactBody=el(compact,'tbody');
            const compactEntries=(overview[key] || []).map(source=>({source,total:false}));
            if(overview.total)compactEntries.push({source:{...overview.total,[fieldName]:'整体汇总'},total:true});
            for(const {source:value,total} of compactEntries){
                const row=el(total?el(compact,'tfoot'):compactBody,'tr');if(fieldName==='team')row.dataset.team=value.team;
                const name=el(row,'th',null,'mt-overview-label');name.scope='row';el(name,'span',value[fieldName] || '未分组');
                el(el(row,'td',null,'mt-number'),'strong',finite(value.formal)?amount(value.formal):'—');
                const previous=el(row,'td',null,'mt-number');el(previous,'strong',finite(value.previous_target)?amount(value.previous_target):'—');
                previous.title=`${overview.previous_month}拔高目标，含已有正式及原表目标，详情见下方说明`;
                const targetChange=el(row,'td',null,'mt-number');
                const targetComparable=finite(value.formal)&&finite(value.previous_target)&&value.previous_target>0;
                const targetRate=targetComparable?(value.formal-value.previous_target)/value.previous_target:null;
                el(targetChange,'strong',targetRate===null?'—':targetRate===0?'持平':`${targetRate>0?'+':'−'}${(Math.abs(targetRate)*100).toFixed(1)}%`,targetRate>0?'mt-good':targetRate<0?'mt-bad':'');
                targetChange.title=targetComparable?'（本月拔高目标 − 上月拔高目标）÷ 上月拔高目标':finite(value.previous_target)&&value.previous_target<=0?'上月目标为零或负数，不计算增减率':'缺少本月或上月目标';
                const actual=el(row,'td',null,'mt-number');el(actual,'strong',finite(value.actual)?amount(value.actual):'—');
                const coverage=value.coverage?.actual;
                actual.title=[value.as_of?'BI利润截至 '+value.as_of:'',coverage?`有记录 ${coverage.shop_count}/${coverage.total_shop_count} 店`:''].filter(Boolean).join('；');
                const [year,mo]=overview.month.split('-').map(Number),days=new Date(year,mo,0).getDate();
                const elapsed=Number(value.as_of?.slice(8,10));
                const validDate=value.as_of?.slice(0,7)===overview.month&&elapsed>0&&elapsed<=days;
                const past=overview.month<new Date().toLocaleDateString('sv-SE').slice(0,7);
                let pace='',tone='';
                if(finite(value.target_gap)&&value.target_gap<=0){pace='达成';tone='mt-good';}
                else if(validDate&&elapsed===days){pace='未达成';tone='mt-bad';}
                else if(validDate&&!past&&finite(value.target_rate)){
                    pace=value.target_rate>=elapsed/days?'正常':'偏慢';tone=pace==='正常'?'mt-good':'mt-warn';
                }
                const progress=el(row,'td',null,'mt-number');
                const progressText=finite(value.target_rate)?(value.target_rate*100).toFixed(1)+'%':finite(value.target_gap)?value.target_gap<=0?'已达成':'尚未达成':'—';
                el(progress,'strong',progressText+(pace?' '+pace:''),tone);
                progress.title='本月累计实际利润 ÷ 本月目标；未结束月份按截至日天数占比判断进度，非最终达成结论';
                const previousProgress=el(row,'td',null,'mt-number');
                const previousText=finite(value.previous_target_rate)?(value.previous_target_rate*100).toFixed(1)+'%':value.previous_target_met===true?'已达成':value.previous_target_met===false?'未达成':'—';
                el(previousProgress,'strong',previousText,value.previous_target_met===true?'mt-good':value.previous_target_met===false?'mt-bad':'');
                previousProgress.title=finite(value.previous_target_actual)?`上月对应目标利润 ${amount(value.previous_target_actual)} ÷ 上月目标 ${amount(value.previous_target)}；原表目标使用原表核实利润，正式目标使用完整月份BI利润`:'上月目标或对应完整利润未留存，不计算完成率';

            }
            if(!compactEntries.length)el(el(compactBody,'tr'),'td','当前范围暂无已下发拔高目标').colSpan=7;
            const details=el(group,'details',null,'mt-overview-details');
            el(details,'summary','利润对比与数据说明');
            const wrap=el(details,'div',null,'mt-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',label+'，可横向滚动');
            const table=el(wrap,'table',null,'mt-overview-table'), head=el(el(table,'thead'),'tr');
            for(const [index,text] of [fieldName==='site'?'站点':'小组','正式拔高目标','BI实际利润','目标完成率','上月拔高目标','上月整月利润','上月同期','同期环比'].entries()){
                const th=el(head,'th',text);th.scope='col';if(index)th.className='mt-number';
                if(index===5)th.title=`${overview.previous_month}整月BI利润`;
                if(index===6)th.title='按本行本月利润截止日，对比上月相同日号；上月较短时截止上月末';
            }
            const tableBody=el(table,'tbody');
            const entries=(overview[key] || []).map(source=>({source,total:false}));
            if(overview.total)entries.push({source:{...overview.total,[fieldName]:'整体汇总'},total:true});
            for(const {source,total} of entries){
                const value=source;
                const row=el(total?el(table,'tfoot'):tableBody,'tr');if(fieldName==='team')row.dataset.team=source.team;
                const name=el(row,'th',null,'mt-overview-label');name.scope='row';el(name,'span',source[fieldName] || '未分组');
                if(Number.isInteger(value.target_count))el(name,'small',`${value.target_count} 条已下发`,'mt-overview-coverage');
                const target=el(row,'td',null,'mt-number');el(target,'strong',finite(value.formal)?amount(value.formal):'—');
                const current=el(row,'td',null,'mt-number');el(current,'strong',finite(value.actual)?amount(value.actual):'—');
                if(value.as_of)el(current,'small','截至 '+value.as_of.slice(5));
                const progress=el(row,'td',null,'mt-number');
                el(progress,'strong',finite(value.target_rate)?(value.target_rate*100).toFixed(1)+'%':finite(value.target_gap)?value.target_gap<=0?'已达成':'尚未达成':'—');
                if(finite(value.target_gap))el(progress,'small',value.target_gap>0?'差 '+amount(value.target_gap):'超 '+amount(-value.target_gap));
                const priorTarget=el(row,'td',null,'mt-number');
                el(priorTarget,'strong',finite(value.previous_target)?amount(value.previous_target):'—');
                if(value.previous_target_count){
                    const formalCount=value.previous_formal_count || 0, historicalCount=value.previous_target_count-formalCount;
                    el(priorTarget,'small',[formalCount?`${formalCount} 条正式`:null,historicalCount?`${historicalCount} 条原表`:null].filter(Boolean).join(' · '));
                    priorTarget.title=`${overview.previous_month}，按上月留存归属及完整授权范围合计已有目标；正式值优先，原表值不代表正式下发`;
                }
                const prior=el(row,'td',null,'mt-number');el(prior,'strong',finite(value.previous_actual)&&value.previous_complete===true?amount(value.previous_actual):'—');
                const same=el(row,'td',null,'mt-number');el(same,'strong',finite(value.previous_same_period)?amount(value.previous_same_period):'—');
                for(const [cell,key] of [[current,'actual'],[prior,'previous_actual'],[same,'previous_same_period']]){
                    const coverage=value.coverage?.[key];
                    if(coverage&&coverage.shop_count<coverage.total_shop_count){
                        el(cell,'small',`有记录 ${coverage.shop_count}/${coverage.total_shop_count} 店`);
                    }
                }
                if(value.previous_as_of)el(same,'small','截至 '+value.previous_as_of.slice(5));
                const change=el(row,'td',null,'mt-number mt-overview-change');
                const comparable=finite(value.actual)&&finite(value.previous_same_period)&&finite(value.change);
                const tone=comparable?(value.change>0?'mt-good':value.change<0?'mt-bad':''):'';
                const text=!comparable?'—':value.change===0?'持平'
                    :finite(value.change_rate)&&value.previous_same_period>0?`${value.change>0?'上涨':'下降'} ${(Math.abs(value.change_rate)*100).toFixed(1)}%`
                    :`${value.change>0?'增加':'减少'} ${amount(Math.abs(value.change))}`;
                el(change,'strong',text,tone);
                if(comparable&&value.change!==0&&finite(value.change_rate)&&value.previous_same_period>0)el(change,'small',(value.change>0?'+':'−')+amount(Math.abs(value.change)),tone);
                else if(comparable&&value.previous_same_period<=0)el(change,'small',value.previous_same_period===0?'上月同期为0':'上月同期为负');
                row.title=['正式拔高目标及其留存店铺范围；BI实际利润按已有记录汇总',value.current_start&&value.as_of?`本月 ${value.current_start} 至 ${value.as_of}`:'',value.previous_start&&value.previous_as_of?`上月同期 ${value.previous_start} 至 ${value.previous_as_of}`:'',source.reason || ''].filter(Boolean).join('；');
            }
            if(!overview[key]?.length)el(el(tableBody,'tr'),'td','当前范围暂无已下发拔高目标').colSpan=8;
        }
    }
    function renderManagement(list) {
        const names=result.reviewers?.map(r=>r.name).join('、');
        accessNote.textContent=result.period_status==='settled'?'已月结 · 目标锁定':canPublish()?'可填写审核并下发'
            :canEditReview()?`可修改审核 · 下发：${names || '审核人未配置'}`:names?`只读 · 审核下发：${names}`:'只读 · 审核人未配置';
        let bulkReason;
        const publishGroup=publishControls;
        const publishAll=button(publishGroup,'一键下发',()=>{
            if(busy||!canPublish()||result.period_status==='settled')return;
            if(unsavedReviewRows(list).length||bulkReason?.value.trim()){message.textContent='还有未保存的修改，请先保存审核，再一键下发。';return;}
            const pending=pendingPublishRows();
            if(!pending.length||pending.length>200)return;
            mutate(`/${month.value}/review`,{action:'publish',reason:'一键下发当前范围内已保存的审核目标',
                items:pending.map(r=>({id:r.id,version:r.version,profit:r.reviewed}))},'POST',true);
        },true);
        const publishHint=el(publishGroup,'span',null,'mt-note');publishHint.setAttribute('role','status');
        renderMonthlyRewardSummary(list);
        renderManagementOverview();
        const bulkToolbar=el(body,'div',null,'mt-toolbar');bulkToolbar.hidden=true;
        const selection=el(bulkToolbar,'span',null,'mt-selection');selection.setAttribute('aria-live','polite');
        const tableWrap=el(body,'div',null,'mt-table-wrap'), table=el(tableWrap,'table',null,'mt-review-table');
        const columns=[['pick',6],['operator',10],['assessment',11],['state',7],['last-month',18],['proposed',10],['reviewed',13],['formal',9],['actual',10],['action',8]];
        const colgroup=el(table,'colgroup');
        for(const [name,width] of columns){const col=el(colgroup,'col');col.className='mt-col-'+name;col.style.width=width+'%';}
        const header=el(el(table,'thead'),'tr');
        const canPick=r=>canEditReview()&&r.id&&result.period_status!=='settled'&&!targetLocked(r);
        const selectable=list.filter(canPick);
        let selectAll;
        for(const [index,title] of ['选择','运营 / 站点','考核月 / 最低线','状态','上月利润 / 达成 / 奖励','申报目标','最终审核目标','正式目标 / 确认','本月利润 / 暂排','审核 / 确认'].entries()){
            const th=el(header,'th',title);th.scope='col';if(index>=4&&index<=8)th.className='mt-number';
            if(index===0){
                th.textContent='';
                const label=el(th,'label',null,'mt-select-all');label.title='全选或取消当前范围内可选择的目标';
                selectAll=el(label,'input');selectAll.type='checkbox';selectAll.setAttribute('aria-label','全选当前目标');
                el(label,'span','全选');
                selectAll.onchange=()=>{
                    if(selectAll.disabled)return;
                    for(const r of selectable)if(selectAll.checked)selected.add(r.id);else selected.delete(r.id);
                    draw();
                };
            }
            if(index===2)th.className='mt-assessment';
            if(index===3)th.className='mt-status';
            if(index===9)th.className='mt-review-action';
            if(index===5)th.title='按选定目标月份显示本站M1–M12及最低考核线，沿用BI月龄标准';
        }
        const tbody=el(table,'tbody');
        const pendingPublishRows=()=>list.filter(r=>!targetLocked(r)&&r.id&&r.state==='reviewed'&&r.reviewed!=null
            &&r.reviewed!==''&&Number.isFinite(Number(r.reviewed))&&!r.scope_changed);
        updatePublishAll=()=>{
            const pending=pendingPublishRows(), dirty=unsavedReviewRows(list).length+(bulkReason?.value.trim()?1:0);
            publishAll.textContent=pending.length?`一键下发（${pending.length}条）`:'一键下发';
            publishAll.disabled=!canPublish()||result.period_status==='settled'||busy||!pending.length||pending.length>200||dirty>0;
            publishAll.title='仅下发当前范围内已保存、待下发且归属无变化的审核值；不发布未保存修改。';
            publishHint.textContent=!canPublish()?(names?`由${names}下发`:'审核人未配置')
                :result.period_status==='settled'?'已月结，目标锁定':dirty?'有修改，请先保存审核'
                :pending.length>200?'超过200条，请分批下发':pending.length?'已保存审核目标':'当前范围暂无待下发审核值';
            publishHint.hidden=canPublish()&&result.period_status!=='settled'&&!dirty&&pending.length>0&&pending.length<=200;
        };
        let bulk;
        function updateSelection(){
            const count=selectable.filter(r=>selected.has(r.id)).length;
            selectAll.disabled=!selectable.length;
            selectAll.checked=selectable.length>0&&count===selectable.length;
            selectAll.indeterminate=count>0&&count<selectable.length;
            selection.textContent=`已选 ${selected.size} 条`;bulkToolbar.hidden=selected.size===0;
            if(bulk)bulk.hidden=selected.size===0;updatePublishAll();
        }
        function draw(){
            tbody.replaceChildren();
            const visible=list;
            const groups=new Map();
            for(const r of visible){const team=r.team || '团队待核';if(!groups.has(team))groups.set(team,[]);groups.get(team).push(r);}
            for(const [team,groupRows] of groups){
                const groupRow=el(tbody,'tr',null,'mt-team-row');groupRow.dataset.team=team;
                const groupCell=el(groupRow,'td');groupCell.colSpan=managementColumns;
                const group=el(groupCell,'div',null,'bi-rank-group');
                el(group,'i',null,'bi-rank-group-mark');el(group,'strong',team);el(group,'span',`${groupRows.length}条`,'mt-note');
                for(const r of groupRows){
                const tr=el(tbody,'tr',null,'mt-target-row');const pick=el(el(tr,'td'),'input');pick.type='checkbox';pick.setAttribute('aria-label',`选择${r.name}${r.site}`);pick.checked=selected.has(r.id);
                tr.dataset.reviewKey=`${r.user_id}:${r.site}`;tr.classList.toggle('mt-review-selected',tr.dataset.reviewKey===activeReviewKey);
                pick.disabled=!canPick(r);pick.onchange=()=>{if(pick.checked)selected.add(r.id);else selected.delete(r.id);updateSelection();};
                const who=el(tr,'td',null,'mt-operator');el(who,'strong',`${r.name} · ${r.site}`);who.title=`${team} · 负责人：${r.leader || '待核'}`;
                assessmentCell(el(tr,'td',null,'mt-assessment'),r);
                const historical=historicalReview(r);
                const state=el(tr,'td',null,'mt-status');el(state,'span',targetLocked(r)?'已确认锁定':historical?'历史已留存':r.state==='reviewed'?'待下发':statusNames[r.state] || r.state,`mt-state mt-state-${targetLocked(r)?'published':historical?'historical':r.state}`);if(r.scope_changed)el(state,'small','归属待核');
                lastMonthCell(el(tr,'td',null,'mt-number mt-last-month'),r);
                el(el(tr,'td',null,'mt-number'),'strong',amount(r.proposed));
                const review=el(tr,'td',null,'mt-number');
                if(historical){review.classList.add('mt-historical-review');el(review,'strong',amount(historical.target));el(review,'small','原表审核目标');}
                else if(canEditReview()&&r.id&&result.period_status!=='settled'&&!targetLocked(r)&&['submitted','reviewed','published'].includes(r.state)){
                    const input=el(review,'input');input.type='number';input.min='-100000000';input.max='100000000';input.step='0.01';input.setAttribute('aria-label',`${r.name}${r.site}审核利润`);
                    input.value=edited.get(`${r.id}:${r.version}`)??r.reviewed??r.formal??r.proposed??'';
                    input.title=r.reviewed==null&&r.formal==null?'尚未保存审核；预填金额仅为运营申报参考。':'修改后需保存审核，再下发目标。';
                    input.className='mt-review-profit';input.dataset.reviewKey=`${r.id}:${r.version}`;
                    input.oninput=()=>syncReviewProfit(r,input);
                } else el(review,'strong',r.reviewed==null?'待审核':amount(r.reviewed),r.reviewed==null?'mt-note':'');
                const formal=el(tr,'td',null,'mt-number');el(formal,'strong',historical?'—':r.formal==null?'待下发':amount(r.formal),r.formal==null?'mt-note':'');
                if(r.confirmation){
                    el(formal,'small',confirmationName(r.confirmation),'mt-confirmation-status '+(['confirmed','default_confirmed'].includes(r.confirmation.state)?'mt-good':'mt-warn'));
                    el(formal,'small',r.confirmation.feedback?'已反馈':'未反馈');
                }
                const actual=el(tr,'td',null,'mt-number');showProfit(actual,r,true);
                if(!historical)renderCurrentRanking(actual,r);
                evidenceBlock(el(tr,'td',null,'mt-review-action'),tbody,r);
                }
            }
            if(!visible.length)el(el(tbody,'tr'),'td','当前范围没有月度目标').colSpan=managementColumns;
            updateSelection();
        }
        if(canEditReview()&&result.period_status!=='settled'){
            bulk=el(bulkToolbar,'div',null,'mt-bulk-review');bulk.hidden=true;
            button(bulk,'清空',()=>{selected.clear();draw();});
            const reason=field(bulk,'批量审核／调整原因','text');reason.maxLength=1000;reason.placeholder='批量审核 / 调整原因';reason.parentNode.className='mt-field mt-reason';
            bulkReason=reason;reason.oninput=()=>updatePublishAll();
            const actions=[['review','批量保存审核']];
            if(canReturn())actions.unshift(['return','批量退回']);
            if(canPublish())actions.push(['publish','批量下发目标']);
            for(const [action,label] of actions)button(bulk,label,()=>{
                if(action==='review'&&!canEditReview()||action==='publish'&&!canPublish()||action==='return'&&!canReturn())return;
                const picked=list.filter(r=>selected.has(r.id)&&canPick(r));
                if(!picked.length){message.textContent='请先选择目标';return;}
                if(!reason.value.trim()){message.textContent='请填写审核或调整原因';reason.focus();return;}
                const items=picked.map(r=>({id:r.id,version:r.version,profit:edited.get(`${r.id}:${r.version}`)??r.reviewed??r.formal??r.proposed}));
                mutate(`/${month.value}/review`,{action,reason:reason.value,items});
            },action==='publish');
        }
        draw();
    }
    function render(){
        profitViews.clear();
        updatePublishAll=null;reviewEditorHost=null;updateReviewEditor=null;
        publishControls?.replaceChildren();
        body.replaceChildren();
        const list=rows();
        if(!list.length)el(body,'p','当前范围没有月度目标。运营需选择本人，管理员可检查人员、团队与完整店铺授权。');
        else if(management)renderManagement(list);else renderOperator(list);
        if(featureTabs){
            const performance=activeFeature==='performance';performanceTab.disabled=!result;
            targetTab.setAttribute('aria-pressed',String(!performance));performanceTab.setAttribute('aria-pressed',String(performance));
            body.hidden=performance;controls.hidden=performance;performanceHost.hidden=!performance;
            if(performance){
                pageTitle.textContent=management?'绩效奖励核对':list.length&&list[0].user_id!==result.actor_id?'个人绩效奖励':'我的绩效奖励';accessNote.textContent='库存周转与订单利润';
                document.title=management?'绩效奖励核对':(scope()==='all'?'我的绩效奖励':scope()+' · 绩效奖励');
                window.MonthlyPerformance.open(performanceHost,{management,actor_id:result.actor_id,who:scope(),rows:result.rows});
            }else{if(management)pageTitle.textContent='月度目标审核';document.title=management?'月度目标审核':(scope()==='all'?'我的月度目标':scope()+' · 月度目标');}
        }
    }
    async function load(force=false,drafts=null){
        const who=scope();
        const group=typeof currentGroupType==='string'?currentGroupType:'ph';
        const hidden=!management&&(!standalone&&who==='all'||group==='jp'||group==='emag');root.hidden=hidden;
        const key=month.value+'|'+who+'|'+group;
        if(!force&&key===currentKey)return;
        currentKey=key;const seq=++sequence;controller?.abort();clearReviewEvidence();controller=new AbortController();selected.clear();edited.clear();reviewReasons.clear();
        if(featureTabs){window.MonthlyPerformance.close();performanceTab.disabled=true;performanceHost.hidden=true;}
        if(!drafts)activeReviewKey='';
        updatePublishAll=null;publishControls?.replaceChildren();
        body.replaceChildren();result=null;accessNote.textContent='';
        if(hidden)return;
        if(!/^\d{4}-\d{2}$/.test(month.value)){message.textContent='请选择目标月份';return;}
        message.textContent='正在读取目标与BI利润…';body.inert=true;
        try{
            const data=await request('?'+new URLSearchParams({month:month.value,...(management&&standalone?{overview:'true',overview_leader:who}:{}),...(!management&&who!=='all'?{operator:who}:{})}));
            if(seq!==sequence)return;
            result=data;
            if(drafts&&canEditReview()){
                for(const r of rows()){
                    const key=`${r.id}:${r.version}`;
                    if(!drafts.keys.has(key)||targetLocked(r))continue;
                    if(drafts.edited.has(key))edited.set(key,drafts.edited.get(key));
                    if(drafts.reasons.has(key))reviewReasons.set(key,drafts.reasons.get(key));
                    if(drafts.selected.has(r.id))selected.add(r.id);
                }
            }
            render();message.textContent='';
        }catch(e){if(seq===sequence&&e.name!=='AbortError')message.textContent=e.message+(e.setupRequired?'。':'。请点击刷新重试。');}
        finally{if(seq===sequence){body.inert=false;controls.inert=false;}}
    }
    month.onchange=()=>load(true);
    window.refreshMonthlyTargets=()=>load();
    if(!management)window.refreshPersonalTargets=()=>load();
    window.addEventListener('pagehide',()=>{++sequence;controller?.abort();clearReviewEvidence();});
    load();
})();
