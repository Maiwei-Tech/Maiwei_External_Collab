from concurrent.futures import ThreadPoolExecutor
import time
import threading
from fastapi import HTTPException
from pydantic import ValidationError
from ..export import workbook
from . import storage,source,ai
from .facts import build_items,canonical,digest,fmt,FACTS_VERSION,RULES_VERSION
from .schemas import RunRequest,SettingsInput
from .strategies import strategies
from .playbook import build as buyer_playbook

EXECUTOR=ThreadPoolExecutor(max_workers=2,thread_name_prefix='purchase-advice')
PENDING=set()
PENDING_LOCK=threading.Lock()


def submit(identity):
    
    with PENDING_LOCK:
        if identity in PENDING:return
        PENDING.add(identity)
    def forget(_=None):
        with PENDING_LOCK:PENDING.discard(identity)
    try:
        future=EXECUTOR.submit(execute,identity)
        if future is not None:future.add_done_callback(forget)
        else:forget()
    except Exception:
        forget();raise


def settings():
    from purchase_supplier_refresh.state import status
    return {**storage.settings(),'ai':ai.configuration(),'storage':'私有持久目录，需备份并供各worker共享','timezone':'Asia/Shanghai',
            'auto_refresh':status('purchase_negotiation')}


def create(request,actor,slot=None):
    
    from ..schemas import ReportQuery
    from ..service import period
    start,end=period(ReportQuery(start=request.start,end=request.end,date_basis=request.date_basis))
    request=request.model_copy(update={'start':start,'end':end})
    config=storage.settings();model={**ai.configuration(),'enabled':config['ai_enabled'],'rules_version':RULES_VERSION,'facts_version':FACTS_VERSION}
    run,new=storage.create(request.model_dump(mode='json'),actor,model,slot)
    if new:submit(run['id'])
    return public_run(run)


def public_run(run):
    data={k:v for k,v in run.items() if k not in ['lease','lease_until','ai_progress']}
    if run['status']=='running' and run.get('lease_until',0)<time.time():data.update(status='interrupted',message='执行已中断，可继续；历史结果仍保留')
    return data


def resume(identity):
    run=storage.manifest(identity)
    if run['request'].get('candidate_scope')!='top':raise HTTPException(409,'历史全量批次不再追加AI分析，请新建Top榜方案')
    if run['status']=='running' and run.get('lease_until',0)>time.time():return public_run(run)
    if run['status'] not in ('queued','running','error','partial'):raise HTTPException(409,'该批次已经完成；数据变化请新建批次')
    submit(identity)
    return public_run(run)


def feedback_snapshot(item):
    events=storage.feedback(item['id'])
    return events[0] if events else {}


def execute(identity):
    claimed=storage.claim(identity)
    if claimed is None:return
    token,run=claimed
    try:
        if run['request'].get('candidate_scope')!='top':
            storage.checkpoint(identity,token,status='partial',message='历史全量批次已归档，请新建Top榜方案');return
        if run['model'].get('facts_version')!=FACTS_VERSION or run['model'].get('rules_version')!=RULES_VERSION:
            storage.checkpoint(identity,token,status='partial',message='规则版本已变化，保留旧结果，请新建批次');return
        request=RunRequest.model_validate(run['request']);bundle=storage.bundle(identity)
        if bundle is None:
            progress=lambda message:storage.checkpoint(identity,token,phase='sources',message=message)
            rows,scope,source_state,extra=source.load(request,progress)
            storage.checkpoint(identity,token,phase='strategies',message='按完整候选计算多维事实和策略')
            items,issues=build_items(rows,scope,source_state,extra)
            for item in items:
                item['base']=strategies(item)
                item['feedback_at_generation']=feedback_snapshot(item)
                if item['feedback_at_generation']:
                    item['base']['constraints'].append('已有人员反馈；先核查反馈后的数据变化，人员记录的报价/采购不等于已验证实际降本。')
                    followup={'not_applicable':'上次标记暂不适用，先核查历史原因及本次条件是否变化，再启动谈判。','negotiating':'已有议价记录，先跟进既有条件和供应商回复，避免重复发起询价。','quoted':'已记录人员报价，优先核实有效期、税费、批量和交付条件，再与同口径成交比较。','purchased':'已记录人员采购反馈，优先关联后续采购和结算单据复盘，再决定新一轮谈判。','adopted':'上次建议已采纳，先跟进执行证据和本次采购条件变化。'}.get(item['feedback_at_generation'].get('status'))
                    if followup:
                        item['base']['conclusion']=followup+item['base']['conclusion']
                        item['base']['constraints'].append(followup)
            items.sort(key=lambda i:(-i['base']['priority'],i['currency'],-(i['base']['spend'] or 0),i['sku']))
            bundle={'scope':scope,'source':source_state,'issues':issues,'items':items,'generated_at':storage.now(),'versions':{'facts':FACTS_VERSION,'rules':RULES_VERSION}}
            storage.save_bundle(identity,token,bundle)
            storage.checkpoint(identity,token,count=len(items),source=source_state,phase='ai',message=f'基础策略已保存，共 {len(items)} 组；准备AI综合分析')
        items=bundle['items'];config=storage.settings()
        run=storage.manifest(identity)
        if not items:
            storage.checkpoint(identity,token,status='ready',phase='done',message='当前筛选未命中各仓Top榜商品；榜外商品可在全部数据查看',completed_at=storage.now());return
        if not run['model']['enabled'] or not run['model']['configured'] or request.ai_limit==0:
            message='基础策略已完成；AI未配置或未启用' if request.ai_limit else '基础策略已完成；本批次未请求AI'
            storage.checkpoint(identity,token,status='ready',phase='done',message=message,completed_at=storage.now());return
        
        
        banks={c:[i for i in items if i['currency']==c] for c in sorted({i['currency'] for i in items})}
        selected=[]
        while banks and len(selected)<request.ai_limit:
            for currency in list(banks):
                if len(selected)>=request.ai_limit:break
                selected.append(banks[currency].pop(0))
                if not banks[currency]:del banks[currency]
        done=cached=failed=0
        for index,item in enumerate(selected):
            run=storage.checkpoint(identity,token,phase='ai',message=f'AI综合分析 {index}/{len(selected)}；其余商品保留完整基础策略')
            entry=run['ai_progress'].get(item['id'],{})
            if entry.get('status')=='ready':done+=1;continue
            key=storage.cache_key(item,run['model'],item['feedback_at_generation'])
            cache=storage.cached(key)
            if cache:
                storage.commit_ai(identity,token,item['id'],key,cache);done+=1;cached+=1
            else:
                current=ai.configuration()
                disabled=not storage.settings()['ai_enabled']
                changed=any(current[k]!=run['model'][k] for k in ['provider','model','prompt_version'])
                if disabled or changed:
                    failed+=1
                    state=storage.manifest(identity)['ai_progress'];state[item['id']]={**state.get(item['id'],{}),'status':'limited','message':'AI已停用，基础策略保留' if disabled else '模型配置已变化，请新建批次；未发起模型请求'}
                    storage.checkpoint(identity,token,ai_progress=state)
                    continue
                ok,reason=storage.reserve_attempt(identity,token,item['id'],config['daily_call_cap'])
                if not ok:
                    failed+=1
                    state=storage.manifest(identity)['ai_progress'];state[item['id']]={**state.get(item['id'],{}),'status':'limited','message':reason}
                    storage.checkpoint(identity,token,ai_progress=state)
                    continue
                try:
                    memo=buyer_playbook(item)
                    if entry.get('status')=='failed':memo={**memo,'validation_feedback':entry.get('message','')}
                    plan=ai.generate(memo,run['model'])
                    
                    storage.commit_ai(identity,token,item['id'],key,{'plan':plan,'created_at':storage.now(),'fingerprint':item['fingerprint'],'model':run['model']});done+=1
                except storage.LostLease:raise
                except Exception as exc:
                    failed+=1
                    message='模型证据校验未通过，基础策略已保留' if isinstance(exc,(ValidationError,ValueError)) else '模型服务暂不可用，基础策略已保留'
                    if type(exc) is ValueError and str(exc).startswith('模型') and len(str(exc))<100:message=str(exc)+'；基础策略已保留'
                    state=storage.manifest(identity)['ai_progress'];state[item['id']].update(status='failed',message=message)
                    storage.checkpoint(identity,token,ai_progress=state)
            storage.checkpoint(identity,token,ai_done=done,ai_cached=cached,ai_failed=failed)
        storage.checkpoint(identity,token,status='partial' if failed else 'ready',phase='done',ai_done=done,ai_cached=cached,ai_failed=failed,message=f'基础策略 {len(items)} 组；AI通过 {done} 组，复用 {cached} 组，待核/预算受限 {failed} 组',completed_at=storage.now())
    except storage.LostLease:return
    except Exception:
        try:storage.checkpoint(identity,token,status='error',message='数据读取或方案保存失败，请检查来源后继续；已保存结果保留',phase='error')
        except storage.LostLease:pass


def runs(page=1):
    rows=[r for r in storage.list_runs() if r['request'].get('candidate_scope')=='top']
    ready=[r for r in rows if r['status'] in ('ready','partial') and r.get('count',0)>0
           and r.get('auto_publication') in (None,'ready')
           and (storage.run_dir(r['id'])/'bundle.json.gz').exists()]
    default=next((r for r in ready if r['request'].get('group')=='all'
                  and not any(r['request'].get(k) for k in ('keyword','sku','currency'))),next(iter(ready),None))
    return {'total':len(rows),'items':[public_run(r) for r in rows[(page-1)*20:page*20]],
            'default_run':public_run(default) if default else None}


def _require_bundle(identity):
    value=storage.bundle(identity)
    if value is None:raise HTTPException(409,'基础策略仍在读取中，请查看生成进度')
    return value


def current_rules(item):
    """Refresh derived advice from frozen evidence, without rewriting the batch."""
    if item.get('rules_version')==RULES_VERSION:return item
    from .commercial import enrich
    value=enrich(item)
    return {**value,'base':strategies(value),'rules_version':RULES_VERSION}


def item_view(run,item,detail=False):
    from .charts import chart_data
    state=run.get('ai_progress',{}).get(item['id'],{})
    cache=storage.cached(state['key']) if state.get('status')=='ready' and state.get('key') else None
    item=buyer_playbook(current_rules(item))
    value={k:v for k,v in item.items() if detail or k not in ('evidence','quotes','quality_events')}
    value['chart_data']=chart_data(item,run.get('request',{}))
    if cache and (cache.get('model',{}).get('rules_version')!=RULES_VERSION or cache.get('model',{}).get('prompt_version')!=ai.PROMPT_VERSION):
        cache={**cache,'plan':{'conclusion':'旧版AI分析已停用，当前展示基于原始单据重算的采购建议。','reasons':[],'actions':[],'tradeoffs':[],'negotiation':None}}
    latest=feedback_snapshot(item)
    value.update(ai_status='ready' if cache else state.get('status','base'),ai_message='AI采购行动方案已通过依据校验，商业条件需确认' if cache and cache['plan'].get('negotiation') else '旧版AI摘要，详细采购行动方案请重新生成' if cache else state.get('message','已生成采购行动方案；可另加AI深入分析'),ai_plan=cache['plan'] if cache else None,feedback=latest,feedback_changed=digest(latest)!=digest(item.get('feedback_at_generation',{})))
    return value


def ordered_items(items,sort='priority'):
    if sort=='priority':return list(items)
    if sort in ('volume_delta','volume_growth'):
        metric='volume_delta' if sort=='volume_delta' else 'volume_growth'
        return sorted(items,key=lambda i:(i['metrics'].get(metric,{}).get('value') is None,-(i['metrics'].get(metric,{}).get('value') or 0),i.get('top_rank') or 999,i['sku'],i['currency']))
    if sort not in ('top_asc','top_desc'):raise HTTPException(422,'不支持的方案排序方式')
    groups={'jingpu':0,'puhuo':1,'australia':2,'shein':3}
    direction=1 if sort=='top_asc' else -1
    return sorted(items,key=lambda i:(i.get('top_rank') is None,direction*(i.get('top_rank') or 0),groups.get(i['group'],99),i['sku'],i['currency']))


def warehouse_items(items,group):
    if group not in ('all','jingpu','puhuo','australia','shein'):raise HTTPException(422,'不支持的查看仓库')
    return [i for i in items if group=='all' or i['group']==group]


def report(identity,keyword='',strategy='',page=1,size=50,sort='priority',group='all'):
    run=storage.manifest(identity);b=_require_bundle(identity);needle=keyword.casefold()
    scoped=[current_rules(i) for i in warehouse_items(b['items'],group)]
    rows=[i for i in scoped if (not needle or needle in ' '.join([i['sku'],i['name'],i['supplier']]).casefold()) and (not strategy or any(s['code']==strategy for s in i['base']['strategies']))]
    rows=ordered_items(rows,sort)
    states=[run.get('ai_progress',{}).get(i['id'],{}).get('status') for i in scoped]
    return {'run':public_run(run),'scope':b['scope'],'source':b['source'],'group':group,'batch_count':len(b['items']),'group_counts':{g:sum(i['group']==g for i in b['items']) for g in ('jingpu','puhuo','australia','shein')},'ai_done':sum(s=='ready' for s in states),'ai_failed':sum(s in ('failed','limited') for s in states),'total':len(rows),'all_count':len(scoped),'items':[item_view(run,i) for i in rows[(page-1)*size:page*size]],'strategy_counts':{code:sum(any(s['code']==code for s in i['base']['strategies']) for i in scoped) for code in sorted({s['code'] for i in scoped for s in i['base']['strategies']})}}


def detail(identity,item_id):
    run=storage.manifest(identity);b=_require_bundle(identity);item=next((i for i in b['items'] if i['id']==item_id),None)
    if item is None:raise HTTPException(404,'该批次没有此商品方案')
    return {'run':public_run(run),'scope':b['scope'],'source':b['source'],'item':item_view(run,item,True),'feedback_history':storage.feedback(item_id)}


def preview(request):
    
    for run in storage.list_runs():
        q=run['request']
        if run.get('auto_publication') not in (None,'ready'):continue
        if q.get('candidate_scope')!='top':continue
        if any(str(q.get(k) or '')!=str(getattr(request,k) or '') for k in ['start','end','date_basis']):continue
        if q.get('group') not in ('all',request.group):continue
        b=storage.bundle(run['id'])
        if b is None:continue
        item=next((i for i in b['items'] if i['group']==request.group and i['sku']==request.sku and i['currency']==request.currency),None)
        if item:return {'run':public_run(run),'item':item_view(run,item),'historical':True,'source':b['source']}
    return {'run':None,'item':None}


def feedback(identity,item_id,value,actor):
    data=detail(identity,item_id)
    return storage.add_feedback(identity,data['item'],value.model_dump(mode='json'),actor)


def export(identity,sort='priority',group='all'):
    r=storage.manifest(identity);b=_require_bundle(identity)
    monthly=[['仓库','SKU','币种','供方范围','月份','是否完整月','采购量','商品金额','采购单数','最近完整月增量','最近完整月增幅(%)','单价超过15元(CNY)']]
    summary=[['仓库','SKU','品名','供应商','币种','主要策略','已下单数','采购量','商品金额','方案来源','综合判断','限制','最近反馈','历史同条件价格说明','仓内Top排名']]
    reasons=[['仓库','SKU','币种','策略','具体动作','证据指标','执行条件']]
    synthesis=[['仓库','SKU','币种','类型','策略代码','AI分析内容','证据指标']]
    buyer=[['仓库','SKU','当前供方','谈判对象','切入点','为什么要谈','具体要求','希望结果','谈不成怎么办','我方交换条件','反驳与回应','原单依据','建议起谈价（未确认）','争取区间（未确认）','假设说明','开场话术']]
    evidence=[['仓库','SKU','币种','证据ID','类型','采购单','采购行ID','下单时间','采购量','单价','金额','供应商','原始异常','原始链接','采购状态','含税标识','税率','首次到货','最后到货','预计到货','待到货数量','入库数量','型号','属性','装箱数']]
    for i in ordered_items([current_rules(i) for i in warehouse_items(b['items'],group)],sort):
        v=item_view(r,i,True);m=v['metrics'];plan=v['ai_plan'];memo=v['playbook'];expert=plan.get('negotiation') if plan else None
        for trend_key,label in [('monthly_trend','该商品各供方'),('current_monthly_trend','当前供方')]:
            trend=v.get(trend_key,{}); c=trend.get('comparison') or {}
            for month in trend.get('months',[]):
                monthly.append([i['warehouse'],i['sku'],i['currency'],label,month['month'],'是' if month['complete'] else '否',month['quantity'],month['amount'],month['order_count'],c.get('delta') if month['month']==c.get('latest_month') else None,c.get('growth_percent') if month['month']==c.get('latest_month') else None,'是' if v.get('high_price') else '否'])
        summary.append([i['warehouse'],i['sku'],i['name'],i['supplier'],i['currency'],memo['title'],m['orders']['value'],m['quantity']['value'],m['spend']['value'],'AI采购行动方案' if expert else '采购行动方案',expert['position'] if expert else memo['summary'],'；'.join(i['base']['constraints']),v['feedback'].get('status',''),memo['price_history']['text']+' '+memo['price_history']['basis'],i.get('top_rank')])
        for s in i['base']['strategies']:reasons.append([i['warehouse'],i['sku'],i['currency'],s['title'],s['action'],'；'.join(m[k]['label']+' '+fmt(m[k]['value'])+m[k]['unit'] for k in s['refs']),'；'.join(s['conditions'])])
        if plan:
            for key,label in [('reasons','综合原因'),('actions','谈判动作'),('tradeoffs','执行取舍')]:
                for part in plan[key]:synthesis.append([i['warehouse'],i['sku'],i['currency'],label,part.get('strategy',''),part['text'],'；'.join(m[k]['label']+' '+fmt(m[k]['value'])+m[k]['unit'] for k in part['refs'])])
        lookup={e['id']:e for e in v['evidence']}
        prop=memo['proposal']
        for a in memo['angles']:
            depth=next((q for q in expert['angles'] if q['id']==a['id']),{}) if expert else {}
            ids=a['evidence_ids']
            buyer.append([i['warehouse'],i['sku'],i['supplier'],a['subject'],a['title'],depth.get('diagnosis',a['why']),depth.get('request',a['request']),depth.get('target') or a['target'],depth.get('fallback',a['fallback']),depth.get('exchange',a['exchange']),depth.get('objection_response',a['objection']+' '+a['response']),'；'.join(str(lookup[k].get('order_sn') or lookup[k].get('purchase_order'))+'（'+k+'）' for k in ids if k in lookup),f"{fmt(prop['opening_low'])}～{fmt(prop['opening_high'])} {i['currency']}" if prop else '待补报价依据',f"{fmt(prop['target_low'])}～{fmt(prop['target_high'])} {i['currency']}" if prop else '',prop['basis']+'；'+prop['condition'] if prop else '证据不足，不预设降幅',expert['opening_script'] if expert else memo['opening_script']])
        for e in v['evidence']:evidence.append([i['warehouse'],i['sku'],i['currency'],e['id'],e['kind'],e.get('order_sn') or e.get('purchase_order'),str(e.get('item_id') or ''),e.get('order_time'),e.get('quantity'),e.get('price'),e.get('amount'),e.get('supplier'),e.get('detail'),e.get('source_url'),*[e.get(k) for k in ['status','is_tax','tax_rate','first_receive_time','last_receive_time','expect_arrive_time','pending_quantity','entry_quantity','model','attributes','quantity_per_case']]])
    export_scope={**b['scope'],'view_group':group,'sort':sort}
    if group!='all':
        if 'top_keys' in export_scope:export_scope['top_keys']=[k for k in export_scope['top_keys'] if k['group']==group]
        if 'top_limits' in export_scope:export_scope['top_limits']={k:v for k,v in export_scope['top_limits'].items() if k==group}
    notes=[['项目','内容'],['范围',canonical(export_scope)],['数据水位',canonical(b['source'])],['版本',canonical(b['versions'])],['口径','仅排除已作废/已删除；历史成交只计已下单正数量。不同币种不合计。历史区间不是新报价或降本。'],['AI','AI通过校验才标综合；其他商品为完整基础策略，未冒充AI成功。'],['权限','四仓采购议价范围；不扩大到全仓供应商分类库权限。']]
    return workbook([('议价方案',summary),('采购谈判行动方案',buyer),('策略与原因',reasons),('AI综合分析',synthesis),('单据依据',evidence),('月度采购趋势',monthly),('统计口径',notes)])


def tick():
    
    
    for run in storage.list_runs():
        if run['request'].get('candidate_scope')!='top':continue
        if run['status']=='queued' or run['status']=='running' and run.get('lease_until',0)<time.time():submit(run['id'])
