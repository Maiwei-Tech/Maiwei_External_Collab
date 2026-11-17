"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

TABLE = "ai_daily_pick"


DEFAULT_SINGLE_TARGET = 2000
DEFAULT_COMBO_TARGET = 300
DEFAULT_WINDOW_DAYS = 30
KEEP_DAYS = 45  

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  pick_date DATE NOT NULL,
  kind VARCHAR(8) NOT NULL,               -- 'single' | 'combo'
  item_key VARCHAR(190) NOT NULL,
  seq INT NOT NULL DEFAULT 0,             -- 当天内排名(1 起)
  marketplace VARCHAR(8) NOT NULL DEFAULT 'UK',
  source VARCHAR(24) NOT NULL DEFAULT '',
  title VARCHAR(255) NULL,
  detail_json MEDIUMTEXT NULL,            -- 卡片快照(前端直接渲染)
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_day_item (pick_date, kind, item_key),
  KEY idx_item_recent (item_key, pick_date),
  KEY idx_day_kind (pick_date, kind, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False


def ensure_table(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True



def _single_key(it: Dict[str, Any]) -> str:
    return f"pool:{str(it.get('parent_asin') or it.get('asin') or '')}"


def _combo_key(it: Dict[str, Any]) -> str:
    src = str(it.get("source") or "")
    if src == "online_online":
        a = str(it.get("compAAsin") or it.get("amazonAsin") or it.get("comp_a_sku") or "")
        b = str(it.get("compBAsin") or it.get("comp_b_sku") or "")
        lo, hi = sorted([a, b])
        return f"combo:oo:{lo}+{hi}"
    if src == "online_local":
        a = str(it.get("comp_a_sku") or "")
        b = str(it.get("compBAsin") or it.get("comp_b_sku") or "")
        return f"combo:ol:{a}+{b}"
    
    a, b = str(it.get("comp_a_sku") or ""), str(it.get("comp_b_sku") or "")
    lo, hi = sorted([a, b])
    return f"combo:ll:{lo}+{hi}"


def _single_title(it: Dict[str, Any]) -> str:
    return str(it.get("title") or it.get("asin") or "")[:255]


def _combo_title(it: Dict[str, Any]) -> str:
    return str(it.get("combo_name_cn") or it.get("title_en")
               or f"{it.get('comp_a_name') or it.get('comp_a_sku') or ''} + {it.get('comp_b_name') or it.get('comp_b_sku') or ''}")[:255]


def _recent_keys(engine: Engine, *, today: date, window_days: int) -> set:
    """近 window_days 天(不含今天)已推过的 item_key —— 用于跨天去重。"""
    start = today - timedelta(days=window_days)
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT DISTINCT item_key FROM {TABLE} "
                 f"WHERE pick_date >= :start AND pick_date < :today"),
            {"start": start, "today": today},
        ).all()
    return {str(r[0]) for r in rows}


def _blocked_keys(engine: Engine) -> set:
    """已认领 ∪ 已弃用 的 item_key(全局,不再进今日推荐)。"""
    from listing.services import ai_selection_claims as claims
    blocked = set(claims.active_claims(engine).keys())
    blocked |= set(claims.active_discards(engine).keys())
    return blocked


MIN_PICK_UNITS = 50               
MIN_PICK_UNITS_PER_VARIATION = 30 
SEASONAL_SHARE_CAP = 0.20         


def _pick_singles(engine: Engine, *, marketplace: str, target: int, exclude: set) -> List[Tuple[str, Dict[str, Any]]]:
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_product_pool
    chosen: List[Tuple[str, Dict[str, Any]]] = []
    seen: set = set()
    seasonal_cap = max(1, int(target * SEASONAL_SHARE_CAP))
    seasonal_n = 0
    page, page_size = 1, 200
    while len(chosen) < target:
        resp = ai_product_pool.query_pool(
            engine, marketplace=marketplace, status="candidate",
            sort="fit", page=page, page_size=page_size,
        )
        items = resp.get("items") or []
        if not items:
            break
        for it in items:
            key = _single_key(it)
            if not key or key == "pool:" or key in seen or key in exclude:
                continue
            units = it.get("units")
            if units is not None:
                if float(units or 0) < MIN_PICK_UNITS:
                    continue
                
                variations = float(it.get("variations") or 1) or 1
                if float(units) / max(variations, 1) < MIN_PICK_UNITS_PER_VARIATION:
                    continue
            if str(it.get("grade") or "") == "seasonal":
                if seasonal_n >= seasonal_cap:
                    continue
                seasonal_n += 1
            seen.add(key)
            chosen.append((key, it))
            if len(chosen) >= target:
                break
        if page * page_size >= int(resp.get("total") or 0):
            break
        page += 1
    return chosen


def _pick_combos(engine: Engine, *, target: int, exclude: set) -> List[Tuple[str, Dict[str, Any]]]:
    """online_online + online_local 合并按 lift 降序,combo key 去重,排除 exclude。"""
    from listing.services import combo_products
    
    depth = max(target * 12, 4000)
    merged: List[Dict[str, Any]] = []
    for fn in (combo_products.query_online_online_combos, combo_products.query_online_local_combos):
        try:
            resp = fn(engine, page=1, page_size=depth, enrich=False)
            merged.extend(resp.get("items") or [])
        except Exception as exc:  # noqa: BLE001
            print(f"[daily-radar] combo source {getattr(fn, '__name__', '?')} failed: {exc}")
    merged.sort(key=lambda x: (x.get("lift_score") or 0, x.get("fit") or 0), reverse=True)
    chosen: List[Tuple[str, Dict[str, Any]]] = []
    seen: set = set()
    for it in merged:
        key = _combo_key(it)
        if not key or key in seen or key in exclude:
            continue
        seen.add(key)
        chosen.append((key, it))
        if len(chosen) >= target:
            break
    return chosen


def generate_daily_picks(
    engine: Engine,
    *,
    single_target: int = DEFAULT_SINGLE_TARGET,
    combo_target: int = DEFAULT_COMBO_TARGET,
    window_days: int = DEFAULT_WINDOW_DAYS,
    marketplace: str = "UK",
    force: bool = False,
    pick_date: Optional[date] = None,
) -> Dict[str, Any]:
    """生成(或重生成)今日推荐。幂等:今天已生成且非 force → 直接返回现状,不重复生成。"""
    ensure_table(engine)
    today = pick_date or date.today()
    mk = (marketplace or "UK").strip().upper()

    with engine.connect() as conn:
        existing = conn.execute(
            text(f"SELECT kind, COUNT(*) FROM {TABLE} WHERE pick_date=:d GROUP BY kind"),
            {"d": today},
        ).all()
    existing_map = {str(k): int(c) for k, c in existing}
    if existing_map and not force:
        return {
            "ok": True, "date": today.isoformat(), "regenerated": False,
            "single": existing_map.get("single", 0), "combo": existing_map.get("combo", 0),
            "note": "今日已生成(未 force,跳过重生成)",
        }

    blocked = _blocked_keys(engine)
    exclude = _recent_keys(engine, today=today, window_days=window_days) | blocked

    singles = _pick_singles(engine, marketplace=mk, target=max(0, int(single_target)), exclude=exclude)
    
    combos = _pick_combos(engine, target=max(0, int(combo_target)), exclude=exclude)

    
    
    
    
    fresh_singles = len(singles)
    if len(singles) < int(single_target):
        refill_exclude = blocked | {k for k, _ in singles}
        refills = _pick_singles(engine, marketplace=mk,
                                target=int(single_target) - len(singles), exclude=refill_exclude)
        for _k, it in refills:
            it["refill"] = True
        singles = singles + refills
    fresh_combos = len(combos)
    if len(combos) < int(combo_target):
        refill_exclude = blocked | {k for k, _ in combos}
        refills_c = _pick_combos(engine, target=int(combo_target) - len(combos), exclude=refill_exclude)
        for _k, it in refills_c:
            it["refill"] = True
        combos = combos + refills_c

    rows: List[Dict[str, Any]] = []
    for i, (key, it) in enumerate(singles, start=1):
        rows.append({
            "d": today, "kind": "single", "key": key, "seq": i, "mk": mk,
            "src": "pool", "title": _single_title(it),
            "detail": json.dumps(it, ensure_ascii=False, default=str),
        })
    for i, (key, it) in enumerate(combos, start=1):
        
        if not it.get("combo_name_cn") and not it.get("title_en"):
            it["combo_name_cn"] = _combo_title(it)
        rows.append({
            "d": today, "kind": "combo", "key": key, "seq": i, "mk": mk,
            "src": str(it.get("source") or ""), "title": _combo_title(it),
            "detail": json.dumps(it, ensure_ascii=False, default=str),
        })

    with engine.begin() as conn:
        if force and existing_map:
            conn.execute(text(f"DELETE FROM {TABLE} WHERE pick_date=:d"), {"d": today})
        if rows:
            conn.execute(
                text(f"INSERT INTO {TABLE} (pick_date, kind, item_key, seq, marketplace, source, title, detail_json) "
                     f"VALUES (:d, :kind, :key, :seq, :mk, :src, :title, :detail) "
                     f"ON DUPLICATE KEY UPDATE seq=VALUES(seq), source=VALUES(source), "
                     f"title=VALUES(title), detail_json=VALUES(detail_json)"),
                rows,
            )
    _prune_old(engine, keep_days=KEEP_DAYS)
    return {
        "ok": True, "date": today.isoformat(), "regenerated": True,
        "single": len(singles), "combo": len(combos),
        "singleFresh": fresh_singles, "comboFresh": fresh_combos,   
        "singleTarget": int(single_target), "comboTarget": int(combo_target),
        "windowDays": window_days,
        "singleShort": fresh_singles < int(single_target),   
        "comboShort": fresh_combos < int(combo_target),
    }


def _prune_old(engine: Engine, *, keep_days: int = KEEP_DAYS) -> None:
    cutoff = date.today() - timedelta(days=keep_days)
    try:
        with engine.begin() as conn:
            conn.execute(text(f"DELETE FROM {TABLE} WHERE pick_date < :c"), {"c": cutoff})
    except Exception as exc:  # noqa: BLE001
        print(f"[daily-radar] prune failed (ignored): {exc}")


def latest_pick_date(engine: Engine) -> Optional[date]:
    ensure_table(engine)
    with engine.connect() as conn:
        d = conn.execute(text(f"SELECT MAX(pick_date) FROM {TABLE}")).scalar()
    return d


def _hydrate_images_from_pool(engine: Engine, items: List[Dict[str, Any]], kind: str) -> None:
    """See the collaboration README for environment and data scope."""
    if not items:
        return
    need: set = set()
    for it in items:
        if kind == "single":
            if not (str(it.get("image_url") or "").strip()) and it.get("asin"):
                need.add(str(it["asin"]))
        else:
            if not (str(it.get("comp_a_image") or "").strip()):
                a = it.get("compAAsin") or it.get("amazonAsin")
                if a:
                    need.add(str(a))
            if not (str(it.get("comp_b_image") or "").strip()):
                b = it.get("compBAsin")
                if b:
                    need.add(str(b))
    need = {x for x in need if x}
    if not need:
        return
    img: Dict[str, str] = {}
    try:
        stmt = text(
            "SELECT asin, image_url FROM ai_product_pool "
            "WHERE asin IN :asins AND image_url IS NOT NULL AND image_url <> ''"
        ).bindparams(bindparam("asins", expanding=True))
        with engine.connect() as conn:
            for r in conn.execute(stmt, {"asins": list(need)}).mappings():
                img[str(r["asin"])] = r["image_url"]
    except Exception as exc:  # noqa: BLE001 —— 补图失败不阻断读取
        print(f"[daily-radar] 读时补图跳过(忽略): {exc}")
        return
    if not img:
        return
    for it in items:
        if kind == "single":
            if not (str(it.get("image_url") or "").strip()) and img.get(str(it.get("asin"))):
                it["image_url"] = img[str(it["asin"])]
        else:
            a = str(it.get("compAAsin") or it.get("amazonAsin") or "")
            b = str(it.get("compBAsin") or "")
            if not (str(it.get("comp_a_image") or "").strip()) and img.get(a):
                it["comp_a_image"] = img[a]
            if not (str(it.get("comp_b_image") or "").strip()) and img.get(b):
                it["comp_b_image"] = img[b]


def query_daily_picks(
    engine: Engine,
    *,
    kind: str = "single",
    pick_date: Optional[date] = None,
    marketplace: str = "UK",
) -> Dict[str, Any]:
    """读某天(默认最近一天)的今日推荐。返回 items(反序列化 detail_json,带 itemKey)。"""
    ensure_table(engine)
    k = "combo" if str(kind).strip().lower() == "combo" else "single"
    d = pick_date or latest_pick_date(engine)
    if d is None:
        return {"ok": True, "date": None, "kind": k, "items": [], "total": 0}
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT item_key, seq, source, title, detail_json FROM {TABLE} "
                 f"WHERE pick_date=:d AND kind=:k ORDER BY seq ASC"),
            {"d": d, "k": k},
        ).mappings().all()
    items: List[Dict[str, Any]] = []
    for r in rows:
        try:
            it = json.loads(r["detail_json"]) if r["detail_json"] else {}
        except Exception:
            it = {}
        it["itemKey"] = r["item_key"]
        it["itemType"] = "pool" if k == "single" else "combo"
        if not it.get("source") and r["source"]:
            it["source"] = r["source"]
        items.append(it)
    _hydrate_images_from_pool(engine, items, k)
    return {
        "ok": True,
        "date": d.isoformat() if hasattr(d, "isoformat") else str(d),
        "kind": k,
        "items": items,
        "total": len(items),
    }


def _cfg() -> Dict[str, Any]:
    try:
        from config import config
        node = config
        for key in ("listing", "ai_daily_radar"):
            if not isinstance(node, dict):
                return {}
            node = node.get(key) or {}
        return node if isinstance(node, dict) else {}
    except Exception:
        return {}


def run_daily_radar_job(engine: Engine) -> Dict[str, Any]:
    """定时任务入口:按配置生成今日推荐(force=True 覆盖当天,保证每天出最新一批)。

    扩池说明:SellerSprite MCP 是 agent 能力,server 端定时任务无法调用;新品流入依赖
    已排的「每周 ABA 同款扫描」(周一自动)+ 按需 MCP 深采。本 job 只负责「今日推荐轮换」,
    从现有池子按「近 N 天不重复」滚动出单品/组合,这部分完全自动、可靠。
    """
    cfg = _cfg()
    
    
    try:
        from listing.services import ai_product_pool
        bf = ai_product_pool.backfill_missing_images(
            engine, marketplace_default=str(cfg.get("marketplace") or "UK"))
        if bf.get("updated"):
            print(f"[ai-daily-radar] 无图回填 updated={bf.get('updated')} "
                  f"scanned={bf.get('scanned')} still={bf.get('still_missing')}")
    except Exception as exc:  # noqa: BLE001 —— 回填失败不阻断今日推荐生成
        print(f"[ai-daily-radar] 无图回填失败(忽略): {exc}")
    return generate_daily_picks(
        engine,
        single_target=int(cfg.get("single_target") or DEFAULT_SINGLE_TARGET),
        combo_target=int(cfg.get("combo_target") or DEFAULT_COMBO_TARGET),
        window_days=int(cfg.get("window_days") or DEFAULT_WINDOW_DAYS),
        marketplace=str(cfg.get("marketplace") or "UK"),
        force=True,
    )


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「AI 选品每日今日推荐」任务。仅挂到 APScheduler;生成逻辑在 job 运行时执行。"""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_AI_DAILY_RADAR, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[ai-daily-radar] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_daily_radar_job(get_db_engine())
                print(f"[ai-daily-radar] completed date={summary.get('date')} "
                      f"single={summary.get('single')} combo={summary.get('combo')} "
                      f"singleShort={summary.get('singleShort')} comboShort={summary.get('comboShort')}")
            except Exception as exc:
                print(f"[ai-daily-radar] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_AI_DAILY_RADAR),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:
        print(f"[ai-daily-radar] register failed (non-fatal): {exc}")


def daily_summary(engine: Engine, *, pick_date: Optional[date] = None) -> Dict[str, Any]:
    """今日推荐概览:日期 + 单品/组合数量(给前端头部显示)。"""
    ensure_table(engine)
    d = pick_date or latest_pick_date(engine)
    if d is None:
        return {"ok": True, "date": None, "single": 0, "combo": 0}
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT kind, COUNT(*) FROM {TABLE} WHERE pick_date=:d GROUP BY kind"),
            {"d": d},
        ).all()
    m = {str(k): int(c) for k, c in rows}
    return {
        "ok": True,
        "date": d.isoformat() if hasattr(d, "isoformat") else str(d),
        "single": m.get("single", 0),
        "combo": m.get("combo", 0),
    }
