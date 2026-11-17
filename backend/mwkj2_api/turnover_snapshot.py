from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import Column, Date, DateTime, Integer, Numeric, String, UniqueConstraint, delete, func, text
from sqlalchemy.orm import Session

from database import Base


JP_GROUPS = ["演示人员005", "演示人员046", "星翠"]
PH_GROUPS = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH"]


class Mwkj2MonthlyTurnoverShopSnapshot(Base):
    __tablename__ = "mwkj2_monthly_turnover_shop_snapshot"
    __table_args__ = (
        UniqueConstraint("snapshot_date", "target_month", "sid", name="uk_mwkj2_monthly_turnover_shop"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_date = Column(Date, nullable=False, index=True)
    target_month = Column(String(7), nullable=False, index=True)
    sid = Column(String(64), nullable=False, index=True)
    shop_name = Column(String(120), nullable=False, index=True)
    marketing_team = Column(String(100), nullable=True, index=True)
    merchandising = Column(String(100), nullable=True, index=True)
    person_in_charge = Column(String(100), nullable=True, index=True)
    inventory_date = Column(Date, nullable=True)
    inventory = Column(Integer, nullable=False, default=0)
    total_sales = Column(Integer, nullable=False, default=0)
    days_in_month = Column(Integer, nullable=False, default=1)
    current_inventory_date = Column(Date, nullable=True)
    current_inventory = Column(Integer, nullable=False, default=0)
    current_total_sales = Column(Integer, nullable=False, default=0)
    current_days_elapsed = Column(Integer, nullable=False, default=1)
    generated_at = Column(DateTime, nullable=False, server_default=func.now(), index=True)


def ensure_monthly_turnover_snapshot_schema(bind) -> None:
    Mwkj2MonthlyTurnoverShopSnapshot.__table__.create(bind=bind, checkfirst=True)


def _to_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float:
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _fmt_date(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


def _month_last_day(year: int, month: int) -> int:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return (nxt - timedelta(days=1)).day


def _snapshot_window(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now()
    year = now.year
    month = now.month - 1
    if month == 0:
        month = 12
        year -= 1
    days = _month_last_day(year, month)
    target_month = f"{year}-{month:02d}"
    return {
        "now": now,
        "target_month": target_month,
        "year": year,
        "month": month,
        "days_in_month": days,
        "start": f"{target_month}-01 00:00:00",
        "end": f"{target_month}-{days:02d} 23:59:59",
        "target_date": f"{target_month}-15",
        "current_month": f"{now.year}-{now.month:02d}",
        "current_start": f"{now.year}-{now.month:02d}-01 00:00:00",
        "current_end": f"{_fmt_date(now)} 23:59:59",
        "current_days_elapsed": max(now.day, 1),
    }


def _nearest_inventory_date(conn, start: str, end: str, target: str) -> Optional[str]:
    row = conn.execute(text("""
        SELECT DATE(time) AS d
          FROM fba_history
         WHERE time BETWEEN :sd AND :ed
         GROUP BY DATE(time)
         ORDER BY ABS(DATEDIFF(time, :td)) ASC
         LIMIT 1
    """), {"sd": start, "ed": end, "td": target}).mappings().first()
    return _fmt_date(row["d"]) if row and row["d"] else None


def _latest_inventory_by_sid(conn, inventory_date: Optional[str], active_sids: List[Any]) -> Dict[str, int]:
    clean_sids = sorted({str(sid).strip() for sid in active_sids if str(sid or "").strip()})
    if not inventory_date or not clean_sids:
        return {}
    params: Dict[str, Any] = {
        "ds": f"{inventory_date} 00:00:00",
        "de": f"{inventory_date} 23:59:59",
    }
    params.update({f"sid{i}": sid for i, sid in enumerate(clean_sids)})
    placeholders = ", ".join(f":sid{i}" for i in range(len(clean_sids)))
    rows = conn.execute(text("""
        SELECT latest_rows.sid, SUM(latest_rows.total) AS total
        FROM (
            SELECT h.sid, h.asin, MAX(CAST(h.available_inventory AS UNSIGNED)) AS total
            FROM fba_history h
            JOIN (
                SELECT sid, asin, MAX(time) AS max_time
                FROM fba_history
                WHERE sid IN (""" + placeholders + """)
                  AND time >= :ds AND time <= :de
                GROUP BY sid, asin
            ) latest
              ON latest.sid = h.sid AND latest.asin = h.asin AND latest.max_time = h.time
            GROUP BY h.sid, h.asin
        ) latest_rows
        GROUP BY latest_rows.sid
    """), params).mappings().all()
    return {str(row["sid"]): _to_int(row["total"]) for row in rows}


def _sales_by_sid(conn, start: str, end: str) -> Dict[str, int]:
    rows = conn.execute(text("""
        SELECT sale_all.sid, SUM(Sales) AS total_sales
          FROM sale_all
          LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
         WHERE order_time >= :sd AND order_time <= :ed
           AND (s.Store_status IS NULL OR s.Store_status != '授权异常')
         GROUP BY sale_all.sid
    """), {"sd": start, "ed": end}).mappings().all()
    return {str(row["sid"]): _to_int(row["total_sales"]) for row in rows if row["sid"] is not None}


def _shop_rows(conn) -> List[Dict[str, Any]]:
    rows = conn.execute(text("""
        SELECT sid, Shop_Name, Marketing_Team, Merchandising, person_in_charge
          FROM amz_shop_list
         WHERE sid IS NOT NULL
           AND Shop_Name IS NOT NULL
           AND Shop_Name != ''
           AND (Store_status IS NULL OR Store_status != '授权异常')
    """)).mappings().all()
    return [dict(row) for row in rows]


def refresh_monthly_turnover_shop_snapshot(db: Session, business_conn=None, now: Optional[datetime] = None) -> Dict[str, Any]:
    from mwkj2_api.inventory_router import _get_engine, connect_with_retry

    ensure_monthly_turnover_snapshot_schema(db.get_bind())
    window = _snapshot_window(now)
    close_conn = False
    if business_conn is None:
        business_conn = connect_with_retry(_get_engine())
        close_conn = True
    try:
        shops = _shop_rows(business_conn)
        active_sids = [row["sid"] for row in shops]
        inventory_date = _nearest_inventory_date(business_conn, window["start"], window["end"], window["target_date"])
        current_inventory_date = _nearest_inventory_date(
            business_conn,
            window["current_start"],
            window["current_end"],
            _fmt_date(window["now"]),
        )
        inventory = _latest_inventory_by_sid(business_conn, inventory_date, active_sids)
        current_inventory = _latest_inventory_by_sid(business_conn, current_inventory_date, active_sids)
        sales = _sales_by_sid(business_conn, window["start"], window["end"])
        current_sales = _sales_by_sid(business_conn, window["current_start"], window["current_end"])
    finally:
        if close_conn:
            business_conn.close()

    snapshot_date = window["now"].date()
    target_month = window["target_month"]
    db.execute(delete(Mwkj2MonthlyTurnoverShopSnapshot).where(
        Mwkj2MonthlyTurnoverShopSnapshot.snapshot_date == snapshot_date,
        Mwkj2MonthlyTurnoverShopSnapshot.target_month == target_month,
    ))
    generated_at = datetime.now()
    rows = []
    for shop in shops:
        sid = str(shop["sid"])
        rows.append(Mwkj2MonthlyTurnoverShopSnapshot(
            snapshot_date=snapshot_date,
            target_month=target_month,
            sid=sid,
            shop_name=str(shop.get("Shop_Name") or ""),
            marketing_team=shop.get("Marketing_Team") or "",
            merchandising=shop.get("Merchandising") or "",
            person_in_charge=shop.get("person_in_charge") or "",
            inventory_date=datetime.strptime(inventory_date, "%Y-%m-%d").date() if inventory_date else None,
            inventory=inventory.get(sid, 0),
            total_sales=sales.get(sid, 0),
            days_in_month=window["days_in_month"],
            current_inventory_date=datetime.strptime(current_inventory_date, "%Y-%m-%d").date() if current_inventory_date else None,
            current_inventory=current_inventory.get(sid, 0),
            current_total_sales=current_sales.get(sid, 0),
            current_days_elapsed=window["current_days_elapsed"],
            generated_at=generated_at,
        ))
    if rows:
        db.add_all(rows)
    db.commit()
    return {
        "snapshot_date": _fmt_date(snapshot_date),
        "target_month": target_month,
        "rows": len(rows),
        "inventory_date": inventory_date,
        "current_inventory_date": current_inventory_date,
    }


def _empty_payload(now: Optional[datetime] = None) -> Dict[str, Any]:
    window = _snapshot_window(now)
    return {
        "month": window["month"],
        "year": window["year"],
        "inventory_date": window["target_date"],
        "inventory": 0,
        "total_sales": 0,
        "avg_daily_sales": 0.0,
        "turnover_days": 0.0,
        "current_month": {
            "month": window["now"].month,
            "year": window["now"].year,
            "inventory_date": _fmt_date(window["now"]),
            "inventory": 0,
            "total_sales": 0,
            "days_elapsed": window["current_days_elapsed"],
            "avg_daily_sales": 0.0,
            "turnover_days": 0.0,
        },
    }


def _apply_group(rows: Iterable[Mwkj2MonthlyTurnoverShopSnapshot], group_type: Optional[str]):
    if group_type == "jp":
        return [row for row in rows if (row.marketing_team or "") in JP_GROUPS]
    if group_type == "ph":
        return [row for row in rows if (row.marketing_team or "") in PH_GROUPS]
    return list(rows)


def _ratio_payload(rows: List[Mwkj2MonthlyTurnoverShopSnapshot], now: Optional[datetime] = None) -> Dict[str, Any]:
    if not rows:
        return _empty_payload(now)
    target_month = rows[0].target_month
    year = int(target_month[:4])
    month = int(target_month[5:7])
    days = max(int(rows[0].days_in_month or 1), 1)
    cm_days = max(int(rows[0].current_days_elapsed or 1), 1)
    inventory = sum(int(row.inventory or 0) for row in rows)
    total_sales = sum(int(row.total_sales or 0) for row in rows)
    cm_inventory = sum(int(row.current_inventory or 0) for row in rows)
    cm_total_sales = sum(int(row.current_total_sales or 0) for row in rows)
    avg = total_sales / days if total_sales > 0 else 0.0
    turnover = inventory / avg if avg > 0 else 0.0
    cm_avg = cm_total_sales / cm_days if cm_total_sales > 0 else 0.0
    cm_turnover = cm_inventory / cm_avg if cm_avg > 0 else 0.0
    now = now or datetime.now()
    return {
        "month": month,
        "year": year,
        "inventory_date": _fmt_date(rows[0].inventory_date) if rows[0].inventory_date else f"{target_month}-15",
        "inventory": inventory,
        "total_sales": total_sales,
        "avg_daily_sales": _to_float(f"{avg:.2f}"),
        "turnover_days": _to_float(f"{turnover:.1f}"),
        "current_month": {
            "month": now.month,
            "year": now.year,
            "inventory_date": _fmt_date(rows[0].current_inventory_date) if rows[0].current_inventory_date else _fmt_date(now),
            "inventory": cm_inventory,
            "total_sales": cm_total_sales,
            "days_elapsed": cm_days,
            "avg_daily_sales": _to_float(f"{cm_avg:.2f}"),
            "turnover_days": _to_float(f"{cm_turnover:.1f}"),
        },
    }


def read_monthly_turnover_snapshot(
    db: Session,
    *,
    sid_filter: Optional[List[str]],
    group_type: Optional[str] = None,
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    breakdown: Optional[str] = None,
    owner_member_names: Optional[List[str]] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ensure_monthly_turnover_snapshot_schema(db.get_bind())
    
    
    if sid_filter == []:
        return _empty_payload(now)

    window = _snapshot_window(now)
    target_month = window["target_month"]
    latest = (
        db.query(func.max(Mwkj2MonthlyTurnoverShopSnapshot.snapshot_date))
        .filter(Mwkj2MonthlyTurnoverShopSnapshot.target_month == target_month)
        .scalar()
    )
    stale_window = False
    payload_now = now
    if latest is None:
        latest = db.query(func.max(Mwkj2MonthlyTurnoverShopSnapshot.snapshot_date)).scalar()
        if latest is None:
            return _empty_payload(now)
        stale_window = True
        payload_now = datetime.combine(latest, datetime.min.time())
        target_month = (
            db.query(func.max(Mwkj2MonthlyTurnoverShopSnapshot.target_month))
            .filter(Mwkj2MonthlyTurnoverShopSnapshot.snapshot_date == latest)
            .scalar()
        )
        if not target_month:
            return _empty_payload(now)

    query = db.query(Mwkj2MonthlyTurnoverShopSnapshot).filter(
        Mwkj2MonthlyTurnoverShopSnapshot.snapshot_date == latest,
        Mwkj2MonthlyTurnoverShopSnapshot.target_month == target_month,
    )
    if sid_filter is not None:
        query = query.filter(Mwkj2MonthlyTurnoverShopSnapshot.sid.in_([str(sid) for sid in sid_filter]))
    member_names = [str(name).strip() for name in (owner_member_names or []) if str(name).strip()]
    if breakdown == "person" and person and person != "all" and member_names:
        query = query.filter(Mwkj2MonthlyTurnoverShopSnapshot.merchandising.in_(member_names))
    elif person and person != "all":
        query = query.filter(Mwkj2MonthlyTurnoverShopSnapshot.person_in_charge == person)
    elif merchandising and merchandising != "all":
        query = query.filter(Mwkj2MonthlyTurnoverShopSnapshot.merchandising == merchandising)

    rows = _apply_group(query.all(), group_type)
    payload = _ratio_payload(rows, payload_now)
    if breakdown == "person" and person and person != "all":
        grouped: Dict[str, List[Mwkj2MonthlyTurnoverShopSnapshot]] = {}
        for row in rows:
            name = (row.merchandising or "").strip()
            if not name:
                continue
            grouped.setdefault(name, []).append(row)
        items = []
        for name, member_rows in grouped.items():
            item = _ratio_payload(member_rows, payload_now)
            items.append({
                "merchandising": name,
                "shop_count": len({str(row.sid) for row in member_rows if row.sid}),
                "inventory": item["inventory"],
                "total_sales": item["total_sales"],
                "avg_daily_sales": item["avg_daily_sales"],
                "turnover_days": item["turnover_days"],
                "current_month": item["current_month"],
            })
        items.sort(key=lambda item: (-_to_float(item["turnover_days"]), item["merchandising"]))
        payload["breakdown"] = "person"
        payload["items"] = items
    payload["snapshot_date"] = _fmt_date(latest)
    payload["expected_target_month"] = window["target_month"]
    payload["is_stale_window"] = stale_window
    payload["snapshot_source"] = "mwkj2_monthly_turnover_shop_snapshot"
    payload["inventory_scope"] = "ph_only" if group_type == "ph" else "default"
    return payload
