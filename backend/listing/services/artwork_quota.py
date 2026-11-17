
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from listing.services.artwork_workload import factor_sql, group_factor_sql, performance_sets

import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

import requests
from sqlalchemy import and_, or_, text, bindparam
from sqlalchemy.engine import Engine

from listing.constants import (
    BIZ_LINE_LABELS,
    biz_line_of,
    business_line_filter_sql,
    is_puhuo_sku,
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
)
from listing.services import artwork_dashboard as artwork_stats
from listing.services import artwork_completion_dates as completion_dates
from listing.services.feishu_listing import _get_tenant_access_token

QUOTA_TABLE = "listing_artwork_monthly_quota"
SHEET_TOKEN = "demoexternalidentifier0003"
SHEET_ID = "vWNGRH"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {QUOTA_TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  month VARCHAR(7) NOT NULL,
  designer VARCHAR(64) NOT NULL,
  target_text VARCHAR(64) NULL,
  completed DECIMAL(12,3) NULL,
  optimized DECIMAL(12,3) NULL,
  dn_puhuo DECIMAL(12,3) NULL,
  dn_aplus DECIMAL(12,3) NULL,
  multi_platform DECIMAL(12,3) NULL,
  standard_text VARCHAR(64) NULL,
  remark VARCHAR(500) NULL,
  updated_by VARCHAR(64) NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_month_designer (month, designer)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False


def ensure_table(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s == "-":
        return None
    
    if re.search(r"[A-Za-z]", s):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _calc_total(row: Dict[str, Any]) -> float:
    """See the collaboration README for environment and data scope."""
    return round(
        (row.get("completed") or 0)
        + (row.get("non_ph") or 0)
        + (row.get("optimized") or 0) * 0.5
        + (row.get("dn_puhuo") or 0) * 3
        + (row.get("dn_aplus") or 0) * 6
        + (row.get("multi_platform") or 0),
        3,
    )


def _standard_num(standard_text: Any) -> Optional[float]:
    """'285(15套/天)' / '277（15套/天）' → 285"""
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(standard_text or ""))
    return float(m.group(1)) if m else None





SINGLE_LEDGER_SINCE = "2026-09"


def single_ledger_active(month: str) -> bool:
    """该月是否走单一口径。YYYY-MM 定长字符串,直接字典序比较。"""
    return bool(re.match(r"^\d{4}-\d{2}$", str(month or ""))) \
        and str(month) >= SINGLE_LEDGER_SINCE


def settle_sets(live: float, pending: float, rejected: float,
                adjust: float) -> float:
    """结算数 = 系统计算 − 待确认 − 驳回未整改 + 调整净额。

    没人认的套数不进结算;确认卡处理掉后 hold 自动消失、数字归位。
    """
    return round(float(live or 0) - float(pending or 0)
                 - float(rejected or 0) + float(adjust or 0), 3)


def _review_hold_rows(month: str, *, strict: bool = False) -> List[Dict[str, Any]]:
    """当月**仍挂着**的每一笔(pending / rejected),一笔一条。

    口径和原来一字不差,只是把「每笔挂多少」从求和里拆出来单独交出去:

      · 新流水(accounting_sets 非空):按 accounting_at 归工作月,
        每笔挂 accounting_sets;
      · 旧快照(accounting_sets 为空):按 created_at 归月、同 SKU 取最后一条,
        挂 claimed_sets 减去同月同 SKU 同美工此前最后一次已确认的累计基数(下限 0)。

    不跨月推测旧基数,不让新流水覆盖旧待确认,不改任何历史行。

    ★★ 汇总(review_holds_by_designer)和明细(review_hold_details)**都从这里取**。
      分两份算法迟早分叉 —— 那时候卡片上写「−24」、点开列出 23 条,
      美工只会更不信这个数,而这两个出口存在的全部意义就是让他能自己核对。
      ★ 所以每条带的是 `heldSets`(**这一笔实际挂了多少**),不是 claimed_sets ——
        新流水挂的是增量、旧快照挂的是减完基数的余额,直接报 claimed_sets 会对不上。
    ★ fail-soft:PG 不可用/表未迁移时返回 [],绝不拖垮绩效页。
    """
    rows_out: List[Dict[str, Any]] = []
    try:
        import database
        from listing.sets_review_models import ArtworkSetsReview as R
        y, m = int(month[:4]), int(month[5:7])
        start = datetime(y, m, 1)
        nxt = datetime(y + 1, 1, 1) if m == 12 else datetime(y, m + 1, 1)
        db = database.SessionLocal()
        try:
            date_scopes = completion_dates.review_scopes(db)
            accounting_at = completion_dates.review_expression(R, R.accounting_at, date_scopes)
            def take(r, value, source):
                d = (r.designer_name or "").strip()
                if not d or r.status not in ("pending", "rejected"):
                    return
                rows_out.append({
                    "reviewId": r.id,
                    "sku": r.sku,
                    "productName": r.product_name or "",
                    "designer": d,
                    "status": r.status,
                    
                    "heldSets": max(0.0, performance_sets(value, r.workload_snapshot)),
                    "actualSets": float(value or 0),
                    "artworkWorkload": r.workload_snapshot,
                    "claimedSets": float(r.claimed_sets or 0),
                    "requiredSets": (None if r.required_sets is None
                                     else float(r.required_sets)),
                    "imageCount": r.image_count,
                    "recipientName": r.recipient_name or "",
                    "decidedByName": r.decided_by_name or "",
                    "rejectReason": r.reject_reason or "",
                    "source": source,          
                    "createdAt": r.created_at.isoformat() if r.created_at else None,
                    "decidedAt": r.decided_at.isoformat() if r.decided_at else None,
                })

            increments = (db.query(R)
                            .filter(R.accounting_sets.isnot(None),
                                    accounting_at >= start, accounting_at < nxt,
                                    R.status.in_(("pending", "rejected"))).all())
            for r in increments:
                take(r, r.accounting_sets, "increment")

            legacy_query = db.query(R).filter(R.accounting_sets.is_(None))
            legacy_scope = and_(R.created_at >= start, R.created_at < nxt)
            if date_scopes:
                legacy_scope = or_(legacy_scope,
                    R.group_id.in_([scope["id"] for scope in date_scopes if scope["kind"] == "group"]),
                    R.sku.in_([scope["sku"] for scope in date_scopes if scope["kind"] == "task"]))
            legacy_rows = legacy_query.filter(legacy_scope).order_by(R.sku, R.id).all()
            by_sku: Dict[str, Any] = {}
            approved_baselines: Dict[Any, float] = {}
            for r in legacy_rows:
                original_month = r.created_at.strftime("%Y-%m") if r.created_at else month
                identity = (r.sku, r.designer_uid, (r.designer_name or "").strip(), original_month)
                baseline = approved_baselines.get(identity, 0.0)
                by_sku[(r.sku, original_month)] = (r, max(0.0, float(r.claimed_sets or 0) - baseline))
                if r.status == "approved":
                    approved_baselines[identity] = float(
                        r.final_sets if r.final_sets is not None else r.claimed_sets or 0)
            for r, value in by_sku.values():
                effective_date = completion_dates.review_date(r, r.created_at, date_scopes)
                if not date_scopes or (effective_date is not None and start <= effective_date < nxt):
                    take(r, value, "legacy")
        finally:
            db.close()
    except Exception as exc:                                   # noqa: BLE001
        if strict:
            raise RuntimeError("套数确认记录读取失败，请重试") from exc
        print(f"[quota] 确认挂账读取失败(忽略,不拦绩效页): {str(exc)[:120]}")
        return []
    return rows_out


def review_holds_by_designer(month: str, business_line: Optional[str] = None,
                            *, strict: bool = False) -> Dict[str, Dict[str, float]]:
    """当月「没人认的套数」按美工汇总。口径与取数见 _review_hold_rows。"""
    out: Dict[str, Dict[str, float]] = {}
    rows = _review_hold_rows(month, strict=True) if strict else _review_hold_rows(month)
    for r in rows:
        if business_line and biz_line_of(r.get("sku")) != business_line:
            continue
        slot = out.setdefault(r["designer"], {"pending": 0.0, "rejected": 0.0})
        slot[r["status"]] += r["heldSets"]
    return {d: {k: round(v, 3) for k, v in slot.items()} for d, slot in out.items()}


def review_hold_details(month: str, designer: str = "", *,
                        business_line: Optional[str] = None,
                        designer_names: Optional[List[str]] = None) -> Dict[str, Any]:
    """挂账明细 —— 绩效卡上「待确认 −24 / 驳回未整改 −1」点开就是它。

    ★ 为什么要有:原来只有两个合计数字,美工看到「−24」**无从知道是哪些套、
      压在谁手里**,月底只能一个个对表格;而驳回理由是服务层强制必填的,
      运营认真写了却没有任何地方能看到。
    ★ 和卡片上那个数字**同源**,逐条 heldSets 加起来正好等于它。
    """
    if business_line is not None:
        validate_business_line(business_line)
    source_rows = (_review_hold_rows(month, strict=True) if business_line == "jingpu"
                   else _review_hold_rows(month))
    rows = [r for r in source_rows
            if (not str(designer or "").strip() or r["designer"] == str(designer).strip())
            and (business_line is None or biz_line_of(r.get("sku")) == business_line)
            and (designer_names is None or r["designer"] in designer_names)]
    rows.sort(key=lambda r: (r["status"] != "rejected",   
                             r["createdAt"] or ""))
    return {
        "month": month,
        "businessLine": business_line,
        "designer": str(designer or "").strip(),
        "pending": round(sum(r["heldSets"] for r in rows
                             if r["status"] == "pending"), 3),
        "rejected": round(sum(r["heldSets"] for r in rows
                              if r["status"] == "rejected"), 3),
        "items": rows,
    }


def adjustments_by_designer(month: str, business_line: str = "puhuo", *,
                            strict: bool = False) -> Dict[str, float]:
    """当月绩效调整流水净额按美工(P0⑥,门户 PG)。fail-soft 返 {}。"""
    out: Dict[str, Decimal] = {}
    validate_business_line(business_line)
    try:
        import database
        from listing.perf_adjust_models import ArtworkPerfAdjustment as A
        db = database.SessionLocal()
        try:
            for r in db.query(A).filter(A.month == month,
                                        A.business_line == business_line).all():
                d = (r.designer_name or "").strip()
                if d:
                    out[d] = out.get(d, Decimal("0")) + Decimal(str(r.delta_sets or 0))
        finally:
            db.close()
    except Exception as exc:                                   # noqa: BLE001
        if strict:
            raise RuntimeError("绩效调整记录读取失败，请重试") from exc
        print(f"[quota] 调整流水读取失败(忽略): {str(exc)[:120]}")
    return {name: float(value) for name, value in out.items()}


def _shape_row(r: Dict[str, Any], *, non_ph: float = 0.0,
               single_ledger: bool = False,
               holds: Optional[Dict[str, float]] = None,
               adjust: float = 0.0) -> Dict[str, Any]:
    live_completed = r.get("_live_completed")
    row = {
        "month": r.get("month"),
        "designer": r.get("designer"),
        "targetText": r.get("target_text") or "",
        "completed": float(r["completed"]) if r.get("completed") is not None else None,
        "liveCompleted": float(live_completed) if live_completed is not None else None,
        "optimized": float(r["optimized"]) if r.get("optimized") is not None else None,
        "dnPuhuo": float(r["dn_puhuo"]) if r.get("dn_puhuo") is not None else None,
        "dnAplus": float(r["dn_aplus"]) if r.get("dn_aplus") is not None else None,
        "multiPlatform": float(r["multi_platform"]) if r.get("multi_platform") is not None else None,
        "standardText": r.get("standard_text") or "",
        "remark": r.get("remark") or "",
        "updatedBy": r.get("updated_by") or "",
        "updatedAt": r["updated_at"].isoformat() if r.get("updated_at") else None,
        "completedSource": r.get("_completed_source") or ("manual" if r.get("completed") is not None else ""),
        
        
        "nonPhCompleted": round(float(non_ph or 0), 3),
    }
    if single_ledger:
        
        h = holds or {}
        live = float(live_completed or 0)
        pending = float(h.get("pending") or 0)
        rejected = float(h.get("rejected") or 0)
        settle = settle_sets(live, pending, rejected, adjust)
        row["completed"] = settle
        row["completedSource"] = "ledger"
        row["settle"] = {
            "live": round(live, 3), "pending": round(pending, 3),
            "rejected": round(rejected, 3), "adjust": float(adjust),
        }
    calc_src = {
        "completed": row["completed"], "non_ph": row["nonPhCompleted"],
        "optimized": row["optimized"],
        "dn_puhuo": row["dnPuhuo"], "dn_aplus": row["dnAplus"],
        "multi_platform": row["multiPlatform"],
    }
    row["total"] = _calc_total(calc_src)
    std = _standard_num(row["standardText"])
    row["standardNum"] = std
    row["overStandard"] = round(row["total"] - std, 3) if std is not None else None
    return row


def _overlay_live_completed(
    rows: List[Dict[str, Any]],
    live_completed: Dict[str, float],
    month: str,
) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        row = dict(r)
        designer = str(row.get("designer") or "").strip()
        if designer:
            seen.add(designer)
        if designer in live_completed:
            row["_live_completed"] = live_completed[designer]
            row["_completed_source"] = "manual" if row.get("completed") is not None else "live"
        merged.append(row)

    for designer, completed in live_completed.items():
        if designer in seen:
            continue
        merged.append({
            "month": month,
            "designer": designer,
            "completed": None,
            "_live_completed": completed,
            "_completed_source": "live",
        })

    merged.sort(key=lambda r: str(r.get("designer") or ""))
    return merged


def group_only_completions_by_designer(
    conn: Any, month: str = "", ph_only: bool = True,
    *, start_dt: Any = None, next_dt: Any = None, designer: str = "",
    business_line: Optional[str] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """See the collaboration README for environment and data scope."""
    if start_dt is None or next_dt is None:
        start_dt, next_dt, _ = artwork_stats._artwork_completion_range(period="month", month=month)
    member_credited_expr = completion_dates.task_sql(
        "COALESCE(t2.image_uploaded_at, m2.image_uploaded_at, t2.completed_at)", alias="t2")
    group_completed_at = completion_dates.group_sql()
    ph_cond = ""
    if business_line is not None:
        validate_business_line(business_line)
    if business_line == "jingpu":
        
        ph_cond = (
            f" AND EXISTS (SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gmn "
            f"WHERE gmn.group_id = g.id AND TRIM(gmn.sku) <> '')"
            f" AND NOT EXISTS (SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gmp "
            f"WHERE gmp.group_id = g.id AND {business_line_filter_sql('gmp.sku', 'puhuo')})"
        )
    elif ph_only or business_line == "puhuo":
        ph_cond = (
            f" AND EXISTS (SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gmp "
            f"WHERE gmp.group_id = g.id AND {business_line_filter_sql('gmp.sku', 'puhuo')})"
        )
    designer_cond = ""
    grp_params: Dict[str, Any] = {"start": start_dt, "next": next_dt}
    if str(designer or "").strip():
        designer_cond = " AND TRIM(g.designer) = :designer"
        grp_params["designer"] = str(designer).strip()
    grp_sql = text(f"""
        SELECT g.id AS gid, TRIM(g.designer) AS designer,
               COALESCE(g.completed_sets, 0) * {group_factor_sql()} AS completed, {group_completed_at} AS completed_at, g.group_type
        FROM {LISTING_ARTWORK_GROUPS_TABLE} g
        WHERE g.status = 'active' AND g.task_status = 'done'
          AND COALESCE(g.completed_sets, 0) > 0
          AND TRIM(COALESCE(g.designer, '')) <> ''
          AND g.designer NOT IN {artwork_stats.EXCLUDED_DESIGNER_SQL}
          AND {group_completed_at} >= :start AND {group_completed_at} < :next
          AND NOT EXISTS (
              SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
              JOIN {artwork_stats.LISTING_ARTWORK_TASKS_TABLE} t2 ON t2.sku = gm.sku
              LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m2 ON m2.sku = t2.sku
              WHERE gm.group_id = g.id
                AND TRIM(COALESCE(t2.designer, '')) <> ''
                AND t2.designer NOT IN {artwork_stats.EXCLUDED_DESIGNER_SQL}
                AND {member_credited_expr} >= :start AND {member_credited_expr} < :next
          )
          {ph_cond}{designer_cond}
        GROUP BY g.id, TRIM(g.designer), g.completed_at, g.group_type, g.completed_sets
    """)
    grows = conn.execute(grp_sql, grp_params).mappings().all()
    if not grows:
        return {}
    gids = [r["gid"] for r in grows]
    mem_sql = text(f"""
        SELECT gm.group_id AS gid, gm.sku AS sku,
               COALESCE(m.product_name, '') AS product_name,
               m.main_image_url AS main_image,
               TRIM(COALESCE(m.developer, pl.product_developer, '')) AS developer
        FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm
        LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = gm.sku
        LEFT JOIN {artwork_stats.PRODUCTS_TABLE} pl ON {artwork_stats._product_sku_join('pl.sku', 'gm.sku')}
        WHERE gm.group_id IN :gids
    """).bindparams(bindparam("gids", expanding=True))
    mem_by_group: Dict[Any, List[Dict[str, Any]]] = {}
    for r in conn.execute(mem_sql, {"gids": gids}).mappings():
        mem_by_group.setdefault(r["gid"], []).append(dict(r))

    out: Dict[str, List[Dict[str, Any]]] = {}
    for g in grows:
        members = mem_by_group.get(g["gid"], [])
        ph_members = [m for m in members if is_puhuo_sku(m.get("sku"))]
        pick = ph_members or members
        rep = pick[0] if pick else {}
        dev = next((m.get("developer") for m in pick if m.get("developer")), rep.get("developer") or "")
        ca = g["completed_at"]
        card = {
            "sku": rep.get("sku") or f"group:{g['gid']}",
            "productName": rep.get("product_name") or "",
            "completedSets": float(g["completed"] or 0),
            "completedAt": ca.isoformat() if hasattr(ca, "isoformat") else (str(ca) if ca else ""),
            "developer": dev,
            "memberSkus": [m.get("sku") for m in members],
            "isComboGroup": str(g["group_type"] or "").lower() == "combo",
            "groupId": g["gid"],
            "mainImage": next((m.get("main_image") for m in pick if m.get("main_image")), None),
            "groupLabel": "组合产品" if str(g["group_type"] or "").lower() == "combo" else "关联组",
        }
        out.setdefault(str(g["designer"]).strip(), []).append(card)
    return out


def _live_completed_by_designer(conn: Any, month: str) -> Dict[str, float]:
    """本月「系统计算」每美工完成套数。两个来源相加:

    1) 单 SKU / 分开传图:listing_artwork_tasks 按 t.designer 汇总(组合子件归 0)。
    2) 合并传图关联组:完成只写在 listing_artwork_groups(组行 designer + completed_sets),
       成员 SKU 的 tasks 行 designer 为空 → 来源 1 的 `designer<>''` 把它们过滤掉了,整组漏算。
       这里按组行 completed_sets 补上,但仅当「该组没有任何成员已在来源 1 按有效 designer
       计入本月」时才加(NOT EXISTS),避免与分开传图(成员各自带 designer)重复计数。
       注:罕见的混合组(部分成员已带 designer 完成、部分没有)会整组跳过 → 偏保守少算,不会虚高。
    """
    start_dt, next_dt, _ = artwork_stats._artwork_completion_range(
        period="month",
        month=month,
    )
    completed_at_expr = completion_dates.task_sql()
    
    
    sql = text(f"""
        SELECT TRIM(t.designer) AS designer,
               SUM({artwork_stats._artwork_set_contribution_sql()}) AS completed
        FROM {artwork_stats.LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE TRIM(COALESCE(t.designer, '')) <> ''
          AND t.designer NOT IN {artwork_stats.EXCLUDED_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND {business_line_filter_sql('t.sku', 'puhuo')}
          AND {completed_at_expr} >= :start
          AND {completed_at_expr} < :next
        GROUP BY TRIM(t.designer)
    """)
    result: Dict[str, float] = {}
    for r in conn.execute(sql, {"start": start_dt, "next": next_dt}).mappings().all():
        designer = str(r.get("designer") or "").strip()
        if designer:
            result[designer] = result.get(designer, 0.0) + round(float(r.get("completed") or 0), 3)

    
    
    for designer, cards in group_only_completions_by_designer(conn, month, ph_only=True).items():
        if designer:
            result[designer] = result.get(designer, 0.0) + sum(
                float(c.get("completedSets") or 0) for c in cards
            )

    
    from listing.services.artwork_revision_credits import credits_sum_by_designer
    for designer, val in credits_sum_by_designer(
        conn, start_dt=start_dt, next_dt=next_dt, ph_only=True,
    ).items():
        result[designer] = result.get(designer, 0.0) + val

    from listing.services.artwork_contributions import contribution_cards
    for designer, cards in contribution_cards(
        start_dt=start_dt, next_dt=next_dt, business_line="puhuo", strict=True,
    ).items():
        result[designer] = result.get(designer, 0.0) + sum(
            float(card["completedSets"]) for card in cards
        )

    return {d: round(v, 3) for d, v in result.items() if d}


def _non_ph_completed_by_designer(conn: Any, month: str) -> Dict[str, float]:
    """本月精铺传图套数；与铺货筛选互补，精确纠正的 SKU 不在两线重复计数。

    保留旧函数名。此数计入共计完成，但不参与铺货结算。
    """
    start_dt, next_dt, _ = artwork_stats._artwork_completion_range(
        period="month", month=month)
    completed_at_expr = completion_dates.task_sql()
    sql = text(f"""
        SELECT TRIM(t.designer) AS designer,
               SUM({artwork_stats._artwork_set_contribution_sql()}) AS completed
        FROM {artwork_stats.LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE TRIM(COALESCE(t.designer, '')) <> ''
          AND t.designer NOT IN {artwork_stats.EXCLUDED_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND {business_line_filter_sql('t.sku', 'jingpu')}
          AND {completed_at_expr} >= :start
          AND {completed_at_expr} < :next
        GROUP BY TRIM(t.designer)
    """)
    out: Dict[str, float] = {}
    for r in conn.execute(sql, {"start": start_dt, "next": next_dt}).mappings().all():
        d = str(r.get("designer") or "").strip()
        if d:
            out[d] = round(float(r.get("completed") or 0), 3)
    from listing.services.artwork_contributions import contribution_cards
    for designer, cards in contribution_cards(
        start_dt=start_dt, next_dt=next_dt, business_line="jingpu", strict=True,
    ).items():
        out[designer] = round(out.get(designer, 0.0) + sum(
            float(card["completedSets"]) for card in cards
        ), 3)
    return out


def validate_business_line(business_line: str) -> str:
    if business_line not in BIZ_LINE_LABELS:
        raise ValueError(f"businessLine 需为 {' / '.join(BIZ_LINE_LABELS)}")
    return business_line


def jingpu_output_by_designer(conn: Any, month: str,
                              designer_names: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """精铺已记录产出，只读。复用贡献/关联组去重，不推算未知历史套数。"""
    names = list(dict.fromkeys(n.strip() for n in designer_names if n.strip()))
    out: Dict[str, List[Dict[str, Any]]] = {n: [] for n in names}
    if not names:
        return out
    start, nxt, _ = artwork_stats._artwork_completion_range(period="month", month=month)
    credited_at = completion_dates.task_sql()
    sql = text(f"""
        SELECT t.sku, TRIM(t.designer) AS designer, m.product_name,
               {credited_at} AS completed_at,
               CASE WHEN t.completed_sets IS NULL THEN NULL
                    ELSE {artwork_stats._artwork_set_contribution_sql()} END AS sets
        FROM {artwork_stats.LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE TRIM(t.designer) IN :names AND TRIM(t.sku) <> ''
          AND {business_line_filter_sql('t.sku', 'jingpu')}
          AND {credited_at} >= :start AND {credited_at} < :next
        ORDER BY {credited_at}, t.sku
    """).bindparams(bindparam("names", expanding=True))

    def append(row, source):
        name = str(row.get("designer") or "").strip()
        if name not in out:
            return
        stamp = row.get("completed_at")
        sets = row.get("sets")
        out[name].append({
            "sku": row.get("sku") or "", "productName": row.get("product_name") or "",
            "completedAt": stamp.isoformat() if hasattr(stamp, "isoformat") else str(stamp or ""),
            "sets": None if sets is None else round(float(sets), 3),
            "source": source, "verificationStatus": "pending_verification",
            **({"requestId": row["requestId"], "memberSkus": row.get("memberSkus") or [],
                "businessLine": "jingpu"} if source == "additional_artwork" else {}),
        })

    params = {"names": names, "start": start, "next": nxt}
    for row in conn.execute(sql, params).mappings().all():
        append(row, "task")
    for name, cards in group_only_completions_by_designer(
        conn, month, business_line="jingpu",
    ).items():
        for card in cards:
            append({"designer": name, "sku": card["sku"],
                    "product_name": card["productName"], "sets": card["completedSets"],
                    "completed_at": card["completedAt"]}, "group")
    
    from listing.services.artwork_revision_credits import TABLE as credits_table
    credit_sql = text(f"""
        SELECT c.sku, TRIM(c.designer) AS designer, c.sets * {factor_sql()} AS sets,
               c.credited_at AS completed_at, m.product_name
        FROM {credits_table} c
        LEFT JOIN {artwork_stats.LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = c.sku
        LEFT JOIN {artwork_stats.LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = c.sku
        WHERE TRIM(c.designer) IN :names AND TRIM(c.sku) <> ''
          AND {business_line_filter_sql('c.sku', 'jingpu')}
          AND c.credited_at >= :start AND c.credited_at < :next
        ORDER BY c.credited_at, c.sku
    """).bindparams(bindparam("names", expanding=True))
    for row in conn.execute(credit_sql, params).mappings().all():
        append(row, "revision_credit")
    from listing.services.artwork_contributions import contribution_cards
    for name, cards in contribution_cards(
        start_dt=start, next_dt=nxt, business_line="jingpu", strict=True,
    ).items():
        for card in cards:
            append({"designer": name, "sku": card["sku"],
                    "product_name": card["productName"], "sets": card["completedSets"],
                    "completed_at": card["completedAt"], "requestId": card.get("requestId"),
                    "memberSkus": card.get("memberSkus")},
                   "additional_artwork" if card.get("isAdditionalArtwork") else "revised_work")
    return out


def _jingpu_month_rows(engine: Engine, month: str,
                       designer_names: Optional[List[str]]) -> Dict[str, Any]:
    if designer_names is None:
        raise ValueError("精铺绩效查询需要服务端提供已授权美工名单")
    with engine.connect() as conn:
        output = jingpu_output_by_designer(conn, month, designer_names)
        from listing.services.artwork_history_import import history_reported_by_designer
        history = history_reported_by_designer(conn, month, designer_names)
    holds = review_holds_by_designer(month, "jingpu", strict=True) if output else {}
    adjustments = adjustments_by_designer(month, "jingpu", strict=True) if output else {}
    items = []
    for name, rows in output.items():
        hold = holds.get(name, {})
        items.append({
            "month": month, "designer": name,
            "recordedSets": round(sum(r["sets"] or 0 for r in rows), 3),
            "recordedEntries": len(rows), "unknownSetEntries": sum(r["sets"] is None for r in rows),
            "pendingSets": hold.get("pending", 0.0), "rejectedSets": hold.get("rejected", 0.0),
            "adjustmentSets": adjustments.get(name, 0.0),
            "settledSets": None, "verificationStatus": "pending_verification", "rows": rows,
            **history.get(name, {}),
        })
    return {"month": month, "businessLine": "jingpu", "readOnly": True,
            "singleLedger": False, "settlementStatus": "pending_verification",
            "items": items, "recordedTotalSets": round(sum(r["recordedSets"] for r in items), 3),
            "months": [month]}


def get_month_rows(engine: Engine, month: str, *, business_line: str = "puhuo",
                   designer_names: Optional[List[str]] = None) -> Dict[str, Any]:
    validate_business_line(business_line)
    if business_line == "jingpu":
        return _jingpu_month_rows(engine, month, designer_names)
    ensure_table(engine)
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT * FROM {QUOTA_TABLE} WHERE month = :m ORDER BY designer"),
            {"m": month},
        ).mappings().all()
        live_completed = _live_completed_by_designer(conn, month)
        non_ph = _non_ph_completed_by_designer(conn, month)
        months = [
            r[0] for r in conn.execute(
                text(f"SELECT DISTINCT month FROM {QUOTA_TABLE} ORDER BY month DESC")
            )
        ]
    merged_rows = _overlay_live_completed([dict(r) for r in rows], live_completed, month)
    single = single_ledger_active(month)
    holds = review_holds_by_designer(month, "puhuo") if single else {}
    adjs = adjustments_by_designer(month) if single else {}
    
    merged_rows = _overlay_live_completed(
        merged_rows, {name: live_completed.get(name, 0.0) for name in adjs}, month)
    shaped = [
        _shape_row(
            r, single_ledger=single,
            non_ph=non_ph.get(str(r.get("designer") or "").strip(), 0.0),
            holds=holds.get(str(r.get("designer") or "").strip()),
            adjust=adjs.get(str(r.get("designer") or "").strip(), 0.0),
        )
        for r in merged_rows
    ]
    if designer_names is not None:
        shaped = [r for r in shaped if r["designer"] in designer_names]
    total_sum = round(sum(r["total"] for r in shaped), 3)
    return {"month": month, "items": shaped, "totalSum": total_sum,
            "months": months, "singleLedger": single, "businessLine": "puhuo"}


def upsert_row(
    engine: Engine,
    *,
    month: str,
    designer: str,
    target_text: Any = None,
    completed: Any = None,
    optimized: Any = None,
    dn_puhuo: Any = None,
    dn_aplus: Any = None,
    multi_platform: Any = None,
    standard_text: Any = None,
    remark: Any = None,
    updated_by: str = "",
) -> Dict[str, Any]:
    
    month_norm = (month or "").strip()
    designer_norm = (designer or "").strip()
    if not re.match(r"^\d{4}-\d{2}$", month_norm):
        raise ValueError("month 需为 YYYY-MM")
    if not designer_norm or len(designer_norm) > 30:
        raise ValueError("designer 非法")
    if single_ledger_active(month_norm) and _num(completed) is not None:
        
        
        raise ValueError(
            f"{SINGLE_LEDGER_SINCE} 起「铺货已完成」为系统口径"
            "(套数确认卡 + 调整流水),不再手工填报;"
            "对系统数有异议请走「绩效调整流水」并写明原因")
    ensure_table(engine)
    params = {
        "month": month_norm,
        "designer": designer_norm,
        "target_text": (str(target_text).strip()[:64] or None) if target_text is not None else None,
        "completed": _num(completed),
        "optimized": _num(optimized),
        "dn_puhuo": _num(dn_puhuo),
        "dn_aplus": _num(dn_aplus),
        "multi_platform": _num(multi_platform),
        "standard_text": (str(standard_text).strip()[:64] or None) if standard_text is not None else None,
        "remark": (str(remark).strip()[:500] or None) if remark is not None else None,
        "updated_by": (updated_by or "")[:64] or None,
    }
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {QUOTA_TABLE}
              (month, designer, target_text, completed, optimized, dn_puhuo, dn_aplus,
               multi_platform, standard_text, remark, updated_by)
            VALUES
              (:month, :designer, :target_text, :completed, :optimized, :dn_puhuo, :dn_aplus,
               :multi_platform, :standard_text, :remark, :updated_by)
            ON DUPLICATE KEY UPDATE
              -- 前端已删「目标数量」列、不再传 target_text;COALESCE 保留历史值不被 NULL 覆盖
              target_text = COALESCE(VALUES(target_text), target_text),
              completed = VALUES(completed),
              optimized = VALUES(optimized),
              dn_puhuo = VALUES(dn_puhuo),
              dn_aplus = VALUES(dn_aplus),
              multi_platform = VALUES(multi_platform),
              standard_text = VALUES(standard_text),
              remark = VALUES(remark),
              updated_by = VALUES(updated_by)
        """), params)
        row = conn.execute(
            text(f"SELECT * FROM {QUOTA_TABLE} WHERE month=:m AND designer=:d"),
            {"m": month_norm, "d": designer_norm},
        ).mappings().first()
    return _shape_row(dict(row))




_TITLE_RE = re.compile(r"设计铺货(\d{2})年(\d{1,2})月份图片数量表")

_HEADER_MAP = [
    ("目标", "target_text"),
    ("铺货已完成", "completed"),
    ("铺货优化", "optimized"),
    ("鼎诺铺货", "dn_puhuo"),
    ("鼎诺A", "dn_aplus"),
    ("多平台", "multi_platform"),
    ("标准", "standard_text"),
    ("备注", "remark"),
]

_TEXT_COLS = {"target_text", "standard_text", "remark"}


def _fetch_sheet_values() -> List[List[Any]]:
    tk = _get_tenant_access_token()
    url = (
        f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{SHEET_TOKEN}"
        f"/values/{SHEET_ID}!A1:M500?valueRenderOption=ToString"
    )
    res = requests.get(url, headers={"Authorization": f"Bearer {tk}"}, timeout=30)
    res.raise_for_status()
    body = res.json()
    if body.get("code") != 0:
        raise RuntimeError(f"飞书表读取失败: {body.get('code')} {body.get('msg')}")
    return ((body.get("data") or {}).get("valueRange") or {}).get("values") or []


def import_from_sheet(engine: Engine, updated_by: str = "feishu-import") -> Dict[str, Any]:
    """解析「数据」sheet 的月度块,逐行 upsert。公式原文跳过(共计列本来就不落库)。"""
    values = _fetch_sheet_values()
    imported = 0
    months: List[str] = []
    i = 0
    while i < len(values):
        cell0 = str((values[i] or [None])[0] or "")
        m = _TITLE_RE.search(cell0)
        if not m:
            i += 1
            continue
        month = f"20{m.group(1)}-{int(m.group(2)):02d}"
        months.append(month)
        header = values[i + 1] if i + 1 < len(values) else []
        col_map: Dict[int, str] = {}
        for ci, h in enumerate(header or []):
            h_str = str(h or "")
            for key, field in _HEADER_MAP:
                if key in h_str:
                    col_map[ci] = field
                    break
        j = i + 2
        while j < len(values):
            row = values[j] or []
            name = str((row[0] if row else "") or "").strip()
            if not name or name == "合计" or _TITLE_RE.search(name):
                break
            if 2 <= len(name) <= 10:
                fields: Dict[str, Any] = {}
                for ci, field in col_map.items():
                    raw = row[ci] if ci < len(row) else None
                    if field in _TEXT_COLS:
                        s = str(raw or "").strip()
                        
                        if s and not re.match(r"^(SUM\(|[A-Z]+\d+[+*])", s):
                            fields[field] = s
                    else:
                        fields[field] = _num(raw)
                upsert_row(engine, month=month, designer=name, updated_by=updated_by, **fields)
                imported += 1
            j += 1
        i = j
    return {"ok": True, "imported": imported, "months": months}
