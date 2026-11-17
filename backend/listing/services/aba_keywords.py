"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import threading
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from listing.db import get_db_engine


_COUNTRY_ALIAS = {"GB": "UK", "UK": "UK"}
SUPPORTED_COUNTRIES = ("UK",)

_MAX_EXEC_MS = 8000   
_BROWSE_CAP = 200     
_ENRICH_CAP = 200     
_TTL = 600.0          

_CACHE: Dict[str, Any] = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(key: str):
    with _CACHE_LOCK:
        v = _CACHE.get(key)
        if v and (time.time() - v[0]) < _TTL:
            return v[1]
    return None


def _cache_set(key: str, val):
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), val)
    return val


def normalize_country(country: Optional[str]) -> Optional[str]:
    """页面站点码 → ABA country 码;不支持的站点返回 None。"""
    return _COUNTRY_ALIAS.get((country or "").strip().upper())


def _hint() -> str:
    return f"/*+ MAX_EXECUTION_TIME({_MAX_EXEC_MS}) */"


def _esc_like(s: str) -> str:
    """转义 LIKE 通配符(MySQL 默认转义符为反斜杠),避免用户输入里的 % _ 当通配。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _agg_end(c: str, which: str):
    """See the collaboration README for environment and data scope."""
    ck = f"{which}end:{c}"
    hit = _cache_get(ck)
    if hit is not None:
        return hit
    val = None
    try:
        with get_db_engine().connect() as conn:
            row = conn.execute(
                text(f"SELECT {_hint()} {which}(data_end_time) FROM aba_search_terms WHERE country=:c"),
                {"c": c},
            ).first()
        if row and row[0]:
            val = row[0]
    except Exception:
        val = None
    return _cache_set(ck, val)


def latest_week(country: str = "UK") -> Optional[str]:
    """最新一周的 data_end_time(ISO 字符串)。"""
    c = normalize_country(country)
    if not c:
        return None
    mx = _agg_end(c, "MAX")
    return mx.isoformat() if mx else None


def list_weeks(country: str = "UK", limit: int = 16) -> List[Dict[str, str]]:
    """See the collaboration README for environment and data scope."""
    c = normalize_country(country)
    if not c:
        return []
    limit = max(1, min(int(limit or 16), 30))
    ck = f"weeks:{c}:{limit}"
    hit = _cache_get(ck)
    if hit is not None:
        return hit
    mx = _agg_end(c, "MAX")
    mn = _agg_end(c, "MIN")
    if not mx:
        return _cache_set(ck, [])
    weeks: List[Dict[str, str]] = []
    cur = mx
    floor = mn or (mx - timedelta(days=7 * limit))
    while cur >= floor and len(weeks) < limit:
        weeks.append({"start": (cur - timedelta(days=6)).isoformat(), "end": cur.isoformat()})
        cur = cur - timedelta(days=7)
    return _cache_set(ck, weeks)


def top_terms(
    country: str = "UK",
    week: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 100,
    only_converting: bool = False,
) -> Dict[str, Any]:
    """某周热门搜索词,按 search_frequency_rank 升序。

    - 默认浏览(无 q、不过滤)走缓存,页面加载零额外库压力。
    - q 非空 → 类目子串搜(LIKE '%q%'),这是运营最常用、最有用的形态。
    - only_converting → 仅 conversion_share>0,过滤品牌/影视/导航类噪声词。
    每行取 click_share_rank=1(该词被点击最多的那个 ASIN)作为代表,自然去重到"每词一行"。
    """
    c = normalize_country(country)
    if not c:
        return {"country": None, "week": None, "terms": [], "supported": False}
    we = week or latest_week(c)
    if not we:
        return {"country": c, "week": None, "terms": []}
    limit = max(1, min(int(limit or 100), _BROWSE_CAP))
    qn = (q or "").strip()

    cache_key = None
    if not qn and not only_converting:
        cache_key = f"top:{c}:{we}:{limit}"
        hit = _cache_get(cache_key)
        if hit is not None:
            return hit

    where = ["country=:c", "data_end_time=:we", "click_share_rank=1"]
    params: Dict[str, Any] = {"c": c, "we": we, "lim": limit}
    if qn:
        params["q"] = f"%{_esc_like(qn)}%"
        where.append("search_term LIKE :q")
    if only_converting:
        where.append("conversion_share > 0")

    sql = (
        f"SELECT {_hint()} search_term, search_frequency_rank AS rk, "
        f"click_share AS cs, conversion_share AS cvs, clicked_asin, clicked_item_name "
        f"FROM aba_search_terms WHERE {' AND '.join(where)} "
        f"ORDER BY search_frequency_rank ASC LIMIT :lim"
    )
    with get_db_engine().connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    terms = [{
        "term": r["search_term"],
        "rank": int(r["rk"]) if r["rk"] is not None else None,
        "clickShare": float(r["cs"]) if r["cs"] is not None else None,
        "conversionShare": float(r["cvs"]) if r["cvs"] is not None else None,
        "topAsin": r["clicked_asin"],
        "topItem": (r["clicked_item_name"] or "")[:120],
    } for r in rows]
    out = {"country": c, "week": we, "terms": terms}
    if cache_key:
        _cache_set(cache_key, out)
    return out


def enrich(terms: List[str], country: str = "UK") -> Dict[str, Any]:
    """校验一批词在 ABA 里的表现(全周维度:历史最佳排名 + 最高点击/转化占比 + 出现周数)。

    用 search_term IN (...) 走 idx_term(0.1s);返回 matched 以词的小写为键,
    便于前端把人工/运营投喂词标注成"在 ABA 里很热 / 没出现过"。
    """
    c = normalize_country(country)
    if not c:
        return {"country": None, "matched": {}, "supported": False}

    clean: List[str] = []
    seen = set()
    for t in (terms or []):
        s = str(t or "").strip()
        k = s.lower()
        if s and k not in seen and len(s) <= 120:
            seen.add(k)
            clean.append(s)
        if len(clean) >= _ENRICH_CAP:
            break
    if not clean:
        return {"country": c, "matched": {}}

    matched: Dict[str, Dict[str, Any]] = {}
    with get_db_engine().connect() as conn:
        for off in range(0, len(clean), 200):
            batch = clean[off:off + 200]
            params: Dict[str, Any] = {"c": c}
            ph = []
            for i, s in enumerate(batch):
                params[f"t{i}"] = s
                ph.append(f":t{i}")
            sql = (
                f"SELECT {_hint()} search_term, MIN(search_frequency_rank) AS best_rk, "
                f"MAX(click_share) AS cs, MAX(conversion_share) AS cvs, "
                f"COUNT(DISTINCT data_end_time) AS weeks_seen "
                f"FROM aba_search_terms WHERE country=:c AND search_term IN ({','.join(ph)}) "
                f"GROUP BY search_term"
            )
            rows = conn.execute(text(sql), params).mappings().all()
            for r in rows:
                matched[str(r["search_term"]).strip().lower()] = {
                    "term": r["search_term"],
                    "bestRank": int(r["best_rk"]) if r["best_rk"] is not None else None,
                    "clickShare": float(r["cs"]) if r["cs"] is not None else None,
                    "conversionShare": float(r["cvs"]) if r["cvs"] is not None else None,
                    "weeksSeen": int(r["weeks_seen"]) if r["weeks_seen"] is not None else None,
                }
    return {"country": c, "matched": matched}
