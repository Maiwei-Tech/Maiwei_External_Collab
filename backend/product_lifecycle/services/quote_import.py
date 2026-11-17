"""报价草稿、核对与发布。只写 Portal；发布版本按日期读取，不启动后台任务。"""
from __future__ import annotations

import copy
import datetime as dt
import re
import uuid
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy import select

from product_lifecycle.models import LogisticsQuote
from product_lifecycle.quote_import_models import QuoteImport, QuoteLayout, QuoteVersion
from product_lifecycle.services.quote_recognition import digest

TEXT_FIELDS = ("country", "channel", "origin", "destination", "cargo", "tax", "transport", "currency", "currency_ref", "unit",
               "effective_from", "aging_text", "volumetric_divisor", "fees_note", "terms", "adjustment", "delta", "manual_reason")
CURRENCIES = {"CNY", "USD", "EUR", "GBP", "AUD", "CAD", "JPY", "HKD"}
UNITS = {"kg", "m³", "票", "件"}


def now():
    return dt.datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)


def normalize_row(raw: dict) -> dict:
    row = {key: str(raw.get(key) or "").strip() for key in TEXT_FIELDS}
    row.update(id=str(raw.get("id") or uuid.uuid4().hex), target_id=raw.get("target_id"),
               confirmed=raw.get("confirmed") is True, suspended=raw.get("suspended") is True,
               replace_manual=raw.get("replace_manual") is True,
               source_refs=[str(v) for v in raw.get("source_refs", [])][:100],
               questions=[str(v) for v in raw.get("questions", [])][:30],
               tiers=[{"tier": str(t.get("tier") or "").strip(), "price": str(t.get("price") if t.get("price") is not None else "").strip(),
                       "price_ref": str(t.get("price_ref") or "").strip()} for t in raw.get("tiers", []) if isinstance(t, dict)])
    if len(row["tiers"]) > 100 or any(len(value) > 20000 for value in row.values() if isinstance(value, str)):
        raise ValueError("单条报价内容过长，请拆分渠道")
    return row


def channel_name(row):
    
    return row["channel"] + "".join(f" · {label}:{row[key]}" for key, label in
                                   (("origin", "始发"), ("destination", "目的范围"), ("cargo", "货型"), ("tax", "税务")) if row.get(key))


def base_snapshot(obj):
    return {"id": obj.id, "country": obj.country, "carrier": obj.carrier, "channel": obj.channel,
            "priority_mode": obj.priority_mode or "", "quote_raw": obj.effective_quote,
            "quote_excel": obj.quote_raw or "", "quote_override": obj.quote_override or "",
            "is_manual": obj.is_manual, "quote_is_image": bool(obj.quote_is_image) and not obj.is_manual,
            "tiers": obj.tiers_json or [], "aging_text": obj.aging_text or "",
            "quote_date": obj.quote_date.isoformat() if obj.quote_date else "",
            "note": obj.note or "", "remark": obj.remark or "", "active": bool(obj.active),
            "source_file": obj.source_file or "", "transport_override": obj.transport_override or "",
            "suspended": bool(obj.suspended)}


def versions(db, quote_id):
    return list(db.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote_id)
                          .order_by(QuoteVersion.effective_from, QuoteVersion.id)).scalars())


def current_snapshot(db, obj, on=None):
    on = on or now().date()
    eligible = [v for v in versions(db, obj.id) if v.effective_from <= on] if obj.has_versions else []
    return copy.deepcopy(eligible[-1].snapshot) if eligible else base_snapshot(obj)


def fingerprint(db, obj):
    if obj is None:
        return "new"
    return digest({"base": base_snapshot(obj), "versions": [v.id for v in versions(db, obj.id)] if obj.has_versions else []})


def project_rows(db, rows, include_inactive=False):
    """旧报价格式适配层；新版本到期生效，历史请求返回留存版本。"""
    from product_lifecycle.services.quote_store import _fee_notes, _name_fee_notes
    ids = [r["id"] for r in rows if r.get("has_versions")]
    if not ids:
        return rows
    grouped = {}
    for version in db.execute(select(QuoteVersion).where(QuoteVersion.quote_id.in_(ids))
                              .order_by(QuoteVersion.effective_from, QuoteVersion.id)).scalars():
        grouped.setdefault(version.quote_id, []).append(version)
    out, today = [], now().date()
    for row in rows:
        retained = grouped.get(row["id"], [])
        if not retained:
            out.append(row)
            continue
        eligible = [v for v in retained if v.effective_from <= today]
        latest = eligible[-1].id if eligible else None
        for version in retained if include_inactive else eligible[-1:]:
            snapshot = copy.deepcopy(version.snapshot)
            if not snapshot.get("active", True) and not snapshot.get("quote_raw"):
                continue
            snapshot.update(id=row["id"], version_id=version.id, has_versions=True,
                            source_import_id=version.batch_id,
                            active=snapshot.get("active", True) and version.id == latest,
                            updated_at=version.created_at.isoformat(), imported_at=version.created_at.isoformat(),
                            fee_notes=_fee_notes(snapshot.get("note"), snapshot.get("remark")),
                            name_fee_notes=_name_fee_notes(snapshot.get("note"), snapshot.get("remark")))
            
            snapshot["display_tiers"] = snapshot.get("all_tiers", snapshot.get("tiers", []))
            if include_inactive or snapshot["active"]:
                out.append(snapshot)
    return out


def clean_rows(rows):
    if not isinstance(rows, list) or len(rows) > 2500:
        raise ValueError("每批最多核对 2500 条渠道")
    normalized = [normalize_row(row) for row in rows if isinstance(row, dict)]
    if len(normalized) != len(rows) or len({r["id"] for r in normalized}) != len(normalized):
        raise ValueError("草稿包含无效或重复行标识")
    return normalized


def merge_recognized(existing, incoming):
    rows = copy.deepcopy(existing)
    keys = {tuple(row.get(k, "") for k in ("country", "channel", "origin", "destination", "cargo", "tax", "currency", "unit", "effective_from")): row
            for row in rows if not row.get("confirmed")}
    for raw in incoming:
        row = normalize_row(raw)
        key = tuple(row[k] for k in ("country", "channel", "origin", "destination", "cargo", "tax", "currency", "unit", "effective_from"))
        old = keys.get(key)
        if old is None:
            rows.append(row)
            keys[key] = row
        else:
            old["tiers"] += [tier for tier in row["tiers"] if tier not in old["tiers"]]
            old["source_refs"] = sorted(set(old["source_refs"] + row["source_refs"]))
            old["questions"] = list(dict.fromkeys(old["questions"] + row["questions"]))
            for field in ("fees_note", "terms", "adjustment"):
                if row[field] and row[field] not in old[field]:
                    old[field] = (old[field] + "\n" + row[field]).strip()
    return rows


def _decimal(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _target(db, batch, row, *, lock=False):
    stmt = select(LogisticsQuote)
    if row.get("target_id"):
        stmt = stmt.where(LogisticsQuote.id == int(row["target_id"]))
    else:
        stmt = stmt.where(LogisticsQuote.country == row["country"], LogisticsQuote.carrier == batch.carrier,
                          LogisticsQuote.channel == channel_name(row))
    if lock:
        stmt = stmt.with_for_update()
    obj = db.execute(stmt).scalars().first()
    if row.get("target_id") and (obj is None or obj.carrier != batch.carrier or obj.country != row["country"]):
        raise ValueError("映射的旧渠道不属于当前物流商或目的国，请重新选择")
    return obj


def _source_header_notes(document, row):
    
    
    refs = row.get("source_refs", []) + [t.get("price_ref", "") for t in row["tiers"]]
    sheets = {ref.rsplit("!", 1)[0] for ref in refs if "!" in ref}
    notes = []
    for sheet in sorted(sheets):
        headers = [(ref, value) for ref, value in document.get("cells", {}).items() if ref.startswith(sheet + "!")][:12]
        notes.extend(f"{ref}：{value}" for ref, value in headers if re.search(r"费|附加|加收", value))
    return "原表收费表头原文（需核对适用范围）：\n" + "\n".join(notes) if notes else ""


def _row_preview(db, batch, row, *, lock=False):
    issues = []
    for field, label in (("country", "目的国"), ("channel", "渠道"), ("effective_from", "生效日期"),
                         ("currency", "币种"), ("unit", "计费单位"), ("aging_text", "承诺时效（未提供请明确填写）")):
        if not row[field]:
            issues.append({"field": field, "message": f"请填写{label}"})
    if row["currency"] and row["currency"] not in CURRENCIES:
        issues.append({"field": "currency", "message": "币种不支持，请核对原表（CND 不能自动当作人民币）"})
    if row["unit"] and row["unit"] not in UNITS:
        issues.append({"field": "unit", "message": "请选择公斤、立方、票或件；复合计费请拆分并保留条款"})
    if row["transport"] not in {"air", "sea", "land", "rail"}:
        issues.append({"field": "transport", "message": "请选择运输方式"})
    if row["volumetric_divisor"] and (_decimal(row["volumetric_divisor"]) is None or _decimal(row["volumetric_divisor"]) <= 1):
        issues.append({"field": "volumetric_divisor", "message": "计泡除数无效；不计泡请在限制条款中明确说明"})
    if not row["volumetric_divisor"] and not any(word in row["terms"] for word in ("不计泡", "按实重", "计泡未提供", "不适用")):
        issues.append({"field": "volumetric_divisor", "message": "请填计泡除数，或在条款中明确不计泡／计泡未提供／不适用"})
    if not row["fees_note"]:
        issues.append({"field": "fees_note", "message": "请核对附加费；未提供需明确注明，不能默认免费"})
    try:
        effective = dt.date.fromisoformat(row["effective_from"])
    except ValueError:
        effective = now().date()
        if row["effective_from"]:
            issues.append({"field": "effective_from", "message": "生效日期须为 YYYY-MM-DD"})
    if not row["confirmed"]:
        issues.append({"field": "confirmed", "message": "请核对原表、适用范围和收费条款后勾选确认"})
    if len(batch.carrier) > 64 or not batch.carrier or len(row["country"]) > 64 or len(channel_name(row)) > 255:
        issues.append({"field": "channel", "message": "物流商、国家不能为空，渠道信息超长时请缩短名称并将说明移入条款"})
    obj = _target(db, batch, row, lock=lock)
    old = current_snapshot(db, obj, effective) if obj else {}
    old_versions = versions(db, obj.id) if obj and obj.has_versions else []
    if any(v.effective_from > effective and v.effective_from <= now().date() for v in old_versions):
        issues.append({"field": "effective_from", "message": "已有较新的生效报价，请核对日期，避免发布后仍显示新版本"})
    if old.get("quote_date") and old["quote_date"] > row["effective_from"]:
        issues.append({"field": "effective_from", "message": "本次日期早于现有报价日期，请核对，旧表不能覆盖新价"})
    if old.get("is_manual") and not row["replace_manual"]:
        issues.append({"field": "replace_manual", "message": "已有人工报价，需明确确认本次替换人工价"})
    tiers = copy.deepcopy(row["tiers"])
    if row["delta"]:
        delta = _decimal(row["delta"])
        base = old.get("all_tiers") or old.get("tiers") or []
        if delta is None or not base or any(t.get("currency") != row["currency"] or t.get("unit") != row["unit"] for t in base):
            issues.append({"field": "delta", "message": "增量必须是明确数字，且旧价的币种、单位均已确认；否则请补绝对新价"})
            tiers = []
        else:
            tiers = [{"tier": t.get("tier", ""), "price": str(_decimal(t["price"]) + delta), "price_ref": ""} for t in base]
    normalized_tiers = []
    if not tiers:
        issues.append({"field": "tiers", "message": "没有绝对单价，请补填价档或明确的调价增量"})
    seen = set()
    for tier in tiers:
        price = _decimal(tier["price"])
        if price is None or price <= 0 or price > Decimal("10000000"):
            issues.append({"field": "tiers", "message": "价档必须填写有效正数单价"})
            continue
        if not tier["tier"] or tier["tier"] in seen:
            issues.append({"field": "tiers", "message": "请补全重量／适用档位，重复档位须拆分渠道或合并"})
        seen.add(tier["tier"])
        source = batch.document.get("cells", {}).get(tier["price_ref"], "")
        numbers = [_decimal(v) for v in re.findall(r"(?<![\d.])-?\d+(?:\.\d+)?", source.replace(",", ""))]
        if not row["delta"] and price not in numbers and not row["manual_reason"]:
            issues.append({"field": "manual_reason", "message": "单价未匹配原表单元格，请补来源坐标或填写人工修正依据"})
        normalized_tiers.append({"price": float(price), "tier": tier["tier"], "raw": f'{price} {row["currency"]}/{row["unit"]} ({tier["tier"]})',
                                 "currency": row["currency"], "unit": row["unit"], "price_ref": tier["price_ref"]})
    quote = "\n".join(t["raw"] for t in normalized_tiers)
    snapshot = {"country": row["country"], "carrier": batch.carrier,
                "channel": obj.channel if obj else channel_name(row), "quote_raw": quote, "quote_excel": quote,
                "quote_override": "", "is_manual": False, "quote_is_image": False,
                "all_tiers": normalized_tiers,
                "quote_source_tiers": normalized_tiers,
                "tiers": normalized_tiers if row["currency"] == "CNY" and row["unit"] == "kg" else [],
                "aging_text": row["aging_text"], "quote_date": row["effective_from"],
                "note": row["fees_note"], "remark": "\n".join(filter(None, [row["terms"],
                    _source_header_notes(batch.document, row),
                    "物流商补充通知（人工提供，具体金额以原表及核对结果为准）：" + batch.document["notice_text"] if batch.document.get("notice_text") else "",
                    "计泡除数：" + row["volumetric_divisor"] if row["volumetric_divisor"] else "",
                    "调价通知：" + row["adjustment"] if row["adjustment"] else "", row["manual_reason"]])),
                "source_file": batch.filename, "active": True, "transport_override": row["transport"],
                "priority_mode": {"air": "空运", "sea": "海运", "land": "卡航", "rail": "铁路"}.get(row["transport"], ""),
                "suspended": row["suspended"], "source_refs": row["source_refs"], "import_row": row}
    compared = ("quote_raw", "aging_text", "note", "remark", "suspended", "transport_override")
    change = "新增" if not old or not old.get("active", True) else "未变化" if all(old.get(k) == snapshot.get(k) for k in compared) else "更新"
    return {"id": row["id"], "target_id": obj.id if obj else None, "change": change, "issues": issues,
            "before": old, "after": snapshot, "fingerprint": fingerprint(db, obj),
            "scheduled_after": sorted({v.effective_from.isoformat() for v in old_versions if v.effective_from > effective})}


def preview(db, batch, selected, *, lock=False):
    if not isinstance(selected, list) or not selected or any(not isinstance(key, str) for key in selected) or len(set(selected)) != len(selected):
        raise ValueError("请勾选需要发布的报价，不能重复选择")
    rows = {r["id"]: r for r in batch.rows}
    if any(key not in rows for key in selected):
        raise ValueError("草稿行已变化，请刷新")
    items = [_row_preview(db, batch, rows[key], lock=lock) for key in selected]
    targets = [(v["after"]["country"], v["after"]["carrier"], v["after"]["channel"]) for v in items]
    if len(set(targets)) != len(targets):
        raise ValueError("多条草稿映射到同一渠道，请合并价档，或按始发仓／货型／税务方式拆分")
    token = digest({"id": batch.id, "revision": batch.revision, "items": items})
    return {"items": items, "token": token, "ready": all(not v["issues"] for v in items),
            "revision": batch.revision}


def _append(db, obj, snapshot, effective, actor, reason, batch_id=None):
    if not obj.has_versions:
        db.add(QuoteVersion(quote_id=obj.id, effective_from=dt.date.min, snapshot=base_snapshot(obj),
                            created_by=actor, created_at=now(), reason="首次版本发布前留档"))
        obj.has_versions = True
    obj.active = True  
    version = QuoteVersion(quote_id=obj.id, batch_id=batch_id, effective_from=effective,
                           snapshot=snapshot, created_by=actor, created_at=now(), reason=reason)
    db.add(version)
    db.flush()
    return version


def publish(db, batch, selected, token, actor):
    if batch.status == "published":
        return {"ok": True, "already_published": True, "batch_id": batch.id}
    
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(15720261102)"))
    checked = preview(db, batch, selected, lock=True)
    if checked["token"] != token:
        raise ValueError("草稿、现价或未来报价已变化，请重新预检后发布")
    if not checked["ready"]:
        raise ValueError("选中报价仍有待确认问题，未发布")
    published_ids = []
    for item in checked["items"]:
        snapshot = item["after"]
        obj = db.get(LogisticsQuote, item["target_id"]) if item["target_id"] else None
        if obj is None:
            obj = LogisticsQuote(country=snapshot["country"], carrier=snapshot["carrier"], channel=snapshot["channel"],
                                 active=False, quote_is_image=False, tiers_json=[], source_file=batch.filename)
            db.add(obj)
            db.flush()
        version = _append(db, obj, snapshot, dt.date.fromisoformat(snapshot["quote_date"]), actor,
                          "原始报价核对发布", batch.id)
        published_ids.append(version.id)
    
    batch.rows = [r for r in batch.rows if r["id"] not in set(selected)]
    batch.status = "published" if not batch.rows else "draft"
    batch.working_token, batch.working_at = None, None
    batch.revision += 1
    batch.updated_at = now()
    hint = batch.document.get("layout_hint") or ""
    aliases = set()
    for item in checked["items"]:
        confirmed_row = item["after"]["import_row"]
        for ref in [confirmed_row["currency_ref"]]:
            original = str(batch.document.get("cells", {}).get(ref, "")).strip().upper()
            if re.fullmatch(r"[A-Z]{3}", original) and original not in CURRENCIES and confirmed_row["currency"] in CURRENCIES:
                aliases.add(f'{original} → {confirmed_row["currency"]}')
    if aliases:
        hint += "\n已确认字段映射（同物流商、同版式且本次原文精确匹配时复用）：币种 " + "；".join(sorted(aliases))
    if hint:
        key = (batch.carrier, batch.document["signature"])
        profile = db.get(QuoteLayout, key)
        if profile is None:
            profile = QuoteLayout(carrier=key[0], signature=key[1])
            db.add(profile)
        profile.instructions, profile.updated_by, profile.updated_at = hint, actor, now()
    db.flush()
    return {"ok": True, "batch_id": batch.id, "version_ids": published_ids, "remaining": len(batch.rows)}


def manual_version(db, obj, payload, actor):
    """旧人工编辑入口继续可用，写新版本，不能改掉之前留档。"""
    obj = db.execute(select(LogisticsQuote).where(LogisticsQuote.id == obj.id).with_for_update()).scalar_one()
    snapshot = current_snapshot(db, obj)
    for field in ("country", "carrier", "channel"):
        if field in payload and payload[field] != getattr(obj, field):
            return {"ok": False, "error": "已版本化的渠道不能改标识，请在报价上传台新建渠道并停发旧渠道"}
    for field in ("priority_mode", "aging_text", "note", "remark", "transport_override", "suspended", "active"):
        if field in payload:
            snapshot[field] = payload[field]
    if "quote" in payload:
        from product_lifecycle.services.quote_store import _tiers_of
        value = str(payload["quote"] or "").strip()
        snapshot["quote_override"] = value
        snapshot["quote_raw"] = value or snapshot.get("quote_excel", "")
        snapshot["is_manual"] = bool(value)
        
        parsed = _tiers_of(snapshot["quote_raw"]) if value else snapshot.get("quote_source_tiers", [])
        snapshot["all_tiers"] = parsed
        snapshot["tiers"] = [t for t in parsed if t.get("currency") == "CNY" and t.get("unit") == "kg"]
    snapshot["quote_date"] = now().date().isoformat()
    _append(db, obj, snapshot, now().date(), actor or 0, "人工维护报价")
    return {"ok": True, "id": obj.id, "effective": snapshot.get("quote_raw", ""),
            "is_manual": snapshot.get("is_manual", False), "tiers": snapshot.get("tiers", [])}
