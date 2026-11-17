/* A single compact BI row; the complete workflow opens in its own tab. */
(function () {
    'use strict';
    const root=document.getElementById('monthly-target-summary');
    if(!root)return;
    const management=root.dataset.mode==='management';
    let key='', sequence=0, controller;
    function add(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;root.appendChild(n);return n;}
    const fmt=value=>value==null?'—':'¥'+Number(value).toLocaleString('zh-CN',{maximumFractionDigits:0});
    const progress=data=>data.rate==null?(data.met==null?'—':data.met?'已达成':'尚未达成'):(data.rate*100).toFixed(1)+'%';
    async function refresh(force=false){
        const who=management?(typeof currentPerson==='string'?currentPerson:'all'):(typeof currentMerchandising==='string'?currentMerchandising:'all');
        const group=typeof currentGroupType==='string'?currentGroupType:'ph';
        const range=typeof getDateRange==='function'?getDateRange():null;
        const rangeStart=String(range?.startDate || '').slice(0,7), rangeEnd=String(range?.endDate || '').slice(0,7);
        const calendarMonth=new Date().toLocaleDateString('sv-SE').slice(0,7);
        // BI stops at yesterday; the first day must still open this month's targets.
        const month=typeof currentDateRange==='string'&&currentDateRange==='month'?calendarMonth
            : /^\d{4}-(0[1-9]|1[0-2])$/.test(rangeStart)&&rangeStart===rangeEnd?rangeStart:calendarMonth;
        const nextKey=[who,group,month].join('|');
        root.dataset.month=month;root.dataset.leader=who;
        root.hidden=!management&&(who==='all'||group==='jp'||group==='emag');
        if(!force&&nextKey===key)return;
        key=nextKey;const seq=++sequence;controller?.abort();controller=new AbortController();root.replaceChildren();
        if(root.hidden)return;
        add('strong',`${Number(month.slice(5))}月个人目标`);
        const reviewContext='上月利润与达成 · 产品分布与节庆 · 利润上涨空间';
        const facts=add('span',management?reviewContext:'正在读取…','mt-summary-facts');
        const link=add('a',management?'审核目标与经营依据 ↗':'填写／查看目标 ↗');
        link.href='/mwkj2-app/monthly-targets.html?'+new URLSearchParams({mode:management?'management':'operator',month,
            group_type:group,v:'20261105-performance-reward',...(management?{leader:who,view:'review'}:{operator:who})});
        link.target='_blank';link.rel='noopener';
        if(management){link.title=reviewContext;return;}
        try{
            const response=await fetch('/api/monthly-targets/summary?'+new URLSearchParams({month,operator:who}),{signal:controller.signal});
            if(!response.ok)throw new Error('目标暂未读取');
            const data=await response.json();if(seq!==sequence)return;
            if(data.eligible===false){root.hidden=true;root.replaceChildren();return;}
            if((data.formal==null||data.actual==null)&&data.sites?.length){
                facts.textContent=data.sites.map(site=>site.formal==null
                    ? `${site.site} 待下发${site.actual==null?'':' · 实际 '+fmt(site.actual)}`
                    : `${site.site} 正式目标 ${fmt(site.formal)} · 实际 ${site.actual==null?'待更新':fmt(site.actual)} · 进度 ${progress(site)}`).join('；');
                facts.title=data.sites.map(site=>`${site.site} ${site.as_of?'BI数据截至'+site.as_of:'利润日期待核'}`).join('；')+'；按各站完整负责范围核算';
            } else {
                facts.textContent=`正式目标 ${data.formal==null?'待下发':fmt(data.formal)} · 实际 ${fmt(data.actual)} · 进度 ${progress(data)}`;
                if(data.as_of)facts.title=`BI数据截至${data.as_of}，按完整个人站点范围核算`;
            }
        }catch(e){if(seq===sequence&&e.name!=='AbortError'){facts.textContent='目标暂未读取';const retry=add('button','重试');retry.type='button';retry.onclick=()=>refresh(true);}}
    }
    if(management)window.refreshMonthlyTargets=(force=false)=>refresh(force);else window.refreshPersonalTargets=(force=false)=>refresh(force);
    window.addEventListener('pagehide',()=>{++sequence;controller?.abort();});
    window.addEventListener('focus',()=>refresh(true));
    refresh();
})();
