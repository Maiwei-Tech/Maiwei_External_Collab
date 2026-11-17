"""Sourcing confirmation cards reuse the artwork form-submit button structure."""
from copy import deepcopy
from decimal import Decimal

ACTION = "supply_chain_operator_review"


def number(value, unit=""):
    if value is None or value == "":
        return "无数据"
    return f"{Decimal(str(value)).normalize():f}{unit}"


def percent(value):
    return "无数据" if value is None else f"{Decimal(str(value)) * 100:.1f}%"


def profit_line(estimate):
    """一行字说清利润。算不出来就直说缺什么 —— 绝不显示 0。"""
    if not estimate:
        return "预计利润：无数据"
    if not estimate.get("supported"):
        country = str(estimate.get("country") or "").strip()
        return (f"预计利润：暂不支持目标国家“{country}”，无法计算" if country else
                "预计利润：目标国家未填，无法计算")
    basis = f"　（{estimate['basis_note']}）" if estimate.get("basis_note") else ""
    if estimate.get("profit") is None:
        missing = "、".join(estimate.get("missing") or []) or "资料不全"
        return f"预计利润：算不出（缺 {missing}）{basis}"
    return (f"预计利润：{number(estimate['profit'], ' 元/件')}　"
            f"毛利率：{percent(estimate.get('margin'))}　"
            f"总成本：{number(estimate.get('total_cost'), ' 元')}{basis}")


def pending(snapshot, notice_id, images=()):
    """See the collaboration README for environment and data scope."""
    data = snapshot["candidate"]
    currency = data.get("currency") or "CNY"
    lines = [f"SKU：{snapshot['sku']}", f"产品：{snapshot['product_name']}",
             f"克重：{number(data.get('net_weight_g'), ' g')}",
             f"成本（含采购物流）：{number(data.get('price'), ' ' + currency)}",
             f"长：{number(data.get('product_length_cm'), ' cm')}　宽：{number(data.get('product_width_cm'), ' cm')}　高：{number(data.get('product_height_cm'), ' cm')}",
             f"采购选项：{data.get('sku_spec') or '无数据'}"]
    
    lines.append(profit_line(snapshot.get("profit")))
    for index, part in enumerate(data.get("components") or []):
        lines.append(f"子品{index + 1}：{part.get('product_name')} × {part.get('quantity')}；供应商：{part.get('supplier_name')}；单价：{number(part.get('product_price'), ' CNY')}；起订量：{part.get('moq')}；采购规格：{part.get('sku_spec')}；链接：{part.get('url')}")
    if snapshot.get("image_note"):
        lines.append(snapshot["image_note"])
    if snapshot.get("outcome") == "not_found":
        lines.append(f"未找到供应商：{snapshot.get('reason') or '无数据'}")
    elements = [{"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}}]
    for key, alt in images:
        elements.append({"tag": "img", "img_key": key, "alt": {"tag": "plain_text", "content": alt}})
    elements.append({"tag": "div", "text": {"tag": "plain_text", "content": f"采购链接：{data.get('url') or '无数据'}"}})
    if data.get("url"):
        elements.append({"tag": "action", "actions": [{"tag": "button", "text": {"tag": "plain_text", "content": "打开采购链接"}, "url": data["url"], "type": "default"}]})
    value = {"act": ACTION, "notice_id": notice_id, "version": snapshot["version"]}
    
    elements.append({"tag": "form", "name": "sourcing_review_form", "elements": [
        {"tag": "input", "name": "reason", "label": {"tag": "plain_text", "content": "修改要求或否决原因"},
         "placeholder": {"tag": "plain_text", "content": "退回修改或否决时必填，确认可不填"}, "max_length": 300, "label_position": "top"},
        {"tag": "button", "text": {"tag": "plain_text", "content": "确认寻源失败" if snapshot.get("outcome") == "not_found" else "通过"}, "type": "primary", "action_type": "form_submit", "name": "approve", "value": {**value, "decision": "approve"}},
        {"tag": "button", "text": {"tag": "plain_text", "content": "退回开发补充"}, "type": "default", "action_type": "form_submit", "name": "revise_requirements", "value": {**value, "decision": "revise_requirements"}},
        {"tag": "button", "text": {"tag": "plain_text", "content": "退回采购修改"}, "type": "default", "action_type": "form_submit", "name": "revise_supplier", "value": {**value, "decision": "revise_supplier"}},
        *([] if snapshot.get("outcome") == "not_found" else [
            {"tag": "button", "text": {"tag": "plain_text", "content": "否决产品"}, "type": "danger", "action_type": "form_submit", "name": "reject", "value": {**value, "decision": "reject"}},
        ]),
    ]})
    return {"config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": f"采购寻源确认 · {snapshot['sku']}"}, "template": "blue"}, "elements": elements}


STALL_TITLES = {
    "failed": "自动重试已停止，需要人工处理",
    "blocked": "资料或规则校验未通过",
    "conflict": "领星资料与审核版本对不上",
    "verification_required": "外部结果不确定，等人工核对",
}
REGISTRATION_NOTICE_TITLES = {
    "failed": "领星录入失败",
    "blocked": "领星录入校验未通过",
    "conflict": "领星录入资料待核对",
    "verification_required": "领星录入结果待核验",
}


def stalled(snapshot):
    """按录入的实际处理状态给原运营发送提醒卡。

    仅提供 ERP 入口；修改资料、重新提交或外部结果核验均按页面权限处理，
    卡片只负责把人叫过去，不在飞书里代做决定。
    """
    status = snapshot["status"]
    lines = [f"SKU：{snapshot['sku']}", f"产品：{snapshot['product_name']}",
             f"当前状态：{STALL_TITLES.get(status, status)}",
             f"系统说明：{snapshot.get('message') or '无'}"]
    if status == "verification_required":
        lines.append("这条**可能已经发到领星**，系统不会自动重发。请先在领星按 SKU 查一次。")
    elif status == "blocked":
        lines.append("已转原运营「待处理录入」。请按拦截原因核对主图与实物是否一致，补充实际材质、用途和规格；"
                     "页面允许时使用「修改资料并重新上传」，保留原审核和采购绩效，系统会重新检查。"
                     "若页面提示已发送请求或结果待核验，请先核验外部结果。")
    elif status == "failed":
        lines.append("已转原运营「待处理录入」。故障排除后可沿用原资料重新提交，无需重传图片，不重复计绩效；如有外部请求记录，将先核验再继续。")
    elements = [{"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}}]
    if snapshot.get("url"):
        elements.append({"tag": "action", "actions": [
            {"tag": "button", "text": {"tag": "plain_text", "content": "去 ERP 处理"},
             "url": snapshot["url"], "type": "primary"}]})
    return {"config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": f"{REGISTRATION_NOTICE_TITLES.get(status, '领星录入待处理')} · {snapshot['sku']}"},
                       "template": "red"}, "elements": elements}


def decided(snapshot):
    card = deepcopy(snapshot["card"])
    card["elements"] = [item for item in card["elements"] if item.get("tag") != "form"]
    decision = snapshot.get("review_decision") or {
        "return": "reject", "revise_requirements": "return_to_operator", "revise_supplier": "return",
    }.get(snapshot["decision"], snapshot["decision"])
    if snapshot.get("outcome") == "not_found" and decision in {"approve", "reject"}:
        decision = "close_failed"
    approved = decision == "approve"
    card["header"]["template"] = "green" if approved else "red"
    if approved:
        card["header"]["title"]["content"] = f"采购寻源已确认 · {snapshot['sku']}"
        lines = [f"{snapshot['recipient_name']} 已确认（{snapshot['decided_at']}）"]
        
        lines.append(f"将于 {snapshot['register_at']} 开始自动录入领星，进度在 ERP 任务详情里看"
                     if snapshot.get("register_at") else "稍后自动录入领星，进度在 ERP 任务详情里看")
    elif decision in {"return_to_operator", "return"}:
        target = "开发补充" if decision == "return_to_operator" else "采购修改"
        card["header"]["template"] = "orange"
        card["header"]["title"]["content"] = f"待{target} · {snapshot['sku']}"
        lines = [f"{snapshot['recipient_name']} 已退回{target}（{snapshot['decided_at']}）",
                 f"修改要求：{snapshot.get('review_reason') or ''}",
                 "请在 ERP 原任务修改并重新提交，原资料保留；本次不录入领星"]
    elif decision == "close_failed":
        card["header"]["title"]["content"] = f"寻源失败已确认 · {snapshot['sku']}"
        lines = [f"{snapshot['recipient_name']} 已确认未找到供应商（{snapshot['decided_at']}）",
                 "任务已结束，不计采购绩效、不录入领星",
                 f"结束原因：{snapshot.get('review_reason') or ''}"]
    else:
        card["header"]["title"]["content"] = f"产品已否决 · {snapshot['sku']}"
        lines = ["已否决该产品，不录入领星",
                 f"{snapshot['recipient_name']} 已否决（{snapshot['decided_at']}）",
                 f"否决原因：{snapshot.get('review_reason') or ''}"]
    card["elements"].append({"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}})
    return card


ASSIGN_ACTION = "supply_chain_assign_notice"


def assigned(items, actor_name, url):
    """「你有新的寻源任务」通知卡。

    ★ 这张卡**没有按钮** —— 所以它不受 `callback_configured()` 限制：卡片回调没开时
      审核卡发不了（按钮点了没人接），但纯通知卡照发不误。采购收到就去 ERP 里干活。

    一次分配一张卡，不是一个任务一张：主管一次批量分 20 个任务，20 张卡等于没通知。
    """
    lines = [f"{item['sku']}　{item['product_name']}" +
             (f"　截止 {item['due_date']}" if item.get("due_date") else "")
             for item in items[:20]]
    if len(items) > 20:
        lines.append(f"……另有 {len(items) - 20} 个，详见 ERP")
    elements = [{"tag": "div", "text": {"tag": "plain_text",
                                        "content": f"{actor_name} 给你分配了 {len(items)} 个寻源任务："}},
                {"tag": "div", "text": {"tag": "plain_text", "content": "\n".join(lines)}}]
    if url:
        elements.append({"tag": "action", "actions": [
            {"tag": "button", "text": {"tag": "plain_text", "content": "去 ERP 处理"},
             "url": url, "type": "primary"}]})
    else:
        elements.append({"tag": "div", "text": {"tag": "plain_text",
                                                "content": "在 ERP「开发需求与寻源」里查看"}})
    return {"config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": f"新的寻源任务 · {len(items)} 个"},
                       "template": "turquoise"},
            "elements": elements}
