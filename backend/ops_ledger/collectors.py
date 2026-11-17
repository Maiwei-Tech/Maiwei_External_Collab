"""响应账本采集器(P1 两源):幂等 upsert,状态只前进(pending→acknowledged→acted)。

- 铺货预警:预警队列里 level 需介入的运营,每人每自然周一张工单;
  发出后 `puhuo_conversation_actions` 出现该运营的主管记录 = 已行动。
- 备货缺货:最新快照日「真实缺货且 AI 建议补货」按运营聚合,每人每周一张;
  五阶段响应折三级 —— 全部有在途/备货动作=acted,只提计划=acknowledged,
  存在完全未响应链接=pending。⚠️ 五阶段表达式口径照抄
  inventory_router 缺货响应分析(搜 plan_air_expr),改那边记得同步这里。
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from ops_ledger.models import LedgerTicket

RISK_LEVELS = {"rescue", "next_wall", "declining", "hopeless"}
STATUS_RANK = {"pending": 0, "acknowledged": 1, "acted": 2}
PUHUO_DEADLINE_DAYS = 7    
RESTOCK_DEADLINE_DAYS = 3  


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _upsert(db, source: str, object_key: str, owner: Optional[str],
            week_start: date, deadline_days: int,
            evidence: Dict[str, Any], now: datetime) -> LedgerTicket:
    row = (db.query(LedgerTicket)
           .filter_by(source=source, object_key=object_key, week_start=week_start)
           .first())
    if row is None:
        row = LedgerTicket(
            source=source, object_key=object_key, owner_name=owner or "",
            week_start=week_start, issued_at=now,
            deadline_at=now + timedelta(days=deadline_days),
            status="pending", evidence=evidence, updated_at=now)
        db.add(row)
        db.flush()
    else:
        row.evidence = evidence  
        row.updated_at = now
    return row


def _advance(row: LedgerTicket, status: str, note: str, now: datetime) -> None:
    if STATUS_RANK.get(status, 0) > STATUS_RANK.get(row.status, 0):
        row.status = status
        if row.responded_at is None:
            row.responded_at = now
        row.response_note = (note or "")[:500]
        row.updated_at = now


def collect_puhuo(db, watch_rows: List[Dict[str, Any]], now: datetime) -> int:
    """预警需介入名单 → 工单;主管谈话留痕 → acted。返回本周工单数。"""
    ws = week_monday(now.date())
    for r in watch_rows:
        watch = r.get("watch") or {}
        if watch.get("level") not in RISK_LEVELS:
            continue
        _upsert(db, "puhuo_watch", str(r.get("operator_name")), r.get("leader"), ws,
                PUHUO_DEADLINE_DAYS,
                {"level": watch.get("level"), "reasons": watch.get("reasons"),
                 "talking_point": r.get("talking_point")}, now)
    tickets = db.query(LedgerTicket).filter_by(source="puhuo_watch", week_start=ws).all()
    for t in tickets:
        acted = db.execute(text(
            "SELECT action_text FROM puhuo_conversation_actions "
            "WHERE operator_name = :op AND created_at >= :since "
            "ORDER BY created_at DESC LIMIT 1"
        ), {"op": t.object_key, "since": t.issued_at}).first()
        if acted:
            _advance(t, "acted", f"主管已记录动作:{acted[0]}", now)
    return len(tickets)


def restock_status(counts: Dict[str, int]) -> str:
    if counts.get("not_responded", 0) > 0:
        return "pending"
    if counts.get("plan_only", 0) > 0:
        return "acknowledged"
    return "acted"


def collect_restock(db, business_conn, table: str, now: datetime) -> int:
    """最新快照日真实缺货(AI 建议>0)按运营聚合 → 工单 + 响应三级判定。"""
    latest = business_conn.execute(
        text(f"SELECT MAX(snapshot_date) FROM {table}")).scalar()
    if not latest:
        return 0
    ai = "(COALESCE(t.suggested_air_qty,0)+COALESCE(t.suggested_kahang_qty,0)+COALESCE(t.suggested_sea_qty,0))"
    stockout = "(COALESCE(t.fba_available,0) <= 0 AND COALESCE(t.sales_7d,0) > 0)"
    plan_air = "COALESCE(CAST(JSON_EXTRACT(t.payload_json,'$.planAirQty') AS SIGNED),0)"
    plan_sea = "COALESCE(CAST(JSON_EXTRACT(t.payload_json,'$.planSeaQty') AS SIGNED),0)"
    purchase = "COALESCE(CAST(JSON_EXTRACT(t.payload_json,'$.purchasePlanQty') AS SIGNED),0)"
    intransit = ("(COALESCE(t.inbound_air,0)+COALESCE(t.inbound_sea,0) > 0"
                 " OR COALESCE(t.inbound_air_ship_date,'') <> ''"
                 " OR COALESCE(t.inbound_sea_ship_date,'') <> '')")
    prep = f"(COALESCE(t.purchasing_qty,0) > 0 OR COALESCE(t.local_stock,0) > 0 OR {purchase} > 0)"
    plan = f"(COALESCE(t.plan_ship_date_text,'') <> '' OR {plan_air} > 0 OR {plan_sea} > 0)"
    rows = business_conn.execute(text(f"""
        SELECT t.operator_name AS operator_name,
          SUM(CASE WHEN {ai} > 0 AND {stockout} THEN 1 ELSE 0 END) AS stockout_n,
          SUM(CASE WHEN {ai} > 0 AND {stockout} AND {intransit} THEN 1 ELSE 0 END) AS intransit,
          SUM(CASE WHEN {ai} > 0 AND {stockout} AND NOT {intransit} AND {prep} THEN 1 ELSE 0 END) AS prep,
          SUM(CASE WHEN {ai} > 0 AND {stockout} AND NOT {intransit} AND NOT {prep} AND {plan} THEN 1 ELSE 0 END) AS plan_only,
          SUM(CASE WHEN {ai} > 0 AND {stockout} AND NOT {intransit} AND NOT {prep} AND NOT {plan} THEN 1 ELSE 0 END) AS not_responded
        FROM {table} t
        WHERE t.snapshot_date = :latest
          AND COALESCE(t.operator_name,'') <> '' AND t.operator_name <> '演示人员017'
        GROUP BY t.operator_name
        HAVING stockout_n > 0
    """), {"latest": latest}).mappings().all()
    ws = week_monday(now.date())
    made = 0
    for r in rows:
        counts = {k: int(r.get(k) or 0) for k in
                  ("stockout_n", "intransit", "prep", "plan_only", "not_responded")}
        row = _upsert(db, "restock", str(r["operator_name"]), str(r["operator_name"]),
                      ws, RESTOCK_DEADLINE_DAYS,
                      {"snapshot_date": str(latest), **counts}, now)
        status = restock_status(counts)
        if status != "pending":
            _advance(row, status,
                     f"快照侦测:在途{counts['intransit']}/备货{counts['prep']}/仅计划{counts['plan_only']}",
                     now)
        made += 1
    return made
