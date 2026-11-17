
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, List, Optional


ACT_SETS_REVIEW = "artwork_sets_review"


FORM_NAME = "sets_review_form"
INPUT_REASON = "reason"


def _bj_now() -> str:
    """See the collaboration README for environment and data scope."""
    tz = _dt.timezone(_dt.timedelta(hours=8))
    return _dt.datetime.now(tz).strftime("%Y-%m-%d %H:%M")


def _n(v) -> str:
    """套数显示:2.0 → 2,2.5 → 2.5。整数不带小数点,运营看着别扭。"""
    if v is None:
        return "-"
    f = float(v)
    return str(int(f)) if f == int(f) else ("%.3f" % f).rstrip("0").rstrip(".")


def _facts(*, sku: str, product_name: str, designer: str,
           claimed_sets, required_sets, image_count: int,
           added_sets=None, accounting_sets=None,
           accounting_at: Optional[_dt.datetime] = None, workload_snapshot=None) -> List[Dict[str, Any]]:
    increment = accounting_sets if accounting_sets is not None else added_sets
    manager_owned = (workload_snapshot or {}).get("quantityOwner") == "artwork_manager"
    pairs = [
        ("SKU", sku or "-"),
        ("美工", designer or "-"),
        ("品名", product_name or "-"),
        ("本次上传", "%d 张" % (image_count or 0)),
        ("主管预估套数" if manager_owned else ("美工报的套数" if increment is None else "美工报的套数(累计)"),
         "**%s 套**" % _n(claimed_sets)),
    ]
    if not manager_owned:
        pairs.append(("运营要求套数", "%s 套" % _n(required_sets)))
    if increment is not None and not manager_owned:
        pairs.append(("本次新增", "%s 套" % _n(increment)))
    if manager_owned and increment == 0:
        pairs.append(("本次交付", "补充或修改图片，套数不重复增加"))
    if accounting_sets is not None:
        pairs.append(("业绩归属月份", accounting_at.strftime("%Y-%m")
                      if accounting_at is not None else "-"))
    if workload_snapshot:
        from listing.services.artwork_workload import DELIVERABLE_LABELS, performance_sets
        quantity = claimed_sets if manager_owned else (increment if increment is not None else claimed_sets)
        pairs.extend([
            ("作图类型", DELIVERABLE_LABELS[workload_snapshot["deliverableType"]]),
            ("作图套数 / 折算绩效" if manager_owned else "本次实际 / 折算绩效", "%s 套 × %s = %s 套" % (
                _n(quantity), _n(workload_snapshot["factor"]),
                _n(performance_sets(quantity, workload_snapshot)))),
        ])
    return [{"is_short": (k != "品名"),
             "text": {"tag": "lark_md", "content": "**%s**\n%s" % (k, v)}}
            for k, v in pairs]


def pending_card(*, review_id: int, sku: str, product_name: str, designer: str,
                 claimed_sets, required_sets, image_count: int = 0,
                 thumb_image_keys: Optional[List[str]] = None,
                 detail_url: str = "", added_sets=None, accounting_sets=None,
                 accounting_at: Optional[_dt.datetime] = None, workload_snapshot=None) -> Dict[str, Any]:
    """待确认卡。两个按钮共用一个输入框。"""
    manager_owned = (workload_snapshot or {}).get("quantityOwner") == "artwork_manager"
    has_gap = (required_sets is not None and claimed_sets is not None
               and float(required_sets) != float(claimed_sets))

    elements: List[Dict[str, Any]] = [
        {"tag": "div", "fields": _facts(
            sku=sku, product_name=product_name, designer=designer,
            claimed_sets=claimed_sets, required_sets=required_sets,
            image_count=image_count, added_sets=added_sets,
            accounting_sets=accounting_sets, accounting_at=accounting_at, workload_snapshot=workload_snapshot)},
    ]

    
    
    
    
    elements.append({
        "tag": "note",
        "elements": [{"tag": "lark_md",
                      "content": ("请美工主管核对图片是否满足作图需求，确认完成或退回修改；运营无需确认，套数仅由美工主管修改。" if manager_owned else
                                 "套数口径：实际套数与折算绩效分列；精铺普通 A+×1、高级 A+×1.5；铺货普通 A+×8、高级 A+×10。普通套图口径:出一套图即 1 套(变体也算 1 套);"
                                 "多一张尺寸图/数量图不另算;"
                                 "复杂或 AI 难识别、实际耗时 50min 以上的可算 2 套。"
                                 "有疑问找刘佩琴界定。")} ]})

    
    
    if has_gap and not manager_owned:
        elements.append({
            "tag": "div",
            "text": {"tag": "lark_md",
                     "content": "⚠️ **美工报的 %s 套与你要求的 %s 套对不上**，"
                                "请确认后再决定。"
                                % (_n(claimed_sets), _n(required_sets))}})

    for k in (thumb_image_keys or [])[:6]:
        if k:
            elements.append({"tag": "img", "img_key": k,
                             "alt": {"tag": "plain_text", "content": "preview"}})

    elements.append({"tag": "hr"})

    
    
    
    
    val_base = {"act": ACT_SETS_REVIEW, "review_id": int(review_id), "sku": sku,
                "claimed": float(claimed_sets) if claimed_sets is not None else None}
    approval_sets = accounting_sets if accounting_sets is not None else claimed_sets
    elements.append({
        "tag": "form",
        "name": FORM_NAME,
        "elements": [
            {
                "tag": "input",
                "name": INPUT_REASON,
                "placeholder": {"tag": "plain_text",
                                "content": "退回修改请写明图片问题" if manager_owned else "不同意请在这里写明理由(同意可不填)"},
                "max_length": 300,
                "label": {"tag": "plain_text", "content": "意见"},
                "label_position": "top",
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text",
                         "content": "确认图片完成" if manager_owned else "同意 %s 套" % _n(approval_sets)},
                "type": "primary",
                "action_type": "form_submit",
                "name": "approve",
                "value": dict(val_base, decision="approve"),
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "退回修改" if manager_owned else "不同意"},
                "type": "danger",
                "action_type": "form_submit",
                "name": "reject",
                "value": dict(val_base, decision="reject"),
            },
        ],
    })

    if detail_url:
        elements.append({
            "tag": "note",
            "elements": [{"tag": "lark_md",
                          "content": "[在工作台查看详情](%s)" % detail_url}]})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": ("图片待主管确认 - " if manager_owned else "请确认作图套数 - ") + (sku or "")},
            "template": "orange" if has_gap else "blue",
        },
        "elements": elements,
    }


def decided_card(*, sku: str, product_name: str, designer: str,
                 claimed_sets, required_sets, final_sets,
                 approved: bool, decided_by: str, reason: str = "",
                 image_count: int = 0, accounting_sets=None,
                 accounting_at: Optional[_dt.datetime] = None, workload_snapshot=None) -> Dict[str, Any]:
    """已处理卡 —— **没有按钮**,防止再点。"""
    manager_owned = (workload_snapshot or {}).get("quantityOwner") == "artwork_manager"
    elements: List[Dict[str, Any]] = [
        {"tag": "div", "fields": _facts(
            sku=sku, product_name=product_name, designer=designer,
            claimed_sets=claimed_sets, required_sets=required_sets,
            image_count=image_count, accounting_sets=accounting_sets,
            accounting_at=accounting_at, workload_snapshot=workload_snapshot)},
        {"tag": "hr"},
    ]
    if approved:
        line = ("✅ **%s** 已确认图片完成，主管套数 **%s 套**（%s）" if manager_owned else
                "✅ **%s** 已确认 **%s 套**（%s）") % (
            decided_by or "美工主管", _n(claimed_sets if manager_owned else final_sets), _bj_now())
    else:
        line = "❌ **%s** 不同意（%s）\n**理由**：%s" % (
            decided_by or "美工主管", _bj_now(), reason or "(未填写)")
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content": line}})
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": ("图片交付已处理 - " if manager_owned else "作图套数已处理 - ") + (sku or "")},
            "template": "green" if approved else "red",
        },
        "elements": elements,
    }


def notice_card(title: str, lines: List[str], template: str = "red", *,
                detail_url: str = "") -> Dict[str, Any]:
    """处理不了时不留审批按钮；可提供仍需登录及商品权限的查看入口。"""
    card = {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title},
                   "template": template},
        "elements": [{"tag": "div",
                      "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
    }
    if detail_url:
        card["elements"].append({"tag": "action", "actions": [{
            "tag": "button", "type": "default", "url": detail_url,
            "text": {"tag": "plain_text", "content": "查看产品图片（需登录）"},
        }]})
    return card


def supervisor_notification_card(*, sku: str, product_name: str, designer: str,
                                 sets, image_count: int, detail_url: str) -> Dict[str, Any]:
    """OPS has no artwork callback connection; all decisions use portal ACL."""
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "blue", "title": {"tag": "plain_text",
                   "content": "作图图片待主管确认 - " + sku}},
        "elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content":
                f"SKU：{sku}\n品名：{product_name}\n美工：{designer}\n"
                f"主管预估：{_n(sets)} 套\n本次上传：{image_count} 张"}},
            {"tag": "note", "elements": [{"tag": "plain_text", "content":
                "由美工主管核对图片并确认完成或退回修改。运营无需确认，套数仅由美工主管调整。"}]},
            {"tag": "action", "actions": [{"tag": "button", "type": "primary",
                "text": {"tag": "plain_text", "content": "查看图片并确认"}, "url": detail_url}]},
        ],
    }
