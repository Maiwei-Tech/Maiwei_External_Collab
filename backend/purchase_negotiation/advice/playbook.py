"""Detailed buyer playbooks. Commercial proposals are labelled assumptions.

No model computes prices, invents losses, or substitutes another supplier's record.
Heavy prose is derived on read, so complete candidate bundles remain compact.
"""
from decimal import Decimal, ROUND_HALF_UP
from .commercial import enrich
from .facts import fmt, numeric, stamp

VERSION = '2026-11-03.buyer-v11'


def quality_requests(events):
    kinds={t['kind'] for e in events for t in e['types']}
    codes={t['code'] for e in events for t in e['types']}
    requests=[]
    if 'quality' in kinds:requests.append('把物理质量异常作为历史表现依据，要求明确出厂检查、复验和后续复发处理条件；结合复购规模讨论价格或服务改善，验收标准保持一致')
    if 'short' in codes:requests.append('把少货记录用于比较发货完整性，要求装箱清点、随货清单、数量复核及责任补发费用约定')
    if 'wrong' in codes:requests.append('把错货记录用于比较规格执行能力，要求出库按确认规格复核并约定错发纠正及责任运输费用')
    if 'extra' in codes:requests.append('多货作为装箱准确性的表现记录，要求发货前数量复核；有留用或退回需求时双方确认，不擅自退回、不追加采购付款、不当成欠补货')
    if kinds=={'unknown'}:requests.append('记录只说明出现过未分类异常，用于提示需进一步了解供货表现，不预设具体问题、换补或赔偿义务')
    return '；'.join(requests)+'。已处理记录仍可用于比较，不以历史闭环为议价前提；确有原单赔补另行处理，不重复索赔，也不替代未来商务优惠。'


def price_history(item):
    """Same supplier/tax/spec group as the latest valid transaction only."""
    m=item['metrics'];get=lambda k:m.get(k,{}).get('value');currency=item['currency']
    latest=get('latest_price');low=get('price_min');high=get('price_max');samples=get('price_samples') or 0
    price=fmt
    basis='当前供方、相同税费及规格口径；按原采购单位，历史成交不代表新报价或已实现降本。'
    if latest is None or not samples:
        return {'text':'同条件价格资料不足，先核对规格、税费和采购单位，再索取可比报价。','basis':basis,'samples':0,'latest':None,'low':None,'high':None,'change_percent':None}
    text=f'最近同条件单价{price(latest)}{currency}；'
    if samples==1:
        text+='仅有1条可比正价明细，暂不足以判断价格趋势。'
    else:
        text+=f'历史同条件成交均为{price(low)}{currency}' if low==high else f'历史同条件单价{price(low)}～{price(high)}{currency}'
        text+=f'（{fmt(samples)}条明细）。'
        drop=item.get('price_reduction')
        if drop:
            text+=f"{drop['since']}起由{price(drop['from'])}降至{price(drop['to'])}{currency}，下降{fmt(round(drop['percent'],2))}%；前一价格阶段{fmt(drop['previous_orders'])}单，最近低价阶段{fmt(drop['current_orders'])}单。"
            if not drop['repeated']:text+='阶段样本偏少，先确认低价适用条件，暂不认定持续调价。'
        change=get('price_change')
        if not drop and low!=high and change is not None:
            text+=f"最近一批较前期数量加权均价{'上涨' if change>0 else '下降'}{fmt(abs(change))}%。" if abs(change)>=.0001 else '最近一批与前期数量加权均价接近。'
    return {'text':text,'basis':basis,'samples':samples,'latest':latest,'low':low,'high':high,'change_percent':get('price_change')}


def concise_summary(item, events, codes, proposal=None):
    """Short buyer actions for every rules-only row; no model call or new prices."""
    m=item['metrics'];get=lambda k:m.get(k,{}).get('value')
    own=[e for e in events if e['supplier_role']=='current']
    historical=[e for e in events if e['supplier_role']=='historical']
    physical=any(t['kind']=='quality' for e in own for t in e['types'])
    fulfillment=any(t['kind']=='fulfillment' for e in own for t in e['types'])
    fulfillment_types={t['code'] for e in own for t in e['types'] if t['kind']=='fulfillment'}
    lead=f"当前供方已下单{fmt(get('current_orders'))}单、{fmt(get('current_quantity'))}采购单位。"
    actions=[]
    trend=item.get('current_monthly_trend',{}).get('comparison')
    if trend and trend['signal']=='up':
        lead+=f"{trend['previous_month']}采购{fmt(trend['previous_quantity'])}，{trend['latest_month']}采购{fmt(trend['latest_quantity'])}，增加{fmt(trend['delta'])}采购单位（{fmt(trend['growth_percent'])}%）。"
        actions.append('可凭已发生的采购增长要求累计量阶梯价或返利，报价保持原规格、税运与交期；先确认是否一次性补货，不承诺未来加量')
        if trend.get('pattern')=='rebound':lead+=f"仍低于{trend['baseline_month']}的{fmt(trend['baseline_quantity'])}，属于单月回升。"
    elif trend and trend['signal']=='new':
        lead+=f"{trend['latest_month']}在当前供方新增采购{fmt(trend['latest_quantity'])}采购单位，上月为零，不计算增幅。"
        actions.append('先确认新增需求能否持续，以本次真实批量索取分档报价')
    if own:
        delivery_label={'short':'少货','wrong':'错货','extra':'多货'}.get(next(iter(fulfillment_types)),'错少多货') if len(fulfillment_types)==1 else '错少多货'
        label='质量及错少货' if physical and fulfillment else '不良' if physical else delivery_label if fulfillment else '待核实异常'
        lead+=f"关联{fmt(get('current_issue_orders'))}张{label}记录"
        lead+='，用于比较供货表现。'
        if physical:
            actions.append('建议结合采购基数看问题是否反复，争取出厂检查、复验和后续改善条件，原单赔补与新报价分开')
            if (get('repeat_defect_orders') or 0)>=2:actions[-1]+='，对重复问题要求整改验证'
        if fulfillment:
            if fulfillment_types=={'extra'}:
                actions.append('建议把多货作为装箱准确性的比较依据，争取发货前数量复核及明确留退货规则')
            else:
                actions.append('建议把'+delivery_label+'作为发货完整性与准确性的比较依据，要求装箱复核、随货清单及明确责任补发运费')
        if not physical and not fulfillment:actions.append('建议了解异常类型后再判断供货表现，不预设欠赔或阻断谈价')
    elif historical:
        lead+='已获取异常来自历史其他供方。'
        actions.append('历史问题只作选商比较，当前供方谈价使用其自身采购和交易条件，不等待历史问题闭环')
    elif (get('unconfirmed_issue_orders') or 0)>0:
        actions.append('异常供方归属尚待确认，先核对原单，暂不向当前供方追责')
    elif get('quality_records') is None:
        lead+='质量资料待核。'
    drop=item.get('price_reduction')
    if drop and drop['repeated']:
        lead+=f"同条件单价已从{fmt(drop['from'])}降至{fmt(drop['to'])}{item['currency']}，低价已有{fmt(drop['current_orders'])}单成交，说明有过实际调价。"
        if proposal and proposal.get('basis_type')=='historical_step':
            actions.append(f"上次每采购单位已让价{fmt(proposal['historical_step'])}{item['currency']}，本轮参考这一让幅再压一档" if proposal['applied_step']==proposal['historical_step'] else f"参考上次每单位让价{fmt(proposal['historical_step'])}{item['currency']}，本轮先试探再降{fmt(proposal['applied_step'])}{item['currency']}")
        if trend and trend['signal']=='down':actions.append('最近月采购量回落，使用累计复购作为筹码，不以承诺未来放量换价')
    elif drop:
        actions.append('出现同条件低价成交，可据此询问后续能否延续；阶段样本偏少，先确认适用批量，不按长期稳定降价推算空间')
    elif get('price_change') is not None and get('price_change')<=-5:
        actions.append('近期同条件价格已回落，优先锁定现价及适用条件，单价之外争取运费或售后改善')
    elif 'increase' in codes:
        actions.append('要求解释近期涨价构成，参考历史同条件成交价争取恢复报价，保留规格与税运条件')
    elif 'tier' in codes and not proposal:
        if 'volume_growth' in codes:
            actions[0]+='；现有批量变化未体现明显优惠，可再争取免运或锁价'
        else:actions.append('批量变化未体现明显优惠，可凭累计采购谈阶梯价；单价不降时争取免运或锁价')
    elif (get('current_orders') or 0)>=4 and not proposal:
        if 'volume_growth' not in codes:actions.append('凭已有复购索取分档报价；单价不降时争取免运、锁价或售后服务条件')
    elif 'portfolio' in codes and not proposal:
        actions.append('结合该供方其他SKU的实际合作额谈组合报价或统一免运条件，不承诺新增采购量')
    elif not own and not proposal:
        actions.append('先补齐同规格、税运和交期的分档报价，结合样品或小单验证后再定调价目标，不承诺加量')
    if proposal:
        if proposal.get('basis_type')!='historical_step':
            if (get('batch_ratio') or 0)>=5 and get('price_cv') is not None and get('price_cv')<=2 and not drop:
                actions.append(f"历史单次批量{fmt(get('batch_min'))}～{fmt(get('batch_max'))}采购单位，可用累计采购争取阶梯让利")
            elif (get('supplier_skus') or 0)>=5 and (get('supplier_orders') or 0)>=20:
                actions.append(f"该供方四仓同币种已合作{fmt(get('supplier_orders'))}单、{fmt(get('supplier_spend'))}{item['currency']}，用整体合作额争取本SKU组合优惠")
        money=lambda value:fmt(value)+item['currency']
        opening=money(proposal['opening_low']) if proposal['opening_low']==proposal['opening_high'] else money(proposal['opening_low'])+'～'+money(proposal['opening_high'])
        target=money(proposal['target_low']) if proposal['target_low']==proposal['target_high'] else money(proposal['target_low'])+'～'+money(proposal['target_high'])
        actions.append(f"建议以{opening}起谈，争取收敛在{target}（拟议报价）")
        if proposal.get('basis_type')=='historical_step':
            actions.append(f"先要求下一单执行{opening}；若只接受{money(proposal['target_high'])}，再争取累计量返利或正常配送免运，避免单价和运费一降一涨")
        else:
            actions.append('让供方同时报单次批量价和累计量价；若坚持原价，再比较返利、免运和锁价组合后的总成本')
    return lead+'；'.join(actions)+'。'


def build(item):
    item = enrich(item)
    item['metrics']={k:v for k,v in item['metrics'].items() if not k.startswith('proposal_')}
    m = item['metrics']
    get = lambda k: m.get(k, {}).get('value')
    currency = item['currency']
    purchases = [e for e in item['evidence'] if e['kind'] == 'purchase']
    active = [e for e in purchases if (str(e.get('supplier_id')) == str(item.get('supplier_id')) if e.get('supplier_id') is not None and item.get('supplier_id') is not None else e.get('supplier') == item.get('supplier')) and stamp(e.get('order_time'))]
    active.sort(key=lambda e: (e['order_time'], e['id']))
    events = item['quality_events']
    angles = []
    def add(code, title, subject, why, request, target, fallback, exchange, objection, response, refs, ids):
        angles.append(dict(id=code, title=title, subject=subject, why=why, request=request,
                           target=target, fallback=fallback, exchange=exchange, objection=objection,
                           response=response, refs=refs, evidence_ids=list(dict.fromkeys(ids))))
    current_events = [e for e in events if e['supplier_role'] == 'current']
    historical = [e for e in events if e['supplier_role'] == 'historical']
    pids = [e['id'] for e in active] or [e['id'] for e in purchases]
    def v(k):return fmt(get(k))
    if current_events:
        labels = '、'.join(dict.fromkeys(t['label'] for e in current_events for t in e['types']))
        repeat = get('repeat_defect_orders') or 0
        reason = f"当前供方已获取异常涉及{v('current_issue_orders')}张采购单，原文归类为{labels}。"
        reason += f"同类物理问题在{v('repeat_defect_orders')}张不同订单出现，可作为过程控制重复问题的比较依据。" if repeat >= 2 else '结合采购单数看记录覆盖与样本量，单次异常不能推断长期质量不稳定。'
        if get('current_issue_order_share') is not None:reason+=f"在{v('current_orders')}张已下单采购单中，异常登记覆盖占比{v('current_issue_order_share')}%；这不是IQC不良率，不能据此断定供方责任。"
        add('quality', '把质量与发货表现纳入价格和服务比较', '当前供方', reason,
            quality_requests(current_events),
            '将质量检查、装箱准确性、复发处理和配送条件写入后续报价或合作约定；结合历史价格、采购规模和表现讨论条件改善，不设统一扣分降价公式。',
            '若单价无法调整，可改谈后续订单检验服务、报价锁定、正常配送费用或复发预警；依法或依约应履行的原单换补及责任费用独立处理，不当作商业让利。',
            '我方可提供已有采购及异常记录供双方核对，并统一规格与询价窗口；未来采购按实际需求另行确认，不以新增采购承诺换补偿。',
            '假设供方回复：以前的问题已处理，不能再用这些记录要求更好条件。',
            '说明本轮是在比较长期合作的价格与服务表现，不是重复索赔；已处理不抹去历史表现，可共同讨论减少后续出错的检查、发货及报价安排。',
            ['current_issue_orders','current_defect_orders','current_fulfillment_orders','current_short_orders','current_wrong_orders','current_extra_orders','repeat_defect_orders','current_orders','current_issue_order_share','current_defect_order_share','current_fulfillment_order_share'],
            [e['id'] for e in current_events] + [p for e in current_events for p in e['purchase_ids']])
        angles[-1]['request']=quality_requests(current_events)
    codes = {s['code'] for s in item.get('base', {}).get('strategies', [])}
    repeat_business = (get('current_orders') or 0) >= 4
    if get('latest_price') and (repeat_business or 'tier' in codes or 'increase' in codes or 'quote' in codes or 'volume_growth' in codes):
        reason = f"当前供方在本SKU已有{v('current_orders')}张订单、累计{v('current_quantity')}采购单位、商品金额{v('current_spend')}{currency}。"
        trend=item.get('current_monthly_trend',{}).get('comparison')
        if trend and trend['signal']=='up':
            reason+=f"{trend['previous_month']}采购{v('volume_previous')}，{trend['latest_month']}采购{v('volume_latest')}，增量{v('volume_delta')}采购单位、增幅{v('volume_growth')}%；可用实际增长要求累计量报价，仍须核实一次性补货和低基数影响。"
            if trend.get('pattern')=='rebound':reason+=f"但仍低于{trend['baseline_month']}的{v('volume_baseline')}采购单位，是回升而非持续增长。"
        if get('batch_min') is not None:
            reason += f"同条件批量从{v('batch_min')}到{v('batch_max')}，单价范围{v('price_min')}至{v('price_max')}{currency}。"
        drop=item.get('price_reduction')
        if drop:
            reason+=f"同条件价格从{v('price_drop_from')}降到{v('latest_price')}{currency}，阶段降幅{v('price_drop_percent')}%，前后分别有{v('price_drop_previous_orders')}和{v('price_drop_current_orders')}张采购单。"
            reason+=('这是已经发生的价格调整，可用现行低价继续询问累计量折扣；不能再称一直同价或批量未获任何优惠，也不能断言降价由批量造成或剩余利润足以再降。' if drop['repeated'] else '阶段样本偏少，先验证低价可延续条件，不认定长期降价或剩余空间。')
        elif 'tier' in codes:reason += '批量放大而单价基本不变，说明现有记录未体现明显阶梯优惠，适合要求把复购和大单价值转化为报价档位。'
        elif 'increase' in codes:reason += f"最近价相对前期同条件加权价变化{v('price_change')}%，应逐项问清涨价原因并要求恢复可解释的价格水平。"
        else:reason += '已有重复合作，可讨论更好的交易条件；历史稳定价不等于已经有降价空间，需要拿正式分档报价验证。'
        add('price', '把复购规模转成明确报价档位', '当前供方', reason,
            '以历史同条件小单、中位批量、大单三个档位分别索取含税/未税、运费、包装与交期一致的书面报价；同时问“累计采购达到同一档位、按需分批收货”能否适用。',
            '先按下方试探区间开价，再围绕可接受区间和服务条件收敛；要求供方逐项说明原材料、加工、包装、税费、运费是否存在随批量变化的成本。',
            '若直接降价空间小，改谈累计采购返利、季度对账折让、锁价有效期或降低运费门槛；每一种优惠写清适用订单，避免拿更高MOQ换账面低价。',
            '可提供已有采购的对账清单及真实、非承诺的滚动需求信息；如需合并排产，先由内部确认库存和计划，再交换更低报价。',
            '假设供方回复：一直是这个价，量小和量大都没有利润空间。',
            '请对方同时报同条件分档价与不降价的服务改善方案；若各档同价，追问差异成本在哪里，再比较累计量返利、分批交货及运费条款的总成本，不只争论单价。',
            [k for k in ['current_orders','current_quantity','current_spend','latest_price','price_min','price_max','price_samples','price_span','price_change','previous_weighted_price','min_price_volume_share','batch_min','batch_median','batch_max','batch_ratio','price_cv','price_orders','volume_previous','volume_latest','volume_delta','volume_growth','volume_baseline','volume_baseline_delta','price_drop_from','price_drop_percent','price_drop_previous_orders','price_drop_current_orders'] if k in m], item.get('comparable_purchase_ids',[]))
    if (get('supplier_skus') or 0) >= 2 and (get('supplier_orders') or 0) >= 3:
        add('portfolio','以供应商整体合作额谈组合条件','当前供方',
            f"该供方在四仓同币种已有{v('supplier_skus')}种SKU、{v('supplier_orders')}张订单、商品金额{v('supplier_spend')}{currency}。单个SKU难谈时，可用整体合作规模而非虚构未来加量做筹码。",
            '带上供方同币种产品组合，询问统一阶梯报价、不同SKU合并达到运费门槛、累计金额返利和锁价条款；将不同规格、报价与交付要求分别列明。',
            '形成可逐SKU核验的报价表与累计金额条件；让供方报出门槛、返利结算期、失效条件及混款限制。',
            '若不接受组合折扣，优先争取统一免运门槛或同价延长锁价期；不能把低价SKU的让利被其他SKU涨价抵消后仍算作降本。',
            '可统一询价窗口、减少重复对账与排产沟通；是否整合订单取决于真实需求及交期，不直接承诺扩大采购。',
            '假设供方回复：不同SKU利润不同，不能统一降价。',
            '接受逐SKU报价，但要求整体合作带来的对账、排产及运费成本改善在组合条件中体现；逐项比较总成本，不以不同SKU数量简单相加。',
            ['supplier_skus','supplier_orders','supplier_spend'],[])
        angles[-1]['why']+='上述为同一采购镜像四仓同币种汇总指标，单个SKU附带的采购单不能单独证明完整产品组合，须采购另附完整供方对账清单。'
    if (get('freight_orders') or 0) >= 3:
        add('freight','把分单及运费作为单价以外的议价项','当前供方',
            f"本SKU涉及{v('freight_orders')}张带表头运费的采购单。表头运费尚未分摊，本SKU可节省多少仍需对账，但反复下单本身适合核查重复运输及免运条件。",
            '索取现行免运门槛、分批配送收费和补发收费规则，逐单对照；分别报价“合并排产按需配送”和“每单独立发货”。',
            '明确同一已确认订单分批发货是否加价、责任补发是否收运费、混SKU能否累计到免运门槛。',
            '单价不降时优先争取降低正常配送的免运门槛或改善分批配送收费；原单责任补发及其应承担费用独立处理，不作为商业让步。计算总成本时按整单核查，不把表头费用重复算到每个SKU。',
            '仅在交期允许的订单上整合排产，紧急单独立保留。',
            '假设供方回复：每批出货都有成本，不能免运。',
            '请对方说明分批配送增量成本，并比较合并排产与发货节奏调整的报价；将责任补发和正常补货费用分开约定。',
            ['freight_orders','same_day_extra_orders','current_orders'],pids[-4:])
    if historical:
        labels='、'.join(dict.fromkeys(t['label'] for e in historical for t in e['types']))
        add('historical_quality','把历史供货表现用于供应商比较','历史供方比较参考',
            f"历史其他供方在本SKU有{v('historical_orders')}张已下单采购单，关联异常涉及{v('historical_issue_orders')}张，类别为{labels}。这些是多家历史供方的汇总参照，不能作为当前供方应承担责任的证据；已处理与否不改变出现过问题这一记录。",
            '采购比较当前和历史其他供方时，同时看采购基数、异常类型、重复性及来源覆盖；向当前供方索取其可执行的质量、装箱与交付条件，历史问题不进入其接受前提。',
            '形成有样本量说明的供货表现比较；将物理不良、错少多货分开，不把异常条数等同不良率，不以历史闭环作为当前供方成交条件。',
            '若样本或来源覆盖不一致，保留风险提示，先比较同规格报价和后续服务约定，不强行给供应商排名或等待历史旧单结案。',
            '我方可统一规格、询价和表现记录，帮助对方说明其服务优势；不会要求当前供方为其他供方的旧问题赔偿。',
            '假设当前供方回复：这些异常并非我方订单，不应影响我方报价。',
            '认可责任边界，说明历史记录只帮助采购识别该商品需要哪些供货保障；当前供方仍凭自己的成交价格与实际表现参与比较，无需先处理他人旧单。',
            ['historical_issue_orders','historical_orders','historical_issue_order_share','historical_defect_order_share','historical_fulfillment_order_share','current_orders','current_issue_orders','current_defect_orders','current_fulfillment_orders','current_issue_order_share','current_defect_order_share','current_fulfillment_order_share'],[e['id'] for e in historical]+[p for e in historical for p in e['purchase_ids']])
    if not angles:
        add('inquiry','先把报价条件问完整，再决定压价','当前供方',
            f"当前供方仅有{v('current_orders')}张可用已下单记录；现有证据不足以区分试单价、批量价或服务差异。",
            '要求同时提交小批、中批与预计可成交批量的完整报价，列明税费、规格、包装、运费、交期与报价有效期；如有备选，保持相同条件再比较。',
            '得到可比较的报价和样品/试单验证结果，不先承诺大批订单。',
            '资料未齐时保留现有采购依据，把询价条件补齐后再给调价目标。',
            '可提供明确规格及真实询价范围，不承诺未来采购量。',
            '假设供方要求先报全年量，才提供优惠价。',
            '要求非约束的阶梯询价，并说明实际采购须另行确认；避免以未经批准的全年承诺换报价。',
            ['current_orders','current_quantity','current_spend'],pids)
    proposal = None
    price_drop=get('price_change') is not None and get('price_change')<=-5
    if price_drop:
        for angle in angles:
            if angle['id']=='price':
                angle['target']='最近同条件价格已经回落，本次不机械叠加降幅；先确认现价能否延续，并对照分档报价、锁价有效期、运费与售后条件，防止低价来自规格或服务缩水。'
    repeated_drop=bool(item.get('price_reduction',{} ) and item['price_reduction']['repeated'])
    if get('latest_price') and (get('price_orders') or 0)>=4 and (not price_drop or repeated_drop):
        batch_leverage=not item.get('price_reduction') and (get('batch_ratio') or 0)>=5 and get('price_cv') is not None and get('price_cv')<=2
        portfolio_leverage=(get('supplier_skus') or 0)>=5 and (get('supplier_orders') or 0)>=20
        low, high = (3,5) if batch_leverage else (2,4) if portfolio_leverage else (1,2)
        target_low, target_high = (1,3) if batch_leverage else (1,2) if portfolio_leverage else (0,1)
        latest=Decimal(str(get('latest_price')))
        quantum=Decimal('.01') if latest>=1 and latest==latest.quantize(Decimal('.01')) else Decimal('.0001')
        def rounded(value):return float(value.quantize(quantum,rounding=ROUND_HALF_UP))
        def price(discount):return rounded(latest*(1-Decimal(str(discount))/100))
        proposal=dict(kind='commercial_hypothesis',opening_low=price(high),opening_high=price(low),
                      target_low=price(target_high),target_high=price(target_low),opening_discount_low=low,opening_discount_high=high,
                      target_discount_low=target_low,target_discount_high=target_high,currency=currency,
                      basis='历史批量扩大而价格基本未变，按阶梯报价筹码设置的内部试探参数' if batch_leverage else '根据供方跨SKU整体合作规模设置的内部试探参数' if portfolio_leverage else '仅有复购筹码，先按较小幅度探价，优先争取服务条件的内部试探参数',
                      condition='上述是拟向供方提出的价格条件，不是已确认报价、合理利润结论或预计实际节省；规格、单位、税运和服务须与当前成交口径一致。')
        if repeated_drop:
            step=Decimal(str(item['price_reduction']['from']))-latest
            
            
            applied=min(step,latest*Decimal('.10'))
            opening=rounded(latest-applied)
            target=rounded(latest-applied/2)
            if opening<float(latest):
                proposal.update(opening_low=opening,opening_high=opening,target_low=opening,target_high=target,
                                basis_type='historical_step',historical_step=float(step),applied_step=float(applied),
                                basis='同条件成交已有实际下调，参考上次每单位绝对让价额再争取一档；起谈最多按现价10%试探，收敛上沿按本次试探额的一半设置，均为内部询价参数')
        if not repeated_drop and get('price_change') is not None and get('price_change')>=5 and get('previous_weighted_price'):
            prior=Decimal(str(get('previous_weighted_price')))
            proposal.update(opening_low=float((prior*Decimal('.98')).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)),opening_high=float(prior),target_low=float(prior),target_high=float(prior),basis='最近同条件成交出现明显涨价，以之前已发生的加权成交价讨论恢复；起谈下沿为该历史锚再让利的内部假设')
            proposal['opening_discount_low']=round((1-proposal['opening_high']/float(latest))*100,4)
            proposal['opening_discount_high']=round((1-proposal['opening_low']/float(latest))*100,4)
        if portfolio_leverage and not batch_leverage and not proposal.get('basis_type')=='historical_step':
            for angle in angles:
                if angle['id']=='price':
                    angle['why']+=f"本次试探幅度另参考该供方在四仓同币种{v('supplier_orders')}单、{v('supplier_skus')}种SKU及{v('supplier_spend')}{currency}整体合作；不是本仓本SKU金额，也不说明我方占其营收比例。"
                    angle['refs']+=['supplier_orders','supplier_skus','supplier_spend']
        for prefix in ('opening','target'):
            proposal[prefix+'_discount_low']=round((1-proposal[prefix+'_high']/float(latest))*100,4)
            proposal[prefix+'_discount_high']=round((1-proposal[prefix+'_low']/float(latest))*100,4)
        for angle in angles:
            if angle['id']=='price':
                lo,hi=proposal['opening_low'],proposal['opening_high']
                opening_text=fmt(lo) if lo==hi else fmt(lo)+'～'+fmt(hi)
                angle['request']=f"本轮以{opening_text}{currency}提出正式询价，规格、采购单位及税运口径沿用现价；请供方分别报单次批量和累计采购两种执行条件。"
                angle['target']=f"争取{fmt(proposal['target_low'])}～{fmt(proposal['target_high'])}{currency}；先谈直接单价，再比较累计返利、正常配送运费与锁价的总成本。"
                if proposal.get('basis_type')=='historical_step':
                    angle['why']+=f"上次每采购单位让价{fmt(proposal['historical_step'])}{currency}，本轮据此提出{opening_text}{currency}，并以近价继续复购作筹码。"
        for key in ['opening_low','opening_high','target_low','target_high','opening_discount_low','opening_discount_high','historical_step','applied_step']:
            if key not in proposal:continue
            m['proposal_'+key]={'label':'拟议条件（假设）：'+{'opening_low':'起谈单价下限','opening_high':'起谈单价上限','target_low':'争取单价下限','target_high':'争取单价上限','opening_discount_low':'起谈折让下限','opening_discount_high':'起谈折让上限','historical_step':'参考的上次每单位实际让价额','applied_step':'本次每单位试探让价额'}[key], 'value':proposal[key],'unit':'%' if 'discount' in key else currency,'dimension':'proposal'}
    title = '结合价格、合作规模和供货表现谈改善' if current_events else '以已发生采购规模争取价格和交易条件' if repeat_business else '结合现有样本完善报价与合作条件'
    brief = f"与{item['supplier']}谈当前SKU时，当前供方已下单{v('current_orders')}单、{v('current_quantity')}采购单位，商品金额{v('current_spend')}{currency}。"
    if historical and not current_events:brief+='已获取异常来自历史其他供方，不能拿来向当前供方追责；只作商品供货表现比较，本次根据当前供方自身采购、分档报价和服务条件推进，不等待历史闭环。'
    else:brief+=angles[0]['why']
    opening=f"本次先核对我们已发生的合作：本SKU向贵方已下单{v('current_orders')}单、{v('current_quantity')}采购单位，商品金额{v('current_spend')}{currency}。"
    if current_events:opening+='历史合作中有质量或发货差错记录，希望结合实际问题改善后续检查、装箱和交付条件，与价格一起比较。'
    opening+='请按相同规格、税费、包装与交期分别报历史小批、中批和大批价，说明累计量计价、分批交货及免运条件。'
    if proposal:
        price_text=fmt(proposal['opening_low']) if proposal['opening_low']==proposal['opening_high'] else fmt(proposal['opening_low'])+'至'+fmt(proposal['opening_high'])
        opening+=f"我们的起谈要求是{price_text}{currency}，请按这个价格核价，未承诺新增采购量。"
    elif price_drop:opening+='近期同条件价格已有回落，本次先确认现价及适用条件，不预设继续降价的统一幅度。'
    opening+='若单价无法调整，请将累计量返利、锁价和正常配送运费改善分别报价，便于同口径比较；已成立的原单换补及责任运费不作为降价的交换条件。'
    checks=['质量和发货差错是供货表现比较维度，不要求先核清每张旧单；已成立的赔补独立处理，不与价格让步互换。','核对采购单位、规格、税费、运费和交期，避免低价来自服务或规格缩水。','采购承诺、合同责任和付款条件由内部确认；报价须注明有效期及适用订单。',
            '采购可按谈判重点补充同条件询价、问题样本与真实需求，必要时请质量和计划人员协助；资料须另行收集，系统不假定已具备，也不要求齐全后才能询价。',
            '先拿到同条件报价及有效期，再内部核准下单；成交后按实际采购、到货验收和结算核对结果，不把历史采购额乘拟议降幅算作已实现降本。']
    if (get('price_orders') or 0)<4:checks.append('同条件采购单样本不足，不给精确开价区间；先补足可比报价及批量条件。')
    if historical:checks.append('历史其他供方表现只作参照，不作为当前供方接受报价或继续合作的历史闭环前提；责任不跨供方。')
    return {**item, 'playbook':dict(version=VERSION,title=title,brief=brief,summary=concise_summary(item,events,codes,proposal),price_history=price_history(item),angles=angles,proposal=proposal,
            opening_script=opening,checks=checks,
            stop_conditions='供方要求降低验收标准、承诺未经批准的采购量，或无法说明新报价完整条件时，暂停接受该方案；保留原供货并对备选做同条件询价及验证。')}
