"""作图需求提交人的图片上传告知卡；纯函数，不发送消息或触发审批。"""
from __future__ import annotations


def delivery_notice_card(*, skus: list[str], product_name: str, designer: str,
                         image_count: int, uploaded_at: str, detail_url: str) -> dict:
    """uploaded_at 由调用方传入本次成功上传的北京时间。"""
    sku_text = "、".join(skus[:8]) or "-"
    if len(skus) > 8:
        sku_text += f" …（共 {len(skus)} 款，完整列表请查看图片）"
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "作图图片已上传"},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "plain_text", "content":
                f"SKU：{sku_text}\n品名：{product_name}\n美工：{designer}\n"
                f"本次上传：{image_count} 张\n上传时间（北京时间）：{uploaded_at}"}},
            {"tag": "note", "elements": [{"tag": "plain_text", "content":
                "仅通知图片已上传，无需运营确认套数；图片审核和套数调整由美工主管处理。"}]},
            {"tag": "action", "actions": [{
                "tag": "button", "type": "primary",
                "text": {"tag": "plain_text", "content": "查看图片"},
                "url": detail_url,
            }]},
        ],
    }
