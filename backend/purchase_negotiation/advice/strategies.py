"""Explainable strategies with evidence references and explicit business gates."""
from .facts import fmt


def strategies(item):
    metrics=item['metrics'];get=lambda key:metrics.get(key,{}).get('value')
    plans=[]
    def add(code,title,action,refs,conditions,priority):
        plans.append({'code':code,'title':title,'action':action,'refs':refs,'conditions':conditions,'priority':priority})
    if (get('volume_previous') or 0)>0 and (get('volume_delta') or 0)>0:
        add('volume_growth','用月度采购增长争取阶梯条件','向当前供方展示最近两个完整月的实际采购量、增量及增幅；要求在原规格、税运及交期一致的条件下，分别报常规批量价、累计量价及按需分批交货价。结合历史价格是否随量调整，讨论累计返利或免运门槛。',['volume_previous','volume_latest','volume_delta','volume_growth','current_orders'],['增长是历史采购事实，不代表销量增长、未来需求或我方加量承诺。','结合绝对增量看基数；单月增长不能证明长期趋势，换供方或一次性补货需核实。'],9)
    elif get('volume_previous')==0 and (get('volume_latest') or 0)>0:
        add('volume_new','新增采购先核对可持续需求','最近完整月在当前供方新增采购，先确认是新合作、转单还是一次性补货；以实际批量询问下一档价格和累计量条件，不称为无限增长。',['volume_previous','volume_latest','current_orders'],['零基数不计算增幅，不以单月新增承诺长期采购。'],4)
    if (get('orders') or 0)<3:
        add('trial','先询价与试单','索取起订量、数量档报价、样品和交付条件；小规模验证供货，不以少量记录承诺长期合作。',['orders','spend'],['历史样本偏少，暂不判断长期价格或质量稳定性。'],2)
    if (get('price_samples') or 0)>=3 and (get('price_span') or 0)>=30 and (get('batch_ratio') or 0)>=3 and get('price_cv') is not None and get('price_cv')<=2:
        add('tier','累计量与阶梯报价','要求供应商提供覆盖历史小、中、大批量的阶梯报价，并询问累计量计价、按需分批交货或季度返利。',['orders','quantity','batch_min','batch_max','price_cv'],['先核实规格、单位和各档服务条件。','没有确认未来需求，不承诺加量或提前囤货。'],8)
    if (get('supplier_skus') or 0)>=2 and (get('supplier_orders') or 0)>=3:
        add('portfolio','供应商整体商务谈判','将当前供应商在四仓同币种的产品组合和采购金额作为合作依据，讨论组合报价、统一运费门槛、锁价和返利。',['supplier_skus','supplier_orders','supplier_spend'],['不同SKU数量不合计为同一种实物。','产品组合与混色、混款计价须供应商确认；采购额不证明我们占其营业额很高。'],6)
    if (get('same_day_extra_orders') or 0)>0 or (get('freight_orders') or 0)>=3:
        add('freight','订单与运费协同','核查同日分单及小单原因，比较统一询价、合并排产、分批配送和运费门槛，避免重复小单成本。',['same_day_extra_orders','freight_orders','orders'],['表头运费涉及整张采购单，先对账再分摊，不能直接归为本商品费用。','有紧急补货或不同交付条件时保留必要分单。'],5)
    if (get('min_price_volume_share') or 100)<=5 and get('reference_low') and get('price_min')<get('reference_low')*.9:
        add('outlier','先核查历史低价原因','回查最低价原单的数量、规格、折让和费用条件；以近期可比成交区间继续询价，暂不把孤立低价当目标。',['price_min','min_price_volume_share','reference_low','reference_high'],['历史区间只是成交参考，不是供应商承诺的新报价。'],7)
    change=get('price_change')
    if not item.get('price_reduction') and change is not None and change>=5:
        add('increase','核查近期涨价','请供应商解释最近成交相对前期变化的原因，核对批量、规格与服务变化，再谈价格保护和涨价提前通知。',['latest_price','price_change','batch_median'],['不是直接认定供应商不合理涨价。'],8)
    elif change is not None and change<=-5:
        add('protect','确认近期低价可持续条件','确认近期下调价格的有效期、适用批量与交付条件，争取后续订单价格保护，避免沿用过时高价作为基准。',['latest_price','price_change','reference_low','reference_high'],['不把历史降价认定为本轮议价成果。'],5)
    if get('current_issue_orders'):
        add('quality','结合质量与发货表现比较合作条件','把当前供方的质量、少货、错货和多货记录与采购单数一并比较，结合价格与合作规模争取检验、装箱复核、交付及商务改善；历史是否处理不作为本轮议价前提。',['current_issue_orders','current_defect_orders','current_fulfillment_orders','current_orders','current_spend','current_issue_order_share'],['已处理记录仍是历史表现依据，不重复索赔；必要的原单赔补与未来商务优惠分开。','异常登记覆盖占比不是不良率；来源与采购规模不同不能直接按异常条数排名。'],7)
    elif get('historical_issue_orders'):
        add('quality_history','历史供货表现作为选商参照','把历史其他供方异常与其采购基数作为商品供货风险的比较资料；当前供方按自身价格和履约表现谈条件，不等待历史问题闭环。',['historical_issue_orders','historical_orders','historical_issue_order_share','current_orders'],['历史其他供方是汇总样本，不能视为单一备选供方或把责任转给当前供方。'],3)
    
    
    if get('suppliers')==1:
        add('backup','保留议价并开发备选','在现有供方合作基础上同步核查备选报价、样品与试单，降低单一采购主档依赖，避免用未验证备选直接替换。',['suppliers','orders','spend'],['单一采购主档不表示市场没有其他供应商。','不同主档ID也不证明独立法人或供货能力。'],4)
    if get('quote_price') and get('latest_price') and get('quote_price')<get('latest_price'):
        add('quote','复核档案阶梯报价','要求确认档案报价的有效期、起订量、规格与完整交易条件，满足真实需求时再索取正式新报价。',['quote_price','quote_moq','latest_price','batch_max'],['档案更新时间不是报价有效期。','历史达到过起订量，不等于当前应增加采购。'],8)
    if not plans:add('review','完善可比条件后询价','核对采购单位、规格、税费、数量档和交付条件，索取可供复核的新报价。',['orders','spend'],['现有证据不足以确定降价幅度。'],1)
    plans.sort(key=lambda p:-p['priority'])
    
    primary=plans[0]
    spend=get('spend')
    confidence='样本充分，可开展商务复核' if (get('orders') or 0)>=4 and (get('price_samples') or 0)>=3 else '样本有限，先补证或询价'
    reasons=[]
    for plan in plans[:4]:
        facts='；'.join(f"{metrics[k]['label']} {fmt(metrics[k]['value'])}{metrics[k]['unit']}" for k in plan['refs'] if k in metrics)
        reasons.append({'text':facts,'refs':plan['refs'],'dimension':plan['code']})
    return {'primary':primary['code'],'title':primary['title'],'conclusion':primary['action'],'strategies':plans,'reasons':reasons,'confidence':confidence,'priority':primary['priority'],'spend':spend,'price_reference':{'low':get('reference_low'),'high':get('reference_high'),'currency':item['currency'],'meaning':'最近同口径有效成交参考区间；不是新报价、目标承诺或已实现降本。'},'constraints':list(dict.fromkeys([*item['warnings'],*[c for p in plans for c in p['conditions']]]))}
