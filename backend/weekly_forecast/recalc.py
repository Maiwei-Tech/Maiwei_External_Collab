"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from weekly_forecast import actuals, weeks
from weekly_forecast.schema import TABLE_CELL, TABLE_UNIT

_UPSERT = text(f"""
    INSERT INTO {TABLE_CELL}
        (week_start, platform, group_name, unit_id,
         actual_amount, actual_purchase_qty, actual_synced_at)
    VALUES (:week_start, :platform, :group_name, :unit_id, :amount, :qty, NOW())
    ON DUPLICATE KEY UPDATE
        unit_id             = VALUES(unit_id),
        actual_amount       = VALUES(actual_amount),
        actual_purchase_qty = VALUES(actual_purchase_qty),
        actual_synced_at    = NOW()
""")


def last_week_start(today: Optional[date] = None) -> date:
    """今天所在周的**上一周**周一。周一跑 → 得到上周一。"""
    from datetime import timedelta
    return weeks.week_start_of(today or date.today()) - timedelta(days=weeks.WEEK_LEN_DAYS)


def recalc_week(engine: Any, week_start: date, *, dry_run: bool = False) -> Dict[str, Any]:
    """回算某一周所有在用单元的实际值。"""
    ws = weeks.week_start_of(week_start)
    we = weeks.week_end_of(ws)
    with engine.connect() as conn:
        units = [dict(r) for r in conn.execute(text(
            f"SELECT id, platform, group_name, match_kind, match_target, warehouse, "
            f"       auto_actual, count_in_total "
            f"FROM {TABLE_UNIT} WHERE active = 1 ORDER BY sort_order, id")).mappings()]

    rows: List[Dict[str, Any]] = []
    failed: List[Dict[str, str]] = []
    manual: List[str] = []
    for u in units:
        
        
        if not int(u.get("auto_actual") or 0):
            manual.append(f'{u["platform"]}/{u["group_name"]}')
            continue
        try:
            got = actuals.compute_actual(
                engine, u["match_kind"], u["match_target"], ws, we,
                warehouse=u.get("warehouse"))
        except Exception as exc:
            
            failed.append({"unit": f'{u["platform"]}/{u["group_name"]}',
                           "why": str(exc)[:120]})
            continue
        rows.append({
            "week_start": ws, "platform": u["platform"], "group_name": u["group_name"],
            "unit_id": u["id"], "amount": got["amount"], "qty": got["purchase_qty"],
            "orders": got.get("orders", 0),
            
            
            "in_total": bool(int(u.get("count_in_total", 1) or 0)),
        })

    
    total = actuals.week_total(engine, ws, we)
    counted = [r for r in rows if r["in_total"]]
    shown_only = [f'{r["platform"]}/{r["group_name"]}' for r in rows if not r["in_total"]]
    summed = round(sum(r["amount"] for r in counted), 2)
    
    
    
    cov = actuals.build_coverage(engine, units)
    hit = actuals.covered_total(engine, ws, we, cov)   
    miss = actuals.unattributed(engine, ws, we, cov)
    missed_amount = round(sum(m["amount"] for m in miss), 2)

    summary = {
        "weekStart": ws.isoformat(),
        "weekEnd": we.isoformat(),
        "weekLabel": weeks.iso_week_label(ws),
        "units": len(units),
        "computed": len(rows),
        "failed": failed,
        "manualOnly": manual,
        "showOnly": shown_only,          
        "totalAmount": summed,
        "totalQty": sum(r["qty"] for r in counted),
        "nonZero": sum(1 for r in rows if r["amount"] or r["qty"]),
        
        
        
        "reconcile": {
            "weekTotalAmount": total["amount"],
            "weekTotalOrders": total["orders"],
            "coveredAmount": hit["amount"],
            "coveredOrders": hit["orders"],
            "sumOfUnits": summed,
            "duplicatedAmount": round(summed - hit["amount"], 2),
            "unattributedAmount": missed_amount,
            "unattributedTop": miss[:10],
            "diff": round(summed - total["amount"], 2),
            "diffPct": round((summed - total["amount"]) / total["amount"] * 100, 1)
                       if total["amount"] else None,
            
            "closureResidual": round(hit["amount"] + missed_amount - total["amount"], 2),
            
            "overlaps": actuals.detect_overlaps(engine, units),
        },
    }
    if dry_run:
        summary["dryRun"] = True
        summary["sample"] = [
            {k: r[k] for k in ("platform", "group_name", "amount", "qty", "orders")}
            for r in sorted(rows, key=lambda x: -x["amount"])[:8]
        ]
        return summary

    with engine.begin() as conn:
        for r in rows:
            conn.execute(_UPSERT, r)
    summary["written"] = len(rows)
    return summary


def run_weekly_job(engine: Any, *, dry_run: bool = False,
                   today: Optional[date] = None) -> Dict[str, Any]:
    """定时任务入口:算上一周。返回 dict → 会被 scheduler 写进运行日志的 details。"""
    return recalc_week(engine, last_week_start(today), dry_run=dry_run)
