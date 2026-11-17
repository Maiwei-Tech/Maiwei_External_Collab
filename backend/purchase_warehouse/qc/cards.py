"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional


ACT_REVIEW_APPROVE = "qc_review_approve"


def _d(v) -> str:
    return "-" if v in (None, "") else str(v)


def _dims(unit) -> str:
    v = [unit.length_cm, unit.width_cm, unit.height_cm]
    if any(x is None for x in v):
        return "-"
    return " × ".join(str(x) for x in v) + " cm"


def _facts(unit, order_sns=None) -> List[Dict[str, Any]]:
    """左右两列的事实字段。运营就是靠这几行判断尺寸毛重对不对。"""
    pos = "、".join([x for x in (order_sns or []) if x]) or "-"
    pairs = [
        ("交付 SKU", _d(unit.target_sku)),
        ("品名", _d(unit.target_product_name)),
        ("采购计划", _d(unit.plan_sn)),
        ("采购单", pos),
        ("产品开发人", _d(getattr(unit, "product_developer", None))),
        ("PP 负责人", _d(unit.plan_creator)),
        ("包装后尺寸", _dims(unit)),
        ("毛重", ("-" if unit.weight_g is None else f"{unit.weight_g} g")),
        ("质检员", _d(unit.qc_user_name)),
        ("目的仓", _d(unit.warehouse_name)),
    ]
    return [
        {"is_short": True, "text": {"tag": "lark_md", "content": f"**{k}**\n{v}"}}
        for k, v in pairs
    ]


def _photo_elements(image_keys: List[str], missing: List[str]) -> List[Dict[str, Any]]:
    """样品照。

    🔴 **飞书只认 image_key,不认 URL** —— 传不上去的那些不占位,
       但「缺哪几类」要照说(missing 由后端 missing_photo_kinds 算,前端不重算)。
    """
    out: List[Dict[str, Any]] = []
    for k in image_keys:
        if k:
            out.append({"tag": "img", "img_key": k, "alt": {"tag": "plain_text",
                                                            "content": "样品照"}})
    if missing:
        out.append({"tag": "div", "text": {
            "tag": "lark_md",
            "content": "⚠️ 还缺：" + "、".join(missing),
        }})
    return out


def review_card(unit, *, order_sns=None, image_keys=None, missing_kinds=None,
                review_url: str = "", round_token: Optional[str] = None,
                reconfirm_note: str = "") -> Dict[str, Any]:
    """待运营确认的卡片。

    `round_token`:本轮送审的轮次(service.review_round),原样放进「通过」按钮 —— 见模块文档。
    `reconfirm_note`:确认过又被质检改了尺寸重量、重新送审时(拍板 40)的「上次确认：…」,
    顶在最上面,运营一眼看得出改了什么。
    """
    elements: List[Dict[str, Any]] = []
    if reconfirm_note:
        elements.append({"tag": "div", "text": {
            "tag": "lark_md", "content": f"**重新确认** · {reconfirm_note}"}})
    elements.append({"tag": "div", "fields": _facts(unit, order_sns)})
    elements.append({"tag": "div", "text": {
        "tag": "lark_md", "content": "负责人任意一人确认即可，先处理的结果生效。"}})
    photos = _photo_elements(list(image_keys or []), list(missing_kinds or []))
    if photos:
        elements.append({"tag": "hr"})
        elements.extend(photos)

    elements.append({"tag": "hr"})
    actions: List[Dict[str, Any]] = [{
        "tag": "button",
        "text": {"tag": "plain_text", "content": "✅ 通过，录入领星"},
        "type": "primary",
        
        
        "value": {"act": ACT_REVIEW_APPROVE, "unit_id": unit.id, "round": round_token},
    }]
    if review_url:
        
        actions.append({
            "tag": "button",
            "text": {"tag": "plain_text", "content": "✕ 驳回（去网页填原因）"},
            "type": "default",
            "url": review_url,
        })
    elements.append({"tag": "action", "actions": actions})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text",
                      "content": f"新品质检资料待确认：{_d(unit.target_sku)}"},
        },
        "elements": elements,
    }


def reviewed_card(unit, *, order_sns=None, image_keys=None,
                  approved: bool = True, who: str = "", when: str = "",
                  reason: str = "", offline_by: str = "",
                  offline_note: str = "", lingxing_result=None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    offline = bool((offline_by or "").strip())
    elements: List[Dict[str, Any]] = [
        {"tag": "div", "fields": _facts(unit, order_sns)},
    ]
    photos = _photo_elements(list(image_keys or []), [])
    if photos:
        elements.append({"tag": "hr"})
        elements.extend(photos)

    if offline:
        
        tail = f"**⚠️ 运营在系统外确认** · {offline_by}"
        if who:
            tail += f"\n由质检 {who} 代录"
        if when:
            tail += f" · {when}"
        if (offline_note or "").strip():
            tail += f" · {offline_note.strip()}"
        tail += "\n没这回事的话，找他说一声"
    else:
        tail = f"**{'✅ 已通过' if approved else '✕ 已驳回'}**"
        if who:
            tail += f" · {who}"
        if when:
            tail += f" · {when}"
        if not approved and reason:
            tail += f"\n驳回原因：{reason}"
        tail += "\n本轮已处理，无需重复确认。"
    if approved:
        
        from .service import lingxing_state

        result = lingxing_result if lingxing_result is not None else getattr(unit, "lingxing_json", None)
        state = lingxing_state(result)
        sync_text = {
            "ok": "已同步",
            "pending": "同步中",
            "failed": "同步失败，请在网页查看详情并重试；照片与尺寸重量尚未同步",
            "skipped": "本次未同步，请在网页查看详情",
        }.get(state, "待同步")
        if state == "failed" and isinstance(result, dict) and result.get("msg"):
            sync_text += f"（{result['msg']}）"
        tail += f"\n领星同步：{sync_text}"
    else:
        tail += "\n领星同步：本轮驳回，未执行同步。"
    elements.append({"tag": "hr"})
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content": tail}})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            
            "template": ("orange" if offline
                         else ("green" if approved else "red")),
            "title": {"tag": "plain_text",
                      "content": f"新品质检资料：{_d(unit.target_sku)}"},
        },
        "elements": elements,
    }


def void_card(sku, *, stale: bool = False, who: str = "", when: str = "",
              note: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    if stale:
        text = ("**已失效**\n资料已更新，请以最新通知或"
                "「运营工作台 · 我的新品确认」页面为准。")
    else:
        text = "**↩ 已撤回**"
        if who:
            text += f" · 质检 {who}"
        if when:
            text += f" · {when}"
        text += "\n" + (note or "本次确认已作废，重新提交后另行通知。")
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "grey",
            "title": {"tag": "plain_text", "content": f"新品质检资料：{_d(sku)}"},
        },
        "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": text}}],
    }


def notice_card(title: str, lines: List[str], *, url: str = "",
                url_text: str = "去处理", template: str = "blue") -> Dict[str, Any]:
    """没有按钮的通知卡(催办、驳回回程等)。

    比富文本好在:标题有色条、字段分栏、链接是个按钮而不是一行小字。
    没有交互所以不依赖长连接 —— 长连接挂了这种卡照常能发。
    """
    elements: List[Dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}},
    ]
    if url:
        elements.append({"tag": "action", "actions": [{
            "tag": "button",
            "text": {"tag": "plain_text", "content": url_text},
            "type": "primary",
            "url": url,
        }]})
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": template,
                   "title": {"tag": "plain_text", "content": title}},
        "elements": elements,
    }
