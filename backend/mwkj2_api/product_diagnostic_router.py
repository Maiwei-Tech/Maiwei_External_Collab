"""See the collaboration README for environment and data scope."""
import ast
import hashlib
import io
import json
import zlib
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Response, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import text, Column, Integer, String, Text, DateTime, LargeBinary, UniqueConstraint
from sqlalchemy.sql import func
from sqlalchemy.orm import Session

from database import get_db, Base
from auth.models import User
from auth.dependencies import get_current_active_user
from restock_board.first_available import fetch_first_available_dates, first_available_key
from mwkj2_api.forced_clearance_age import fetch_age_rows_for_offers, summarize_offer_age
from mwkj2_api.clearance_program_notes import attach_clearance_program_notes



class PhDiagNote(Base):
    """PH 新品诊断 · 运营备注,一行一个 (sid, asin)。"""
    __tablename__ = "ph_diag_notes"
    id = Column(Integer, primary_key=True)
    sid = Column(String(32), nullable=False, index=True)
    asin = Column(String(32), nullable=False, index=True)
    note = Column(Text, nullable=False, default="")
    updated_by = Column(String(120))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    __table_args__ = (UniqueConstraint("sid", "asin", name="uq_ph_diag_note_sid_asin"),)


class PhDiagResultCache(Base):
    """产品诊断全量结果的跨进程共享缓存(迁移 129 建表),一行一个请求范围。"""
    __tablename__ = "ph_diag_result_cache"
    cache_key_hash = Column(String(40), primary_key=True)
    cache_key = Column(Text, nullable=False)          
    sid_filter_json = Column(Text)                    
    period = Column(String(16), nullable=False)
    payload = Column(LargeBinary, nullable=False)     
    computed_at = Column(DateTime, nullable=False)
    last_access_at = Column(DateTime, nullable=False)


class DiagNoteIn(BaseModel):
    sid: str
    asin: str
    note: str = ""


class ExportSheet(BaseModel):
    name: str
    headers: List[str]
    rows: List[List[Any]]


class ExportIn(BaseModel):
    sheets: List[ExportSheet]
    filename: str = "export"

from mwkj2_api.inventory_router import (
    _get_engine,
    connect_with_retry,
    _resolve_sid_filter,
    _sid_in_clause,
    _to_int,
    _to_float,
    _fmt_date,
    PH_GROUPS,
)

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)



PACK_FEE_CNY = 2.0      
CNY_PER_USD = 6.86      



_ACTIVE_STORE_FILTER = (
    "TRIM(COALESCE(s.Store_status, '')) "
    "NOT IN ('停用', '已停用', '关停', '授权异常')"
)



_DIAGNOSTIC_LISTING_FILTER = (
    "(l.status='1' OR ("
    "l.status='0' AND COALESCE(l.thirty_volume,0)>0 "
    "AND COALESCE(CAST(NULLIF(l.afn_fulfillable_quantity,'') AS UNSIGNED),0)=0 "
    "AND (COALESCE(l.fourteen_volume,0)>0 OR ("
    "COALESCE(CAST(NULLIF(l.afn_inbound_shipped_quantity,'') AS UNSIGNED),0) "
    "+ COALESCE(CAST(NULLIF(l.afn_inbound_working_quantity,'') AS UNSIGNED),0) "
    "+ COALESCE(CAST(NULLIF(l.afn_inbound_receiving_quantity,'') AS UNSIGNED),0))>0)"
    ")) AND IFNULL(l.is_delete,0)=0"
)
_DIAGNOSTIC_GROUPS = (*PH_GROUPS, "数字化")



_MKT_CCY = {
    "ATVPDKIKX0DER": "USD", "A1F83G8C2ARO7P": "GBP", "A39IBJ37TRP1C6": "AUD", "A2EUQ1WTGCTBG2": "CAD",
    "A2NODRKZP88ZB9": "SEK", "A1C3SOZRARQ6R3": "PLN", "A33AVAJ2PDY3EV": "TRY", "A21TJRUUN4KGV": "INR",
    "A1PA6795UKMFR9": "EUR", "A13V1IB3VIYZZH": "EUR", "A1RKKUPIHCS9HS": "EUR", "APJ6JRA9NG5V4": "EUR",
    "A1805IZSGTT6HS": "EUR", "AMEN7PMS3EDWL": "EUR", "A28R8C7NBKEWEA": "EUR",
}
_MKT_CCY_CASE = "CASE s.marketplace_id " + " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in _MKT_CCY.items()) + " END"


def _period_where(col: str, period: Optional[str]) -> str:
    """利润/广告周期 → 日期过滤片段。30/90 天 · 本年 · 全部。"""
    p = (period or "30").lower()
    if p == "90":
        return f"{col} >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)"
    if p in ("year", "本年"):
        return f"YEAR({col}) = YEAR(CURDATE())"
    if p == "all":
        return "1=1"
    return f"{col} >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"


def _div(a: float, b: float) -> Optional[float]:
    return (a / b) if b else None


def _listing_price(value: Any) -> Any:
    if value is None or value == "":
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return str(value).strip()


def _summarize_store_ad(
    ad_map: Dict[str, Dict[str, Any]],
    margin_by_shop: Dict[str, Dict[str, Any]],
    active_asins: set[str],
) -> Dict[str, Any]:
    """Aggregate the selected shops before calculating ratio KPIs."""
    ad_rows = list(ad_map.values())
    return {
        "cost": round(sum(_to_float(row.get("cost")) for row in ad_rows), 2),
        "adSales": round(sum(_to_float(row.get("sales")) for row in ad_rows), 2),
        "adOrders": sum(_to_int(row.get("orders")) for row in ad_rows),
        "clicks": sum(_to_int(row.get("clicks")) for row in ad_rows),
        "salesRevenue": round(sum(_to_float(row.get("revenue")) for row in margin_by_shop.values()), 2),
        "adAsinCount": len(ad_map),
        "outsideActiveListingCount": len(set(ad_map) - active_asins),
    }











_RESULT_CACHE: Dict[Any, Any] = {}
_RESULT_TTL = 900.0
_RESULT_CACHE_MAX = 8                  
_RESULT_CACHE_LOCK = threading.Lock()
_LAST_COMPUTE: Dict[Any, float] = {}   
_REFRESH_THROTTLE = 60.0
_PRECOMPUTE_LOOKBACK_DAYS = 7


def _scope_sig(sid_filter) -> str:
    return "ALL" if sid_filter is None else "S:" + ",".join(map(str, sorted(sid_filter)))


def _save_daily_snapshot(db: Session, items: List[Dict[str, Any]]) -> None:
    """Best-effort daily snapshot; a missing migration must not break the BI page."""
    if not items:
        return
    insert_sql = """
        INSERT INTO ph_diag_daily_snapshot (
            snapshot_date, sid, asin, sku, shop, operator, action,
            sales_7d, sales_30d, revenue_30d, gross_profit, gross_margin,
            ad_cost, ad_sales, ad_orders, clicks, acos, tacos,
            fulfillable, available_days, health_score, momentum, updated_at
        ) VALUES (
            :snapshot_date, :sid, :asin, :sku, :shop, :operator, :action,
            :sales_7d, :sales_30d, :revenue_30d, :gross_profit, :gross_margin,
            :ad_cost, :ad_sales, :ad_orders, :clicks, :acos, :tacos,
            :fulfillable, :available_days, :health_score, :momentum, NOW()
        )
    """
    mysql_update_sql = """
        ON DUPLICATE KEY UPDATE
            shop=VALUES(shop), operator=VALUES(operator), action=VALUES(action),
            sales_7d=VALUES(sales_7d), sales_30d=VALUES(sales_30d),
            revenue_30d=VALUES(revenue_30d), gross_profit=VALUES(gross_profit),
            gross_margin=VALUES(gross_margin), ad_cost=VALUES(ad_cost),
            ad_sales=VALUES(ad_sales), ad_orders=VALUES(ad_orders), clicks=VALUES(clicks),
            acos=VALUES(acos), tacos=VALUES(tacos), fulfillable=VALUES(fulfillable),
            available_days=VALUES(available_days), health_score=VALUES(health_score),
            momentum=VALUES(momentum), updated_at=NOW()
    """
    postgres_update_sql = """
        ON CONFLICT (snapshot_date, sid, asin, sku) DO UPDATE SET
            shop=EXCLUDED.shop, operator=EXCLUDED.operator, action=EXCLUDED.action,
            sales_7d=EXCLUDED.sales_7d, sales_30d=EXCLUDED.sales_30d,
            revenue_30d=EXCLUDED.revenue_30d, gross_profit=EXCLUDED.gross_profit,
            gross_margin=EXCLUDED.gross_margin, ad_cost=EXCLUDED.ad_cost,
            ad_sales=EXCLUDED.ad_sales, ad_orders=EXCLUDED.ad_orders, clicks=EXCLUDED.clicks,
            acos=EXCLUDED.acos, tacos=EXCLUDED.tacos, fulfillable=EXCLUDED.fulfillable,
            available_days=EXCLUDED.available_days, health_score=EXCLUDED.health_score,
            momentum=EXCLUDED.momentum, updated_at=NOW()
    """
    rows = []
    for item in items:
        sales, profit = item.get("sales") or {}, item.get("profit") or {}
        ad, stock = item.get("ad") or {}, item.get("stock") or {}
        rows.append({
            "snapshot_date": date.today(), "sid": str(item.get("sid") or ""),
            "asin": str(item.get("asin") or ""), "sku": str(item.get("sku") or ""),
            "shop": str(item.get("shop") or ""), "operator": str(item.get("operator") or ""),
            "action": str(item.get("action") or ""), "sales_7d": int(sales.get("s7") or 0),
            "sales_30d": int(sales.get("s30") or 0), "revenue_30d": float(sales.get("revenue") or 0),
            "gross_profit": float(profit.get("grossProfit") or 0), "gross_margin": profit.get("grossMargin"),
            "ad_cost": float(ad.get("cost") or 0), "ad_sales": float(ad.get("adSales") or 0),
            "ad_orders": int(ad.get("adOrders") or 0), "clicks": int(ad.get("clicks") or 0),
            "acos": ad.get("acos"), "tacos": ad.get("tacos"),
            "fulfillable": int(stock.get("fulfillable") or 0), "available_days": stock.get("availableDays"),
            "health_score": item.get("healthScore"), "momentum": str(item.get("momentum") or ""),
        })
    try:
        update_sql = postgres_update_sql if db.get_bind().dialect.name == "postgresql" else mysql_update_sql
        db.execute(text(insert_sql + update_sql), rows)
        db.commit()
    except Exception:
        db.rollback()


def _progress_improved(action: str, old: Dict[str, Any], new: Dict[str, Any]) -> bool:
    if action == "止损清仓":
        return new["sales_7d"] > old["sales_7d"] or new["fulfillable"] < old["fulfillable"]
    if action == "优化广告":
        lower_acos = old["acos"] is not None and new["acos"] is not None and new["acos"] < old["acos"]
        return lower_acos or new["ad_orders"] > old["ad_orders"]
    if action == "加码":
        return new["sales_7d"] > old["sales_7d"] or new["gross_profit"] > old["gross_profit"]
    return new["health_score"] > old["health_score"] or new["sales_7d"] > old["sales_7d"]


def _cache_get(key):
    with _RESULT_CACHE_LOCK:
        hit = _RESULT_CACHE.get(key)
        if hit and hit[0] <= time.time():
            _RESULT_CACHE.pop(key, None)
            return None
    return hit[1] if hit else None


def _cache_put(key, result) -> None:
    
    
    
    now = time.time()
    with _RESULT_CACHE_LOCK:
        _RESULT_CACHE[key] = (now + _RESULT_TTL, result)
        for k in [k for k, v in _RESULT_CACHE.items() if v[0] <= now]:
            _RESULT_CACHE.pop(k, None)
        while len(_RESULT_CACHE) > _RESULT_CACHE_MAX:
            _RESULT_CACHE.pop(min(_RESULT_CACHE, key=lambda k: _RESULT_CACHE[k][0]), None)


def _shared_key(cache_key):
    raw = json.dumps(list(cache_key), ensure_ascii=False)
    return raw, hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _safe_rollback(db) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _shared_cache_load(db, cache_key):
    """读共享表里「今天」算好的结果;没有 / 过期 / 表不可用都返回 None,退回现算。"""
    if db is None:
        return None
    try:
        row = db.get(PhDiagResultCache, _shared_key(cache_key)[1])
        if row is None or row.computed_at.date() != date.today():
            return None
        row.last_access_at = datetime.now()
        result = json.loads(zlib.decompress(row.payload).decode("utf-8"))
        db.commit()
        return result
    except Exception:
        logger.exception("ph diagnostic shared cache read failed; computing instead")
        _safe_rollback(db)
        return None


def _shared_cache_save(db, cache_key, sid_filter, result, touch: bool) -> None:
    """写回共享表。touch=False(定时预计算)不刷新 last_access_at,没人再用的范围 7 天后自然不再预算。"""
    if db is None:
        return
    try:
        raw, key_hash = _shared_key(cache_key)
        payload = zlib.compress(json.dumps(jsonable_encoder(result), ensure_ascii=False,
                                           separators=(",", ":")).encode("utf-8"))
        now = datetime.now()
        row = db.get(PhDiagResultCache, key_hash)
        if row is None:
            db.add(PhDiagResultCache(
                cache_key_hash=key_hash, cache_key=raw, period=str(cache_key[2]),
                sid_filter_json=None if sid_filter is None else json.dumps(sid_filter),
                payload=payload, computed_at=now, last_access_at=now))
        else:
            row.payload, row.computed_at = payload, now
            if touch:
                row.last_access_at = now
        db.commit()
    except Exception:
        logger.exception("ph diagnostic shared cache write failed")
        _safe_rollback(db)


def _sub_rank(v) -> str:
    """listing.small_rank 是 {category,rank,link}(Python 单引号字符串或 JSON)或裸数字 → 取子类排名数字。"""
    if v is None or v == "":
        return ""
    if isinstance(v, dict):
        return str(v.get("rank") or "")
    s = str(v).strip()
    if s.startswith("{"):
        for parse in (json.loads, ast.literal_eval):
            try:
                d = parse(s)
                if isinstance(d, dict) and d.get("rank"):
                    return str(d.get("rank"))
            except Exception:
                pass
        mm = re.search(r"['\"]rank['\"]\s*:\s*(\d+)", s)
        return mm.group(1) if mm else ""
    return s


def _chunks(seq: List[Any], n: int = 500):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _fetch_map_by_key(conn, sql_tmpl: str, values: List[str], key_field: Any,
                      extra_params: Optional[Dict[str, Any]] = None,
                      single_scan: bool = False) -> Dict[Any, Dict[str, Any]]:
    """按分块 IN 查询,合并成 {key: row_dict}。sql_tmpl 里用 {ph} 占位 IN 列表。
    single_scan=True:sql_tmpl 不带 IN,只执行一次,结果按 values 过滤 —— 给 key 列没有前导索引、
    每个分块都要重扫同一时间窗的大表用(结果与分块 IN 相同)。"""
    out: Dict[Any, Dict[str, Any]] = {}
    if single_scan:
        wanted = {str(v).strip() for v in values}
        for r in conn.execute(text(sql_tmpl), dict(extra_params or {})).mappings().all():
            k = str(r[key_field] or "").strip()
            if k in wanted:
                out[k] = dict(r)
        return out
    for chunk in _chunks(values):
        params: Dict[str, Any] = dict(extra_params or {})
        ph = ",".join(f":k{i}" for i in range(len(chunk)))
        for i, v in enumerate(chunk):
            params[f"k{i}"] = v
        rows = conn.execute(text(sql_tmpl.format(ph=ph)), params).mappings().all()
        for r in rows:
            if isinstance(key_field, tuple):
                k = tuple(str(r[field] or "").strip() for field in key_field)
                if all(k):
                    out[k] = dict(r)
            else:
                k = str(r[key_field] or "").strip()
                if k:
                    out[k] = dict(r)
    return out



def _lifecycle(shelf_days: Optional[int]) -> str:
    if shelf_days is None:
        return "未知"
    if shelf_days <= 14:
        return "观察期"
    if shelf_days <= 30:
        return "验证期"
    if shelf_days <= 60:
        return "决策期"
    return "长尾"


def _momentum(sales_7d: int, sales_14d: int) -> str:
    prev7 = max(sales_14d - sales_7d, 0)
    if sales_7d > prev7 * 1.15 and sales_7d > 0:
        return "up"
    if sales_7d < prev7 * 0.85:
        return "down"
    return "flat"


def _pct(v: Optional[float]) -> str:
    return "—" if v is None else f"{round(v * 100, 1)}%"


def _health_score(sales_30d: int, momentum: str, gross_margin: Optional[float],
                  acos: Optional[float], ad_sales: float, avail_days: Optional[float]):
    """返回 (总分, 四维构成明细[{dim,score,max,note}])。note 解释该维得分原因。"""
    mom_txt = {"up": "↑上升", "down": "↓衰退", "flat": "→走平"}.get(momentum, "")
    
    base = min(25.0, sales_30d / 60.0 * 25.0)
    mom = {"up": 10.0, "flat": 5.0, "down": 0.0}.get(momentum, 5.0)
    s_sales = min(35.0, base + mom)
    
    if gross_margin is None:
        s_profit = 10.0
        profit_note = "无近30天利润数据(按中性计)"
    else:
        s_profit = max(0.0, min(1.0, (gross_margin + 0.20) / 0.50)) * 35.0
        profit_note = f"毛利率 {_pct(gross_margin)}"
    
    if ad_sales <= 0:
        s_ad = 10.0
        ad_note = "无广告(按中性计)"
    elif gross_margin is None or gross_margin <= 0 or acos is None:
        s_ad = 0.0
        ad_note = f"毛利率≤0/缺失,广告全亏(ACOS {_pct(acos)})"
    else:
        ratio = acos / gross_margin
        s_ad = max(0.0, min(1.0, 1.2 - ratio)) * 20.0
        ad_note = f"ACOS {_pct(acos)} vs 毛利率 {_pct(gross_margin)}"
    
    if avail_days is None:
        s_stock = 6.0
        stock_note = "未形成销量，暂不能计算可售天数" if sales_30d <= 0 else "可售天数未知"
    elif avail_days <= 0:
        s_stock = 5.0
        stock_note = "已断货"
    elif avail_days < 15:
        s_stock = 6.0
        stock_note = f"可售仅 {avail_days} 天(偏缺货)"
    elif avail_days <= 90:
        s_stock = 10.0
        stock_note = f"可售 {avail_days} 天(健康)"
    else:
        s_stock = max(0.0, 10.0 - (avail_days - 90) / 30.0)
        stock_note = f"可售 {avail_days} 天(积压)"
    total = int(round(s_sales + s_profit + s_ad + s_stock))
    breakdown = [
        {"dim": "动销", "score": round(s_sales, 1), "max": 35,
         "note": f"近30天 {sales_30d} 件 · 动能{mom_txt}"},
        {"dim": "利润", "score": round(s_profit, 1), "max": 35, "note": profit_note},
        {"dim": "广告效率", "score": round(s_ad, 1), "max": 20, "note": ad_note},
        {"dim": "库存", "score": round(s_stock, 1), "max": 10, "note": stock_note},
    ]
    return total, breakdown



LOW_SALES_30D = 3       
REAL_TRACTION_30D = 5   


def _diagnose(shelf_days: Optional[int], gross_margin: Optional[float], sales_30d: int,
              avail_days: Optional[float], acos: Optional[float], ad_sales: float,
              momentum: str):
    """返回 (动作, 命中红线[], 判定原因文字)。"""
    if shelf_days is None and sales_30d <= 0:
        return "观察", [], "尚无实际新品上架时间 → 待上架，不进入未出单判定"
    past_validation = shelf_days is not None and shelf_days > 30
    over_60 = shelf_days is not None and shelf_days > 60
    overstock = avail_days is not None and avail_days > 90
    losing = gross_margin is not None and gross_margin < 0
    no_traction = sales_30d <= LOW_SALES_30D
    real_traction = sales_30d >= REAL_TRACTION_30D
    ad_bleeding = (ad_sales > 0 and acos is not None and gross_margin is not None
                   and acos > gross_margin)
    gmp, acp = _pct(gross_margin), _pct(acos)
    days = shelf_days if shelf_days is not None else "?"

    redlines: List[str] = []
    if losing:
        redlines.append("单件亏损(毛利率<0)")
    if ad_bleeding and past_validation:
        redlines.append("广告在亏(ACOS>毛利率)")
    if overstock and no_traction:
        redlines.append("滞销积压(可售>90天)")

    
    if (over_60 and (losing or no_traction) and overstock) or \
       (past_validation and losing and no_traction and overstock):
        action = "止损清仓"
        why = [f"上架{days}天已过{'决策期' if over_60 else '验证期'}"]
        if losing:
            why.append(f"毛利率{gmp}为负")
        if no_traction:
            why.append(f"近30天仅{sales_30d}件几无动销")
        if overstock:
            why.append(f"可售{avail_days}天严重积压")
        reason = "、".join(why) + " → 建议清仓止损"
    elif real_traction and ad_bleeding:
        action = "优化广告"
        reason = (f"近30天{sales_30d}件有真实需求,但 ACOS {acp} 高于毛利率 {gmp},"
                  f"每单广告都在亏 → 先优化广告 / 压 ACOS")
    elif real_traction and (gross_margin is not None and gross_margin > 0) \
            and momentum != "down" \
            and (ad_sales <= 0 or (acos is not None and acos < gross_margin)):
        action = "加码"
        ad_txt = "暂无广告" if ad_sales <= 0 else f"ACOS {acp} 低于毛利率 {gmp}"
        reason = (f"近30天{sales_30d}件、毛利率{gmp}为正、动能未衰退、{ad_txt} "
                  f"→ 可加大投入放量")
    else:
        action = "观察"
        if not past_validation:
            reason = f"上架{days}天仍在观察/验证期,数据不足以判定 → 继续观察"
        elif no_traction:
            reason = f"近30天仅{sales_30d}件动销不足,但未同时触发亏损+积压 → 继续观察"
        else:
            reason = "有一定动销但未达加码线,也未触发止损 → 继续观察"
    return action, redlines, reason



@router.get("/ph-new-product-diagnostic")
def ph_new_product_diagnostic(
    shop: Optional[str] = Query(None),
    operator: Optional[str] = Query(None),
    period: Optional[str] = Query("30"),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    refresh: bool = False,
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
    if sid_filter == []:
        return {"summary": _empty_summary(), "adSummary": None, "items": []}

    cache_key = (shop or "", operator or "", period or "30", _scope_sig(sid_filter))
    
    if not refresh or time.time() - _LAST_COMPUTE.get(cache_key, 0) < _REFRESH_THROTTLE:
        cached = _cache_get(cache_key)
        if cached is None:
            cached = _shared_cache_load(db, cache_key)
            if cached is not None:
                _cache_put(cache_key, cached)
        if cached is not None:
            return _with_fresh_notes(cached, db)

    result = _compute_diagnostic(shop, operator, period, sid_filter, db)
    if "version" in result:
        if refresh:
            _LAST_COMPUTE[cache_key] = time.time()
        _cache_put(cache_key, result)
        _shared_cache_save(db, cache_key, sid_filter, result, touch=True)
    return _with_fresh_notes(result, db)


def _compute_diagnostic(shop, operator, period, sid_filter, db):
    """按给定可见范围全量计算(不读任何缓存)。页面冷算与 08:30 预计算共用;
    sid_filter 必须来自 _resolve_sid_filter 或共享表里记录的同一值,绝不接受前端传入。"""
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        params: Dict[str, Any] = {}
        pi = ",".join(f":team{i}" for i in range(len(_DIAGNOSTIC_GROUPS)))
        for i, g in enumerate(_DIAGNOSTIC_GROUPS):
            params[f"team{i}"] = g
        
        
        where = (
            f"s.Marketing_Team IN ({pi}) AND {_ACTIVE_STORE_FILTER} "
            f"AND {_DIAGNOSTIC_LISTING_FILTER}"
        )
        if shop:
            where += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        if operator and operator not in ("all", "全部运营"):
            where += " AND s.Merchandising = :operator"
            params["operator"] = operator
        where += _sid_in_clause(sid_filter, params, "l.sid", "scope")

        base_raw = conn.execute(text(f"""
            SELECT l.sid, l.asin, l.seller_sku, l.price AS offer_price,
                   COALESCE(NULLIF(l.local_sku,''), l.seller_sku, '') AS sku,
                   s.Shop_Name AS shop_name,
                   COALESCE(NULLIF(l.local_name,''), l.item_name, l.title, '') AS product_name,
                   s.Merchandising AS operator,
                   l.parent_asin AS parent_asin,
                   l.small_image_url AS image_url,
                   {_SHELF_EXPR} AS shelf_date,
                   CAST(l.afn_fulfillable_quantity AS UNSIGNED) AS fulfillable
            FROM listing l
            JOIN amz_shop_list s ON s.sid = l.sid
            {_NA_SHELF_JOIN}
            WHERE {where}
        """), params).mappings().all()
        if not base_raw:
            return {"summary": _empty_summary(), "adSummary": None, "items": []}
        base_raw = _attach_first_available_shelf(conn, base_raw, "shelf_date")

        
        _dedup: Dict[str, Any] = {}
        for r in base_raw:
            a = str(r["asin"] or "").strip()
            if not a:
                continue
            rr = dict(r)
            d = rr["shelf_date"]
            if not hasattr(d, "toordinal"):
                try:
                    d = date.fromisoformat(str(d)[:10])
                except Exception:
                    d = None
            rr["shelf_date"] = d
            cur = _dedup.get(a)
            if cur is None or (d is not None and (cur["shelf_date"] is None or d < cur["shelf_date"])):
                _dedup[a] = rr
        base_rows = list(_dedup.values())

        try:
            age_by_offer = fetch_age_rows_for_offers(conn, (
                (r["sid"], r["asin"], r["seller_sku"], r["shop_name"])
                for r in base_rows
                if all(str(r.get(key) or "").strip()
                       for key in ("sid", "asin", "seller_sku", "shop_name"))
            ))
            force_clearance_ready = True
        except Exception:
            logger.exception("fba_v2 age evidence unavailable for product diagnosis")
            age_by_offer = {}
            force_clearance_ready = False

        asins = sorted({str(r["asin"]).strip() for r in base_rows if r["asin"]})
        skus = sorted({str(r["sku"]).strip() for r in base_rows if r["sku"]})
        shop_names = sorted({str(r["shop_name"]).strip() for r in base_rows if r["shop_name"]})

        
        listing_map = _fetch_map_by_key(conn, """
            SELECT asin, MAX(price) AS price, MAX(first_order_time) AS first_order_time,
                   MAX(review_num) AS review_num, MAX(last_star) AS last_star,
                   MAX(seller_rank) AS seller_rank, MAX(small_rank) AS small_rank,
                   MAX(CAST(NULLIF(afn_inbound_shipped_quantity,'') AS UNSIGNED)) AS inb_shipped,
                   MAX(CAST(NULLIF(afn_inbound_working_quantity,'') AS UNSIGNED)) AS inb_working,
                   MAX(CAST(NULLIF(afn_inbound_receiving_quantity,'') AS UNSIGNED)) AS inb_receiving
            FROM listing WHERE asin IN ({ph}) GROUP BY asin
        """, asins, "asin")

        
        
        
        
        
        
        
        
        margin_map = _fetch_map_by_key(conn, f"""
            SELECT m.ASIN AS asin,
                   SUM(m.Gross_profit * COALESCE(er.rate_to_cny, 1)) AS gp_all_cny,
                   SUM(m.Gross_profit * COALESCE(er.rate_to_usd, 1)) AS gp_all_usd,
                   SUM(CASE WHEN m.amount > 0 THEN m.Gross_profit * COALESCE(er.rate_to_usd, 1) ELSE 0 END) AS gp,
                   SUM(m.amount * COALESCE(er.rate_to_usd, 1)) AS amt,
                   SUM(CAST(NULLIF(m.volume,'') AS DECIMAL(14,2))) AS vol,
                   SUM(m.selling_fee * COALESCE(er.rate_to_cny, 1)) AS selling_fee,
                   SUM(m.fulfillment_fee * COALESCE(er.rate_to_cny, 1)) AS fulfillment_fee,
                   SUM(m.total_stock_fee * COALESCE(er.rate_to_cny, 1)) AS stock_fee,
                   SUM(m.ad_volume) AS ad_volume,
                   SUM(m.refund_quantity) AS refund_qty
            FROM margin m
            LEFT JOIN monthly_exchange_rate er
              ON er.currency_code = m.Currency AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE {_period_where('m.datetime', period)}
            GROUP BY m.ASIN
        """, asins, "asin", single_scan=True)

        
        
        ad_map = _fetch_map_by_key(conn, f"""
            SELECT d.asin_info AS asin,
                   SUM(d.impressions) AS impressions, SUM(d.clicks) AS clicks,
                   SUM(d.cost * COALESCE(er.rate_to_usd, 1)) AS cost,
                   SUM(d.sales * COALESCE(er.rate_to_usd, 1)) AS sales,
                   SUM(d.orders) AS orders, SUM(d.units) AS units
            FROM sp_report_daily d
            LEFT JOIN amz_shop_list s ON s.Shop_Name = d.shop_name COLLATE utf8mb4_general_ci
            LEFT JOIN monthly_exchange_rate er
              ON er.currency_code = COALESCE(NULLIF(TRIM(s.Currency), ''), {_MKT_CCY_CASE})
                 AND er.year = YEAR(d.report_date) AND er.month = MONTH(d.report_date)
            WHERE d.shop_name IN ({{ph}}) AND d.entity_level = '商品广告'
              AND {_period_where('d.report_date', period)}
            GROUP BY d.asin_info
        """, shop_names, "asin")
        
        
        

        
        
        margin_by_shop = _fetch_map_by_key(conn, f"""
            SELECT m.shop AS shop,
                   SUM(m.amount * COALESCE(er.rate_to_usd, 1)) AS revenue
            FROM margin m
            LEFT JOIN monthly_exchange_rate er
              ON er.currency_code = m.Currency AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE m.shop IN ({{ph}}) AND {_period_where('m.datetime', period)}
            GROUP BY m.shop
        """, shop_names, "shop")
        ad_summary = _summarize_store_ad(ad_map, margin_by_shop, set(asins))

        
        sale_map = _fetch_map_by_key(conn, """
            SELECT ASIN AS asin,
              SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)  THEN Sales ELSE 0 END) AS s7,
              SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 14 DAY) THEN Sales ELSE 0 END) AS s14,
              SUM(CASE WHEN order_time >= DATE_SUB(CURDATE(), INTERVAL 21 DAY) THEN Sales ELSE 0 END) AS s21,
              SUM(Sales) AS s30
            FROM sale_all
            WHERE ASIN IN ({ph}) AND order_time >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
            GROUP BY ASIN
        """, asins, "asin")

        
        cost_map = _fetch_map_by_key(conn, """
            SELECT sku, MAX(cg_price) AS cg_price, MAX(category_name) AS category_name FROM productList
            WHERE sku IN ({ph}) GROUP BY sku
        """, skus, "sku") if skus else {}

        
        
        try:
            traffic_map = _fetch_map_by_key(conn, """
                SELECT asin, shop, sessions, page_views, units_ordered, ordered_sales,
                       unit_session_pct, buybox_pct, window_start, window_end
                FROM ph_sales_traffic WHERE asin IN ({ph})
            """, asins, ("shop", "asin"))
        except Exception:
            traffic_map = {}

        
        sale_band_map = _listing_band_map(conn, {r["asin"]: r["shelf_date"] for r in base_rows})

        today = date.today()
        age_now = datetime.now()
        items: List[Dict[str, Any]] = []
        for r in base_rows:
            asin = str(r["asin"]).strip()
            sku = str(r["sku"] or "").strip()
            shelf = r["shelf_date"]
            shelf_days = (today - shelf).days + 1 if shelf else None
            sm = sale_map.get(asin, {})
            s7, s14, s21, s30 = _to_int(sm.get("s7")), _to_int(sm.get("s14")), _to_int(sm.get("s21")), _to_int(sm.get("s30"))
            fulfillable = _to_int(r["fulfillable"])
            avg_daily30 = s30 / 30.0

            lg = listing_map.get(asin, {})
            mg = margin_map.get(asin, {})
            ad = ad_map.get(asin, {})
            cg = _to_float((cost_map.get(sku) or {}).get("cg_price"))
            category = str((cost_map.get(sku) or {}).get("category_name") or "").strip()

            gp = _to_float(mg.get("gp"))                       
            gp_all_cny = _to_float(mg.get("gp_all_cny"))       
            amt = _to_float(mg.get("amt"))                     
            vol = _to_float(mg.get("vol"))
            pack_fee_cny = PACK_FEE_CNY * vol                  
            pack_fee_usd = (PACK_FEE_CNY / CNY_PER_USD) * vol  
            net_profit_cny = gp_all_cny - pack_fee_cny         
            gross_margin = _div(gp - pack_fee_usd, amt)        
            net_margin = _div(_to_float(mg.get("gp_all_usd")) - pack_fee_usd, amt)  
            unit_profit_cny = _div(net_profit_cny, vol)        
            aov = _div(amt, vol) or _to_float(lg.get("price"))  

            imp = _to_int(ad.get("impressions"))
            clk = _to_int(ad.get("clicks"))
            cost = _to_float(ad.get("cost"))                   
            ad_sales = _to_float(ad.get("sales"))              
            ad_orders = _to_int(ad.get("orders"))
            ctr = _div(clk, imp)
            cpc = _div(cost, clk)                              
            acos = _div(cost, ad_sales)                        
            break_even_acos = gross_margin                     
            acos_gap = (
                break_even_acos - acos
                if break_even_acos is not None and acos is not None
                else None
            )
            if acos_gap is None:
                acos_status = "unknown"
            elif acos_gap < 0:
                acos_status = "over"
            elif break_even_acos > 0 and acos > break_even_acos * 0.8:
                acos_status = "near"
            else:
                acos_status = "safe"
            cvr = _div(ad_orders, clk)
            cpa = _div(cost, ad_orders)                        
            tacos = _div(cost, amt)                            
            ad_dep = _div(ad_orders, vol)                      
            roas = _div(ad_sales, cost)                        
            inbound = _to_int(lg.get("inb_shipped")) + _to_int(lg.get("inb_working")) + _to_int(lg.get("inb_receiving"))
            capital_cny = round(fulfillable * cg, 2) if cg else None  

            if avg_daily30 > 0:
                avail_days = round(fulfillable / avg_daily30, 1)
            elif fulfillable == 0:
                avail_days = 0.0
            else:
                avail_days = None

            momentum = _momentum(s7, s14)
            action, redlines, action_reason = _diagnose(shelf_days, gross_margin, s30, avail_days,
                                                         acos, ad_sales, momentum)
            age_key = (str(r["sid"] or "").strip(), asin.upper(),
                       str(r["seller_sku"] or "").strip().lower(),
                       str(r["shop_name"] or "").strip())
            age_evidence = (summarize_offer_age(age_by_offer.get(age_key, ()),
                                                 sales_30d=s30, now=age_now)
                            if force_clearance_ready else
                            {"status": "unavailable", "reason": "fba_v2 库龄数据暂不可读"})
            if age_evidence.get("action") == "强制清仓":
                action = "强制清仓"
                action_reason = age_evidence["reason"] + "；真实库存证据预演，尚未开案或通知"
                redlines.append("库龄超过150天的可售库存")
            score, score_breakdown = _health_score(s30, momentum, gross_margin, acos, ad_sales, avail_days)

            first_ot = str(lg.get("first_order_time")).strip() if lg.get("first_order_time") else ""
            has_order = bool(first_ot) or s30 > 0 or vol > 0
            no_sale_days = shelf_days if not has_order else None

            sbm = sale_band_map.get(asin, {})
            item_bands = {k: {"units": _to_int(sbm.get(k)),
                              "state": _band_state(shelf_days - 1 if shelf_days is not None else None, lo, hi, _to_int(sbm.get(k)))}
                          for k, _, lo, hi in _LIFE_BANDS}

            tr = traffic_map.get((str(r["shop_name"] or "").strip(), asin))
            conversion = None
            if tr:
                conversion = {
                    "sessions": _to_int(tr.get("sessions")),
                    "unitSessionPct": _to_float(tr.get("unit_session_pct")),   
                    "units": _to_int(tr.get("units_ordered")),
                    "sales": round(_to_float(tr.get("ordered_sales")), 2),
                    "pageViews": _to_int(tr.get("page_views")),
                    "buyboxPct": _to_float(tr.get("buybox_pct")),
                    "window": f"{tr.get('window_start') or ''}~{tr.get('window_end') or ''}",
                }

            items.append({
                "asin": asin, "sku": sku, "sellerSku": r["seller_sku"], "sid": str(r["sid"]), "shop": r["shop_name"] or "",
                "operator": r["operator"] or "", "category": category,
                "parentAsin": (r["parent_asin"] or "").strip(),
                "title": r["product_name"] or "", "image": r["image_url"] or "",
                "listingPrice": _listing_price(r.get("offer_price")),
                "shelfDays": shelf_days, "shelfDate": _fmt_date(shelf),
                "lifecycle": _lifecycle(shelf_days),
                "healthScore": score, "action": action, "momentum": momentum,
                "hasOrder": has_order,
                "noSaleDays": no_sale_days,
                "hitRedlines": redlines, "actionReason": action_reason,
                "clearanceEvidence": age_evidence,
                "scoreBreakdown": score_breakdown,
                "sales": {
                    "s7": s7, "s14": s14, "s21": s21, "s30": s30,
                    "avgDaily7": round(s7 / 7.0, 2), "avgDaily30": round(avg_daily30, 2),
                    "totalUnits": int(vol), "revenue": round(amt, 2),
                    "firstOrderTime": first_ot,
                },
                "profit": {
                    "grossMargin": round(gross_margin, 4) if gross_margin is not None else None,
                    "netMargin": round(net_margin, 4) if net_margin is not None else None,
                    "grossProfit": round(net_profit_cny, 2), "unitProfit": round(unit_profit_cny, 2) if unit_profit_cny is not None else None,
                    "aov": round(aov, 2) if aov is not None else None, "cgPrice": round(cg, 2) if cg else None,
                    "packFee": round(PACK_FEE_CNY * vol, 2),
                    "sellingFee": round(_to_float(mg.get("selling_fee")), 2),
                    "fulfillmentFee": round(_to_float(mg.get("fulfillment_fee")), 2),
                    "stockFee": round(_to_float(mg.get("stock_fee")), 2),
                },
                "ad": {
                    "impressions": imp, "clicks": clk, "cost": round(cost, 2),
                    "adSales": round(ad_sales, 2), "adOrders": ad_orders,
                    "ctr": round(ctr, 4) if ctr is not None else None,
                    "cpc": round(cpc, 2) if cpc is not None else None,
                    "acos": round(acos, 4) if acos is not None else None,
                    "breakEvenAcos": round(break_even_acos, 4) if break_even_acos is not None else None,
                    "acosGap": round(acos_gap, 4) if acos_gap is not None else None,
                    "acosStatus": acos_status,
                    "cvr": round(cvr, 4) if cvr is not None else None,
                    "cpa": round(cpa, 2) if cpa is not None else None,
                    "tacos": round(tacos, 4) if tacos is not None else None,
                    "adDependency": round(ad_dep, 4) if ad_dep is not None else None,
                    "roas": round(roas, 2) if roas is not None else None,
                },
                "stock": {
                    "fulfillable": fulfillable, "availableDays": avail_days,
                    "returnRate": round(_div(_to_float(mg.get("refund_qty")), vol), 4) if vol else None,
                    "refundQty": _to_int(mg.get("refund_qty")),
                    "inbound": inbound, "capitalCny": capital_cny,
                },
                "review": {
                    "reviewNum": _to_int(lg.get("review_num")),
                    "star": _to_float(lg.get("last_star")),
                    "sellerRank": (str(lg.get("seller_rank")).strip() if lg.get("seller_rank") else ""),
                    "subRank": _sub_rank(lg.get("small_rank")),
                },
                "conversion": conversion,  
                "bands": item_bands,       
            })

        
        for it in items:
            it["note"] = ""

        
        program_notes_status = attach_clearance_program_notes(conn, items)
        items.sort(key=lambda x: x["healthScore"])  
        result = {"summary": _summarize(items), "adSummary": ad_summary, "items": items,
                  "forceClearanceReady": force_clearance_ready,
                  "version": _content_version(items),
                  "computedAt": datetime.now().isoformat(timespec="seconds")}
        
        if (period or "30") == "30":
            _save_daily_snapshot(db, items)
        result["programNotesStatus"] = program_notes_status
        return result


def run_ph_diagnostic_precompute_job(db=None) -> Dict[str, Any]:
    """每天 08:30:重算最近 7 天有人打开过的近 30 天口径范围 + 全公司范围,写入共享表。
    其它口径(90 天 / 本年 / 全部)仍按需现算。范围取自共享表里记录的 sid 列表,不经任何用户输入。"""
    own_session = db is None
    if own_session:
        from database import SessionLocal

        db = SessionLocal()
    try:
        since = datetime.now() - timedelta(days=_PRECOMPUTE_LOOKBACK_DAYS)
        scopes = {("", "", "30", _scope_sig(None)): None}
        for row in db.query(PhDiagResultCache).filter(
            PhDiagResultCache.period == "30", PhDiagResultCache.last_access_at >= since
        ).all():
            key = tuple(json.loads(row.cache_key))
            scopes[key] = json.loads(row.sid_filter_json) if row.sid_filter_json else None
        done = failed = 0
        for key, sid_filter in scopes.items():
            shop, operator, period, _sig = key
            try:
                result = _compute_diagnostic(shop or None, operator or None, period, sid_filter, db)
                if "version" in result:
                    _shared_cache_save(db, key, sid_filter, result, touch=False)
                done += 1
            except Exception:
                logger.exception("ph diagnostic precompute failed for %s", key)
                _safe_rollback(db)
                failed += 1
        summary = {"scopes": len(scopes), "done": done, "failed": failed}
        print(f"[ph-diagnostic-precompute] {summary}")
        return summary
    finally:
        if own_session:
            db.close()


def _with_fresh_notes(result, db):
    """附加运营备注(门户库 bi_portal;按 sid+asin 匹配)。每次请求现查、返回副本,不改缓存本体。"""
    items = result.get("items") or []
    if not items or db is None:
        return result
    note_rows = db.query(PhDiagNote).filter(
        PhDiagNote.asin.in_(sorted({it["asin"] for it in items}))
    ).all()
    note_map = {(nr.sid, nr.asin): nr.note for nr in note_rows}
    return dict(result, items=[dict(it, note=note_map.get((it["sid"], it["asin"]), "")) for it in items])


def _diagnostic_key(item):
    return json.dumps([str(item.get(k) or "") for k in ("sid", "asin", "sku")], ensure_ascii=False)


_INDEX_FIELDS = ("sid", "asin", "sku", "shop", "title", "parentAsin", "category", "operator",
                 "shelfDays", "lifecycle", "hasOrder", "noSaleDays", "healthScore", "action", "listingPrice")


def _index_row(item):
    row = {key: item.get(key) for key in _INDEX_FIELDS}
    row["key"] = _diagnostic_key(item)
    row["sales"] = {key: (item.get("sales") or {}).get(key) for key in ("s7", "s30", "avgDaily7")}
    row["profit"] = {"grossMargin": (item.get("profit") or {}).get("grossMargin")}
    row["ad"] = {"acos": (item.get("ad") or {}).get("acos")}
    row["stock"] = {key: (item.get("stock") or {}).get(key) for key in ("fulfillable", "availableDays")}
    row["hitRedlines"] = [None] * len(item.get("hitRedlines") or [])
    return row


def _content_version(items) -> str:
    """首屏索引内容的指纹。缓存是进程内的,索引和翻页可能由不同 worker、或缓存过期后重算得出;
    用计算时刻当版本号会让「数据没变」也判成不一致 → 翻页 409。只取索引可见字段,明细变化不打断翻页。"""
    payload = json.dumps([_index_row(item) for item in items], ensure_ascii=False,
                         sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _diagnostic_index(result):
    """Small full-scope index for exact browser filtering/order; no detail payloads."""
    rows = [_index_row(item) for item in result.get("items", [])]
    return {"items": rows, "summary": result.get("summary"),
            "forceClearanceReady": result.get("forceClearanceReady", False), "detailPageSize": 50,
            "version": result.get("version", ""), "computedAt": result.get("computedAt")}


@router.get("/ph-new-product-diagnostic/index")
def ph_diagnostic_index(
    operator: Optional[str] = Query(None), period: str = Query("30"),
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db),
    refresh: bool = Query(False),
):
    result = ph_new_product_diagnostic(shop=None, operator=operator, period=period,
                                       current_user=current_user, db=db, refresh=refresh)
    return _diagnostic_index(result)


@router.get("/ph-new-product-diagnostic/page")
def ph_diagnostic_page(
    keys: str = Query(..., max_length=16000), operator: Optional[str] = Query(None),
    period: str = Query("30"), current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    version: Optional[str] = Query(None, max_length=64),
):
    try:
        requested = json.loads(keys)
        if not isinstance(requested, list) or not 1 <= len(requested) <= 50 or any(not isinstance(k, str) for k in requested):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "每页只能请求 1–50 个产品")
    
    result = ph_new_product_diagnostic(shop=None, operator=operator, period=period,
                                       current_user=current_user, db=db)
    if isinstance(version, str) and version and version != result.get("version"):
        raise HTTPException(409, "诊断数据已更新，请刷新列表")
    by_key = {_diagnostic_key(item): item for item in result.get("items", [])}
    if any(key not in by_key for key in requested):
        raise HTTPException(409, "产品范围已变化，请刷新列表")
    return {"items": [dict(by_key[key], key=key) for key in requested]}


@router.get("/ph-new-product-diagnostic/progress")
def ph_diag_action_progress(
    shop: Optional[str] = Query(None),
    operator: Optional[str] = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """近四周诊断池规模与动作成效；数据来自每日快照。"""
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
    if sid_filter == []:
        return {"historyReady": False, "weeks": [], "actions": []}

    params = {
        "start": date.today() - timedelta(days=34),
        "shop": (shop or "").strip(),
        "operator": (operator or "").strip(),
    }
    try:
        rows = db.execute(text("""
            SELECT snapshot_date, sid, asin, sku, action, sales_7d, gross_profit,
                   ad_orders, acos, fulfillable, health_score
            FROM ph_diag_daily_snapshot
            WHERE snapshot_date >= :start
              AND (:shop = '' OR shop = :shop)
              AND (:operator = '' OR operator = :operator)
            ORDER BY snapshot_date
        """), params).mappings().all()
    except Exception:
        db.rollback()
        return {"historyReady": False, "weeks": [], "actions": []}

    allowed_sids = None if sid_filter is None else {str(v) for v in sid_filter}
    by_week: Dict[date, Dict[tuple, Dict[str, Any]]] = {}
    for raw in rows:
        if allowed_sids is not None and str(raw.get("sid") or "") not in allowed_sids:
            continue
        raw_date = raw.get("snapshot_date")
        try:
            snapshot_date = raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date)[:10])
        except (TypeError, ValueError):
            continue
        week = snapshot_date - timedelta(days=snapshot_date.weekday())
        key = (str(raw.get("sid") or ""), str(raw.get("asin") or ""), str(raw.get("sku") or ""))
        row = dict(raw)
        row["snapshot_date"] = snapshot_date
        row["sales_7d"] = _to_int(row.get("sales_7d"))
        row["gross_profit"] = _to_float(row.get("gross_profit"))
        row["ad_orders"] = _to_int(row.get("ad_orders"))
        row["acos"] = _to_float(row.get("acos")) if row.get("acos") is not None else None
        row["fulfillable"] = _to_int(row.get("fulfillable"))
        row["health_score"] = _to_float(row.get("health_score"))
        current = by_week.setdefault(week, {}).get(key)
        if current is None or snapshot_date >= current["snapshot_date"]:
            by_week[week][key] = row

    weeks = sorted(by_week)[-4:]
    if not weeks:
        return {"historyReady": False, "weeks": [], "actions": []}

    action_names = ("止损清仓", "优化广告", "观察", "加码")
    latest_week = weeks[-1]
    previous_week = weeks[-2] if len(weeks) > 1 else None
    action_rows = []
    for action in action_names:
        counts = [sum(1 for row in by_week[w].values() if row.get("action") == action) for w in weeks]
        latest = {key: row for key, row in by_week[latest_week].items() if row.get("action") == action}
        previous = ({key: row for key, row in by_week[previous_week].items() if row.get("action") == action}
                    if previous_week else {})
        common = sorted(set(latest) & set(previous))
        improved = sum(1 for key in common if _progress_improved(action, previous[key], latest[key]))

        stagnant = 0
        if len(weeks) >= 3:
            for key, newest in latest.items():
                history = [by_week[w].get(key) for w in weeks]
                same_action = [row for row in history if row and row.get("action") == action]
                if len(same_action) >= 3 and not _progress_improved(action, same_action[0], newest):
                    stagnant += 1

        delta = counts[-1] - counts[-2] if len(counts) > 1 else None
        action_rows.append({
            "action": action,
            "counts": counts,
            "currentCount": counts[-1],
            "delta": delta,
            "comparable": len(common),
            "improved": improved,
            "effectiveness": round(improved / len(common), 4) if common else None,
            "stagnantCount": stagnant,
        })
    return {
        "historyReady": len(weeks) >= 2,
        "weeks": [w.strftime("%m/%d") for w in weeks],
        "actions": action_rows,
    }


@router.post("/ph-new-product-diagnostic/note")
def save_ph_diag_note(
    payload: DiagNoteIn,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """保存/更新单个新品的运营备注(门户库)。"""
    sid = (payload.sid or "").strip()
    asin = (payload.asin or "").strip()
    if not sid or not asin:
        return {"ok": False, "error": "missing sid/asin"}
    who = (getattr(current_user, "full_name", None) or getattr(current_user, "username", None) or "") if current_user else ""
    row = db.query(PhDiagNote).filter_by(sid=sid, asin=asin).first()
    if row:
        row.note = payload.note or ""
        row.updated_by = who
    else:
        db.add(PhDiagNote(sid=sid, asin=asin, note=payload.note or "", updated_by=who))
    db.commit()
    return {"ok": True}


@router.post("/ph-new-product-diagnostic/export")
def export_ph_diag_xlsx(
    payload: ExportIn,
    current_user: User = Depends(get_current_active_user),
):
    """把前端组好的四维度数据写成多 Sheet 的 .xlsx 返回下载。
    前端按 DIMS 列定义组 headers/rows(含必带 本地SKU/品名/站点/ASIN),后端只负责写 Excel。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    wb.remove(wb.active)
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="2563EB")
    for sh in payload.sheets:
        title = (sh.name or "Sheet")[:31]
        ws = wb.create_sheet(title=title)
        ws.append(sh.headers)
        for c in ws[1]:
            c.font = head_font
            c.fill = head_fill
            c.alignment = Alignment(vertical="center")
        for row in sh.rows:
            ws.append(["" if v is None else v for v in row])
        ws.freeze_panes = "A2"
        
        for i, h in enumerate(sh.headers, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(42, max(10, len(str(h)) + 4))

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    from urllib.parse import quote
    fname = (payload.filename or "export").replace('"', "")
    
    disp = f"attachment; filename=export.xlsx; filename*=UTF-8''{quote(fname)}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disp},
    )



_LIFE_BANDS = [  
    ("b0_7",  "0-7天",  0, 6),
    ("b0_14", "0-14天", 0, 13),
    ("b0_30", "0-30天", 0, 29),
    ("b0_60", "0-60天", 0, 59),
    ("b0_90", "0-90天", 0, 89),
]


def _band_state(age: Optional[int], lo: int, hi: int, units: int) -> str:
    """产品年龄相对某区间[lo,hi]的动销态:notyet 未到 / inprogress 进行中 / sold 出单 / nosale 未出单。
    开区间(hi 极大,如 90+)进入即按累计出单/未出单评。"""
    if age is None:
        return "unknown"
    if age < lo:
        return "notyet"
    if hi >= 10 ** 8:
        return "sold" if units > 0 else "nosale"
    if age <= hi:
        return "inprogress"
    return "sold" if units > 0 else "nosale"




_NA_SHELF_JOIN = (
    "LEFT JOIN (SELECT sid, asin, sku, MIN(shelf_time) AS na_shelf FROM new_arrival_monitoring_history "
    "WHERE shelf_time IS NOT NULL AND asin IS NOT NULL AND asin <> '' "
    "AND sku IS NOT NULL AND sku <> '' GROUP BY sid, asin, sku) na "
    "ON na.sid = l.sid "
    "AND na.asin COLLATE utf8mb4_0900_ai_ci = l.asin "
    "AND na.sku COLLATE utf8mb4_0900_ai_ci = COALESCE(NULLIF(l.local_sku,''), l.seller_sku)"
)
_SHELF_EXPR = "DATE(na.na_shelf)"


def _attach_first_available_shelf(conn, rows, field):
    """补监控漏覆盖；在 ASIN 展示去重前按当前完整 offer 查询。"""
    rows = [dict(row) for row in rows]
    today = date.today()
    for row in rows:
        raw = row.get(field)
        try:
            parsed = date.fromisoformat(str(raw)[:10]) if raw else None
        except (TypeError, ValueError):
            parsed = None
        row[field] = parsed if parsed and parsed <= today else None
    first_dates = fetch_first_available_dates(conn, [row for row in rows if row[field] is None])
    for row in rows:
        first = first_dates.get(first_available_key(row))
        if first is not None:
            row[field] = first.date()
    return rows


def _listing_band_map(conn, shelf_by_asin) -> Dict[str, Any]:
    """当前可见 ASIN 按已解析首可售日期分桶；ASIN 聚合口径保持不变。"""
    band_cols = ",\n".join(
        f"SUM(CASE WHEN DATEDIFF(sa.order_time, u.shelf) BETWEEN {lo} AND {hi} THEN sa.Sales ELSE 0 END) AS {k}"
        for k, _, lo, hi in _LIFE_BANDS)
    entries = [(asin, shelf) for asin, shelf in shelf_by_asin.items() if shelf is not None]
    result = {}
    for offset in range(0, len(entries), 200):
        params = {}
        selects = []
        for index, (asin, shelf) in enumerate(entries[offset:offset + 200]):
            params[f"band_asin{index}"] = asin
            params[f"band_shelf{index}"] = shelf
            selects.append(f"SELECT :band_asin{index} AS asin, :band_shelf{index} AS shelf")
        rows = conn.execute(text(f"""
            SELECT sa.ASIN AS asin, {band_cols}
            FROM ({' UNION ALL '.join(selects)}) u
            JOIN sale_all sa ON sa.ASIN = u.asin COLLATE utf8mb4_0900_ai_ci
            WHERE sa.order_time >= u.shelf AND sa.order_time <= NOW()
            GROUP BY sa.ASIN
        """), params).mappings().all()
        result.update({str(r["asin"]).strip(): r for r in rows})
    return result


@router.get("/ph-lifecycle-sales")
def ph_lifecycle_sales(
    operator: Optional[str] = Query(None),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """全量在售(status=1)PH listing 的生命周期动销：每个产品自实际新品上架时间起，
    在 0-7/8-14/15-30/30-60/60-90/90+ 各区间是否出单(sale_all 按下单龄 DATEDIFF 分桶)。
    每区间三态:sold 出单 / nosale 已评完未出单 / inprogress 进行中(年龄未过该区间末)。"""
    eng = _get_engine()
    empty = {"bands": [{"key": k, "label": lb, "sold": 0, "nosale": 0, "inProgress": 0, "rate": None}
                       for k, lb, _, _ in _LIFE_BANDS], "items": [], "total": 0}
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty
        cache_key = ("LIFE", operator or "", _scope_sig(sid_filter))
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        params: Dict[str, Any] = {}
        pi = ",".join(f":team{i}" for i in range(len(_DIAGNOSTIC_GROUPS)))
        for i, g in enumerate(_DIAGNOSTIC_GROUPS):
            params[f"team{i}"] = g
        where = (
            f"s.Marketing_Team IN ({pi}) AND {_ACTIVE_STORE_FILTER} "
            "AND l.status='1' AND IFNULL(l.is_delete,0)=0"
        )
        if operator and operator not in ("all", "全部运营"):
            where += " AND s.Merchandising = :operator"
            params["operator"] = operator
        where += _sid_in_clause(sid_filter, params, "l.sid", "scope")

        base_raw = conn.execute(text(f"""
            SELECT l.asin, l.seller_sku,
                   COALESCE(NULLIF(l.local_sku,''), l.seller_sku, '') AS sku,
                   COALESCE(NULLIF(l.local_name,''), l.item_name, l.title, '') AS name,
                   l.small_image_url AS image, l.parent_asin AS parent_asin,
                   {_SHELF_EXPR} AS shelf,
                   CAST(l.afn_fulfillable_quantity AS UNSIGNED) AS fulfillable,
                   s.Shop_Name AS shop, s.Merchandising AS operator, l.sid AS sid
            FROM listing l JOIN amz_shop_list s ON s.sid = l.sid
            {_NA_SHELF_JOIN}
            WHERE {where}
        """), params).mappings().all()
        if not base_raw:
            return empty
        base_raw = _attach_first_available_shelf(conn, base_raw, "shelf")

        
        def _parse_d(v):
            if v is None:
                return None
            if hasattr(v, "toordinal"):
                return v
            try:
                return date.fromisoformat(str(v)[:10])
            except Exception:
                return None
        by_asin: Dict[str, Any] = {}
        for r in base_raw:
            a = str(r["asin"] or "").strip()
            if not a:
                continue
            d = _parse_d(r["shelf"])
            cur = by_asin.get(a)
            if cur is None or (d is not None and (cur["_d"] is None or d < cur["_d"])):
                rr = dict(r); rr["_d"] = d; by_asin[a] = rr
        base = list(by_asin.values())

        asins = sorted(by_asin.keys())
        skus = sorted({str(r["sku"]).strip() for r in base if r["sku"]})

        band_map = _listing_band_map(conn, {r["asin"]: r["_d"] for r in base})

        cat_map = _fetch_map_by_key(conn, """
            SELECT sku, MAX(category_name) AS category_name FROM productList
            WHERE sku IN ({ph}) GROUP BY sku
        """, skus, "sku") if skus else {}

        today = date.today()
        summ = {k: {"sold": 0, "nosale": 0, "inProgress": 0} for k, _, _, _ in _LIFE_BANDS}
        items: List[Dict[str, Any]] = []
        for r in base:
            asin = str(r["asin"]).strip()
            sku = str(r["sku"] or "").strip()
            shelf_d = r["_d"]
            age = (today - shelf_d).days + 1 if shelf_d else None
            bm = band_map.get(asin, {})
            bands_out = {}
            for k, lb, lo, hi in _LIFE_BANDS:
                units = _to_int(bm.get(k))
                state = _band_state(age - 1 if age is not None else None, lo, hi, units)
                bands_out[k] = {"units": units, "state": state}
                if state == "sold":
                    summ[k]["sold"] += 1
                elif state == "nosale":
                    summ[k]["nosale"] += 1
                elif state == "inprogress":
                    summ[k]["inProgress"] += 1
            items.append({
                "asin": asin, "sku": sku, "sid": str(r["sid"]),
                "shop": r["shop"] or "", "operator": r["operator"] or "",
                "category": str((cat_map.get(sku) or {}).get("category_name") or "").strip(),
                "parentAsin": (r["parent_asin"] or "").strip(),
                "title": r["name"] or "", "image": r["image"] or "",
                "shelfDate": _fmt_date(shelf_d) if shelf_d else "",
                "ageDays": age, "fulfillable": _to_int(r["fulfillable"]),
                "bands": bands_out,
            })

        bands_summary = []
        for k, lb, _, _ in _LIFE_BANDS:
            sd, ns, ip = summ[k]["sold"], summ[k]["nosale"], summ[k]["inProgress"]
            done = sd + ns
            bands_summary.append({"key": k, "label": lb, "sold": sd, "nosale": ns,
                                  "inProgress": ip, "rate": round(sd / done, 4) if done else None})
        result = {"bands": bands_summary, "items": items, "total": len(items)}
        _cache_put(cache_key, result)
        return result


def _empty_summary() -> Dict[str, int]:
    return {"total": 0, "止损清仓": 0, "优化广告": 0, "观察": 0, "加码": 0}


def _summarize(items: List[Dict[str, Any]]) -> Dict[str, int]:
    out = _empty_summary()
    out["total"] = len(items)
    for it in items:
        out[it["action"]] = out.get(it["action"], 0) + 1
    return out
