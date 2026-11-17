
"""报价表的库读写 —— 取代「从 Excel 文件现读」。

三件事:
  import_from_sheet()  把《物流发货渠道》Excel 导进库(按自然键 upsert)
  list_quotes()        读出来给页面用,形状和原来解析 Excel 的一模一样
  set_override()       人工改一条的报价数值(比价用的是这个值)

★ 导入语义(这段是这个模块最容易改坏的地方,想清楚再动):
    · quote_raw       每次导入覆盖 —— Excel 是运营的权威源
    · quote_override  导入**永不触碰** —— 人工补的 22 条数值不能被一次重导冲掉
    · Excel 里没有了的行 → active=False,**不物理删** ——
      物理删会把该行的人工值一起带走,运营下次导回来得重填
"""
from __future__ import annotations

import datetime as _dt
import os
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from product_lifecycle.models import LogisticsQuote
from product_lifecycle.services import logistics_quotes as _parser


def _tiers_of(text: str) -> List[Dict[str, Any]]:
    """把报价文本解析成阶梯。复用解析 Excel 的那一份,别抄第二份实现。"""
    return _parser._tiers(text)


def _key(r: Dict[str, Any]) -> tuple:
    """导入时的自然键。**换行在这里也要归一**(见 _clean_key)。

    ★ 解析侧(parse_channel_sheet)已经归一过了,这里再来一次不是多余:
      _key 是**入库前最后一道**,任何绕过解析器往 import_from_sheet 喂行的路
      (别的脚本、以后换个解析器)都得从这儿过。少了这道,脏渠道名照样能落库,
      而落库之后就要靠迁移才捞得回来。
    """
    return (_clean_key(r.get("country")),
            _clean_key(r.get("carrier")),
            _clean_key(r.get("channel")))


def _as_date(v: Any) -> Optional[_dt.date]:
    if not v:
        return None
    if isinstance(v, _dt.date) and not isinstance(v, _dt.datetime):
        return v
    if isinstance(v, _dt.datetime):
        return v.date()
    try:
        return _dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def import_from_sheet(db, path: str, *, user_id: Optional[int] = None,
                      carrier_scope: Optional[str] = None) -> Dict[str, Any]:
    """解析 Excel 并 upsert 进库。返回 {新增, 更新, 下架, 保留人工值}。"""
    rows = _parser.parse_channel_sheet(path)
    if not rows:
        return {"ok": False, "error": f"这个表里没解析出任何报价行:{path}",
                "created": 0, "updated": 0, "deactivated": 0, "kept_override": 0}

    
    
    scope = _clean_key(carrier_scope) if carrier_scope is not None else None
    if scope is not None and (not scope or any(_key(r)[1] != scope for r in rows)):
        return {"ok": False, "error": "表内物流商与指定导入范围不一致，未导入"}
    keys = [_key(r) for r in rows]
    if len(set(keys)) != len(keys):
        return {"ok": False, "error": "表内存在重复的国家、物流商、渠道，请先核对重复行"}

    src = os.path.basename(path)
    now = _dt.datetime.now()
    query = select(LogisticsQuote)
    if scope is not None:
        query = query.where(LogisticsQuote.carrier == scope)
    existing = {(_o.country, _o.carrier, _o.channel): _o
                for _o in db.execute(query).scalars()}

    seen, created, updated, kept, kept_versioned = set(), 0, 0, 0, 0
    for r in rows:
        k = _key(r)
        seen.add(k)
        obj = existing.get(k)
        if obj is not None and obj.has_versions:
            
            kept_versioned += 1
            continue
        if obj is None:
            obj = LogisticsQuote(country=k[0], carrier=k[1], channel=k[2])
            db.add(obj)
            created += 1
        else:
            updated += 1
        obj.priority_mode = r.get("priority_mode") or None
        obj.quote_raw = r.get("quote_raw") or None
        obj.quote_is_image = bool(r.get("quote_is_image"))
        obj.aging_text = r.get("aging_text") or None
        obj.quote_date = _as_date(r.get("quote_date"))
        obj.note = r.get("note") or None
        obj.remark = r.get("remark") or None
        obj.source_file = src
        obj.imported_at = now
        obj.updated_by = user_id
        obj.active = True
        
        
        if (obj.quote_override or "").strip():
            kept += 1
            obj.tiers_json = _tiers_of(obj.quote_override)
        else:
            obj.tiers_json = r.get("tiers") or []

    deactivated = 0
    for k, obj in existing.items():
        if k not in seen and obj.active and not obj.has_versions:
            
            
            
            
            if (obj.source_file or "") == MANUAL_SOURCE:
                continue
            obj.active = False
            deactivated += 1

    db.flush()
    return {"ok": True, "source": src, "created": created, "updated": updated,
            "deactivated": deactivated, "kept_override": kept, "total": len(rows),
            "carrier_scope": scope, "kept_versioned": kept_versioned}


def _fee_notes(*texts) -> List[str]:
    """突出按票、件、托及欧元清关费原文，不解析金额或并入公斤比价。"""
    found = []
    for value in texts:
        lines = str(value or "").splitlines()
        for index, line in enumerate(lines):
            line = line.strip()
            if line and (re.search(r"元\s*[/／]\s*(?:票|件|托)", line) or "每票操作费" in line or "清关处理费（欧元" in line):
                if "清关处理费（欧元" in line:
                    related = [line]
                    for following in lines[index + 1:]:
                        if following.startswith(("【", "原表条款")):
                            break
                        if following.strip():
                            related.append(following.strip())
                    line = "\n".join(related)
                if line not in found:
                    found.append(line)
    return found


def _name_fee_notes(*texts) -> List[str]:
    """Display complete supplied commodity-name fee rules without inferring amounts."""
    found = []
    for value in texts:
        for line in str(value or "").splitlines():
            line = line.strip()
            if "品名" in line and re.search(r"(?:加收|收取|收费|费用|免费|不收|限(?:制)?\s*\d|超过|不超|最多|不接|超[^，；。\n]*[+＋])", line) and (re.search(r"\d", line) or re.search(r"免费|不收", line)):
                if line not in found:
                    found.append(line)
    return found


def _display_tiers(obj) -> list:
    """Known cubic-metre rates are display-only, never kg recommendation inputs."""
    if obj.tiers_json:
        return list(obj.tiers_json)
    if obj.is_manual or "人民币元/立方米" not in (obj.note or ""):
        return []
    result = []
    for line in obj.effective_quote.splitlines():
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\((.+CBM.+)\)\s*", line, re.I)
        if not match:
            return []
        result.append({"price": float(match[1]), "tier": match[2], "currency": "CNY", "unit": "m³", "raw": line})
    return result


def list_quotes(db, *, include_inactive: bool = False, quote_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """读出来给页面 —— 形状与原来「现读 Excel」保持一致,只多几个库特有字段。"""
    stmt = select(LogisticsQuote)
    if quote_id is not None:
        stmt = stmt.where(LogisticsQuote.id == quote_id)
    if not include_inactive:
        stmt = stmt.where(LogisticsQuote.active.is_(True) | LogisticsQuote.has_versions.is_(True))
    out = []
    for o in db.execute(stmt).scalars():
        out.append({
            "id": o.id,
            "has_versions": bool(o.has_versions),
            "country": o.country or "",
            "priority_mode": o.priority_mode or "",
            "carrier": o.carrier or "",
            "channel": o.channel or "",
            "quote_raw": o.effective_quote,          
            "quote_excel": o.quote_raw or "",        
            "quote_override": o.quote_override or "",
            "is_manual": o.is_manual,
            
            "quote_is_image": bool(o.quote_is_image) and not o.is_manual,
            "tiers": list(o.tiers_json or []),
            "display_tiers": _display_tiers(o),
            "aging_text": o.aging_text or "",
            "quote_date": o.quote_date.isoformat() if o.quote_date else "",
            "note": o.note or "",
            "remark": o.remark or "",
            "fee_notes": _fee_notes(o.note, o.remark),
            "name_fee_notes": _name_fee_notes(o.note, o.remark),
            "active": bool(o.active),
            "source_file": o.source_file or "",
            "imported_at": o.imported_at.isoformat() if o.imported_at else None,
            "updated_at": o.updated_at.isoformat() if o.updated_at else None,
            
            "transport_override": getattr(o, "transport_override", None) or "",
            "suspended": bool(getattr(o, "suspended", False)),
        })
    if any(r.get("has_versions") for r in out):
        from product_lifecycle.services.quote_import import project_rows
        out = project_rows(db, out, include_inactive=include_inactive)
    out.sort(key=lambda r: (r["country"], r["carrier"], r["channel"]))
    return out






MANUAL_SOURCE = "手工新增"

_EDITABLE = ("country", "carrier", "channel", "priority_mode", "aging_text",
             "note", "remark", "transport_override")


_KEY_COLS = ("country", "carrier", "channel")


def _clean(v, limit=None):
    s = "" if v is None else str(v).strip()
    return s[:limit] if (limit and s) else s


def _clean_key(v, limit=None):
    """See the collaboration README for environment and data scope."""
    s = _parser.one_line(v)
    return s[:limit] if (limit and s) else s


def _apply(obj, payload: Dict[str, Any], user_id: Optional[int]) -> None:
    """把 payload 里出现过的可编辑字段写上去。

    ★ 用 `in payload` 判断而不是取值判空 —— 否则「把备注清空」这个动作做不到
      (传空串会被当成「没传」而跳过)。
    """
    for k in _EDITABLE:
        if k in payload:
            cleaner = _clean_key if k in _KEY_COLS else _clean
            
            limit = {"country": 64, "carrier": 64, "channel": 255,
                     "priority_mode": 64, "transport_override": 8}.get(k)
            setattr(obj, k, cleaner(payload.get(k), limit) or None)
    if "quote" in payload:
        obj.quote_override = _clean(payload.get("quote")) or None
        obj.tiers_json = _tiers_of(obj.effective_quote)
    if "suspended" in payload:
        obj.suspended = bool(payload.get("suspended"))
    obj.updated_by = user_id


def create_quote(db, payload: Dict[str, Any], *,
                 user_id: Optional[int] = None) -> Dict[str, Any]:
    """新增一个渠道。自然键 (country, carrier, channel) 唯一。"""
    country = _clean_key(payload.get("country"), 64)
    carrier = _clean_key(payload.get("carrier"), 64)
    channel = _clean_key(payload.get("channel"), 255)
    if not (country and carrier and channel):
        return {"ok": False, "error": "国家、物流商、渠道三项都必填"}

    dup = db.execute(select(LogisticsQuote).where(
        LogisticsQuote.country == country,
        LogisticsQuote.carrier == carrier,
        LogisticsQuote.channel == channel)).scalars().first()
    if dup is not None:
        if dup.has_versions:
            from product_lifecycle.services.quote_import import manual_version
            return manual_version(db, dup, {**payload, "active": True}, user_id)
        
        
        
        dup.active = True
        _apply(dup, payload, user_id)
        db.flush()
        return {"ok": True, "id": dup.id, "revived": True,
                "message": "这个渠道以前存在过(被 Excel 下架),已复活并更新"}

    obj = LogisticsQuote(country=country, carrier=carrier, channel=channel,
                         source_file=MANUAL_SOURCE, active=True,
                         quote_is_image=False, tiers_json=[])
    _apply(obj, payload, user_id)
    db.add(obj)
    db.flush()
    return {"ok": True, "id": obj.id, "revived": False}


def update_quote(db, quote_id: int, payload: Dict[str, Any], *,
                 user_id: Optional[int] = None) -> Dict[str, Any]:
    obj = db.get(LogisticsQuote, quote_id)
    if obj is None:
        return {"ok": False, "error": f"没有 id={quote_id} 这条渠道"}
    if obj.has_versions:
        from product_lifecycle.services.quote_import import manual_version
        return manual_version(db, obj, payload, user_id)
    
    nk = (_clean_key(payload.get("country"), 64) or obj.country,
          _clean_key(payload.get("carrier"), 64) or obj.carrier,
          _clean_key(payload.get("channel"), 255) or obj.channel)
    if nk != (obj.country, obj.carrier, obj.channel):
        dup = db.execute(select(LogisticsQuote).where(
            LogisticsQuote.country == nk[0], LogisticsQuote.carrier == nk[1],
            LogisticsQuote.channel == nk[2],
            LogisticsQuote.id != quote_id)).scalars().first()
        if dup is not None:
            return {"ok": False,
                    "error": "已经有一条 %s / %s / %s(id=%s),不能改成重名"
                             % (nk[0], nk[1], nk[2], dup.id)}
    _apply(obj, payload, user_id)
    db.flush()
    return {"ok": True, "id": obj.id, "effective": obj.effective_quote}


def delete_quote(db, quote_id: int, *, user_id: Optional[int] = None) -> Dict[str, Any]:
    """下架一个渠道 —— **软删**(active=False),不物理删。

    物理删会一并抹掉人工填的报价:68 行里有 22 行 Excel 侧没有数值、全靠人工补。
    误删一条,那份人工录入就永远回不来了。
    """
    obj = db.get(LogisticsQuote, quote_id)
    if obj is None:
        return {"ok": False, "error": f"没有 id={quote_id} 这条渠道"}
    if obj.has_versions:
        from product_lifecycle.services.quote_import import manual_version
        return manual_version(db, obj, {"active": False}, user_id)
    obj.active = False
    obj.updated_by = user_id
    db.flush()
    return {"ok": True, "id": obj.id, "active": False}


def set_override(db, quote_id: int, value: Optional[str], *,
                 user_id: Optional[int] = None) -> Dict[str, Any]:
    """改一条的人工报价。传空串/None = 撤销人工值,回落 Excel 原文。"""
    obj = db.get(LogisticsQuote, quote_id)
    if obj is None:
        return {"ok": False, "error": f"没有 id={quote_id} 这条报价"}
    if obj.has_versions:
        from product_lifecycle.services.quote_import import manual_version
        return manual_version(db, obj, {"quote": value}, user_id)
    v = (value or "").strip()
    obj.quote_override = v or None
    obj.updated_by = user_id
    obj.tiers_json = _tiers_of(obj.effective_quote)
    db.flush()
    return {"ok": True, "id": obj.id, "effective": obj.effective_quote,
            "is_manual": obj.is_manual, "tiers": list(obj.tiers_json or [])}


def count(db) -> int:
    from sqlalchemy import func as _f
    return int(db.execute(
        select(_f.count()).select_from(LogisticsQuote)
        .where(LogisticsQuote.active.is_(True))).scalar() or 0)
