"""市场周期分析 —— /api/market-cycle

只读共享盘上运营导出的卖家精灵市场文件,算流量/销量季节性。
**不写任何库、不调外部 API**;拿不到目录就如实说不可用,不编数据。

可见性走 Tool ACL(工具页),不新增菜单 key —— 与 profit-calculator / ops-toolbox 同款。
"""
from __future__ import annotations

import threading
import time
from platform import system
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import get_current_active_user
from auth.models import User
from config import config

from . import service

router = APIRouter(prefix="/api/market-cycle", tags=["市场周期分析"])


_CACHE_TTL = 900.0
_cache: Dict[str, Any] = {}
_lock = threading.Lock()


def _root() -> str:
    cfg = config.get("market_cycle") or {}
    default = r"\\192.0.2.1\r\市场分析" if system() == "Windows" else "/mnt/nas-r/市场分析"
    return str(cfg.get("root") or default)


def _cached(key: str, build):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and (now - hit[0]) < _CACHE_TTL:
            return hit[1]
    value = build()
    with _lock:
        _cache[key] = (now, value)
        
        if len(_cache) > 64:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
    return value


@router.get("/markets")
def list_markets(_: User = Depends(get_current_active_user)):
    """可用市场清单。目录不可达时 available=false,并把路径回给运维排查。"""
    root = _root()

    def build():
        files = service.list_market_files(root)
        return {
            "available": bool(files),
            "root": root,
            "count": len(files),
            "note": "" if files else "市场分析目录不可访问或暂无文件（需运维确认服务器能挂载该共享盘）",
            "markets": [
                {
                    "site": f.site,
                    "siteLabel": service.SITE_LABELS.get(f.site, f.site),
                    "keyword": f.keyword,
                    "fileId": f.file_id,
                    "window": f.window,
                    "updatedAt": time.strftime("%Y-%m-%d %H:%M",
                                               time.localtime(f.mtime)) if f.mtime else "",
                }
                for f in files
            ],
        }

    return _cached(f"markets::{root}", build)


@router.get("/detail")
def market_detail(
    site: str = Query(...),
    keyword: str = Query(...),
    _: User = Depends(get_current_active_user),
):
    """单个市场的季节性分析。"""
    root = _root()
    site = str(site or "").strip().upper()
    keyword = str(keyword or "").strip()
    if not site or not keyword:
        raise HTTPException(400, "site 和 keyword 必须是非空值")

    def build():
        target: Optional[service.MarketFile] = None
        for f in service.list_market_files(root):
            if f.site == site and f.keyword.lower() == keyword.lower():
                target = f
                break
        if not target:
            return None
        return service.analyze_file(target)

    data = _cached(f"detail::{root}::{site}::{keyword.lower()}", build)
    if not data:
        raise HTTPException(404, "没有找到该市场文件")
    return data


@router.get("/product-match")
def product_market_match(
    site: str = Query(...),
    asin: str = Query(""),
    local_sku: str = Query(""),
    _: User = Depends(get_current_active_user),
):
    """按文件映射把产品精确关联到一个市场词；不做标题或关键词模糊推断。"""
    root = _root()
    normalized_site = str(site or "").strip().upper()
    if not normalized_site:
        raise HTTPException(400, "site 必须是非空值")

    def build():
        result = service.find_product_mapping(root, normalized_site, asin, local_sku)
        mapped = result.get("mapping") or {}
        keyword = str(mapped.get("keyword") or "")
        market_exists = any(
            f.site == ("GB" if normalized_site == "UK" else normalized_site)
            and f.keyword.lower() == keyword.lower()
            for f in service.list_market_files(root)
        ) if keyword else False
        result["marketExists"] = market_exists
        if not result["configured"]:
            result["note"] = "尚未配置产品市场映射文件，可先手动选择市场预览"
        elif not mapped:
            result["note"] = "映射文件中没有当前产品，请补充站点、ASIN/本地SKU和市场词"
        elif not market_exists:
            result["note"] = "产品已映射，但对应的卖家精灵市场文件尚未放入共享盘"
        else:
            result["note"] = ""
        return result

    key = (
        f"product-match::{root}::{normalized_site}::"
        f"{str(asin).upper()}::{str(local_sku).upper()}"
    )
    return _cached(key, build)


@router.get("/overview")
def markets_overview(_: User = Depends(get_current_active_user)):
    """所有市场的季节性总览:旺季月 + 流量领先量,用于横向对比与排期。"""
    root = _root()

    def build():
        rows: List[Dict[str, Any]] = []
        for f in service.list_market_files(root):
            try:
                
                d = service.analyze_file(f, include_extended=False)
            except Exception:
                
                rows.append({"site": f.site, "keyword": f.keyword,
                             "error": "解析失败"})
                continue
            rows.append({
                "site": d["site"],
                "siteLabel": d["siteLabel"],
                "keyword": d["keyword"],
                "mainKeyword": d["mainKeyword"],
                "trafficPeak": d["traffic"]["peakLabel"],
                "trafficMonths": d["traffic"]["months"],
                "salesPeak": d["sales"]["peakLabel"],
                "salesMonths": d["sales"]["months"],
                "leadMonths": d["leadMonths"],
                "seasonalStrength": d["seasonalStrength"],
                "trafficIndex": d["traffic"]["index"],
                "salesIndex": d["sales"]["index"],
            })
        
        rows.sort(key=lambda r: (r.get("seasonalStrength") or 0), reverse=True)
        return {"available": bool(rows), "root": root, "rows": rows}

    return _cached(f"overview::{root}", build)
