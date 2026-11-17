"""Read existing clearance evidence for ACL-filtered diagnostic rows.

No connections, schema changes, writes, or remote calls are made here. Human
``note`` is never read or changed. Price history has no ASIN: attribute it only
through an unambiguous clearance-item interval for the exact shop and seller SKU.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re

from sqlalchemy import text


BATCH_SIZE = 200
ROW_LIMIT = 10000
SUFFIX = "（程序执行）"
SOURCES = ("clearance_item", "ad_ops_price_log", "clearance_exec_state", "clearance_action")
_FIELDS = {
    "clearance_item": "id, shop, seller_sku, asin, entered_at, closed_at",
    "ad_ops_price_log": "id, shop_name AS shop, seller_sku, change_date, currency, action, "
                        "before_price, after_price, verified, verified_price, verified_at, reason, created_at",
    "clearance_exec_state": "id, shop, seller_sku, item_id, check1_at, check1_defects, "
                            "check2_at, check2_defects, ads_rounds, ads_last_at, ads_done_at, "
                            "ads_plan_json, hold_reason, updated_at",
    "clearance_action": "id, shop, seller_sku, item_id, action, decided_by, status, created_at",
}
_ACTION_NAMES = {
    "freeze_inbound": "冻结补货", "cut_price": "人工降价", "halt_ads": "广告处理",
    "build_removal": "移除/清货审核", "drop_review": "弃置评估",
    "fix_listing": "Listing修复", "chase": "清仓跟进",
}
_ACTION_STATES = {"open": "待认领", "acked": "已认领", "overdue": "已超期",
                  "done": "已标记完成", "cancelled": "已取消"}


def _s(value):
    return str(value or "").strip()


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _stamp(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    raw = _s(value)
    try:
        datetime.fromisoformat(raw)
        return raw
    except ValueError:
        return ""


def _number(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() and n > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _json(value, expected):
    try:
        result = json.loads(value) if isinstance(value, str) else value
        return result if isinstance(result, expected) else None
    except (ValueError, TypeError):
        return None


def _event(key, at, kind, status, detail):
    stamp = _stamp(at)
    if not stamp:
        return None
    return {"id": key, "at": stamp, "kind": kind, "status": status,
            "text": stamp + " · " + detail + SUFFIX}


def _query(conn, source, keys):
    """Only constant identifiers enter SQL; even SKU quotes are bound values."""
    params, clauses = {}, []
    for i, (sid, shop, sku, _asin) in enumerate(keys):
        params.update({f"shop{i}": shop, f"sku{i}": sku})
        if source == "identity":
            params[f"sid{i}"] = sid
            clauses.append(f"(s.sid=:sid{i} AND s.Shop_Name=:shop{i} AND l.seller_sku=:sku{i})")
        else:
            shop_col = "shop_name" if source == "ad_ops_price_log" else "shop"
            clauses.append(f"({shop_col}=:shop{i} AND seller_sku=:sku{i})")
    if source == "identity":
        sql = "SELECT s.sid, s.Shop_Name AS shop, l.seller_sku, l.asin FROM listing l " \
              "JOIN amz_shop_list s ON s.sid=l.sid WHERE "
    else:
        sql = "SELECT " + _FIELDS[source] + " FROM " + source + " WHERE "
    sql += " OR ".join(clauses) + f" LIMIT {ROW_LIMIT + 1}"
    rows = [dict(row) for row in conn.execute(text(sql), params).mappings().all()]
    if len(rows) > ROW_LIMIT:
        raise ValueError("bounded clearance source limit exceeded")
    return rows


def _price_event(row):
    
    
    if not _s(row.get("reason")).startswith("【清仓流水线"):
        return None
    action = row.get("action")
    if action not in ("price_cut", "price_cut_failed"):
        return None
    before, after, verified = (_number(row.get(k)) for k in
                               ("before_price", "after_price", "verified_price"))
    currency = _s(row.get("currency"))
    currency = currency if re.fullmatch(r"[A-Z]{3}", currency) else "原币"
    values = f"{currency} {before:.2f} → {after:.2f}" if before and after else "金额待核验"
    good = (action == "price_cut" and str(row.get("verified")) == "1" and
            before is not None and after is not None and after < before and
            verified == after and bool(_stamp(row.get("verified_at"))))
    if good:
        status, detail, at = "confirmed", "清仓改价已回读确认（历史执行记录）：" + values, row["verified_at"]
    elif action == "price_cut_failed":
        status, detail, at = "blocked", "清仓改价执行受阻，未确认生效", row.get("created_at")
    else:
        status, detail, at = "pending", "清仓改价待核验：" + values, row.get("created_at")
    return _event("clearance-price:" + str(row["id"]), at or row.get("change_date"),
                  "price", status, detail)


def _confirmed_changes(entities):
    """Summarize only confirmed decreases, never infer who performed the write."""
    labels = {"campaign": "预算", "group": "广告组默认竞价",
              "target": "投放竞价", "keyword": "关键词竞价"}
    grouped = {}
    for entity in entities:
        before, target = _number(entity.get("before")), _number(entity.get("target"))
        if before is not None and target is not None and target < before:
            key = (entity["kind"], before, target)
            grouped[key] = grouped.get(key, 0) + 1
    ordered = sorted(grouped, key=lambda key: (tuple(labels).index(key[0]), key[1], key[2]))
    parts = [f"{labels[kind]} {before:.2f}→{target:.2f}（{grouped[(kind, before, target)]}项）"
             for kind, before, target in ordered[:3]]
    if len(ordered) > 3:
        parts.append(f"另{sum(grouped[key] for key in ordered[3:])}项有降幅的确认记录")
    return "；回读确认值：" + "、".join(parts) if parts else ""


def _state_events(row):
    events, rid, sku = [], str(row["id"]), _s(row.get("seller_sku"))
    for n in (1, 2):
        at = row.get(f"check{n}_at")
        if not at:
            continue
        defects = _json(row.get(f"check{n}_defects"), list)
        valid = defects is not None and all(isinstance(d, dict) and d.get("code") and
                                           d.get("severity") in ("red", "yellow") for d in defects)
        if not valid:
            status, detail = "pending", f"第{n}轮Listing检查记录待核验"
        elif any(d["code"] == "fetch_error" for d in defects):
            status, detail = "blocked", f"第{n}轮Listing官方读取失败，检查未完成"
        else:
            reds = sum(d["severity"] == "red" for d in defects)
            status = "confirmed"
            detail = f"第{n}轮Listing官方检查完成：" + (
                f"发现{reds}项红色缺陷、{len(defects) - reds}项其他缺陷" if defects else "未发现检查项缺陷")
        events.append(_event(f"clearance-state:{rid}:check{n}", at, "listing_check", status, detail))

    raw = row.get("ads_plan_json")
    plan = _json(raw, dict)
    if raw or row.get("ads_done_at") or row.get("ads_last_at"):
        entities = plan.get("entities") if plan else None
        number = plan.get("round") if plan else None
        valid = (plan is not None and type(plan.get("version")) is int and plan["version"] == 1 and type(number) is int and
                 number in (1, 2) and isinstance(entities, list) and bool(entities))
        seen = set()
        if valid:
            for entity in entities:
                if not isinstance(entity, dict):
                    valid = False
                    break
                identity = (entity.get("kind"), _s(entity.get("id")))
                before, target = _number(entity.get("before")), _number(entity.get("target"))
                if (identity[0] not in ("campaign", "group", "target", "keyword") or
                        not identity[1].isdigit() or identity in seen or
                        not isinstance(entity.get("skus"), list) or sku not in entity["skus"] or
                        entity.get("round") != number or before is None or target is None or target > before):
                    valid = False
                    break
                seen.add(identity)
        at = row.get("ads_last_at") or row.get("ads_done_at") or row.get("updated_at")
        if not valid:
            status, detail = "pending", "清仓广告执行记录待核验，尚不能确认本轮完成"
        else:
            at = plan.get("created_at") or at
            confirmed = [e for e in entities if e.get("status") == "success" and
                         not e.get("error") and _stamp(e.get("completed_at"))]
            if (len(confirmed) == len(entities) and plan.get("status") == "completed" and
                    str(row.get("ads_rounds")) == str(number) and
                    _stamp(row.get("ads_last_at"))):
                status, at = "confirmed", row["ads_last_at"]
                detail = f"第{number}轮清仓广告已完成Amazon回读核验（{len(entities)}项）"
                if all(_number(e["before"]) == _number(e["target"]) for e in entities):
                    detail += "，记录目标与调整前值相同，无新增降幅"
                detail += _confirmed_changes(confirmed)
            elif confirmed:
                status, at = "partial", max(_stamp(e["completed_at"]) for e in confirmed)
                detail = f"第{number}轮清仓广告部分完成：{len(confirmed)}/{len(entities)}项已回读确认，其余待核验或受阻"
                detail += _confirmed_changes(confirmed)
            else:
                status = "blocked" if any(e.get("error") for e in entities) else "pending"
                if status == "blocked":
                    at = row.get("updated_at") or at
                detail = f"第{number}轮清仓广告" + ("执行受阻，尚未确认完成" if status == "blocked" else "计划待执行或核验")
        events.append(_event(f"clearance-state:{rid}:ads:{number or 'legacy'}", at, "ads", status, detail))
    if _s(row.get("hold_reason")):
        
        events.append(_event(f"clearance-state:{rid}:hold", row.get("updated_at"), "hold", "blocked",
                             "清仓流程暂缓，等待资格或执行条件复核"))
    return [event for event in events if event]


def _action_event(row):
    name, state = _ACTION_NAMES.get(row.get("action")), _ACTION_STATES.get(row.get("status"))
    if not name or not state or row.get("decided_by") not in ("system", "clearance_exec", "clearance_sync"):
        return None
    
    detail = f"已创建清仓{name}工单，当前{state}"
    if row.get("action") in ("build_removal", "drop_review"):
        detail += "；仅为人工审核/处理记录，未据此确认已弃置"
    elif row.get("status") == "done":
        detail += "；实际效果未在此核验"
    status = "blocked" if row.get("status") in ("cancelled", "overdue") else "pending"
    return _event("clearance-action:" + str(row["id"]), row.get("created_at"), "work_order", status, detail)


def attach_clearance_program_notes(conn, items):
    """Attach independent programNotes; return a safe availability summary.

    Input must already be ACL-filtered and contain sid/shop/sellerSku/asin.
    programNotesStatus describes source availability, while event.status describes
    execution evidence. Empty available notes means no attributable events found.
    Missing identity/table, query limits and query failures never mean no actions.
    """
    keyed, all_missing = {}, set()
    for item in items:
        item["programNotes"] = []
        item["programNotesStatus"] = "unavailable"
        item["programNotesUnavailableSources"] = []
        key = tuple(_s(item.get(k)) for k in ("sid", "shop", "sellerSku", "asin"))
        if not all(key) or not key[0].isdigit() or not re.fullmatch(r"[A-Z0-9]{10}", key[3]):
            item["programNotesUnavailableSources"] = ["identity"]
            all_missing.add("identity")
        else:
            keyed.setdefault(key, []).append(item)

    keys = sorted(keyed)
    for offset in range(0, len(keys), BATCH_SIZE):
        batch = keys[offset:offset + BATCH_SIZE]
        missing = {key: set() for key in batch}
        notes = {key: {} for key in batch}
        try:
            identities = _query(conn, "identity", batch)
            actual = {}
            for row in identities:
                pair = tuple(_s(row.get(k)) for k in ("sid", "shop", "seller_sku"))
                actual.setdefault(pair, set()).add(_s(row.get("asin")))
            valid = [key for key in batch if actual.get(key[:3]) == {key[3]}]
        except Exception:
            valid = []
        for key in set(batch) - set(valid):
            missing[key].add("identity")

        rows_by_source = {}
        for source in SOURCES:
            if not valid:
                break
            try:
                rows_by_source[source] = _query(conn, source, valid)
            except Exception:
                for key in valid:
                    missing[key].add(source)
        anchors = rows_by_source.get("clearance_item", [])
        for key in valid:
            _sid, shop, sku, asin = key
            own = lambda r: _s(r.get("shop")) == shop and _s(r.get("seller_sku")) == sku
            history = [r for r in anchors if own(r)]
            item_ids = {_s(r.get("id")) for r in history if _s(r.get("asin")) == asin and r.get("id")}
            if "clearance_item" in missing[key]:
                continue  
            for source, rows in rows_by_source.items():
                if source == "clearance_item":
                    continue
                for row in rows:
                    if not own(row) or not row.get("id"):
                        continue
                    if source == "ad_ops_price_log":
                        event = _price_event(row)
                        if not event:
                            continue
                        day = _day(row.get("change_date"))
                        matches = [r for r in history if day and _day(r.get("entered_at")) and
                                   _day(r["entered_at"]) <= day and
                                   (not r.get("closed_at") or (_day(r["closed_at"]) and day <= _day(r["closed_at"])))]
                        if not matches or {_s(r.get("asin")) for r in matches} != {asin}:
                            missing[key].add("price_identity")
                            continue
                        events = [event]
                    else:
                        if _s(row.get("item_id")) not in item_ids:
                            
                            if not any(_s(r.get("id")) == _s(row.get("item_id")) for r in history):
                                missing[key].add("event_identity")
                            continue
                        events = _state_events(row) if source == "clearance_exec_state" else [_action_event(row)]
                    for event in events:
                        if event:
                            notes[key][event["id"]] = event
            
            

        for key in batch:
            unavailable = sorted(missing[key])
            all_missing.update(unavailable)
            status = ("unavailable" if "identity" in missing[key] or "clearance_item" in missing[key]
                      or all(source in missing[key] for source in SOURCES[1:])
                      else "partial" if unavailable else "available")
            ordered = sorted(notes[key].values(), key=lambda event: (event["at"], event["id"]))
            for item in keyed[key]:
                item["programNotes"] = deepcopy(ordered)
                item["programNotesStatus"] = status
                item["programNotesUnavailableSources"] = unavailable[:]
    statuses = {item["programNotesStatus"] for item in items}
    overall = ("unavailable" if statuses == {"unavailable"} else
               "partial" if statuses - {"available"} else "available")
    return {"status": overall, "unavailableSources": sorted(all_missing)}
