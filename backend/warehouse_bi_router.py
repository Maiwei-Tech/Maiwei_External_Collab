"""See the collaboration README for environment and data scope."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
import re
from sqlalchemy import text, create_engine
from sqlalchemy.orm import Session

from config import config
from db_url import build_board_db_url
from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user
from scope import get_initiator_scope
from perf_cache import TTLCache

router = APIRouter(prefix="/api/warehouse-bi", tags=["仓库BI看板"])


_business_engine = None




_summary_cache = TTLCache(ttl=30.0, max_entries=256)

REVIEW_PERIOD_DAYS = {
    "7d": 7,
    "14d": 14,
    "30d": 30,
}


def get_db_engine(db_config: Dict[str, Any] = None):
    """warehouse_bi 读 BI 看板库(board_db 覆盖 business_db 的 host/port),独立于门户库。"""
    global _business_engine
    if db_config is not None:
        url = (
            f"mysql+pymysql://{db_config['username']}:{db_config['password']}"
            f"@{db_config['host']}:{db_config['port']}/{db_config['database']}"
        )
        return create_engine(url, pool_pre_ping=True, pool_recycle=1800)
    if _business_engine is None:
        _business_engine = create_engine(build_board_db_url(), pool_pre_ping=True, pool_recycle=1800)
    return _business_engine


def get_table_name():
    return config.get('warehouse_bi', {}).get('approval_details_table', 'shipping_process')


def get_sku_details_table_name():
    return config.get('warehouse_bi', {}).get('sku_details_table', 'sku_details')


def get_shipping_table_name():
    return get_table_name()


def get_sku_table_name():
    return get_sku_details_table_name()


def _build_initiator_clause(scope: Optional[List[str]]) -> tuple:
    """根据 scope 返回 (SQL 片段, params dict)。

    None  → admin / 无限制 → ('', {})
    []    → 空可见范围 → 强制 1=0
    list  → AND initiator IN (...)
    """
    if scope is None:
        return ("", {})
    if not scope:
        return (" AND 1=0", {})
    placeholders = ",".join([f":nm{i}" for i in range(len(scope))])
    return (f" AND initiator IN ({placeholders})", {f"nm{i}": v for i, v in enumerate(scope)})


def _to_int(value: Any) -> int:
    if value is None:
        return 0
    return int(value)


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), 1)


def _split_handlers(value: Optional[str]) -> List[str]:
    if not value:
        return []
    names = [
        item.strip()
        for item in re.split(r"[、,，;/；|\s]+", str(value))
        if item.strip()
    ]
    
    return list(dict.fromkeys(names))


def _resolve_review_period(review_period: str, today: datetime) -> Dict[str, Any]:
    """返回周/月复盘使用的闭区间日期窗口。"""
    if review_period == "month":
        start = today.replace(day=1)
        return {
            "code": "month",
            "label": "本月",
            "start": start,
            "end": today,
            "days": (today - start).days + 1,
        }

    days = REVIEW_PERIOD_DAYS.get(review_period, 30)
    return {
        "code": review_period if review_period in REVIEW_PERIOD_DAYS else "30d",
        "label": f"近 {days} 天",
        "start": today - timedelta(days=days - 1),
        "end": today,
        "days": days,
    }


@router.get("/summary")
def get_warehouse_bi_summary(
    review_period: str = Query("30d", pattern="^(7d|14d|30d|month)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """
    获取仓库BI看板汇总数据(按当前用户的 initiator scope 过滤):
    - 今日新增发货计划: start_time为今天且status=PENDING
    - 昨日未完成发货计划: start_time为昨天且status=PENDING
    - 积压未完成发货计划: start_time为昨天之前且status=PENDING
    - 待发SKU数: status=PENDING的发货计划中包含的不同SKU数量
    - 待发总件数: status=PENDING的发货计划中所有SKU的plan_quantity总和
    """
    try:
        
        scope = get_initiator_scope(user, db)
        init_sql, init_params = _build_initiator_clause(scope)

        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = today - timedelta(days=1)
        today_str = today.strftime('%Y-%m-%d')
        yesterday_str = yesterday.strftime('%Y-%m-%d')
        review_window = _resolve_review_period(review_period, today)
        period_start = review_window["start"]
        period_end = review_window["end"]
        period_days = review_window["days"]
        period_start_str = period_start.strftime('%Y-%m-%d')
        period_end_str = period_end.strftime('%Y-%m-%d')

        def _load():
            db_engine = get_db_engine()
            shipping_table = get_shipping_table_name()
            sku_table = get_sku_table_name()

            with db_engine.connect() as conn:
                
                counts_row = conn.execute(
                    text(f"""
                        SELECT
                            SUM(CASE WHEN DATE(start_time) = :today THEN 1 ELSE 0 END),
                            SUM(CASE WHEN DATE(start_time) = :yesterday THEN 1 ELSE 0 END),
                            SUM(CASE WHEN DATE(start_time) < :yesterday THEN 1 ELSE 0 END)
                        FROM {shipping_table}
                        WHERE status = 'PENDING'{init_sql}
                    """),
                    {"today": today_str, "yesterday": yesterday_str, **init_params}
                ).fetchone()
                today_new_count = (counts_row[0] if counts_row else 0) or 0
                yesterday_pending_count = (counts_row[1] if counts_row else 0) or 0
                backlog_count = (counts_row[2] if counts_row else 0) or 0

                
                sku_row = conn.execute(
                    text(f"""
                        SELECT COUNT(DISTINCT sku_code), COALESCE(SUM(plan_quantity), 0)
                        FROM {sku_table}
                        WHERE serial_number IN (
                            SELECT serial_number FROM {shipping_table}
                            WHERE status = 'PENDING'{init_sql}
                        )
                    """),
                    init_params
                ).fetchone()
                pending_sku_count = (sku_row[0] if sku_row else 0) or 0
                pending_total_quantity = (sku_row[1] if sku_row else 0) or 0

                
                today_plans_result = conn.execute(
                    text(f"""
                        SELECT serial_number, status, approval_name, start_time,
                               initiator, initiator_department, delivery_store,
                               delivery_country, delivery_date, transport_mode,
                               current_node
                        FROM {shipping_table}
                        WHERE status = 'PENDING' AND DATE(start_time) = :today{init_sql}
                        ORDER BY start_time DESC
                    """),
                    {"today": today_str, **init_params}
                )
                today_plans = []
                for row in today_plans_result.fetchall():
                    today_plans.append({
                        "serial_number": row[0],
                        "status": row[1],
                        "approval_name": row[2],
                        "start_time": row[3].isoformat() if row[3] else None,
                        "initiator": row[4],
                        "initiator_department": row[5],
                        "delivery_store": row[6],
                        "delivery_country": row[7],
                        "delivery_date": row[8].isoformat() if row[8] else None,
                        "transport_mode": row[9],
                        "current_node": row[10]
                    })

                
                yesterday_plans_result = conn.execute(
                    text(f"""
                        SELECT serial_number, status, approval_name, start_time,
                               initiator, initiator_department, delivery_store,
                               delivery_country, delivery_date, transport_mode,
                               current_node
                        FROM {shipping_table}
                        WHERE status = 'PENDING' AND DATE(start_time) = :yesterday{init_sql}
                        ORDER BY start_time DESC
                    """),
                    {"yesterday": yesterday_str, **init_params}
                )
                yesterday_plans = []
                for row in yesterday_plans_result.fetchall():
                    yesterday_plans.append({
                        "serial_number": row[0],
                        "status": row[1],
                        "approval_name": row[2],
                        "start_time": row[3].isoformat() if row[3] else None,
                        "initiator": row[4],
                        "initiator_department": row[5],
                        "delivery_store": row[6],
                        "delivery_country": row[7],
                        "delivery_date": row[8].isoformat() if row[8] else None,
                        "transport_mode": row[9],
                        "current_node": row[10]
                    })

                
                backlog_plans_result = conn.execute(
                    text(f"""
                        SELECT serial_number, status, approval_name, start_time,
                               initiator, initiator_department, delivery_store,
                               delivery_country, delivery_date, transport_mode,
                               current_node
                        FROM {shipping_table}
                        WHERE status = 'PENDING' AND DATE(start_time) < :yesterday{init_sql}
                        ORDER BY start_time ASC
                    """),
                    {"yesterday": yesterday_str, **init_params}
                )
                backlog_plans = []
                for row in backlog_plans_result.fetchall():
                    backlog_plans.append({
                        "serial_number": row[0],
                        "status": row[1],
                        "approval_name": row[2],
                        "start_time": row[3].isoformat() if row[3] else None,
                        "initiator": row[4],
                        "initiator_department": row[5],
                        "delivery_store": row[6],
                        "delivery_country": row[7],
                        "delivery_date": row[8].isoformat() if row[8] else None,
                        "transport_mode": row[9],
                        "current_node": row[10]
                    })

                
                pending_skus_result = conn.execute(
                    text(f"""
                        SELECT
                            sku_code,
                            product_name,
                            SUM(plan_quantity) as total_quantity,
                            delivery_store,
                            transport_channel,
                            GROUP_CONCAT(DISTINCT serial_number ORDER BY serial_number SEPARATOR ', ') as serial_numbers
                        FROM {sku_table}
                        WHERE serial_number IN (
                            SELECT serial_number FROM {shipping_table}
                            WHERE status = 'PENDING'{init_sql}
                        )
                        GROUP BY sku_code, product_name, delivery_store, transport_channel
                        ORDER BY total_quantity DESC
                    """),
                    init_params
                )
                pending_skus = []
                for row in pending_skus_result.fetchall():
                    pending_skus.append({
                        "sku_code": row[0],
                        "product_name": row[1],
                        "total_quantity": row[2],
                        "delivery_store": row[3],
                        "transport_channel": row[4],
                        "serial_number": row[5]
                    })

                
                week_start = today - timedelta(days=today.weekday())
                week_start_str = week_start.strftime('%Y-%m-%d')

                sku_agg_sql = f"""
                    SELECT
                        serial_number,
                        COUNT(*) AS sku_line_count,
                        COALESCE(SUM(COALESCE(actual_quantity, plan_quantity, 0)), 0) AS quantity
                    FROM {sku_table}
                    GROUP BY serial_number
                """

                review_row = conn.execute(
                    text(f"""
                        SELECT
                            COUNT(DISTINCT sp.serial_number) AS completed_count,
                            COALESCE(SUM(COALESCE(sa.quantity, 0)), 0) AS completed_quantity,
                            AVG(TIMESTAMPDIFF(MINUTE, sp.start_time, sp.end_time)) AS avg_minutes,
                            SUM(CASE WHEN
                                NULLIF(TRIM(COALESCE(sp.picking_handler, '')), '') IS NULL
                                AND NULLIF(TRIM(COALESCE(sp.packing_handler, '')), '') IS NULL
                                AND NULLIF(TRIM(COALESCE(sp.invoice_handler, '')), '') IS NULL
                                AND NULLIF(TRIM(COALESCE(sp.logistics_handler, '')), '') IS NULL
                                THEN 1 ELSE 0 END) AS no_handler_count,
                            SUM(CASE WHEN COALESCE(sa.sku_line_count, 0) = 0 THEN 1 ELSE 0 END) AS no_sku_count,
                            SUM(CASE WHEN TIMESTAMPDIFF(HOUR, sp.start_time, sp.end_time) > 24 THEN 1 ELSE 0 END) AS slow_count,
                            SUM(CASE WHEN
                                (
                                    NULLIF(TRIM(COALESCE(sp.picking_handler, '')), '') IS NULL
                                    AND NULLIF(TRIM(COALESCE(sp.packing_handler, '')), '') IS NULL
                                    AND NULLIF(TRIM(COALESCE(sp.invoice_handler, '')), '') IS NULL
                                    AND NULLIF(TRIM(COALESCE(sp.logistics_handler, '')), '') IS NULL
                                )
                                OR COALESCE(sa.sku_line_count, 0) = 0
                                OR TIMESTAMPDIFF(HOUR, sp.start_time, sp.end_time) > 24
                                THEN 1 ELSE 0 END) AS issue_count
                        FROM {shipping_table} sp
                        LEFT JOIN ({sku_agg_sql}) sa ON sa.serial_number = sp.serial_number
                        WHERE sp.status = 'APPROVED'
                          AND sp.end_time IS NOT NULL
                          AND DATE(sp.end_time) BETWEEN :period_start AND :period_end{init_sql}
                    """),
                    {"period_start": period_start_str, "period_end": period_end_str, **init_params}
                ).fetchone()

                week_row = conn.execute(
                    text(f"""
                        SELECT
                            COUNT(DISTINCT sp.serial_number) AS completed_count,
                            COALESCE(SUM(COALESCE(sa.quantity, 0)), 0) AS completed_quantity
                        FROM {shipping_table} sp
                        LEFT JOIN ({sku_agg_sql}) sa ON sa.serial_number = sp.serial_number
                        WHERE sp.status = 'APPROVED'
                          AND sp.end_time IS NOT NULL
                          AND DATE(sp.end_time) BETWEEN :week_start AND :period_end{init_sql}
                    """),
                    {"week_start": week_start_str, "period_end": period_end_str, **init_params}
                ).fetchone()

                trend_result = conn.execute(
                    text(f"""
                        SELECT
                            DATE(sp.end_time) AS done_date,
                            COUNT(DISTINCT sp.serial_number) AS completed_count,
                            COALESCE(SUM(COALESCE(sa.quantity, 0)), 0) AS quantity
                        FROM {shipping_table} sp
                        LEFT JOIN ({sku_agg_sql}) sa ON sa.serial_number = sp.serial_number
                        WHERE sp.status = 'APPROVED'
                          AND sp.end_time IS NOT NULL
                          AND DATE(sp.end_time) BETWEEN :period_start AND :period_end{init_sql}
                        GROUP BY DATE(sp.end_time)
                        ORDER BY done_date
                    """),
                    {"period_start": period_start_str, "period_end": period_end_str, **init_params}
                )
                trend_by_date = {
                    row[0].isoformat() if hasattr(row[0], "isoformat") else str(row[0]): {
                        "completed_count": _to_int(row[1]),
                        "quantity": _to_int(row[2])
                    }
                    for row in trend_result.fetchall()
                }
                trend = []
                for i in range(period_days):
                    d = period_start + timedelta(days=i)
                    key = d.strftime('%Y-%m-%d')
                    item = trend_by_date.get(key, {})
                    trend.append({
                        "date": key,
                        "completed_count": _to_int(item.get("completed_count")),
                        "quantity": _to_int(item.get("quantity"))
                    })

                role_rows = conn.execute(
                    text(f"""
                        SELECT
                            sp.serial_number,
                            sp.picking_handler,
                            sp.packing_handler,
                            sp.invoice_handler,
                            sp.logistics_handler,
                            COALESCE(sa.sku_line_count, 0) AS sku_line_count,
                            COALESCE(sa.quantity, 0) AS quantity
                        FROM {shipping_table} sp
                        LEFT JOIN ({sku_agg_sql}) sa ON sa.serial_number = sp.serial_number
                        WHERE sp.status = 'APPROVED'
                          AND sp.end_time IS NOT NULL
                          AND DATE(sp.end_time) BETWEEN :period_start AND :period_end{init_sql}
                    """),
                    {"period_start": period_start_str, "period_end": period_end_str, **init_params}
                ).fetchall()

                role_defs = [
                    ("picking", "配货", 1),
                    ("packing", "打包", 2),
                    ("invoice", "发票", 3),
                    ("logistics", "物流", 4),
                ]
                role_summary_map = {
                    role_key: {
                        "role_key": role_key,
                        "role_name": role_name,
                        "order_count": 0,
                        "sku_line_count": 0,
                        "quantity": 0,
                        "handler_count": 0,
                        "missing_handler_count": 0,
                    }
                    for role_key, role_name, _ in role_defs
                }
                handler_map: Dict[tuple, Dict[str, Any]] = {}

                for row in role_rows:
                    sku_line_count = _to_int(row[5])
                    quantity = _to_int(row[6])
                    for role_key, role_name, idx in role_defs:
                        handlers = _split_handlers(row[idx])
                        role_bucket = role_summary_map[role_key]
                        if handlers:
                            role_bucket["order_count"] += 1
                            role_bucket["sku_line_count"] += sku_line_count
                            role_bucket["quantity"] += quantity
                            role_bucket["handler_count"] += len(handlers)
                        else:
                            role_bucket["missing_handler_count"] += 1

                        for handler in handlers:
                            key = (handler, role_key)
                            if key not in handler_map:
                                handler_map[key] = {
                                    "handler": handler,
                                    "role_key": role_key,
                                    "role_name": role_name,
                                    "order_count": 0,
                                    "sku_line_count": 0,
                                    "quantity": 0,
                                }
                            handler_map[key]["order_count"] += 1
                            handler_map[key]["sku_line_count"] += sku_line_count
                            handler_map[key]["quantity"] += quantity

                role_summary = list(role_summary_map.values())
                top_handlers = sorted(
                    handler_map.values(),
                    key=lambda item: (item["order_count"], item["quantity"]),
                    reverse=True
                )[:8]

                no_handler_count = _to_int(review_row[3] if review_row else 0)
                no_sku_count = _to_int(review_row[4] if review_row else 0)
                slow_count = _to_int(review_row[5] if review_row else 0)
                workload_review = {
                    "period_code": review_window["code"],
                    "period_label": review_window["label"],
                    "period_days": period_days,
                    "period_start": period_start_str,
                    "period_end": period_end_str,
                    "kpi": {
                        "completed_count": _to_int(review_row[0] if review_row else 0),
                        "completed_quantity": _to_int(review_row[1] if review_row else 0),
                        "avg_hours": _to_float((review_row[2] if review_row else None) / 60 if review_row and review_row[2] is not None else None),
                        "issue_count": _to_int(review_row[6] if review_row else 0),
                        "week_completed_count": _to_int(week_row[0] if week_row else 0),
                        "week_completed_quantity": _to_int(week_row[1] if week_row else 0),
                    },
                    "trend": trend,
                    "role_summary": role_summary,
                    "top_handlers": top_handlers,
                    "issues": [
                        {
                            "key": "no_handler",
                            "label": "未归因",
                            "count": no_handler_count,
                            "description": "四类处理人均为空的已完成单"
                        },
                        {
                            "key": "no_sku",
                            "label": "无明细",
                            "count": no_sku_count,
                            "description": "已完成单未关联发货明细"
                        },
                        {
                            "key": "slow",
                            "label": "超 24 小时",
                            "count": slow_count,
                            "description": "从开始到完成超过 24 小时"
                        },
                    ],
                }

            return {
                "summary": {
                    "today_new_count": today_new_count,
                    "yesterday_pending_count": yesterday_pending_count,
                    "backlog_count": backlog_count,
                    "pending_sku_count": pending_sku_count,
                    "pending_total_quantity": pending_total_quantity
                },
                "today_plans": today_plans,
                "yesterday_plans": yesterday_plans,
                "backlog_plans": backlog_plans,
                "pending_skus": pending_skus,
                "workload_review": workload_review,
                "scope_label": (
                    "全部记录" if scope is None
                    else ("部门可见 · " + str(len(scope)) + " 人") if len(scope) > 1
                    else "仅自己 · " + (scope[0] if scope else "")
                ),
            }

        
        scope_sig = "ALL" if scope is None else tuple(sorted(scope))
        return _summary_cache.get_or_set((today_str, review_window["code"], scope_sig), _load)

    except HTTPException:
        raise
    except Exception as e:
        print(f"获取仓库BI看板数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取数据失败: {str(e)}")
