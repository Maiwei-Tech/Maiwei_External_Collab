"""Concrete execution problems and recorded clearance outcomes; no business writes."""
from datetime import datetime
import re


_PROBLEMS = {
    'd_grade_stage_review': ('replenishment_history', '补货历史需更新', '数据维护',
        '源建议的补货阶段依据不完整；应合并精确店铺、Offer的首次可售及发货记录，再区分首补和后续补货，不重复要求运营填写已有资料。', '合并历史并重生成补货建议'),
    'd_grade_business_review': ('d_grade_decision', 'D级采购需决策', '运营',
        '补货阶段已有依据，D级商品仍按经营规则保留人工采购决策；结合实际利润和继续经营计划处理。', '记录经营决策'),
    'first_quantity_bound_review': ('moq_limit', '首补限量与起订量冲突', '采购/运营',
        '当前最小起订量或凑整数量超出首补上限，不能为满足起订量直接加量。', '协商起订量或调整采购方案'),
    'purchase_scope_review': ('shared_stock_allocation', '共享库存需分配', '运营/采购',
        '源建议未完成共享库存归属；对照有效店铺和实际采购明细确定分配，停用店铺不能仅凭历史Listing继续参与新建议。', '核对有效店铺后重生成库存分配'),
    'self_check_data_conflict': ('source_conflict', '供应资料冲突', '运营/数据维护',
        '来源自查发现供应归属或数量冲突，先更正对应资料，再重新生成建议。', '查看冲突字段并更正资料'),
    'in_stock_no_orders_review': ('no_orders', '连续7天有货无单', '运营',
        '近7个完整日均有可售库存，但销量及订单为0；当前采购候选暂停，需检查需求和继续经营计划。', '检查需求并记录经营决策'),
    'selling_intent_review': ('stop_decision', '原停补事项未解除', '运营',
        '历史停补事项尚无解除记录；纳入展示不等于恢复采购或发货。', '查看原停补记录及解除依据'),
}


def review_problem(status, evidence):
    definition = _PROBLEMS.get(status) if isinstance(status, str) else None
    if not definition:
        return None
    code, title, owner, description, action = definition
    return dict(code=code, title=title, owner=owner, description=description,
                action=action, evidence='；'.join(evidence))


def recorded_clearance(row, log, today):
    """A grade-only fallback can have a recorded clearance or sellout stop.

    The caller must provide its already identity-matched latest action. Never
    infer clearance from a grade, an inactive Listing, or an older action.
    """
    if row.get('kind') != 'grade' or row.get('restockId') or not log:
        return None
    if log.get('action') == '纳入备货复核':
        return None
    record_id, recorded_at = log.get('id'), log.get('createdAt')
    if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id <= 0:
        return None
    try:
        if datetime.fromisoformat(str(recorded_at)).date() > today:
            return None
    except (ValueError, TypeError):
        return None
    note = str(log.get('note') or '').strip()
    from .restock_remark import remark_from_log
    
    if remark_from_log(log):
        note = ''
    if log.get('action') == '售完停补':
        if re.search(r'取消售完停补|解除停补|恢复补货|继续补货|继续经营', note):
            return None
        return dict(label='售完停补', note=note, recordId=record_id, recordedAt=recorded_at,
                    action=log.get('action'), source='restock_stage_action_log')
    if (log.get('action') == '观察' and re.fullmatch(r'(?:批量)?清货在\s*\d+\s*[-~至]\s*\d+\s*天的\s*\d+\s*(?:件|套)[。.!！]?', note)):
        return None
    if (re.search(r'卖完不卖|卖完不做|卖完不补|不再补货|停止补货', note)
            and not re.search(r'如果|的话|是否|考虑|可能|取消|解除|恢复补货|继续补货|继续经营|不是|并非', note)):
        return dict(label='售完停补', note=note, recordId=record_id, recordedAt=recorded_at,
                    action=log.get('action'), source='restock_stage_action_log')
    text = re.sub(r'(?:不是|并非|不|非)(?:清仓|清货|停售|下架)', '', f"{log.get('action') or ''} {note}")
    if not re.search(r'清仓|清货', text):
        return None
    return dict(label='清仓停补', note=note, recordId=record_id, recordedAt=recorded_at,
                action=log.get('action'), source='restock_stage_action_log')
