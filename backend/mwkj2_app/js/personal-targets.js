(function () {
    const card = document.getElementById('personal-targets');
    const month = document.getElementById('personal-target-month');
    const status = document.getElementById('personal-target-status');
    const content = document.getElementById('personal-target-content');
    const now = new Date();
    month.value = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,'0')}`;
    let scope = '', sequence = 0, controller;
    const fmt = (v, prefix='') => v == null ? '未填写' : prefix + Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
    function add(parent, tag, text, className) {
        const el = document.createElement(tag);
        if (text != null) el.textContent = text;
        if (className) el.className = className;
        parent.appendChild(el);
        return el;
    }
    async function json(url, signal) {
        const response = await fetch(url,{signal});
        const data = await response.json();
        if (!response.ok || data.error) throw new Error(data.detail || data.error || '目标读取失败，请重试');
        return data;
    }
    function render(plan, target, actual, dates) {
        content.replaceChildren();
        if (!target) add(content,'p','本月个人目标未设置，可在目标月份中查看已导入月份。');
        else {
            const grid = add(content,'div',null,'personal-metrics');
            // BI 组规则：三项顺序固定「销量 → 销售额 → 利润」，指标色 销量绿 / 销售额蓝 / 利润红（含数字与进度条）。
            for (const [label,key,prefix,actualKey,tone] of [['销量目标（件）','orders','','totalSales','units'],['销售额目标（美元）','revenueUsd','$','gmvUsd','sales'],['利润目标（人民币）','profitCny','¥','totalProfitCny','profit']]) {
                const quantity = key === 'orders';
                const amount = v => fmt(v,prefix) + (quantity ? ' 件' : '');
                const signed = v => (v < 0 ? '-' : '+') + amount(Math.abs(v));
                const metric = add(grid,'div',null,'personal-metric');
                const head = add(metric,'span',null,'personal-label');
                add(head,'i',null,`bi-dot is-${tone}`); head.append(label);
                const badge = (text,tone='neutral') => add(head,'span',text,`personal-status is-${tone}`);
                add(metric,'strong',amount(target[key]),`personal-number bi-val-${tone}`);
                if (target[key] == null) { badge('未设置'); add(metric,'p','目标未填写，暂不比较实际'); continue; }
                const value = actualKey && actual?.[actualKey];
                if (value != null && value !== '' && Number.isFinite(Number(value))) {
                    const rate = target[key] > 0 ? Number(value)/target[key]*100 : null;
                    add(metric,'p',`BI 实际 ${amount(value)}`);
                    const finished = dates.remaining === 0;
                    const forecastRate = rate != null && dates.elapsed > 0 && !finished ? Number(value) * dates.days / (dates.elapsed * target[key]) * 100 : null;
                    if (rate == null) badge('数据不足');
                    else if (rate >= 100) badge('已达标','good');
                    else if (finished) badge('未达标','bad');
                    else if (dates.elapsed < 7) badge('观察中');
                    else if (forecastRate >= 100) badge('按期可达','good');
                    else if (forecastRate >= 80) badge('有风险','warning');
                    else badge('明显落后','bad');
                    if (rate != null) {
                        const chart = add(metric,'div',null,`personal-completion is-${tone}`);
                        chart.title = '进度条固定0–100%。实线为当前，虚线为整月预测；超额仅展示真实百分比，负值不绘制正向长度。预测按截至昨日的日均实际推算，不代表保证达成。';
                        const legend = add(chart,'div',null,'personal-completion-legend');
                        add(legend,'span',`当前 ${fmt(rate)}%`,'personal-current-label');
                        if (!finished) add(legend,'span',`预测 ${forecastRate == null ? '—' : fmt(forecastRate)+'%'}`,'personal-forecast-label');
                        const track = add(chart,'div',null,'personal-completion-track');
                        track.setAttribute('role','img');
                        track.setAttribute('aria-label',`${label}当前完成率 ${fmt(rate)}%${finished ? '' : `，预测完成率 ${forecastRate == null ? '未知' : fmt(forecastRate)+'%'}`}，目标100%`);
                        const current = add(track,'i',null,'personal-current-line');
                        current.setAttribute('style',`width:${Math.max(0,Math.min(100,rate))}%`);
                        if (forecastRate != null) {
                            const forecast = add(track,'i',null,'personal-forecast-line');
                            forecast.setAttribute('style',`width:${Math.max(0,Math.min(100,forecastRate))}%`);
                        }
                        const goal = add(track,'span','100%','personal-goal-marker');
                        goal.setAttribute('style','left:100%');
                    } else add(metric,'p','非正目标，不计算百分比完成率');
                    add(metric,'p',`距目标 ${amount(Math.max(0,target[key]-Number(value)))}`);
                    if (dates.elapsed > 0 && dates.remaining > 0) {
                        // 差额是涨跌类数字：落后 = 坏色、领先 = 好色，方向看正负号
                        const gap = Number(value)-target[key]*dates.elapsed/dates.days;
                        add(metric,'p',`进度差 ${signed(gap)}`,gap < 0 ? 'personal-gap is-bad' : 'personal-gap is-good');
                        add(metric,'p',`剩余日均需 ${amount(Math.max(0,target[key]-Number(value))/dates.remaining)}`);
                    }
                } else { badge(dates.future ? '未开始' : '数据不足'); add(metric,'p',dates.future ? '尚未开始，暂不比较实际' : 'BI 实际暂未加载'); }
            }
        }
        const details = add(content,'details'); add(details,'summary','个人目标总览明细');
        const table=add(add(details,'div',null,'personal-table-wrap'),'table');
        const head=add(add(table,'thead'),'tr');
        ['月份','销量（件）','日均销量（件）','销售额 USD','利润 RMB','毛利率','在售链接','销售密度'].forEach(t=>add(head,'th',t));
        const tbody=add(table,'tbody');
        for(const t of plan.months) {
            const row=add(tbody,'tr');
            [t.month,fmt(t.orders),fmt(t.dailyOrders),fmt(t.revenueUsd,'$'),fmt(t.profitCny,'¥'),t.margin == null ? '未填写' : fmt(t.margin*100)+'%',t.listings ?? '未填写',t.density == null ? '未填写' : fmt(t.density*100)+'%'].forEach(v=>add(row,'td',v));
        }
    }
    window.refreshPersonalTargets = async function(force=false) {
        const operator=currentMerchandising;
        const visible=operator && operator!=='all' && operator!=='数字化' && operator!==EMAG_OPERATOR;
        card.hidden=!visible;
        const key=visible ? `${operator}:${month.value}` : '';
        if (!force && key===scope) return;
        scope=key; const seq=++sequence;
        controller?.abort(); controller=new AbortController();
        content.replaceChildren(); status.textContent='';
        if(!visible) return;
        if(!/^\d{4}-\d{2}$/.test(month.value)) {status.textContent='请选择目标月份';return;}
        status.textContent=`正在读取 ${operator} 的个人目标…`;
        try {
            const result=await json('/api/operator-personal-targets?'+new URLSearchParams({operator}),controller.signal);
            if(seq!==sequence)return;
            const plan=result.plan;
            if(!plan) {status.textContent=`${operator} · 个人目标未设置，后续可补充。`;return;}
            const target=plan.months.find(t=>t.month===month.value);
            const [year,mo]=month.value.split('-').map(Number);
            const days=new Date(year,mo,0).getDate();
            const yesterday=new Date(); yesterday.setDate(yesterday.getDate()-1); yesterday.setHours(0,0,0,0);
            const start=new Date(year,mo-1,1), end=new Date(year,mo,0);
            const future=start>yesterday;
            const cutoff=end<yesterday?end:yesterday;
            const elapsed=future?0:cutoff.getDate();
            const dates={days,elapsed,remaining:days-elapsed,future};
            status.textContent='';
            render(plan,target,null,dates);
            if(!target || future)return;
            const endDate=`${cutoff.getFullYear()}-${String(cutoff.getMonth()+1).padStart(2,'0')}-${String(cutoff.getDate()).padStart(2,'0')}`;
            try {
                const actual=await json('/api/gmv?'+new URLSearchParams({merchandising:operator,startDate:month.value+'-01',endDate,...(plan.shop ? {shop:plan.shop} : {})}),controller.signal);
                if(seq!==sequence)return;
                render(plan,target,actual,dates);
            } catch(error) {
                if(seq===sequence && error.name!=='AbortError') add(content,'p','目标已加载，BI 实际读取失败，请点刷新重试。');
            }
        } catch(error) { if(seq===sequence && error.name!=='AbortError') status.textContent=error.message; }
    };
    month.onchange=()=>window.refreshPersonalTargets(true);
    document.getElementById('personal-target-refresh').onclick=()=>window.refreshPersonalTargets(true);
    window.addEventListener('pagehide',()=>{sequence++;controller?.abort();});
    window.refreshPersonalTargets();
})();
