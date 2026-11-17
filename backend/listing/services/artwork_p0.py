
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime as _dt
import threading
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.constants import business_line_filter_sql
from listing.services.product_identity import visible_sql

_ensure_lock = threading.Lock()
_ensured = False


PRIORITY_REASONS = ("已到货", "计划上架", "活动", "补图", "其它")



PRIORITY_ORDER_SQL = (
    "CASE"
    " WHEN t.due_at IS NOT NULL AND t.due_at < NOW() THEN 0"
    " WHEN t.priority = 'urgent' THEN 1"
    " WHEN t.due_at IS NOT NULL AND t.due_at < DATE_ADD(NOW(), INTERVAL 48 HOUR) THEN 2"
    " ELSE 3 END"
)


def ensure_p0_columns(engine: Engine) -> None:
    """幂等加列。列已存在则跳过;首次调用执行一次,失败不阻塞调用方主流程。"""
    global _ensured
    if _ensured:
        return
    with _ensure_lock:
        if _ensured:
            return
        wanted = {
            
            "due_at": "DATETIME NULL",
            "priority": "VARCHAR(16) NULL",
            "priority_reason": "VARCHAR(64) NULL",
            "priority_note": "VARCHAR(255) NULL",
            
            "removal_requested": "TINYINT(1) NOT NULL DEFAULT 0",
            "removal_reason": "VARCHAR(255) NULL",
            "removal_requested_by": "VARCHAR(64) NULL",
            "removal_requested_at": "DATETIME NULL",
            
            "cancelled_by": "VARCHAR(64) NULL",
            "cancelled_at": "DATETIME NULL",
            "cancel_reason": "VARCHAR(255) NULL",
            
            
            
            "assign_batch_id": "VARCHAR(40) NULL",
            
            
            
            "return_reason_code": "VARCHAR(24) NULL",
            
            "snap_operator_name": "VARCHAR(64) NULL",
            "snap_operator_uid": "BIGINT NULL",
            "snap_designer_name": "VARCHAR(64) NULL",
            "snap_designer_uid": "BIGINT NULL",
            "snap_team_name": "VARCHAR(128) NULL",
        }
        try:
            with engine.begin() as conn:
                have = {r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = DATABASE() "
                    "AND table_name = 'listing_artwork_tasks'"))}
                for col, ddl in wanted.items():
                    if col not in have:
                        conn.execute(text(
                            "ALTER TABLE listing_artwork_tasks "
                            f"ADD COLUMN `{col}` {ddl}"))
                        print(f"[artwork-p0] 加列 {col}")
            _ensured = True
        except Exception as exc:                               # noqa: BLE001
            print(f"[artwork-p0] ensure columns failed(功能降级不阻塞): {exc}")






def _root_sku_sql(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    return (f"(CASE WHEN {sku_expr} REGEXP '-[0-9]+$' "
            f"THEN REGEXP_REPLACE({sku_expr}, '-[0-9]+$', '') "
            f"ELSE {sku_expr} END)")


def _long_pending_conds(days: int, developer: str = "", business_line: str = ""):
    """See the collaboration README for environment and data scope."""
    d = max(1, min(int(days or 30), 365))
    conds = [
        visible_sql(),
        "t.sku IS NOT NULL AND CHAR_LENGTH(TRIM(t.sku)) > 0",
        "COALESCE(t.artwork_required, m.artwork_required, 1) = 1",
        "COALESCE(t.task_status, m.artwork_status, '') NOT IN "
        "('not_required','无需作图','returned','已打回')",
        "COALESCE(t.task_status, m.artwork_status, '') <> 'unconfirmed'",
        
        
        "COALESCE(t.task_status, m.artwork_status, '') NOT IN "
        "('done','completed','已完成')",
        "(t.designer IS NULL OR CHAR_LENGTH(TRIM(t.designer)) = 0 "
        "OR t.designer IN ('未分配','待分配'))",
        "COALESCE(t.image_uploaded_at, m.image_uploaded_at) IS NULL",
        "t.completed_at IS NULL",
        "t.cancelled_at IS NULL",
        "COALESCE(t.assigned_at, t.confirmed_at, t.created_at, m.created_at) "
        f"< DATE_SUB(NOW(), INTERVAL {d} DAY)",
    ]
    params: Dict[str, Any] = {}
    if (developer or "").strip():
        conds.append("TRIM(COALESCE(t.developer, m.developer)) = :dev")
        params["dev"] = developer.strip()
    if business_line:
        conds.append(business_line_filter_sql("t.sku", business_line))
    return d, conds, params


def fetch_long_pending(engine: Engine, *, days: int = 30,
                       developer: str = "", limit: int = 500,
                       business_line: str = "") -> Dict[str, Any]:
    """>days 天仍未分配、且没被明确取消的任务。平铺,一条不漏。

    ★ 故意**不带** 60 天 stale 排除、不走家族分组 —— 这个视图存在的意义
      就是把被各种口径藏起来的东西摊开。子体不因「父体已认领」隐藏,
      但带 parent_claimed_by 标注,运营看得到上下文再决定派单还是移出。
    """
    d, conds, params = _long_pending_conds(days, developer, business_line)
    params["lim"] = max(1, min(int(limit or 500), 2000))
    root = _root_sku_sql("t.sku")
    sql = text(f"""
        SELECT t.sku,
               COALESCE(t.developer, m.developer) AS developer,
               COALESCE(t.task_status, m.artwork_status, '') AS task_status,
               m.product_name,
               COALESCE(t.assigned_at, t.confirmed_at, t.created_at, m.created_at)
                   AS since,
               DATEDIFF(NOW(), COALESCE(t.assigned_at, t.confirmed_at,
                                        t.created_at, m.created_at)) AS waiting_days,
               t.removal_requested, t.removal_reason, t.removal_requested_by,
               (SELECT TRIM(t_parent.designer) FROM listing_artwork_tasks t_parent
                 WHERE t.sku REGEXP '-[0-9]+$' AND t_parent.sku = {root}
                   AND t_parent.designer IS NOT NULL
                   AND CHAR_LENGTH(TRIM(t_parent.designer)) > 0
                   AND t_parent.designer NOT IN ('未分配','待分配')
                 LIMIT 1) AS parent_claimed_by
        FROM listing_artwork_tasks t
        LEFT JOIN listing_product_master m ON m.sku = t.sku
        WHERE {' AND '.join(conds)}
        ORDER BY waiting_days DESC, t.sku
        LIMIT :lim
    """)
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).mappings()]
    return {"days": d, "total": len(rows), "items": rows}


def long_pending_count(engine: Engine, *, days: int = 30,
                       developer: str = "", business_line: str = "") -> int:
    """看板徽标计数 —— 复用 _long_pending_conds,与平铺视图天然同数。"""
    _, conds, params = _long_pending_conds(days, developer, business_line)
    sql = text(f"""
        SELECT COUNT(*)
        FROM listing_artwork_tasks t
        LEFT JOIN listing_product_master m ON m.sku = t.sku
        WHERE {' AND '.join(conds)}
    """)
    with engine.connect() as conn:
        return int(conn.execute(sql, params).scalar() or 0)





















def _returned_pending_conds(days: int = 0, developer: str = "", business_line: str = ""):
    """See the collaboration README for environment and data scope."""
    conds = [
        "t.sku IS NOT NULL AND CHAR_LENGTH(TRIM(t.sku)) > 0",
        "COALESCE(t.task_status, m.artwork_status, '') IN ('returned','已打回')",
    ]
    params: Dict[str, Any] = {}
    d = max(0, min(int(days or 0), 365))
    if d:
        conds.append(
            "DATEDIFF(NOW(), COALESCE(t.updated_at, t.created_at)) >= :rdays")
        params["rdays"] = d
    if developer:
        conds.append("COALESCE(t.developer, m.developer) = :rdev")
        params["rdev"] = developer
    if business_line:
        conds.append(business_line_filter_sql("t.sku", business_line))
    return d, conds, params


_reason_col_cache: Dict[str, bool] = {}


def _has_reason_code_column(engine: Engine) -> bool:
    """`return_reason_code` 这列在不在(结果缓存,每进程只查一次)。

    ★ 为什么要探测,而不是在这里调 ensure_p0_columns():**绝不能把 DDL 放进读路径**。
      仓库有过实锤事故 —— 读请求里跑建表把表锁住,连接池雪崩、全站卡死。
      加列由 queries.py 那条热路径上的 ensure_p0_columns 负责;本视图只需要
      在「列还没加上」的那段窗口里**照常工作**(原因码留空),不能 500。
    """
    key = str(id(engine))
    if key in _reason_col_cache:
        return _reason_col_cache[key]
    ok = False
    try:
        with engine.connect() as conn:
            ok = bool(conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = DATABASE() "
                "AND table_name = 'listing_artwork_tasks' "
                "AND column_name = 'return_reason_code'")).scalar())
    except Exception as exc:                                   # noqa: BLE001
        print(f"[artwork-p0] 探测 return_reason_code 失败(按无处理): {exc}")
    _reason_col_cache[key] = ok
    return ok


def fetch_returned_pending(engine: Engine, *, days: int = 0,
                           developer: str = "",
                           limit: int = 500, business_line: str = "") -> Dict[str, Any]:
    """被打回、运营还没处置的任务。平铺,按等待天数倒序。

    带出 `designer`(原美工)——「退回原美工」这个动作要用它。注意打回时
    designer 常被清空(存量 45 条里多数为空),这种只能靠事件里的原美工补,
    前端要能接受空值,别拿它当必有字段。
    """
    d, conds, params = _returned_pending_conds(days, developer, business_line)
    params["lim"] = max(1, min(int(limit or 500), 2000))
    reason_expr = ("COALESCE(t.return_reason_code, '')"
                   if _has_reason_code_column(engine) else "''")
    sql = text(f"""
        SELECT t.sku,
               COALESCE(t.developer, m.developer) AS developer,
               TRIM(COALESCE(t.designer, '')) AS designer,
               m.product_name,
               {reason_expr} AS return_reason_code,
               COALESCE(t.updated_at, t.created_at) AS returned_at,
               DATEDIFF(NOW(), COALESCE(t.updated_at, t.created_at))
                   AS waiting_days,
               COALESCE(t.required_sets, m.artwork_required_sets) AS required_sets
        FROM listing_artwork_tasks t
        LEFT JOIN listing_product_master m ON m.sku = t.sku
        WHERE {' AND '.join(conds)}
        ORDER BY waiting_days DESC, t.sku
        LIMIT :lim
    """)
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).mappings()]
    return {"days": d, "total": len(rows), "items": rows}


def returned_pending_count(engine: Engine, *, days: int = 0,
                           developer: str = "", business_line: str = "") -> int:
    """看板徽标计数 —— 与列表同一份条件,天然同数。"""
    _, conds, params = _returned_pending_conds(days, developer, business_line)
    sql = text(f"""
        SELECT COUNT(*)
        FROM listing_artwork_tasks t
        LEFT JOIN listing_product_master m ON m.sku = t.sku
        WHERE {' AND '.join(conds)}
    """)
    with engine.connect() as conn:
        return int(conn.execute(sql, params).scalar() or 0)






def request_removal(engine: Engine, *, sku: str, actor: str,
                    reason: str, owner_scope=None) -> Dict[str, Any]:
    """美工申请把任务移出队列。**不改任务状态** —— 只挂申请,等运营确认。

    ★ 理由必填:没有理由的申请,运营没法判断,只能来回问 —— 和套数驳回同一条道理。
    """
    if not (reason or "").strip():
        
        return {"ok": False, "error": "申请移出必须写明原因(资料不全/图片不可用/疑似重复/不适合等)"}
    ensure_p0_columns(engine)
    with engine.begin() as conn:
        from listing.services.artwork_deadline import lock_transfer_scope
        lock_transfer_scope(conn, sku, owner_scope, allow_designer=True)
        n = conn.execute(text("""
            UPDATE listing_artwork_tasks
            SET removal_requested = 1,
                removal_reason = :r,
                removal_requested_by = :a,
                removal_requested_at = NOW()
            WHERE sku = :s
        """), {"s": sku, "r": reason.strip()[:255], "a": (actor or "")[:64]}).rowcount
    if not n:
        return {"ok": False, "error": f"任务表里没有 {sku}"}
    return {"ok": True, "sku": sku}


def resolve_removal(engine: Engine, *, sku: str, actor: str, approve: bool,
                    reason: str = "", owner_scope=None) -> Dict[str, Any]:
    """运营处理移出申请。同意 → 真取消(带完整审计);驳回 → 清申请,任务留在队列。

    ★ 同意时的取消审计三件套(谁/何时/为什么)必落 —— 「任务可以取消,
      但不能无声消失」是这一批改造的第一原则。
    """
    ensure_p0_columns(engine)
    with engine.begin() as conn:
        from listing.services.artwork_deadline import lock_transfer_scope
        lock_transfer_scope(conn, sku, owner_scope)
        row = conn.execute(text(
            "SELECT removal_requested, removal_reason FROM listing_artwork_tasks "
            "WHERE sku = :s"), {"s": sku}).mappings().first()
        if not row:
            return {"ok": False, "error": f"任务表里没有 {sku}"}
        if approve:
            final_reason = (reason or "").strip() or (row["removal_reason"] or "")
            conn.execute(text("""
                UPDATE listing_artwork_tasks
                SET task_status = 'not_required',
                    artwork_required = 0,
                    removal_requested = 0,
                    cancelled_by = :a, cancelled_at = NOW(),
                    cancel_reason = :r
                WHERE sku = :s
            """), {"s": sku, "a": (actor or "")[:64],
                   "r": final_reason[:255] or "运营确认移出"})
            return {"ok": True, "sku": sku, "action": "cancelled"}
        conn.execute(text("""
            UPDATE listing_artwork_tasks
            SET removal_requested = 0, removal_reason = NULL,
                removal_requested_by = NULL, removal_requested_at = NULL
            WHERE sku = :s
        """), {"s": sku})
        return {"ok": True, "sku": sku, "action": "kept"}


def pending_removals(engine: Engine, *, developer: str = "", business_line: str = "") -> List[Dict[str, Any]]:
    ensure_p0_columns(engine)
    conds = ["t.removal_requested = 1", business_line_filter_sql("t.sku", business_line)]
    params: Dict[str, Any] = {}
    if (developer or "").strip():
        conds.append("TRIM(COALESCE(t.developer, m.developer)) = :dev")
        params["dev"] = developer.strip()
    sql = text(f"""
        SELECT t.sku, COALESCE(t.developer, m.developer) AS developer,
               t.designer, m.product_name,
               t.removal_reason, t.removal_requested_by, t.removal_requested_at
        FROM listing_artwork_tasks t
        LEFT JOIN listing_product_master m ON m.sku = t.sku
        WHERE {' AND '.join(conds)}
        ORDER BY t.removal_requested_at DESC
        LIMIT 500
    """)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).mappings()]






def check_assign_readiness(engine: Engine, sku: str) -> List[str]:
    """返回缺项清单(空列表 = 可派)。反馈必须具体到缺什么,不给百分比。"""
    with engine.connect() as conn:
        m = conn.execute(text("""
            SELECT m.product_name, m.main_image_url, m.developer,
                   COALESCE(t.required_sets, m.artwork_required_sets) AS req_sets,
                   f.purchase_url, f.supplier_url1, f.amazon_ref1, m.competitor_asin
            FROM listing_product_master m
            LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
            LEFT JOIN fs_data f ON f.sku = m.sku COLLATE utf8mb4_general_ci  -- fs_data 是 general_ci,master 是 0900_ai_ci,不转报 1267
            WHERE m.sku = :s
        """), {"s": sku}).mappings().first()
    if not m:
        return [f"{sku} 不在产品主档里"]
    missing: List[str] = []
    if not (m["product_name"] or "").strip():
        missing.append("缺产品名称")
    if not (m["main_image_url"] or "").strip():
        missing.append("缺可用产品图")
    if not (m["developer"] or "").strip():
        missing.append("缺运营负责人(开发人)")
    
    
    refs = [m["amazon_ref1"], m["competitor_asin"], m["purchase_url"], m["supplier_url1"]]
    if not any((x or "").strip() for x in refs):
        missing.append("竞品链接/参考SKU/供应商链接至少填一项(或在备注写明「无参考,按产品特性设计」)")
    return missing






def set_schedule(engine: Engine, *, sku: str, actor: str,
                 due_at: Optional[str] = None, priority: str = "",
                 priority_reason: str = "", priority_note: str = "", owner_scope=None,
                 authorize=None) -> Dict[str, Any]:
    """设/清 due_at 与优先级。紧急必须给原因(§5.4)。"""
    pr = (priority or "").strip().lower()
    if pr and pr not in ("normal", "urgent"):
        return {"ok": False, "error": "priority 只能是 normal / urgent"}
    if pr == "urgent" and (priority_reason or "").strip() not in PRIORITY_REASONS:
        return {"ok": False,
                "error": "紧急任务必须选原因:%s" % " / ".join(PRIORITY_REASONS)}
    due_val: Optional[_dt.datetime] = None
    if (due_at or "").strip():
        try:
            due_val = _dt.datetime.fromisoformat(due_at.strip().replace(" ", "T"))
        except ValueError:
            return {"ok": False, "error": "due_at 格式要 YYYY-MM-DD HH:MM(或省略时间)"}
    ensure_p0_columns(engine)
    with engine.begin() as conn:
        from listing.services.artwork_deadline import lock_transfer_scope
        lock_transfer_scope(conn, sku, owner_scope)
        if authorize is not None:
            authorize(conn, [sku])
        n = conn.execute(text("""
            UPDATE listing_artwork_tasks
            SET due_at = :d, priority = :p,
                priority_reason = :pr, priority_note = :pn
            WHERE sku = :s
        """), {"s": sku, "d": due_val, "p": pr or None,
               "pr": (priority_reason or "").strip() or None,
               "pn": (priority_note or "").strip()[:255] or None}).rowcount
    if not n:
        return {"ok": False, "error": f"任务表里没有 {sku}"}
    return {"ok": True, "sku": sku, "due_at": due_at, "priority": pr}






def snapshot_on_complete(engine: Engine, *, sku: str,
                         designer_name: str = "",
                         operator_name: str = "") -> None:
    """完成/传图时把「当时的人和团队」冻结进任务行。**只写空的,不覆盖已有**
    —— 快照的意义就是它不再变;重传图不该刷新历史归属。fail-soft。"""
    ensure_p0_columns(engine)
    try:
        with engine.begin() as conn:
            team = ""
            op = (operator_name or "").strip()
            if op:
                r = conn.execute(text(
                    "SELECT `部门` FROM user_ids WHERE TRIM(`姓名`) = :n "
                    "OR TRIM(SUBSTRING_INDEX(`姓名`, '|', 1)) = :n LIMIT 1"),
                    {"n": op}).scalar()
                team = (str(r).split(",")[0] if r else "")[:128]
            conn.execute(text("""
                UPDATE listing_artwork_tasks
                SET snap_designer_name = COALESCE(snap_designer_name, NULLIF(:dn, '')),
                    snap_operator_name = COALESCE(snap_operator_name, NULLIF(:op, '')),
                    snap_team_name     = COALESCE(snap_team_name, NULLIF(:tm, ''))
                WHERE sku = :s
            """), {"s": sku, "dn": (designer_name or "")[:64],
                   "op": op[:64], "tm": team})
    except Exception as exc:                                   # noqa: BLE001
        print(f"[artwork-p0] snapshot failed(不阻塞主流程): {exc}")
