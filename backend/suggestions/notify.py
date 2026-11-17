"""新建议 → 雅典娜发卡到「数字化部」群。

**身份**:`feishu.service` 即 config 的 `feishu` 段 = 雅典娜(`external_demo_identity`),
和 `todo/daily_digest.py` 的每日推送同一个应用。不新开应用配置。

**执行模式**:HTTP 入口,挂 FastAPI `BackgroundTasks`(模板见
`purchase_warehouse/qc/router.py` 的 `_push_review_notice`)。所有数据在
`enqueue()` 时就打包成纯值传进来,后台任务**不碰数据库** —— 省掉一个 session,
也不用担心行在发卡途中被 admin 删掉。

🔴 **发卡失败绝不影响提交。** `feishu.service` 的发送函数从不抛异常,失败只回
   `{ok: False, error, code}`;不检查返回值 = 静默失败且日志里什么都没有。
   所以这里逐个检查并记日志,同时整体再包一层 try/except。

🔴 **按钮用 url 跳转,不用回调按钮。** 卡片回调走 `feishu/card_actions.py` 的
   WebSocket 长连接,而它只在 `PORTAL_PROCESS_ROLE == "scheduler"` 严格相等时
   才连 —— 提交发生在 web 进程,回调按钮点了没有任何进程会接。
"""
import logging
from typing import List, Optional, Sequence

from config import config
from feishu.service import send_card, upload_image

logger = logging.getLogger(__name__)


BODY_LIMIT = 800


def _chat_id() -> str:
    return str(
        ((config.get("suggestions") or {}).get("feishu") or {}).get("chat_id") or ""
    ).strip()


def _board_url() -> str:
    base = str((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    return f"{base}/#/suggestions/index" if base else ""


def _clean(text: str) -> str:
    """去掉控制字符。正文一律走 plain_text,不需要转义,见 build_card。"""
    return "".join(c for c in (text or "") if c >= " " or c in "\n\t").strip()


def build_card(
    *,
    category: Optional[str],
    content: str,
    created_at: str,
    image_keys: Sequence[str],
    board_url: str,
) -> dict:
    """card 1.0。

    ⚠️ 全仓零个 card 2.0;测试里的 `"schema": "2.0"` 是**飞书事件信封**的
       schema,不是卡片版本,极易看错。

    🔴 **所有用户输入都走 `plain_text`,不走 `lark_md`。** 正文和分类都是
       匿名提交的自由文本,而 lark_md 会把 `<at id=all></at>` 渲染成
       @全体成员 —— 那等于给了任何一个员工匿名 @ 整个数字化部群的能力。
       plain_text 同时也顺手消掉了 markdown 注入。
    """
    body = _clean(content)
    if len(body) > BODY_LIMIT:
        body = body[:BODY_LIMIT] + "…(全文见看板)"

    meta = f"分类:{_clean(category) or '未分类'}    ·    {created_at}"

    elements: List[dict] = [
        {"tag": "div", "text": {"tag": "plain_text", "content": meta}},
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "plain_text", "content": body}},
    ]
    for key in image_keys:
        elements.append(
            {"tag": "img", "img_key": key, "alt": {"tag": "plain_text", "content": ""}}
        )
    if board_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "去看板处理"},
                        "type": "primary",
                        "url": board_url,
                    }
                ],
            }
        )

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "匿名建议 · 新提交"},
        },
        "elements": elements,
    }


def push_new_suggestion(
    *,
    suggestion_id: int,
    category: Optional[str],
    content: str,
    created_at: str,
    images: Sequence[bytes] = (),
) -> None:
    """后台任务本体。**任何情况下都不抛** —— 调用方是 BackgroundTasks。"""
    try:
        chat_id = _chat_id()
        if not chat_id:
            logger.info("event=suggestions.card.skipped reason=unconfigured "
                        "suggestion_id=%s", suggestion_id)
            return

        image_keys: List[str] = []
        for buf in images:
            
            
            
            
            key = upload_image(buf, filename="a.jpg", mime="image/jpeg")
            if key:
                image_keys.append(key)
            else:
                
                logger.warning("event=suggestions.card.image_failed suggestion_id=%s",
                               suggestion_id)

        card = build_card(
            category=category,
            content=content,
            created_at=created_at,
            image_keys=image_keys,
            board_url=_board_url(),
        )
        res = send_card(chat_id, card, receive_id_type="chat_id")
        if res.get("ok"):
            logger.info("event=suggestions.card.sent suggestion_id=%s images=%d "
                        "message_id=%s", suggestion_id, len(image_keys),
                        res.get("message_id"))
        else:
            
            logger.warning("event=suggestions.card.failed suggestion_id=%s code=%s "
                           "error=%s", suggestion_id, res.get("code"), res.get("error"))
    except Exception as exc:  # noqa: BLE001 —— 后台任务里抛出去没人接
        logger.warning("event=suggestions.card.failed suggestion_id=%s error=%s",
                       suggestion_id, exc)
