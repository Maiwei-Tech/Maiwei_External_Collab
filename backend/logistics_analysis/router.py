
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional

import requests
from fastapi import APIRouter, Depends, HTTPException, Query

from logistics_analysis import analysis
from logistics_analysis.feishu_read import BudgetExceeded, SheetReader, read_month_sheets
from portal.menu_access import require_menu_eager
from purchase_plan_sheet.feishu_sheets import FeishuSheetsError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/logistics-analysis", tags=["物流数据分析"])

_MENU = require_menu_eager("warehouse_admin")
MIN_REFRESH_GAP = 30          
FAIL_COOLDOWN = 60            
READ_BUDGET = 40              
SHIP_LAST_COL = "Z"           
OPS_LAST_COL = "Q"            


_cache: Dict[str, Any] = {"data": None, "at": None, "failed_at": None, "error": None}
_fetch_lock = threading.Lock()


def _cfg() -> Dict[str, Any]:
    from config import config
    return config.get("logistics_analysis") or {}


def _public_error(e: Exception) -> str:
    """给页面看的一句话。完整原因由调用方写日志。"""
    if isinstance(e, HTTPException):
        return str(e.detail)                     
    if isinstance(e, BudgetExceeded):
        return f"读飞书表超过 {READ_BUDGET} 秒没读完(飞书限流或网络慢)"
    if isinstance(e, FeishuSheetsError):
        return "飞书接口报错(多半是限流或机器人对表格没有权限)"
    if isinstance(e, requests.RequestException):
        return "连不上飞书(网络不通或超时)"
    return "读表程序出错"


def _load() -> Dict[str, Any]:
    """读两张飞书表 → 页面数据。任何一步失败都抛,由 _get 决定用不用旧数据。"""
    from config import config
    cfg = _cfg()
    ship_token = str(cfg.get("shipments_sheet") or "").strip()
    ops_token = str(cfg.get("ops_sheet") or "").strip()
    year = int(cfg.get("year") or datetime.now().year)
    if not ship_token or not ops_token:
        raise HTTPException(503, "config.yaml 的 logistics_analysis 没配两张表的 token")
    creds = config.get("feishu") or {}
    if not creds.get("app_id") or not creds.get("app_secret"):
        raise HTTPException(503, "飞书主应用(雅典娜)凭证未配置:FEISHU_APP_ID / FEISHU_APP_SECRET")
    reader = SheetReader(str(creds["app_id"]), str(creds["app_secret"]), budget_seconds=READ_BUDGET)
    started = time.monotonic()
    ship_book = read_month_sheets(reader, ship_token, SHIP_LAST_COL)
    ops_book = read_month_sheets(reader, ops_token, OPS_LAST_COL)

    ships, ship_problems = analysis.parse_shipment_book(ship_book["sheets"], year)
    ops, ops_problems = analysis.parse_ops_book(ops_book["sheets"], year)
    ops_by_fba = analysis.merge_tax(ships, ops)

    data = analysis.build_overview(ships, ops_by_fba,
                                   sheet_problems={"物流表": ship_problems, "运营表": ops_problems})
    data.update({
        "year": year,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "fetch_seconds": round(time.monotonic() - started, 1),
        "sources": [
            {"title": ship_book["title"], "sheets": len(ship_book["sheets"]), "rows": len(ships)},
            {"title": ops_book["title"], "sheets": len(ops_book["sheets"]), "rows": len(ops)},
        ],
        "thresholds": {"thin_days": analysis.THIN_DAYS_SAMPLES,
                       "min_country": analysis.MIN_COUNTRY_SHIPMENTS},
        "stale": False,
        "error": None,
    })
    return data


def _fallback() -> Dict[str, Any]:
    """最近一次读失败时的回应:有旧数据回旧数据 + stale,没有就 502。"""
    old, msg = _cache["data"], _cache["error"] or "读飞书表失败"
    if old is None:
        raise HTTPException(502, msg)
    return dict(old, stale=True, error=msg)


def _get(force: bool) -> Dict[str, Any]:
    ttl = int(_cfg().get("cache_seconds") or 600)
    asked = time.monotonic()
    at, failed_at = _cache["at"], _cache["failed_at"]
    if _cache["data"] is not None and at is not None and asked - at < (MIN_REFRESH_GAP if force else ttl):
        return _cache["data"]
    if failed_at is not None and asked - failed_at < FAIL_COOLDOWN:
        return _fallback()
    with _fetch_lock:
        
        if _cache["at"] is not None and _cache["at"] >= asked and _cache["data"] is not None:
            return _cache["data"]
        if _cache["failed_at"] is not None and _cache["failed_at"] >= asked:
            return _fallback()
        try:
            fresh = _load()
        except Exception as e:                                   # noqa: BLE001
            
            known = isinstance(e, (HTTPException, FeishuSheetsError, requests.RequestException))
            logger.warning("[logistics_analysis] 读飞书表失败:%r", e, exc_info=not known)
            _cache.update(failed_at=time.monotonic(), error=_public_error(e))
            return _fallback()
        _cache.update(data=fresh, at=time.monotonic(), failed_at=None, error=None)
        return fresh


@router.get("/overview")
def overview(refresh: bool = Query(False, description="true = 不用缓存,立即重读飞书"),
             _=Depends(_MENU)) -> Dict[str, Any]:
    """整页数据:各国家 → 运输方式 → 货代的时效 / 单价 / 包税递延 / 月度走势 + 数据待补。"""
    return _get(force=refresh)


def _reset_cache_for_tests(data: Optional[Dict[str, Any]] = None, age: Optional[float] = None,
                           failed_age: Optional[float] = None, error: Optional[str] = None) -> None:
    """age / failed_age = 距现在多少秒(None = 没有)。"""
    now = time.monotonic()
    _cache.update(data=data, at=None if age is None else now - age,
                  failed_at=None if failed_age is None else now - failed_age, error=error)
