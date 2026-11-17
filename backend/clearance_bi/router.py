"""清退平台 BI —— 只读接口:把周记录表按平台整理成页面要的形状。

鉴权:登录即可(`get_current_active_user`),与 sku_board / warehouse_bi 同口径 ——
看板入口的可见性由 dashboards 表的 ACL 控(admin 在「看板管理」里授权),接口本身不按店铺收窄:
这张表只有平台级汇总,没有店铺 / SKU 维度,没什么可收窄的。
采集(写表)不在这里,在 collector.run_weekly_snapshot_job,由 portal-scheduler / 管理页手动执行触发。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from database import get_db

from .collector import LOCAL_WAREHOUSE, PLATFORM_LABELS, PLATFORMS
from .models import ClearancePlatformWeekly

router = APIRouter(prefix="/api/clearance-bi", tags=["清退平台BI"])

MAX_WEEKS = 104


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def _total(row: ClearancePlatformWeekly) -> Optional[int]:
    """合计库存 = 平台仓 + 本地仓。任一项没采到就是 None —— 不拿一半的数冒充合计。"""
    if row.platform_stock is None or row.local_stock is None:
        return None
    return int(row.platform_stock) + int(row.local_stock)


def _row_dict(row: ClearancePlatformWeekly, prev_total: Optional[int]) -> Dict[str, Any]:
    total = _total(row)
    
    consumption = (prev_total - total) if (prev_total is not None and total is not None) else None
    return {
        "week_start": _iso(row.week_start),
        "week_end": _iso(row.week_end),
        "sales_qty": row.sales_qty,
        "sales_days": row.sales_days,
        "sales_note": row.sales_note,
        "platform_stock": row.platform_stock,
        "platform_stock_note": row.platform_stock_note,
        "local_stock": row.local_stock,
        "local_stock_note": row.local_stock_note,
        "total_stock": total,
        "consumption": consumption,
        "stat_date": _iso(row.stat_date),
        "collected_at": row.collected_at.isoformat(timespec="seconds") if row.collected_at else None,
        "status": row.status,
        "error": row.error,
    }


def build_weekly_payload(rows: List[ClearancePlatformWeekly]) -> Dict[str, Any]:
    """纯函数:表里的行 → 页面 payload(单测直接喂 ORM 对象)。"""
    week_keys = sorted({r.week_start for r in rows})
    by_platform: Dict[str, List[ClearancePlatformWeekly]] = {p: [] for p in PLATFORMS}
    for r in rows:
        by_platform.setdefault(r.platform, []).append(r)

    platforms = []
    for platform in PLATFORMS:
        prows = sorted(by_platform.get(platform, []), key=lambda r: r.week_start)
        
        weeks_out = []
        prev: Optional[ClearancePlatformWeekly] = None
        for r in prows:
            prev_total = None
            if prev is not None and (r.week_start - prev.week_start).days == 7:
                prev_total = _total(prev)
            weeks_out.append(_row_dict(r, prev_total))
            prev = r
        platforms.append(
            {
                "platform": platform,
                "label": PLATFORM_LABELS[platform],
                "local_warehouse": LOCAL_WAREHOUSE[platform],
                "weeks": weeks_out,
                "latest": weeks_out[-1] if weeks_out else None,
            }
        )

    latest_collect = max((r.collected_at for r in rows if r.collected_at), default=None)
    return {
        "weeks": [{"week_start": _iso(w), "week_end": _iso(w + timedelta(days=6))} for w in week_keys],
        "platforms": platforms,
        "latest_week": {"week_start": _iso(week_keys[-1])} if week_keys else None,
        "last_collected_at": latest_collect.isoformat(timespec="seconds") if latest_collect else None,
    }


@router.get("/weekly")
def weekly(
    weeks: int = Query(12, ge=1, le=MAX_WEEKS, description="取最近几周(按 week_start 去重)"),
    db: Session = Depends(get_db),
    _=Depends(get_current_active_user),
):
    """最近 N 周、三个平台的周记录。前端画趋势图 + 逐周表都用这一份。"""
    recent_weeks: List[date] = [
        w
        for (w,) in db.query(ClearancePlatformWeekly.week_start)
        .distinct()
        .order_by(ClearancePlatformWeekly.week_start.desc())
        .limit(weeks)
        .all()
    ]
    if not recent_weeks:
        return build_weekly_payload([])
    rows = (
        db.query(ClearancePlatformWeekly)
        .filter(ClearancePlatformWeekly.week_start >= min(recent_weeks))
        .order_by(ClearancePlatformWeekly.week_start, ClearancePlatformWeekly.platform)
        .all()
    )
    return build_weekly_payload(rows)
