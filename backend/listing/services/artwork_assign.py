"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import uuid

import json
import time
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote

import requests
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from listing.constants import (
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    PRODUCTS_TABLE,
    sets_num,
    business_line_filter_sql,
)
from listing.services.feishu_listing import _get_tenant_access_token

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


ARTWORK_INVALID_DESIGNERS: Set[str] = {
    "不做", "先不做", "无", "未分配", "待分配",
}


def _normalize_sku(value: Any) -> str:
    """SKU 标准化 — trim + None safe(server.js normalizeSku)"""
    if value is None:
        return ""
    return str(value).strip()


def _is_assigned_designer(name: str) -> bool:
    """有效美工(不在排除集 + 长度合理)"""
    s = (name or "").strip()
    if not s or s in ARTWORK_INVALID_DESIGNERS:
        return False
    return 2 <= len(s) <= 30


def _fmt_dt(value: Any) -> Optional[str]:
    if not value:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _build_product_detail_url(base_url: str, sku: str) -> str:
    origin = (base_url or "").strip().rstrip("/")
    path = f"/listing-app/products.html?openDetail=1&sku={quote(sku, safe='')}"
    return f"{origin}{path}" if origin else path


def _lookup_designer_user_id(engine: Engine, designer: str) -> Optional[str]:
    name = (designer or "").strip()
    if not name:
        return None
    
    
    
    sql = """
        SELECT `用户 ID` AS user_id
        FROM user_ids
        WHERE TRIM(`姓名`) = :name
           OR TRIM(SUBSTRING_INDEX(`姓名`, '|', 1)) = :name
           OR `姓名` LIKE CONCAT(:name, '|%')
        ORDER BY
          CASE
            WHEN TRIM(`姓名`) = :name THEN 0
            WHEN TRIM(SUBSTRING_INDEX(`姓名`, '|', 1)) = :name THEN 1
            ELSE 2
          END,
          CASE
            WHEN `账号状态` IN ('正常', '在职') THEN 0
            WHEN `账号状态` IS NULL OR `账号状态` = '' THEN 1
            ELSE 2
          END
        LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"name": name}).mappings().first()
    user_id = (row or {}).get("user_id") if row else None
    return str(user_id).strip() if user_id else None


def _send_im_card(token: str, receive_id: str, card: Dict[str, Any], receive_id_type: str = "user_id") -> Optional[str]:
    try:
        res = requests.post(
            f"{FEISHU_API_BASE}/im/v1/messages",
            params={"receive_id_type": receive_id_type},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
            json={
                "receive_id": receive_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            },
            timeout=30,
        )
        body = res.json()
        if body.get("code") == 0:
            return (body.get("data") or {}).get("message_id")
        print(f"[artwork-assign-im] send card failed: {body}")
    except Exception as exc:  # noqa: BLE001
        print(f"[artwork-assign-im] send card exception: {exc}")
    return None


def _build_assign_card(
    *,
    designer: str,
    items: List[Dict[str, Any]],
    detail_base_url: str = "",
) -> Dict[str, Any]:
    assigned_count = len(items)
    first_sku = str(items[0].get("sku") or "") if items else ""
    title = f"作图任务已分配 - {first_sku}" if assigned_count == 1 else f"批量作图任务已分配 - {assigned_count} 个 SKU"
    required_sets = sum(sets_num(item.get("artworkRequiredSets") or item.get("artworkImageSets") or 1) for item in items)
    sku_lines = []
    for item in items[:10]:
        sku = str(item.get("sku") or "")
        product_name = str(item.get("productName") or "-")
        url = _build_product_detail_url(detail_base_url, sku)
        sku_lines.append(f"- [{sku}]({url}) · {product_name}")
    if assigned_count > 10:
        sku_lines.append(f"- 其余 {assigned_count - 10} 个 SKU 请在美工工作台查看")

    elements: List[Dict[str, Any]] = [
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**美工**\n{designer}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**分配数量**\n{assigned_count} 个 SKU"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**主管预估套数**\n{required_sets:g} 套"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**分配时间**\n{time.strftime('%Y-%m-%d %H:%M:%S')}"}},
            ],
        },
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "lark_md", "content": "**SKU 明细**\n" + "\n".join(sku_lines)}},
    ]
    if first_sku:
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "action",
            "actions": [{
                "tag": "button",
                "text": {"tag": "plain_text", "content": "打开详情"},
                "url": _build_product_detail_url(detail_base_url, first_sku),
                "type": "primary",
            }],
        })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": "blue",
        },
        "elements": elements,
    }


def _notify_assignment(
    engine: Engine,
    *,
    designer: str,
    items: List[Dict[str, Any]],
    token: str,
    detail_base_url: str = "",
) -> Dict[str, Any]:
    if not items:
        return {"notificationSent": False, "notificationWarning": "没有成功分配的 SKU,未发送通知"}
    user_id = _lookup_designer_user_id(engine, designer)
    if not user_id:
        return {"notificationSent": False, "notificationWarning": f"user_ids 中未找到美工「{designer}」的用户 ID"}
    card = _build_assign_card(designer=designer, items=items, detail_base_url=detail_base_url)
    message_id = _send_im_card(token, user_id, card, receive_id_type="user_id")
    if not message_id:
        return {"notificationSent": False, "notificationUserId": user_id, "notificationWarning": "飞书 IM 卡片发送失败"}
    return {
        "notificationSent": True,
        "notificationUserId": user_id,
        "notificationMessageId": message_id,
    }


class ArtworkAssignError(Exception):
    """See the collaboration README for environment and data scope."""
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _sync_group_designer(conn, *, sku: str, designer: str, operator: str,
                         assign_unassigned: bool = False) -> List[str]:
    """See the collaboration README for environment and data scope."""
    target = (designer or "").strip()
    if not target:
        return []
    groups = conn.execute(
        text(
            f"""
            SELECT g.id AS group_id, g.designer AS group_designer
            FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
            JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = gm.group_id
            WHERE gm.sku = :sku AND g.status = 'active'
            """
        ),
        {"sku": sku},
    ).mappings().all()

    moved: List[str] = []
    for grp in groups:
        gid = int(grp.get("group_id") or 0)
        if gid <= 0 or (grp.get("group_designer") or "").strip() == target:
            continue
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_ARTWORK_GROUPS_TABLE}
                SET designer = :designer, assigned_at = NOW(),
                    {"task_status = CASE WHEN task_status = 'unassigned' THEN 'assigned' ELSE task_status END," if assign_unassigned else ""}
                    updated_by = :operator, updated_at = NOW()
                WHERE id = :gid AND status = 'active'
                """
            ),
            {"designer": target, "operator": operator or None, "gid": gid},
        )

        members = [
            str(r[0]).strip()
            for r in conn.execute(
                text(f"SELECT sku FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} WHERE group_id = :gid"),
                {"gid": gid},
            ).all()
            if r and r[0]
        ]
        others = [s for s in members if s and s != sku]
        if not others:
            continue

        
        
        stale = [
            str(r["sku"])
            for r in conn.execute(
                text(
                    f"""
                    SELECT m.sku AS sku
                    FROM {LISTING_PRODUCT_MASTER_TABLE} m
                    LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
                    WHERE m.sku IN :skus
                      AND COALESCE(
                            NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), ''
                          ) <> :designer
                    """
                ).bindparams(bindparam("skus", expanding=True)),
                {"skus": others, "designer": target},
            ).mappings().all()
        ]
        if not stale:
            continue

        conn.execute(
            text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET designer = :designer, updated_at = NOW() "
                f"WHERE sku IN :skus"
            ).bindparams(bindparam("skus", expanding=True)),
            {"designer": target, "skus": stale},
        )
        conn.execute(
            text(
                f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET designer = :designer, updated_at = NOW() "
                f"WHERE sku IN :skus"
            ).bindparams(bindparam("skus", expanding=True)),
            {"designer": target, "skus": stale},
        )
        for member in stale:
            conn.execute(
                text(
                    f"""
                    INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                        sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                    )
                    VALUES (
                        :sku, 'ARTWORK_ASSIGN', CONCAT('artwork_assign:', :sku, ':', UUID()),
                        :actor, 'Artwork assigned',
                        JSON_OBJECT(
                          'designer', :designer,
                          'new_designer', :designer,
                          'operator', :operator,
                          'via_group', :gid,
                          'trigger_sku', :trigger_sku,
                          'source', 'artwork_group_follow'
                        ),
                        NOW()
                    )
                    """
                ),
                {
                    "sku": member,
                    "designer": target,
                    "operator": operator or None,
                    "actor": operator or target,
                    "gid": gid,
                    "trigger_sku": sku,
                },
            )
        moved.extend(stale)
    return moved


def assign_artwork_designer(
    engine: Engine,
    *,
    sku: str,
    designer: str,
    detail_base_url: str = "",
    notify: bool = True,
    operator_name: str = "",
    operator_uid: Optional[int] = None,
    batch_id: str = "",
    require_unassigned: bool = False,
    business_line: Optional[str] = None,
    expected_skus: Optional[List[str]] = None,
    sets: Optional[float] = None,
    member_sets: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    normalized_sku = _normalize_sku(sku)
    target_designer = (designer or "").strip()
    operator = (operator_name or "").strip()
    if not normalized_sku:
        raise ArtworkAssignError("sku is required", 400)
    if not _is_assigned_designer(target_designer):
        raise ArtworkAssignError("designer is required", 400)

    
    with engine.connect() as conn:
        row = conn.execute(
            text(
                f"""
                SELECT
                    m.sku,
                    COALESCE(m.product_name, p.product_name) AS product_name,
                    COALESCE(t.required_sets, m.artwork_required_sets, 1) AS artwork_required_sets,
                    COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', m.sku)) AS record_id,
                    COALESCE(t.developer, m.developer, p.product_developer) AS developer,
                    COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), '')) AS old_designer
                FROM {LISTING_PRODUCT_MASTER_TABLE} m
                -- ★ 必须带 lingxing_product_id 消歧:productList 同一个 SKU 可能有多行,
                --   只按 sku join 会取到 id 最小的**旧行**,美工就拿到别的品的品名/开发人。
                --   来由与实测数据见 listing.queries._product_sku_join 的注释。
                LEFT JOIN productList p
                  ON p.sku = m.sku COLLATE utf8mb4_0900_ai_ci
                 AND p.id = (SELECT MAX(p_dedup.id) FROM productList p_dedup
                              WHERE p_dedup.sku = m.sku COLLATE utf8mb4_0900_ai_ci)
                LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
                WHERE m.sku = :sku
                LIMIT 1
                """
            ),
            {"sku": normalized_sku},
        ).mappings().first()

    if not row:
        raise ArtworkAssignError(f"SKU {normalized_sku} not found in listing_product_master", 404)
    record_id = row.get("record_id")
    token: Optional[str] = None

    
    required_sets = sets_num(row.get("artwork_required_sets"))
    with engine.begin() as conn:
        if require_unassigned:
            from listing.services.artwork_dispatch import require_unassigned as check_unassigned
            check_unassigned(conn, sku=normalized_sku, business_line=business_line,
                             expected_skus=expected_skus)
        if sets is not None:
            from listing.services.artwork_manager_estimate import set_assignment_estimate
            estimate = set_assignment_estimate(
                conn, sku=normalized_sku, sets=sets, member_sets=member_sets,
                operator=operator, operator_uid=operator_uid,
            )
            required_sets = estimate["sets"]
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                SET designer = :designer,
                    artwork_status = {"CASE WHEN artwork_status IN ('revision_pending','done','completed','已完成','已发送') THEN artwork_status ELSE 'assigned' END" if require_unassigned else "'assigned'"},
                    artwork_required = 1,
                    artwork_required_sets = COALESCE(artwork_required_sets, :sets),
                    updated_at = NOW()
                WHERE sku = :sku
                """
            ),
            {"designer": target_designer, "sets": required_sets, "sku": normalized_sku},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_ARTWORK_TASKS_TABLE} (
                    sku, task_status, developer, designer, artwork_required, required_sets,
                    assigned_at, source_record_id, note, source_json, assign_batch_id
                )
                VALUES (
                    :sku, 'assigned', :developer, :designer, 1,
                    :sets, NOW(), :record_id,
                    'assigned from artwork manager',
                    JSON_OBJECT('source', 'artwork_assign', 'sku', :sku, 'record_id', :record_id),
                    :batch_id
                )
                ON DUPLICATE KEY UPDATE
                    task_status = {"CASE WHEN task_status IN ('revision_pending','done','completed','已完成','已发送') THEN task_status ELSE 'assigned' END" if require_unassigned else "'assigned'"},
                    assign_batch_id = VALUES(assign_batch_id),
                    assigned_at = CASE
                        WHEN COALESCE(designer, '') <> COALESCE(VALUES(designer), '') THEN NOW()
                        ELSE COALESCE(assigned_at, NOW())
                    END,
                    designer = VALUES(designer),
                    artwork_required = 1,
                    required_sets = COALESCE(required_sets, VALUES(required_sets)),
                    source_record_id = COALESCE(source_record_id, VALUES(source_record_id)),
                    note = VALUES(note),
                    updated_at = NOW()
                """
            ),
            {
                "batch_id": (batch_id or "").strip() or None,
                "designer": target_designer,
                "sets": required_sets,
                "sku": normalized_sku,
                "record_id": record_id,
                "developer": row.get("developer"),
            },
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                )
                VALUES (
                    :sku, 'ARTWORK_ASSIGN', CONCAT('artwork_assign:', :sku, ':', UUID()),
                    :actor, 'Artwork assigned',
                    JSON_OBJECT(
                      'designer', :designer,
                      'old_designer', :old_designer,
                      'new_designer', :designer,
                      'operator', :operator,
                      'operator_uid', :operator_uid,
                      'batch_id', :batch_id,
                      'record_id', :record_id,
                      'source', 'artwork_manager'
                    ),
                    NOW()
                )
                """
            ),
            {
                "sku": normalized_sku,
                "designer": target_designer,
                "old_designer": (row.get("old_designer") or "").strip() or None,
                "operator": operator or None,
                
                
                
                "operator_uid": int(operator_uid) if operator_uid else None,
                "batch_id": (batch_id or "").strip() or None,
                "actor": operator or target_designer,
                "record_id": record_id,
            },
        )
        
        
        group_moved = _sync_group_designer(
            conn, sku=normalized_sku, designer=target_designer, operator=operator,
            assign_unassigned=require_unassigned,
        )
        
        try:
            from product_lifecycle.services.change_log import record as _rec
            _rec(conn, sku=normalized_sku, domain="artwork", field="美工",
                 before=(row.get("old_designer") or "").strip() or None,
                 after=target_designer, actor_uid=operator_uid,
                 actor_name=operator, source="portal",
                 src_table="listing_artwork_tasks", src_id=normalized_sku)
            for _m in group_moved:
                _rec(conn, sku=_m, domain="artwork", field="美工",
                     before=None, after=target_designer, actor_uid=operator_uid,
                     actor_name=operator, source="portal",
                     reason=f"随同组 {normalized_sku} 一起改派",
                     src_table="listing_artwork_tasks", src_id=_m)
        except Exception as exc:                                # noqa: BLE001
            print(f"[artwork-assign] 变更流水记录失败(不影响改派): {exc}")

    
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except ImportError:
        pass

    notification: Dict[str, Any] = {}
    if notify:
        try:
            token = token or _get_tenant_access_token()
            notification = _notify_assignment(
                engine,
                designer=target_designer,
                items=[{
                    "sku": normalized_sku,
                    "productName": row.get("product_name") or "",
                    "artworkRequiredSets": required_sets,
                }],
                token=token,
                detail_base_url=detail_base_url,
            )
        except Exception as exc:  # noqa: BLE001
            notification = {"notificationSent": False, "notificationWarning": f"飞书 IM 通知失败: {exc}"}

    return {
        "ok": True,
        "sku": normalized_sku,
        "designer": target_designer,
        "productName": row.get("product_name") or "",
        "artworkRequiredSets": required_sets,
        "artworkImageSets": required_sets,
        "bitableUrl": None,
        
        "groupMembersMoved": group_moved,
        **notification,
    }


def assign_artwork_designers_batch(
    engine: Engine,
    *,
    skus: List[str],
    designer: str,
    detail_base_url: str = "",
    operator_name: str = "",
    operator_uid: Optional[int] = None,
    require_unassigned: bool = False,
    business_line: Optional[str] = None,
    expected_members: Optional[Dict[str, List[str]]] = None,
    estimates: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    seen: Set[str] = set()
    deduped: List[str] = []
    for raw in skus or []:
        s = _normalize_sku(raw)
        if s and s not in seen:
            seen.add(s)
            deduped.append(s)

    target_designer = (designer or "").strip()
    if not deduped:
        raise ArtworkAssignError("skus is required", 400)
    if len(deduped) > 100:
        raise ArtworkAssignError("一次最多批量分配 100 个 SKU", 422)
    if not _is_assigned_designer(target_designer):
        raise ArtworkAssignError("designer is required", 400)

    
    
    
    batch_id = uuid.uuid4().hex

    results: List[Dict[str, Any]] = []
    failed: List[Dict[str, str]] = []
    for sku in deduped:
        try:
            results.append(assign_artwork_designer(
                engine,
                sku=sku,
                designer=target_designer,
                detail_base_url=detail_base_url,
                notify=False,
                operator_name=operator_name,
                operator_uid=operator_uid,
                batch_id=batch_id,
                require_unassigned=require_unassigned,
                business_line=business_line,
                expected_skus=(expected_members or {}).get(sku),
                sets=(estimates or {}).get(sku, {}).get("sets"),
                member_sets=(estimates or {}).get(sku, {}).get("memberSets"),
            ))
        except ArtworkAssignError as exc:
            failed.append({"sku": sku, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            failed.append({"sku": sku, "error": f"{type(exc).__name__}: {exc}"})

    notification = {}
    if results:
        try:
            token = _get_tenant_access_token()
            notification = _notify_assignment(
                engine,
                designer=target_designer,
                items=results,
                token=token,
                detail_base_url=detail_base_url,
            )
        except Exception as exc:  # noqa: BLE001
            notification = {"notificationSent": False, "notificationWarning": f"飞书 IM 通知失败: {exc}"}

    return {
        "ok": len(failed) == 0,
        "designer": target_designer,
        "requested": len(deduped),
        "assigned": len(results),
        "failed": len(failed),
        "results": results,
        "failedItems": failed,
        "batchId": batch_id,
        **notification,
    }


def return_artwork_to_operations(
    engine: Engine,
    *,
    sku: str,
    operator_name: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    """把已分配作图任务打回运营确认。

    打回不是删除:保留任务和事件流,清空当前美工,让运营在产品列表看到
    returned 状态后重新选择「要作图/不作图/套数」。
    """
    normalized_sku = _normalize_sku(sku)
    operator = (operator_name or "").strip()
    reason_norm = (reason or "").strip()
    if not normalized_sku:
        raise ArtworkAssignError("sku is required", 400)

    with engine.connect() as conn:
        row = conn.execute(
            text(
                f"""
                SELECT
                    t.sku,
                    COALESCE(m.product_name, p.product_name) AS product_name,
                    COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), '')) AS designer,
                    COALESCE(t.developer, m.developer, p.product_developer) AS developer,
                    COALESCE(t.task_status, m.artwork_status) AS task_status,
                    COALESCE(t.required_sets, m.artwork_required_sets, 1) AS required_sets,
                    COALESCE(t.completed_sets, m.image_completed_sets, 0) AS completed_sets
                FROM {LISTING_ARTWORK_TASKS_TABLE} t
                LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
                -- ★ 同上:按 sku 会取到旧行。m 是 LEFT JOIN 可能为 NULL,
                --   IS NULL 分支正好回落成原来的纯 sku 匹配。
                LEFT JOIN productList p
                  ON p.sku = t.sku COLLATE utf8mb4_0900_ai_ci
                 AND p.id = (SELECT MAX(p_dedup.id) FROM productList p_dedup
                              WHERE p_dedup.sku = t.sku COLLATE utf8mb4_0900_ai_ci)
                WHERE t.sku = :sku
                LIMIT 1
                """
            ),
            {"sku": normalized_sku},
        ).mappings().first()

    if not row:
        raise ArtworkAssignError(f"SKU {normalized_sku} not found in listing_artwork_tasks", 404)

    previous_designer = (row.get("designer") or "").strip()
    with engine.begin() as conn:
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_ARTWORK_TASKS_TABLE}
                SET task_status = 'returned',
                    designer = NULL,
                    artwork_required = NULL,
                    assigned_at = NULL,
                    note = :note,
                    updated_at = NOW()
                WHERE sku = :sku
                """
            ),
            {
                "sku": normalized_sku,
                "note": reason_norm or "returned to operations",
            },
        )
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                SET designer = NULL,
                    artwork_status = 'returned',
                    artwork_required = NULL,
                    updated_at = NOW()
                WHERE sku = :sku
                """
            ),
            {"sku": normalized_sku},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                    sku, event_type, source_key, actor, event_title, event_detail, occurred_at
                )
                VALUES (
                    :sku, 'ARTWORK_RETURNED', CONCAT('artwork_return:', :sku, ':', UUID()),
                    :actor, '美工作图打回运营',
                    JSON_OBJECT(
                      'previous_designer', :previous_designer,
                      'operator', :operator,
                      'reason', :reason,
                      'required_sets', :required_sets,
                      'completed_sets', :completed_sets,
                      'source', 'artwork_assign_history'
                    ),
                    NOW()
                )
                """
            ),
            {
                "sku": normalized_sku,
                "actor": operator or previous_designer or None,
                "operator": operator or None,
                "reason": reason_norm or None,
                "previous_designer": previous_designer or None,
                "required_sets": sets_num(row.get("required_sets")),
                "completed_sets": float(row.get("completed_sets") or 0),
            },
        )

    try:
        from listing.services.artwork_dashboard import clear_artwork_caches
        clear_artwork_caches()
    except ImportError:
        pass

    return {
        "ok": True,
        "sku": normalized_sku,
        "status": "returned",
        "previousDesigner": previous_designer or None,
        "developer": row.get("developer") or "",
        "productName": row.get("product_name") or "",
        "reason": reason_norm,
    }


def fetch_artwork_assignment_history(
    engine: Engine,
    *,
    search: str = "",
    designer: str = "",
    page: int = 1,
    page_size: int = 20,
    business_line: str = "",
) -> Dict[str, Any]:
    """查询美工分配记录。

    当前负责人以 listing_artwork_tasks/listing_product_master 为准；最近分配时间和操作人
    从 listing_product_events 的 ARTWORK_ASSIGN 事件取。这个接口给主管用来复核并改分配。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(100, int(page_size or 20)))
    offset = (page - 1) * page_size
    params: Dict[str, Any] = {"limit": page_size, "offset": offset}
    
    
    designer_expr = "COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), NULLIF(TRIM(g.designer), ''), '')"
    invalid = ", ".join(f":invalid_{idx}" for idx, _ in enumerate(ARTWORK_INVALID_DESIGNERS))
    for idx, name in enumerate(ARTWORK_INVALID_DESIGNERS):
        params[f"invalid_{idx}"] = name

    where = [
        f"{designer_expr} <> ''",
        f"{designer_expr} NOT IN ({invalid})",
        business_line_filter_sql("t.sku", business_line),
    ]
    if search.strip():
        params["kw"] = f"%{search.strip()}%"
        where.append(
            "("
            "t.sku LIKE :kw OR m.product_name LIKE :kw OR p.product_name LIKE :kw OR "
            "m.supplier_name LIKE :kw OR p.supplier_name LIKE :kw OR "
            "t.developer LIKE :kw OR m.developer LIKE :kw OR p.product_developer LIKE :kw OR "
            f"{designer_expr} LIKE :kw"
            ")"
        )
    if designer.strip():
        params["designer"] = designer.strip()
        where.append(f"{designer_expr} = :designer")

    where_sql = " AND ".join(where)
    from_sql = f"""
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        -- ★ 带 lingxing_product_id 消歧,否则取到 productList 里 id 最小的旧行
        --   (来由见 listing.queries._product_sku_join)
        LEFT JOIN productList p
          ON p.sku = t.sku COLLATE utf8mb4_0900_ai_ci
         AND p.id = (SELECT MAX(p_dedup.id) FROM productList p_dedup
                      WHERE p_dedup.sku = t.sku COLLATE utf8mb4_0900_ai_ci)
        -- 一个 SKU 万一同属多个活跃组,取最新组(MAX group_id)为准,保证 g.* 取值确定
        -- (C3,2026-06-29;uk_lagm_group_sku + 排他成员通常已防住多组,这里再兜底确定性)
        LEFT JOIN (
            SELECT gm.sku AS sku, MAX(gm.group_id) AS group_id
            FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
            JOIN {LISTING_ARTWORK_GROUPS_TABLE} g0 ON g0.id = gm.group_id AND g0.status = 'active'
            GROUP BY gm.sku
        ) gpick ON gpick.sku = t.sku
        LEFT JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = gpick.group_id
        LEFT JOIN (
            SELECT sku, COUNT(*) AS assignment_count, MAX(id) AS last_event_id
            FROM {LISTING_PRODUCT_EVENTS_TABLE}
            WHERE event_type = 'ARTWORK_ASSIGN'
            GROUP BY sku
        ) evs ON evs.sku = t.sku
        LEFT JOIN {LISTING_PRODUCT_EVENTS_TABLE} ev ON ev.id = evs.last_event_id
        WHERE {where_sql}
    """
    count_sql = f"SELECT COUNT(*) AS total FROM (SELECT t.sku {from_sql} GROUP BY t.sku) x"
    list_sql = f"""
        SELECT
            t.sku,
            ANY_VALUE(COALESCE(NULLIF(m.product_name, ''), NULLIF(p.product_name, ''), '')) AS product_name,
            ANY_VALUE(COALESCE(NULLIF(t.developer, ''), NULLIF(m.developer, ''), NULLIF(p.product_developer, ''), '')) AS developer,
            ANY_VALUE(COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, ''), '')) AS supplier_name,
            ANY_VALUE({designer_expr}) AS designer,
            ANY_VALUE(COALESCE(NULLIF(g.task_status, ''), NULLIF(t.task_status, ''), NULLIF(m.artwork_status, ''), 'assigned')) AS task_status,
            MAX(COALESCE(t.required_sets, g.required_sets, m.artwork_required_sets, 1)) AS required_sets,
            MAX(COALESCE(t.completed_sets, m.image_completed_sets, 0)) AS completed_sets,
            MAX(COALESCE(t.assigned_at, g.assigned_at)) AS assigned_at,
            MAX(t.updated_at) AS task_updated_at,
            MAX(ev.occurred_at) AS last_event_at,
            ANY_VALUE(ev.actor) AS last_event_actor,
            ANY_VALUE(ev.event_title) AS last_event_title,
            ANY_VALUE(CAST(ev.event_detail AS CHAR)) AS last_event_detail,
            MAX(COALESCE(evs.assignment_count, 0)) AS assignment_count
        {from_sql}
        GROUP BY t.sku
        ORDER BY COALESCE(MAX(ev.occurred_at), MAX(t.assigned_at), MAX(g.assigned_at), MAX(t.updated_at)) DESC, t.sku
        LIMIT :limit OFFSET :offset
    """
    with engine.connect() as conn:
        total = int((conn.execute(text(count_sql), params).mappings().first() or {}).get("total") or 0)
        rows = conn.execute(text(list_sql), params).mappings().all()

    items: List[Dict[str, Any]] = []
    for row in rows:
        detail = row.get("last_event_detail")
        if isinstance(detail, str) and detail:
            try:
                detail_obj = json.loads(detail)
            except Exception:  # noqa: BLE001
                detail_obj = {}
        elif isinstance(detail, dict):
            detail_obj = detail
        else:
            detail_obj = {}
        items.append({
            "sku": row.get("sku") or "",
            "productName": row.get("product_name") or "",
            "developer": row.get("developer") or "",
            "supplierName": row.get("supplier_name") or "",
            "designer": row.get("designer") or "",
            "taskStatus": row.get("task_status") or "",
            "requiredSets": sets_num(row.get("required_sets")),
            "completedSets": float(row.get("completed_sets") or 0),
            "assignedAt": _fmt_dt(row.get("assigned_at")),
            "updatedAt": _fmt_dt(row.get("task_updated_at")),
            "lastEventAt": _fmt_dt(row.get("last_event_at")),
            "lastEventActor": row.get("last_event_actor") or "",
            "lastEventTitle": row.get("last_event_title") or "",
            "lastEventDetail": detail_obj,
            "assignmentCount": int(row.get("assignment_count") or 0),
        })

    return {
        "items": items,
        "total": total,
        "page": page,
        "pageSize": page_size,
        "businessLine": business_line,
        "totalPages": max(1, (total + page_size - 1) // page_size),
    }















_ARRIVAL_DONE_STATUS = ("done", "completed", "已完成", "已发送", "已发", "已上传")


def _arrival_status_label(*, is_done: bool, assigned: bool, task_status: str) -> str:
    """到货行的状态标签(给主管看的中文档位)。"""
    if is_done:
        return "已完成"
    st = (task_status or "").strip().lower()
    if not assigned:
        
        if st in ("unconfirmed", "pending", "待确认", "unconfirm"):
            return "待运营确认"
        return "待分配"
    return "待出图"


def fetch_artwork_arrivals(
    engine: Engine,
    *,
    search: str = "",
    designer: str = "",
    scope: str = "pending",
    limit: int = 800,
    business_line: str = "",
) -> Dict[str, Any]:
    """美工到货列表:FBA 已到货的作图产品 + 当前美工(含组级 designer)。

    scope='pending':只看到货但作图【未完成】(待运营确认 / 待分配 / 待出图)——主管要盯的;
    scope='all'    :所有到货产品(含已完成),可搜索参照。
    designer 解析与「分配记录」同口径(任务 → 主表 → 组);'未派' = designer 为空/占位。
    """
    scope = (scope or "pending").strip().lower()
    if scope not in ("pending", "all"):
        scope = "pending"
    limit = max(1, min(3000, int(limit or 800)))

    designer_expr = (
        "COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), ''), "
        "NULLIF(TRIM(g.designer), ''), '')"
    )
    done_set = "(" + ", ".join(f"'{s}'" for s in _ARRIVAL_DONE_STATUS) + ")"
    done_expr = (
        f"( COALESCE(g.task_status, '') IN {done_set} "
        f"  OR COALESCE(t.task_status, m.artwork_status, '') IN {done_set} "
        f"  OR COALESCE(t.image_uploaded_at, m.image_uploaded_at) IS NOT NULL "
        f"  OR COALESCE(t.completed_sets, m.image_completed_sets, 0) "
        f"     >= COALESCE(t.required_sets, g.required_sets, m.artwork_required_sets, 1) )"
    )
    invalid_ph = ", ".join(f":inv_{i}" for i in range(len(ARTWORK_INVALID_DESIGNERS)))
    assigned_expr = f"({designer_expr} <> '' AND {designer_expr} NOT IN ({invalid_ph}))"
    status_expr = "COALESCE(NULLIF(g.task_status, ''), NULLIF(t.task_status, ''), NULLIF(m.artwork_status, ''), '')"
    
    
    _unconfirmed_set = "('unconfirmed', 'unconfirm', 'pending', '待确认', '待运营确认', '待运营')"

    params: Dict[str, Any] = {"limit": limit}
    for i, name in enumerate(sorted(ARTWORK_INVALID_DESIGNERS)):
        params[f"inv_{i}"] = name

    
    from_sql = f"""
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        JOIN (
            SELECT sku, MAX(CAST(NULLIF(TRIM(afn_fulfillable_quantity), '') AS DECIMAL(18,2))) AS fba_qty
            FROM fba_v2
            GROUP BY sku
            HAVING fba_qty > 0
        ) fa ON fa.sku = t.sku COLLATE utf8mb4_0900_ai_ci
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        -- ★ 带 lingxing_product_id 消歧,否则取到 productList 里 id 最小的旧行
        --   (来由见 listing.queries._product_sku_join)
        LEFT JOIN {PRODUCTS_TABLE} p
          ON p.sku = t.sku COLLATE utf8mb4_0900_ai_ci
         AND p.id = (SELECT MAX(p_dedup.id) FROM {PRODUCTS_TABLE} p_dedup
                      WHERE p_dedup.sku = t.sku COLLATE utf8mb4_0900_ai_ci)
        LEFT JOIN (
            SELECT gm.sku AS sku, MAX(gm.group_id) AS group_id
            FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
            JOIN {LISTING_ARTWORK_GROUPS_TABLE} g0 ON g0.id = gm.group_id AND g0.status = 'active'
            GROUP BY gm.sku
        ) gpick ON gpick.sku = t.sku
        LEFT JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = gpick.group_id
    """
    base_where = [
        business_line_filter_sql("t.sku", business_line),
        "COALESCE(t.artwork_required, m.artwork_required, 1) = 1",
        f"({assigned_expr} OR {status_expr} NOT IN {_unconfirmed_set})",
    ]

    list_where = list(base_where)
    if scope == "pending":
        list_where.append(f"NOT ({done_expr})")
    if search.strip():
        params["kw"] = f"%{search.strip()}%"
        list_where.append(
            "(t.sku LIKE :kw OR m.product_name LIKE :kw OR p.product_name LIKE :kw "
            f"OR m.supplier_name LIKE :kw OR p.supplier_name LIKE :kw OR {designer_expr} LIKE :kw)"
        )
    if designer.strip():
        params["designer"] = designer.strip()
        list_where.append(f"{designer_expr} = :designer")
    list_where_sql = " AND ".join(list_where)

    list_sql = f"""
        SELECT
            t.sku AS sku,
            ANY_VALUE(COALESCE(NULLIF(m.product_name, ''), NULLIF(p.product_name, ''), '')) AS product_name,
            ANY_VALUE(COALESCE(NULLIF(t.developer, ''), NULLIF(m.developer, ''), NULLIF(p.product_developer, ''), '')) AS developer,
            ANY_VALUE(COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, ''), '')) AS supplier_name,
            ANY_VALUE({designer_expr}) AS designer,
            MAX(CASE WHEN {assigned_expr} THEN 1 ELSE 0 END) AS assigned_valid,
            ANY_VALUE(COALESCE(NULLIF(g.task_status, ''), NULLIF(t.task_status, ''), NULLIF(m.artwork_status, ''), '')) AS task_status,
            MAX(CASE WHEN {done_expr} THEN 1 ELSE 0 END) AS is_done,
            MAX(COALESCE(t.required_sets, g.required_sets, m.artwork_required_sets, 1)) AS required_sets,
            MAX(COALESCE(t.completed_sets, m.image_completed_sets, 0)) AS completed_sets,
            MAX(fa.fba_qty) AS fba_qty,
            ANY_VALUE(m.main_image_url) AS master_main_image,
            ANY_VALUE(p.pic_url) AS pl_pic_url,
            MAX(COALESCE(t.assigned_at, g.assigned_at)) AS assigned_at,
            MAX(COALESCE(t.updated_at, m.updated_at)) AS updated_at
        {from_sql}
        WHERE {list_where_sql}
        GROUP BY t.sku
        ORDER BY MAX(CASE WHEN {done_expr} THEN 1 ELSE 0 END) ASC,
                 MAX(COALESCE(t.assigned_at, g.assigned_at, t.updated_at)) DESC,
                 t.sku
        LIMIT :limit
    """

    
    count_sql = f"""
        SELECT
            COUNT(*) AS arrived_total,
            SUM(is_done) AS done_cnt,
            SUM(1 - is_done) AS pending_cnt,
            SUM(CASE WHEN is_done = 0 AND assigned_valid = 0 THEN 1 ELSE 0 END) AS pending_unassigned
        FROM (
            SELECT t.sku,
                   MAX(CASE WHEN {done_expr} THEN 1 ELSE 0 END) AS is_done,
                   MAX(CASE WHEN {assigned_expr} THEN 1 ELSE 0 END) AS assigned_valid
            {from_sql}
            WHERE {' AND '.join(base_where)}
            GROUP BY t.sku
        ) x
    """

    with engine.connect() as conn:
        rows = conn.execute(text(list_sql), params).mappings().all()
        cnt = conn.execute(text(count_sql), params).mappings().first() or {}

        
        
        skus = [str(r.get("sku") or "") for r in rows if r.get("sku")]
        img_map: Dict[str, str] = {}
        if skus:
            try:
                img_sql = text(
                    f"SELECT sku, image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                    "WHERE sku IN :sk AND image_type = 'main' "
                    "AND COALESCE(status, 'success') = 'success' "
                    "AND image_url IS NOT NULL AND CHAR_LENGTH(TRIM(image_url)) > 0 "
                    "ORDER BY is_primary DESC, sort_order ASC, updated_at DESC, id DESC"
                ).bindparams(bindparam("sk", expanding=True))
                for r in conn.execute(img_sql, {"sk": skus}).mappings():
                    s = str(r.get("sku") or "")
                    if s and s not in img_map:
                        img_map[s] = (r.get("image_url") or "").strip()
            except Exception as exc:  # noqa: BLE001  缩略图缺失不该拖垮列表
                print(f"[artwork] arrivals image fetch failed: {exc}")

    from listing.queries import _looks_image_bed  

    invalid = set(ARTWORK_INVALID_DESIGNERS)
    items: List[Dict[str, Any]] = []
    for r in rows:
        sku = str(r.get("sku") or "")
        raw_designer = (r.get("designer") or "").strip()
        assigned = bool(r.get("assigned_valid")) and raw_designer and raw_designer not in invalid
        designer_name = raw_designer if assigned else ""
        is_done = bool(r.get("is_done"))
        task_status = r.get("task_status") or ""

        image = img_map.get(sku) or ""
        if not image:
            for cand in (r.get("master_main_image"), r.get("pl_pic_url")):
                cand = (cand or "").strip()
                if cand and _looks_image_bed(cand):
                    image = cand
                    break

        items.append({
            "sku": sku,
            "productName": r.get("product_name") or "",
            "developer": r.get("developer") or "",
            "supplierName": r.get("supplier_name") or "",
            "designer": designer_name,
            "assigned": assigned,
            "taskStatus": task_status,
            "statusLabel": _arrival_status_label(is_done=is_done, assigned=assigned, task_status=task_status),
            "isDone": is_done,
            "requiredSets": sets_num(r.get("required_sets")),
            "completedSets": float(r.get("completed_sets") or 0),
            "fbaQty": float(r.get("fba_qty") or 0),
            "mainImage": image,
            "assignedAt": _fmt_dt(r.get("assigned_at")),
            "updatedAt": _fmt_dt(r.get("updated_at")),
        })

    
    items.sort(key=lambda it: (
        1 if it["isDone"] else 0,
        1 if it["assigned"] else 0,
    ))

    return {
        "items": items,
        "total": len(items),
        "scope": scope,
        "businessLine": business_line,
        "counts": {
            "arrivedTotal": int(cnt.get("arrived_total") or 0),
            "done": int(cnt.get("done_cnt") or 0),
            "pending": int(cnt.get("pending_cnt") or 0),
            "pendingUnassigned": int(cnt.get("pending_unassigned") or 0),
        },
    }


def _build_arrival_urge_card(
    *,
    designer: str,
    items: List[Dict[str, Any]],
    detail_base_url: str = "",
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    n = len(items)
    first_sku = str(items[0].get("sku") or "") if items else ""
    sku_lines = []
    for item in items[:15]:
        sku = str(item.get("sku") or "")
        product_name = str(item.get("productName") or "-")
        qty = item.get("fbaQty")
        qty_txt = f" · FBA可售 {int(qty)}" if qty else ""
        url = _build_product_detail_url(detail_base_url, sku)
        sku_lines.append(f"- [{sku}]({url}) · {product_name}{qty_txt}")
    if n > 15:
        sku_lines.append(f"- 其余 {n - 15} 个请在美工工作台查看")

    elements: List[Dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content":
            f"**{designer}**,你有 **{n}** 个产品**货已经到 FBA 仓、但图还没出** 📦\n"
            "货已到仓、listing 却没图会拖上架和出单,请**尽快作图**。"}},
        {"tag": "hr"},
        {"tag": "div", "text": {"tag": "lark_md", "content": "**待出图明细(已到货)**\n" + "\n".join(sku_lines)}},
    ]
    if first_sku:
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "action",
            "actions": [{
                "tag": "button",
                "text": {"tag": "plain_text", "content": "打开工作台"},
                "url": _build_product_detail_url(detail_base_url, first_sku),
                "type": "primary",
            }],
        })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f"⚠️ 货已到仓 · {n} 个待出图,请尽快作图"},
            "template": "red",
        },
        "elements": elements,
    }


def remind_arrival_pending_designers(
    engine: Engine,
    *,
    skus: Optional[List[str]] = None,
    designer: str = "",
    detail_base_url: str = "",
    business_line: str = "",
) -> Dict[str, Any]:
    """给「已到货 + 待出图(已派美工,图未出)」产品的美工发飞书催作图。

    范围 = fetch_artwork_arrivals(scope='pending') 里 assigned=True 的行(有美工、未完成);
    可用 skus 限定到指定 SKU(逐行 🔔),或 designer 限定到某美工。按美工分组,一人一张卡。
    """
    data = fetch_artwork_arrivals(engine, scope="pending", designer=designer, limit=2000,
                                  business_line=business_line)
    rows = [it for it in data.get("items", []) if it.get("assigned") and (it.get("designer") or "").strip()]

    if skus:
        want = {_normalize_sku(s) for s in skus if _normalize_sku(s)}
        rows = [it for it in rows if it.get("sku") in want]

    if not rows:
        return {
            "ok": True, "remindedDesigners": 0, "sent": 0, "skuCount": 0, "results": [],
            "businessLine": business_line,
            "message": "没有需要提醒的产品(到货 + 待出图 + 已派美工)",
        }

    by_designer: Dict[str, List[Dict[str, Any]]] = {}
    for it in rows:
        by_designer.setdefault(it["designer"].strip(), []).append(it)

    try:
        token = _get_tenant_access_token()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "remindedDesigners": 0, "sent": 0, "skuCount": len(rows),
                "businessLine": business_line,
                "results": [], "message": f"获取飞书 token 失败: {exc}"}

    results: List[Dict[str, Any]] = []
    sent = 0
    for d, ditems in by_designer.items():
        user_id = _lookup_designer_user_id(engine, d)
        if not user_id:
            results.append({"designer": d, "count": len(ditems), "sent": False,
                            "warning": f"user_ids 中未找到美工「{d}」的用户 ID"})
            continue
        card = _build_arrival_urge_card(designer=d, items=ditems, detail_base_url=detail_base_url)
        message_id = _send_im_card(token, user_id, card, receive_id_type="user_id")
        ok = bool(message_id)
        sent += 1 if ok else 0
        results.append({"designer": d, "count": len(ditems), "sent": ok,
                        "messageId": message_id, "warning": None if ok else "飞书 IM 卡片发送失败"})

    return {
        "ok": sent == len(by_designer),
        "businessLine": business_line,
        "remindedDesigners": len(by_designer),
        "sent": sent,
        "skuCount": len(rows),
        "results": results,
    }


























UNDO_WINDOW_SECONDS = 300


def undo_assign_batch(engine: Engine, *, batch_id: str, operator_name: str = "",
                      operator_uid: Optional[int] = None) -> Dict[str, Any]:
    """撤销一次批派。返回 {ok, batchId, reverted, skipped, items, notified}。

    只撤**还能撤**的:窗口内、未开工、属于本批。已开工的逐条列进 skipped 并
    说明原因 —— 静默少撤比撤错更难查。
    """
    bid = (batch_id or "").strip()
    if not bid:
        raise ArtworkAssignError("batch_id is required", 400)
    operator = (operator_name or "").strip()

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT t.sku,
                       TRIM(COALESCE(t.designer, '')) AS designer,
                       t.assigned_at,
                       t.image_uploaded_at,
                       COALESCE(t.completed_sets, 0) AS completed_sets,
                       TIMESTAMPDIFF(SECOND, t.assigned_at, NOW()) AS age_s
                FROM {LISTING_ARTWORK_TASKS_TABLE} t
                WHERE t.assign_batch_id = :bid
                """
            ),
            {"bid": bid},
        ).mappings().all()

    if not rows:
        raise ArtworkAssignError("批次 %s 没有可撤销的任务(可能已撤或不存在)" % bid, 404)

    with engine.connect() as conn:
        ev = conn.execute(
            text(
                f"""
                SELECT sku,
                       JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.old_designer'))
                           AS old_designer,
                       JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.operator'))
                           AS operator,
                       JSON_EXTRACT(event_detail, '$.operator_uid') AS operator_uid
                FROM {LISTING_PRODUCT_EVENTS_TABLE}
                WHERE event_type = 'ARTWORK_ASSIGN'
                  AND JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.batch_id')) = :bid
                """
            ),
            {"bid": bid},
        ).mappings().all()
    old_by_sku = {r["sku"]: (r["old_designer"] or "") for r in ev}
    batch_operator = next((r["operator"] for r in ev if r["operator"]), "")
    batch_uid = next((r["operator_uid"] for r in ev if r["operator_uid"] is not None), None)

    
    if batch_uid is not None and operator_uid is not None:
        if int(batch_uid) != int(operator_uid):
            raise ArtworkAssignError("只能撤销自己派出的批次", 403)
    elif batch_operator and operator and batch_operator != operator:
        raise ArtworkAssignError("只能撤销自己派出的批次", 403)

    reverted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for r in rows:
        age = int(r["age_s"] or 0)
        if age > UNDO_WINDOW_SECONDS:
            skipped.append({"sku": r["sku"],
                            "reason": "超过 %d 分钟撤销窗口"
                                      % (UNDO_WINDOW_SECONDS // 60)})
            continue
        if r["image_uploaded_at"] is not None or float(r["completed_sets"] or 0) > 0:
            skipped.append({"sku": r["sku"], "reason": "美工已开工(已传图/已计套)"})
            continue
        reverted.append({"sku": r["sku"], "designer": r["designer"],
                         "restoreTo": old_by_sku.get(r["sku"], "")})

    if reverted:
        with engine.begin() as conn:
            for it in reverted:
                restore = (it["restoreTo"] or "").strip()
                if restore:
                    conn.execute(
                        text(
                            f"""
                            UPDATE {LISTING_ARTWORK_TASKS_TABLE}
                            SET designer = :restore, task_status = 'assigned',
                                assign_batch_id = NULL, updated_at = NOW()
                            WHERE sku = :sku
                            """
                        ),
                        {"restore": restore, "sku": it["sku"]},
                    )
                    conn.execute(
                        text(
                            f"""
                            UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                            SET designer = :restore, artwork_status = 'assigned',
                                updated_at = NOW()
                            WHERE sku = :sku
                            """
                        ),
                        {"restore": restore, "sku": it["sku"]},
                    )
                else:
                    conn.execute(
                        text(
                            f"""
                            UPDATE {LISTING_ARTWORK_TASKS_TABLE}
                            SET designer = NULL, task_status = 'unassigned',
                                assigned_at = NULL, assign_batch_id = NULL,
                                updated_at = NOW()
                            WHERE sku = :sku
                            """
                        ),
                        {"sku": it["sku"]},
                    )
                    conn.execute(
                        text(
                            f"""
                            UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                            SET designer = NULL, artwork_status = 'unassigned',
                                updated_at = NOW()
                            WHERE sku = :sku
                            """
                        ),
                        {"sku": it["sku"]},
                    )
                conn.execute(
                    text(
                        f"""
                        INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} (
                            sku, event_type, source_key, actor, event_title,
                            event_detail, occurred_at
                        )
                        VALUES (
                            :sku, 'ARTWORK_ASSIGN_REVERT',
                            CONCAT('artwork_assign_revert:', :sku, ':', UUID()),
                            :actor, 'Artwork assignment reverted',
                            JSON_OBJECT(
                              'batch_id', :bid,
                              'from_designer', :from_designer,
                              'restored_to', :restore,
                              'operator', :operator,
                              'operator_uid', :operator_uid,
                              'source', 'undo_batch'
                            ),
                            NOW()
                        )
                        """
                    ),
                    {"sku": it["sku"], "bid": bid,
                     "from_designer": it["designer"] or None,
                     "restore": (it["restoreTo"] or "").strip() or None,
                     "operator": operator or None,
                     "operator_uid": int(operator_uid) if operator_uid else None,
                     "actor": operator or "撤销本批"},
                )

    
    notified = 0
    try:
        by_designer: Dict[str, List[str]] = {}
        for it in reverted:
            if it["designer"]:
                by_designer.setdefault(it["designer"], []).append(it["sku"])
        if by_designer:
            token = _get_tenant_access_token()
            for d, skus in by_designer.items():
                uid = _lookup_designer_user_id(engine, d)
                if not uid:
                    continue
                head = ("刚才派给你的 **%d 个 SKU** 已由 %s 撤回,**请不要再做**。"
                        % (len(skus), operator or "派单人"))
                body = "涉及:" + "、".join(skus[:20]) + ("…" if len(skus) > 20 else "")
                card = {
                    "config": {"wide_screen_mode": True},
                    "header": {"title": {"tag": "plain_text",
                                         "content": "作图任务已撤回"},
                               "template": "orange"},
                    "elements": [
                        {"tag": "div", "text": {"tag": "lark_md", "content": head}},
                        {"tag": "div", "text": {"tag": "lark_md", "content": body}},
                    ],
                }
                if _send_im_card(token, uid, card, receive_id_type="user_id"):
                    notified += 1
    except Exception as exc:                                   # noqa: BLE001
        print("[artwork-undo] 撤回通知失败(不影响撤销本身): %s" % exc)

    return {
        "ok": True,
        "batchId": bid,
        "reverted": len(reverted),
        "skipped": len(skipped),
        "items": reverted,
        "skippedItems": skipped,
        "notified": notified,
        "windowSeconds": UNDO_WINDOW_SECONDS,
    }
