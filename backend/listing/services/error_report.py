"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import config
from listing.services.artwork_assign import _lookup_designer_user_id, _send_im_card
from listing.services.feishu_listing import _get_tenant_access_token

ERROR_REPORTS_TABLE = "listing_error_reports"

_tables_ready = False


def ensure_table(engine: Engine) -> None:
    global _tables_ready
    if _tables_ready:
        return
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {ERROR_REPORTS_TABLE} (
              id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
              sku VARCHAR(128) NOT NULL DEFAULT '',
              seller_sku VARCHAR(128) NOT NULL DEFAULT '',
              shop_id INT NULL,
              shop_name VARCHAR(128) NOT NULL DEFAULT '',
              marketplace_id VARCHAR(32) NOT NULL DEFAULT '',
              product_type VARCHAR(128) NOT NULL DEFAULT '',
              stage VARCHAR(64) NOT NULL DEFAULT '',
              error_text TEXT NULL,
              issues_json LONGTEXT NULL,
              reporter VARCHAR(64) NOT NULL DEFAULT '',
              notified TINYINT(1) NOT NULL DEFAULT 0,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              KEY idx_created (created_at),
              KEY idx_sku (sku)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """))
    _tables_ready = True


def _receivers() -> List[str]:
    cfg = (config.get("listing") or {}).get("error_report") or {}
    names = cfg.get("receivers")
    if isinstance(names, list) and names:
        return [str(n).strip() for n in names if str(n or "").strip()]
    return ["演示人员035"]


def _enabled() -> bool:
    cfg = (config.get("listing") or {}).get("error_report") or {}
    return bool(cfg.get("enabled", True))


def _build_error_card(payload: Dict[str, Any]) -> Dict[str, Any]:
    sku = payload.get("sku") or payload.get("seller_sku") or "-"
    lines = [
        f"**SKU:**{sku}" + (f"(提交 SKU {payload['seller_sku']})" if payload.get("seller_sku") and payload.get("seller_sku") != sku else ""),
        f"**店铺:**{payload.get('shop_name') or payload.get('shop_id') or '-'} · **类目:**{payload.get('product_type') or '-'}",
        f"**环节:**{payload.get('stage') or '-'} · **上报人:**{payload.get('reporter') or '-'}",
        f"**错误:**{(payload.get('error_text') or '').strip()[:800] or '-'}",
    ]
    issues = payload.get("issues") or []
    if issues:
        shown = []
        for it in issues[:5]:
            code = str((it or {}).get("code") or "")
            msg = str((it or {}).get("message") or "")[:160]
            shown.append(f"· [{code}] {msg}" if code else f"· {msg}")
        more = f"\n…共 {len(issues)} 条" if len(issues) > 5 else ""
        lines.append("**问题明细:**\n" + "\n".join(shown) + more)
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red",
            "title": {"tag": "plain_text", "content": f"🚨 建listing报错 - {sku}"},
        },
        "elements": [
            {"tag": "markdown", "content": "\n".join(lines)},
            {"tag": "note", "elements": [{"tag": "plain_text",
                "content": "来自运营工作台「一键报告错误」— 运营被卡住了,请尽快看一下"}]},
        ],
    }


def submit_error_report(engine: Engine, payload: Dict[str, Any]) -> Dict[str, Any]:
    """落库 + 飞书通知。返回 {ok, reportId, notified, receivers}。"""
    try:
        ensure_table(engine)
    except Exception as exc:  # noqa: BLE001
        print(f"[error-report] ensure table failed: {exc}")

    report_id: Optional[int] = None
    try:
        with engine.begin() as conn:
            res = conn.execute(text(f"""
                INSERT INTO {ERROR_REPORTS_TABLE}
                  (sku, seller_sku, shop_id, shop_name, marketplace_id, product_type,
                   stage, error_text, issues_json, reporter)
                VALUES (:sku, :ssku, :sid, :sname, :mp, :pt, :stage, :err, :issues, :rep)
            """), {
                "sku": str(payload.get("sku") or "")[:128],
                "ssku": str(payload.get("seller_sku") or "")[:128],
                "sid": payload.get("shop_id"),
                "sname": str(payload.get("shop_name") or "")[:128],
                "mp": str(payload.get("marketplace_id") or "")[:32],
                "pt": str(payload.get("product_type") or "")[:128],
                "stage": str(payload.get("stage") or "")[:64],
                "err": str(payload.get("error_text") or "")[:4000],
                "issues": json.dumps(payload.get("issues") or [], ensure_ascii=False)[:60000],
                "rep": str(payload.get("reporter") or "")[:64],
            })
            report_id = int(res.lastrowid or 0) or None
    except Exception as exc:  # noqa: BLE001
        print(f"[error-report] insert failed: {exc}")

    notified: List[str] = []
    if _enabled():
        try:
            token = _get_tenant_access_token()
            card = _build_error_card(payload)
            for name in _receivers():
                uid = _lookup_designer_user_id(engine, name)
                if not uid:
                    print(f"[error-report] receiver '{name}' not found in user_ids, skipped")
                    continue
                if _send_im_card(token, uid, card):
                    notified.append(name)
        except Exception as exc:  # noqa: BLE001
            print(f"[error-report] feishu notify failed: {exc}")
        if notified and report_id:
            try:
                with engine.begin() as conn:
                    conn.execute(text(
                        f"UPDATE {ERROR_REPORTS_TABLE} SET notified = 1 WHERE id = :id"
                    ), {"id": report_id})
            except Exception:  # noqa: BLE001
                pass
    return {"ok": True, "reportId": report_id, "notified": notified, "receivers": _receivers()}
