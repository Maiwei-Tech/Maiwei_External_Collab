"""数量依据：展示同一建议快照的事实，不另算备货量或把执行建议当计算证明。"""
import json
import math

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from restock_board.execution_advice import execution_fields

TABLE = "restock_suggestion_daily_snapshot"
CHANNELS = (("air", "空派"), ("kahang", "卡航"), ("sea", "海派"))

TASK_FIELDS = {
    "fba_available": "fba_available", "sales_14d": "sales_14d",
    "purchasing_signed": "purchasing_signed_qty", "gap_days": "gap_days",
}


def number(value):
    """未知不补零，非法数字不进入展示。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def _string(value):
    return str(value).strip() if value is not None else ""


def _display(value, unit=""):
    n = number(value)
    return f"{n:g}{unit}" if n is not None else "未记录"


def unavailable(note, status="unavailable"):
    return {"status": status, "note": note,
            "source": None, "facts": [], "channels": [], "actions": [], "issues": []}


def build_quantity_evidence(record):
    """只用白名单字段；execution-v1 是执行模型版本，不是备货计算规则版本。"""
    p = _object(record.get("payload_json"))
    source = {"table": TABLE, "snapshotId": record.get("id"),
              "snapshotDate": _string(record.get("snapshot_date"))[:10],
              "generatedAt": _string(record.get("generated_at")), "mode": "saved"}
    rows = []
    for key, label in CHANNELS:
        suffix = key.title()
        rows.append({"channel": label, "purchase": number(record.get(f"suggested_{key}_qty")),
                     "local": number(p.get(f"local{suffix}")),
                     "pendingPurchase": number(p.get(f"buy{suffix}")),
                     "pendingPlan": number(p.get(f"planBuy{suffix}"))})
    formal = [row["purchase"] for row in rows]
    issues = []
    if any(n is None or n < 0 or not n.is_integer() for n in formal):
        issues.append("新采购渠道数量缺失或格式异常，不能按零件处理。")
    elif number(record.get("suggested_total_qty")) != sum(formal):
        issues.append("新采购渠道之和与源快照合计不一致。")
    if any(n is not None and (n < 0 or not n.is_integer())
           for row in rows for key, n in row.items() if key != "channel"):
        issues.append("快照含无效的渠道数量，需核对数据。")
    fields = execution_fields(record)
    advice = fields["executionAdvice"]
    
    if advice:
        for row, (key, _) in zip(rows, CHANNELS):
            expected_local = 0 if p.get("local" + key.title()) == "" else row["local"]
            if (advice["procurement"]["formalChannels"][key] != row["purchase"]
                    or advice["shipping"]["localChannels"][key] != expected_local):
                issues.append("执行建议的渠道数量与正式快照不一致，已隐藏执行动作。")
                advice = None
                break
    elif fields["executionAdviceStatus"] != "not_generated":
        issues.append(fields["executionAdviceNote"])
    facts = [
        {"label": "采用销速", "value": _display(record.get("daily_sales"), " 件/天")},
        {"label": "销速来源 / 窗口", "value": " · ".join(filter(None, [
            _string(p.get("rateSrc")), _string(p.get("rateWindow"))])) or "未记录"},
        {"label": "FBA 可售 / 预留", "value": " / ".join(
            _display(record.get(k), " 件") for k in ("fba_available", "fba_reserved"))},
        {"label": "在途空派 / 慢通道", "value": " / ".join(
            _display(record.get(k), " 件") for k in ("inbound_air", "inbound_sea"))},
        {"label": "渠道待核在途", "value": _display(p.get("inboundUnknown"), " 件（到货时间待确认）")},
        {"label": "本地仓 / 可分配", "value": f"{_display(record.get('local_stock'), ' 件')} / {_display(p.get('freeLocal'), ' 件')}"},
        {"label": "已提空派 / 慢通道计划", "value": " / ".join(
            _display(p.get(k), " 件") for k in ("planAirQty", "planSeaQty"))},
        {"label": "采购中 / 已签收", "value": " / ".join(
            _display(record.get(k), " 件") for k in ("purchasing_qty", "purchasing_signed_qty"))},
        {"label": "已提采购计划", "value": _display(p.get("purchasePlanQty"), " 件")},
        {"label": "断货缺口", "value": f"{_display(record.get('gap_days'), ' 天')} / {_display(record.get('gap_qty'), ' 件')}（不等于最终建议量）"},
        {"label": "上游原始处理判断", "value": _string(p.get("rawSt")) or "未记录"},
        {"label": "最终备货方式", "value": _string(record.get("restock_method")) or "未记录"},
    ]
    return {"status": "conflict" if issues else "partial",
            "note": "数量直接采用上游备货建议，以下展示对应数据供核对，不在门户重新计算。",
            "source": source, "facts": facts, "channels": rows,
            "actions": advice["actions"] if advice else [],
            "issues": issues + ([item["message"] for item in advice["issues"]] if advice else [])}


def evidence_matches_task(record, saved):
    """旧任务回查只认原日期、原 offer 和已冻结事实；拒绝把新快照嫁接到旧数量。"""
    pairs = (("shop", "store"), ("asin", "asin"), ("seller_sku", "seller_sku"),
             ("local_sku", "local_sku"), ("snapshot_date", "snapshot_date"))
    if any(_string(record.get(a)).casefold() != _string(saved.get(b)).casefold() for a, b in pairs):
        return False
    p = _object(record.get("payload_json"))
    for key, _ in CHANNELS:
        local = p.get("local" + key.title())
        
        if (number(record.get(f"suggested_{key}_qty")) != number((saved.get("buy") or {}).get(key))
                or number(0 if local == "" else local) != number((saved.get("local") or {}).get(key))):
            return False
    for group in ("buy", "local"):
        values = [number((saved.get(group) or {}).get(k)) for k, _ in CHANNELS]
        if None in values or sum(values) != number(saved.get(group + "_total")):
            return False
    for key, column in TASK_FIELDS.items():
        if key in saved and number(record.get(column)) != number(saved[key]):
            return False
    for key, column in (("restock_method", "restock_method"), ("bridge_state", "bridge_state"),
                        ("stockout_date", "stockout_date_text"), ("earliest_supply", "earliest_supply_text")):
        if key in saved and _string(record.get(column)) != _string(saved[key]):
            return False
    for key, columns in (("transit", ("inbound_air", "inbound_sea")),
                         ("buying", ("purchasing_qty", "purchasing_signed_qty"))):
        values = [number(record.get(c)) for c in columns]
        if key == "transit" and "transit_unknown" in saved:
            unknown = number(p.get("inboundUnknown")) or 0
            if unknown != number(saved["transit_unknown"]):
                return False
            values.append(unknown)
        if key in saved and (None in values or sum(values) != number(saved[key])):
            return False
    return True


def task_quantity_evidence(saved):
    """新任务读已保存证据；旧任务只读精确历史行，不更新任务、不回退今天。"""
    if isinstance(saved.get("quantity_evidence"), dict):
        return saved["quantity_evidence"]
    if not saved.get("in_snapshot") or not all(saved.get(k) for k in ("snapshot_date", "store", "asin", "seller_sku")):
        return unavailable("任务没有对应的建议快照，数量依据待核。")
    from mwkj2_api.inventory_router import _get_engine
    try:
        with _get_engine().connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            records = conn.execute(text(f"""
                SELECT /*+ MAX_EXECUTION_TIME(3000) */ * FROM {TABLE}
                WHERE snapshot_date=:day AND shop=:shop AND asin=:asin AND seller_sku=:sku LIMIT 2
            """), {"day": saved["snapshot_date"], "shop": saved["store"],
                   "asin": saved["asin"], "sku": saved["seller_sku"]}).mappings().all()
    except SQLAlchemyError:
        return unavailable("原建议快照暂时读取失败，请稍后重试；任务和执行进度仍可查看。")
    if len(records) != 1:
        return unavailable("原日期未找到唯一的建议快照，不能借用其他日期或产品的数据。")
    if not evidence_matches_task(records[0], saved):
        return unavailable("原日期快照与任务保存的数量或事实不一致，已停止拼接依据，请核对快照是否被重跑覆盖。", "conflict")
    result = build_quantity_evidence(records[0])
    result["source"]["mode"] = "historical_lookup"
    result["note"] = "按任务原日期回查，已核对任务保存的数量和事实；旧任务未保存完整生成版本。" + result["note"]
    return result
