
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import collections
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple


def _as_date(v: Any) -> Optional[date]:
    """See the collaboration README for environment and data scope."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:len(fmt) + 2].strip(), fmt).date()
        except ValueError:
            continue
    try:                                   
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None






def load_overrides(db) -> Dict[str, Dict[str, Any]]:
    """{tracking_no: {...}}。db 是**门户 PG** 的 Session。

    表不存在时返回空 dict —— 迁移还没跑的环境不该因此整个看板打不开。
    """
    if db is None:
        return {}
    try:
        from sqlalchemy import select
        from product_lifecycle.models import LogisticsVerify
        stmt = select(LogisticsVerify).where(LogisticsVerify.active.is_(True))
        out = {}
        for o in db.execute(stmt).scalars():
            out[str(o.tracking_no).strip()] = {
                "sign_date": o.sign_date,
                "days_override": o.days_override,
                "conflict": bool(o.conflict),
                "raw_sign_date": o.raw_sign_date,
                "by": o.uploaded_by_name,
                "at": o.created_at,
                "source_file": o.source_file,
            }
        return out
    except Exception as e:                                    # noqa: BLE001
        print(f"[logistics_verify] 读人工校验值跳过(不阻断看板):{type(e).__name__}: {e}")
        return {}


def apply_overrides(rows: List[Dict[str, Any]],
                    overrides: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """把人工值合进 load_rows 出来的行。**原地改 rows**,返回一份合并报告。

    ★ 只补**空缺**,不覆盖已有值。库里已经有签收日期而人工值不同 → 记 conflict,
      原值保持不动。改历史数据得有人显式决定,不能靠上传一个文件顺手完成。
    """
    filled = conflicts = confirmed = 0
    conflict_rows: List[Dict[str, Any]] = []
    rejected_rows: List[Dict[str, Any]] = []
    for r in rows:
        ov = overrides.get((r.get("tracking_no") or "").strip())
        if not ov:
            continue
        sign = ov.get("sign_date")
        sign_s = sign.isoformat() if hasattr(sign, "isoformat") else str(sign)
        if r.get("sign_date"):
            
            if str(r["sign_date"]) != sign_s:
                conflicts += 1
                r["verify_conflict"] = True
                conflict_rows.append({
                    "tracking_no": r.get("tracking_no"),
                    "carrier": r.get("carrier"), "channel": r.get("channel"),
                    "in_db": r["sign_date"], "uploaded": sign_s,
                    "by": ov.get("by"), "source_file": ov.get("source_file"),
                })
            else:
                confirmed += 1
                r["verified"] = True
            continue
        
        r["sign_date"] = sign_s
        r["verified"] = True
        r["verify_by"] = ov.get("by")
        calc = None
        if r.get("ship_date"):
            a, b = _as_date(sign_s), _as_date(r["ship_date"])
            calc = (a - b).days if (a and b) else None
        days = calc if (calc is not None and 0 < calc < 200) else ov.get("days_override")
        if days and 0 < days < 200:
            r["days"] = days
            r["days_source"] = "人工校验"
        else:
            
            
            
            
            
            
            
            r["verify_days_rejected"] = calc
            rejected_rows.append({
                "tracking_no": r.get("tracking_no"),
                "carrier": r.get("carrier"), "channel": r.get("channel"),
                "ship_date": r.get("ship_date"), "sign_date": sign_s,
                "days": calc,
                "why": ("发货日晚于签收日" if (calc is not None and calc <= 0)
                        else "间隔 %s 天,超出 200 天上限" % calc
                        if calc is not None else "这一票没有发货日期,算不出天数"),
            })
        filled += 1
    return {"filled": filled, "conflicts": conflicts, "confirmed": confirmed,
            "conflict_rows": conflict_rows,
            
            "days_rejected": len(rejected_rows), "rejected_rows": rejected_rows}






def gap_report(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """签收数据缺口的全景。给校验页当首屏。"""
    total = len(rows)
    missing = [r for r in rows if not r.get("sign_date")]
    
    
    no_track = [r for r in missing if not (r.get("tracking_no") or "").strip()]

    by_channel = collections.defaultdict(lambda: {"total": 0, "missing": 0, "no_track": 0})
    for r in rows:
        k = (r.get("carrier") or "未填", r.get("channel") or "未填")
        by_channel[k]["total"] += 1
        if not r.get("sign_date"):
            by_channel[k]["missing"] += 1
            if not (r.get("tracking_no") or "").strip():
                by_channel[k]["no_track"] += 1

    channels = []
    for (carrier, channel), v in by_channel.items():
        if not v["missing"]:
            continue
        channels.append({
            "carrier": carrier, "channel": channel,
            "shipments": v["total"], "missing": v["missing"],
            "missing_no_tracking": v["no_track"],
            "fixable_by_upload": v["missing"] - v["no_track"],
            "missing_pct": round(100.0 * v["missing"] / v["total"], 1),
        })
    channels.sort(key=lambda x: -x["missing"])

    return {
        "shipments": total,
        "missing_sign": len(missing),
        "missing_pct": round(100.0 * len(missing) / total, 1) if total else 0,
        "missing_no_tracking": len(no_track),
        "fixable_by_upload": len(missing) - len(no_track),
        "verified": sum(1 for r in rows if r.get("verified")),
        "conflicts": sum(1 for r in rows if r.get("verify_conflict")),
        
        
        "days_rejected": sum(1 for r in rows if r.get("verify_days_rejected") is not None
                             or (r.get("verified") and not r.get("days"))),
        "channels": channels,
        
        "note": ("缺签收日期 =「还没签收」和「签收了但没登记」两种混在一起,库里分不开。"
                 "补上之后时效和准时率才算得准。"
                 f"其中 {len(no_track)} 票**连运单号都没有**,靠上传单号补不了,"
                 "要按批次号补录。"),
    }


def starved_channels(profiles: List[Dict[str, Any]], min_sample: int = 5
                     ) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    out = []
    for p in profiles:
        n, d = p.get("shipments") or 0, p.get("days_samples") or 0
        if n >= min_sample and d < min_sample:
            out.append({
                "carrier": p.get("carrier"), "channel": p.get("channel"),
                "country": p.get("country"),
                "shipments": n, "days_samples": d, "need": min_sample - d,
            })
    out.sort(key=lambda x: -x["shipments"])
    return out


def thin_evidence(profiles: List[Dict[str, Any]], ratio: float = 0.5
                  ) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    out = []
    for p in profiles:
        n, d = p.get("shipments") or 0, p.get("days_samples") or 0
        if d and n and d >= 5 and d < n * ratio:
            out.append({
                "carrier": p.get("carrier"), "channel": p.get("channel"),
                "country": p.get("country"), "shipments": n, "days_samples": d,
                "coverage_pct": round(100.0 * d / n, 1),
            })
    out.sort(key=lambda x: x["coverage_pct"])
    return out






def import_verified(db, mysql_engine, shipments: Iterable[Dict[str, Any]], *,
                    source_file: str = "", user_id=None, user_name: str = "",
                    ) -> Dict[str, Any]:
    """把解析好的上传数据写进 logistics_verify。

    shipments 用 tracking_import.parse_export 的输出格式:
      [{"trackingNo": ..., "deliveredAt": ..., "transitDays": ...}, ...]

    ★ 不 commit —— 事务边界由调用方(路由)决定。
    """
    from sqlalchemy import bindparam, select, text
    from product_lifecycle.models import LogisticsVerify
    from product_lifecycle.services import logistics_stats as stats

    incoming: Dict[str, Tuple[date, Optional[int]]] = {}
    no_date: List[str] = []
    for s in shipments:
        no = str(s.get("trackingNo") or "").strip()
        if not no:
            continue
        d = _as_date(s.get("deliveredAt"))
        if not d:
            no_date.append(no)
            continue
        incoming[no] = (d, s.get("transitDays"))
    if not incoming:
        return {"matched": 0, "unknown": [], "no_date": no_date,
                "created": 0, "updated": 0, "conflicts": 0,
                "error": "文件里没有一行带得出签收日期 —— "
                         "需要一列表头含「签收时间 / 签收日期 / delivered」"}

    
    nos = list(incoming)
    sql = text("SELECT tracking_no, sign_date, carrier, channel, shipment_no "
               "FROM logistics_plan WHERE tracking_no IN :nos") \
        .bindparams(bindparam("nos", expanding=True))
    known: Dict[str, Dict[str, Any]] = {}
    with mysql_engine.connect() as conn:
        for r in conn.execute(sql, {"nos": nos}).mappings():
            known[str(r["tracking_no"]).strip()] = dict(r)
    unknown = [n for n in nos if n not in known]

    created = updated = conflicts = 0
    for no, (d, days) in incoming.items():
        if no not in known:            
            continue
        plan = known[no]
        raw = stats.parse_sign_date(plan.get("sign_date"))
        is_conflict = bool(raw and raw != d)
        if is_conflict:
            conflicts += 1
        obj = db.execute(select(LogisticsVerify).where(
            LogisticsVerify.tracking_no == no)).scalars().first()
        if obj is None:
            obj = LogisticsVerify(tracking_no=no)
            db.add(obj)
            created += 1
        else:
            updated += 1
        obj.sign_date = d
        obj.days_override = days if (days and 0 < days < 200) else None
        obj.raw_sign_date = raw
        obj.conflict = is_conflict
        obj.carrier = (plan.get("carrier") or "").strip() or None
        obj.channel = (plan.get("channel") or "").strip() or None
        obj.shipment_no = (plan.get("shipment_no") or "").strip() or None
        obj.source = "warehouse_upload"
        obj.source_file = (source_file or "")[:255] or None
        obj.active = True
        obj.uploaded_by = user_id
        obj.uploaded_by_name = (user_name or "")[:64] or None

    return {"matched": len(nos) - len(unknown), "unknown": unknown,
            "no_date": no_date, "created": created, "updated": updated,
            "conflicts": conflicts}
