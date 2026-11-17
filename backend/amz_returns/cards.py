"""Single-message returns cards using Feishu's native ten-row table paging."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from .periods import SITE_NAMES, SITES

RETURNS_PAGE_SIZE = 10
MAX_CARD_BYTES = 28_000  
MAX_MESSAGE_BYTES = 30_000


def returns_card_content(card: Mapping[str, Any]) -> str:
    """Validate before sending; never silently truncate or split the analysis."""
    tables = [
        element
        for element in card.get("body", {}).get("elements", [])
        if element.get("tag") == "table"
    ]
    if len(tables) != 1 or tables[0].get("page_size") != RETURNS_PAGE_SIZE:
        raise ValueError("退货分析需使用一张表格、每页10条，请重新生成卡片。")
    content = json.dumps(card, ensure_ascii=False)
    if len(content.encode("utf-8")) > MAX_CARD_BYTES:
        raise ValueError(
            "本次分析内容超过飞书单条消息容量，尚未发送，也不会拆成多条或删减商品。"
            "需要精简文字或接入按页加载后再发送；每页10条本身不会减少消息总大小。"
        )
    return content


def validate_returns_message(payload: Mapping[str, Any]) -> None:
    """Count the actual UTF-8 request, including escaped card JSON and routing."""
    size = len(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )
    if size > MAX_MESSAGE_BYTES:
        raise ValueError(
            "退货分析超过飞书单条消息容量，尚未发送。"
            "请精简文字或接入按页加载，不会自动拆成多条消息。"
        )


def build_returns_analysis_card(
    *,
    title: str,
    summary: str,
    intro: str,
    category_text: str,
    priority: str,
    footer: str,
    products: Sequence[Mapping[str, Any]],
    amazon_domain: str,
) -> dict[str, Any]:
    """Retain every reviewed product and all text in one native paginated table."""
    if not products:
        raise ValueError("没有商品分析明细，不能生成退货明细卡片。")
    if amazon_domain not in {site[3] for site in SITES.values()}:
        raise ValueError(f"当前退货卡片只配置了{SITE_NAMES}站的商品链接。")
    asins = [p["asin"] for p in products]
    if len(set(asins)) != len(asins):
        raise ValueError("商品分析中有重复ASIN，请先合并再生成卡片。")
    count = len(products)
    page_count = math.ceil(count / RETURNS_PAGE_SIZE)
    paging = (
        f"共{count}个商品，每页10条，共{page_count}页。"
        "可在下方表格内翻页，全部内容都在这一条消息里。"
    )
    elements: list[dict[str, Any]] = [{"tag": "markdown", "content": intro}]
    if category_text:
        elements.append(
            {"tag": "markdown", "content": "**原因汇总**\n" + category_text}
        )
    if priority:
        elements.append({"tag": "markdown", "content": "**优先处理**\n" + priority})
    elements += [
        {"tag": "markdown", "content": paging},
        {
            "tag": "table",
            "page_size": RETURNS_PAGE_SIZE,
            "row_height": "auto",
            "row_max_height": "500px",
            "header_style": {"bold": True, "background_style": "grey", "lines": 2},
            "columns": [
                {
                    "name": "product",
                    "display_name": "商品 / ASIN",
                    "data_type": "lark_md",
                    "width": "200px",
                    "vertical_align": "top",
                },
                {
                    "name": "quantity",
                    "display_name": "本期退货件数",
                    "data_type": "number",
                    "width": "90px",
                    "vertical_align": "top",
                },
                {
                    "name": "problem",
                    "display_name": "从留言及原因选项发现的问题",
                    "data_type": "text",
                    "width": "330px",
                    "vertical_align": "top",
                },
                {
                    "name": "action",
                    "display_name": "建议处理方向",
                    "data_type": "text",
                    "width": "300px",
                    "vertical_align": "top",
                },
            ],
            "rows": [
                {
                    "product": (
                        f"{p['product_name']}\n"
                        f"[{p['asin']}](https://{amazon_domain}/dp/{p['asin']})"
                    ),
                    "quantity": p["quantity"],
                    "problem": p["problem"],
                    "action": p["action"],
                }
                for p in products
            ],
        },
        {"tag": "markdown", "content": footer},
    ]
    card = {
        "schema": "2.0",
        "config": {"width_mode": "fill", "summary": {"content": summary}},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "subtitle": {
                "tag": "plain_text",
                "content": f"每页10条 · 共{page_count}页",
            },
            "template": "blue",
        },
        "body": {"elements": elements},
    }
    returns_card_content(card)
    return card
