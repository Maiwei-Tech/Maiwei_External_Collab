"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLE = "ai_spike_radar"
SPIKE_MIN_UNITS = 3        
SPIKE_MIN_RATIO = 3.0      
SPIKE_LIMIT = 40           

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  run_date DATE NOT NULL,
  spikes_json JSON NULL,
  factors_json JSON NULL,
  summary VARCHAR(500) NULL,
  expanded_json JSON NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_run_date (run_date)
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


def detect_spikes(
    engine: Engine,
    *,
    min_units: int = SPIKE_MIN_UNITS,
    min_ratio: float = SPIKE_MIN_RATIO,
    limit: int = SPIKE_LIMIT,
) -> List[Dict[str, Any]]:
    """昨日销量突刺 SKU(在售、未删、昨日≥min_units 且 ≥min_ratio×30日均量)。"""
    with engine.connect() as conn:
        rows = conn.execute(text(
            """
            SELECT l.seller_sku,
                   COALESCE(NULLIF(l.local_name,''), l.item_name) AS name,
                   l.asin, l.marketplace, l.small_image_url, l.price,
                   CAST(NULLIF(l.yesterday_volume,'') AS DECIMAL(10,1)) AS yd,
                   CAST(NULLIF(l.average_seven_volume,'') AS DECIMAL(10,2)) AS avg7,
                   CAST(NULLIF(l.average_thirty_volume,'') AS DECIMAL(10,2)) AS avg30
            FROM listing l
            WHERE l.status='1' AND (l.is_delete IS NULL OR l.is_delete IN ('0',''))
              AND CAST(NULLIF(l.yesterday_volume,'') AS DECIMAL(10,1)) >= :mu
              AND CAST(NULLIF(l.yesterday_volume,'') AS DECIMAL(10,1)) >=
                  :mr * GREATEST(CAST(NULLIF(l.average_thirty_volume,'') AS DECIMAL(10,2)), 0.5)
            ORDER BY CAST(NULLIF(l.yesterday_volume,'') AS DECIMAL(10,1))
                     / GREATEST(CAST(NULLIF(l.average_thirty_volume,'') AS DECIMAL(10,2)), 0.5) DESC
            LIMIT :lim
            """
        ), {"mu": int(min_units), "mr": float(min_ratio), "lim": int(limit)}).mappings().all()
    out: List[Dict[str, Any]] = []
    for r in rows:
        yd = float(r["yd"] or 0)
        avg30 = float(r["avg30"] or 0)
        out.append({
            "sku": r["seller_sku"],
            "name": str(r["name"] or ""),
            "asin": r["asin"] or "",
            "marketplace": str(r["marketplace"] or ""),
            "image": r["small_image_url"] or "",
            "price": str(r["price"] or ""),
            "yesterday": yd,
            "avg7": float(r["avg7"] or 0),
            "avg30": avg30,
            "ratio": round(yd / max(avg30, 0.5), 1),
        })
    return out


def _parse_json_block(raw: str) -> Optional[Dict[str, Any]]:
    """MiniMax 输出 → JSON。容忍 ```json 围栏 / 前后闲话。"""
    s = str(raw or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s)
    if m:
        s = m.group(1).strip()
    if not s.startswith("{"):
        i, j = s.find("{"), s.rfind("}")
        if i >= 0 and j > i:
            s = s[i:j + 1]
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def deduce_factors(spikes: List[Dict[str, Any]], *, timeout: int = 300) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_minimax as aim
    if not aim.is_configured():
        raise RuntimeError("MiniMax 未配置(LISTING_MINIMAX_API_KEY)")
    lines = [
        f"- {s['name']}(站点 {s['marketplace']},昨日 {s['yesterday']:.0f} 件,"
        f"30日均 {s['avg30']:.1f},{s['ratio']}倍)"
        for s in spikes[:25]
    ]
    from datetime import date
    today = date.today().isoformat()
    prompt = (
        "你是跨境电商(Amazon 英国/澳洲为主)选品分析师。下面是我们自己店铺【昨日销量突刺】"
        "的产品清单(销量突然达到 30 日均量的数倍,说明背后有真实驱动因素):\n\n"
        + "\n".join(lines)
        + f"\n\n今天是 {today}。关键约束:从开品到 Amazon 上架产生销量需要 4-8 周"
        "(1688拿样/备货/头程/入仓/listing起量),所以【追当下正在爆的品已经晚了】。"
        "突刺清单的价值是【验证驱动因子真实存在】,推演要以【提前布局】为主:"
        "现在开品、6-8 周后上架时正好赶上需求起量的品类(如 7 月布局万圣节/圣诞、"
        "8 月布局秋冬保暖)。\n\n"
        "请归纳驱动因子并输出 JSON(不要任何其他文字):\n"
        "{\n"
        '  "summary": "一句话概括本期信号",\n'
        '  "factors": [\n'
        "    {\n"
        '      "factor": "驱动因子中文名(如: 英国热浪·宠物降温)",\n'
        '      "evidence": ["支撑该因子的突刺产品名(用清单原文)"],\n'
        '      "adjacent": ["同因子当季相邻品类中文(仅适合有现货能立即上架时参考)"],\n'
        '      "keywords_en": ["当季品英文词, 最多4个(次要,现货速上才用)"],\n'
        '      "lookahead": ["提前布局品类中文:现在开品、6-8周后上架正好起量的"],\n'
        '      "lookahead_keywords_en": ["提前布局品类的英文扩挖关键词, 每个2-4词, 最多6个(主推)"]\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "因子最多 4 个,按证据强度排序;lookahead 是重点,要具体到品类而非泛泛的'节日用品';"
        "别把单一孤例强行归因子。"
    )
    
    res = aim.call_minimax(prompt, timeout=timeout, max_tokens=16384)
    obj = _parse_json_block(res.get("text", ""))
    if not obj or not isinstance(obj.get("factors"), list):
        raise RuntimeError(f"MiniMax 因子推演输出无法解析: {str(res.get('text'))[:200]}")
    factors = []
    for f in obj["factors"][:4]:
        if not isinstance(f, dict) or not f.get("factor"):
            continue
        factors.append({
            "factor": str(f.get("factor") or "")[:80],
            "evidence": [str(x)[:60] for x in (f.get("evidence") or [])[:8]],
            "adjacent": [str(x)[:40] for x in (f.get("adjacent") or [])[:8]],
            "lookahead": [str(x)[:40] for x in (f.get("lookahead") or [])[:8]],
            
            "keywords_en": [str(x)[:50] for x in (f.get("keywords_en") or [])[:4]],
            "lookahead_keywords_en": [str(x)[:50] for x in (f.get("lookahead_keywords_en") or [])[:6]],
        })
    return {"summary": str(obj.get("summary") or "")[:500], "factors": factors}


def run_spike_radar_job(engine: Engine) -> Dict[str, Any]:
    """每日任务入口:检测 → 推演 → 落库(同日重跑覆盖)。"""
    ensure_table(engine)
    spikes = detect_spikes(engine)
    factors: Dict[str, Any] = {"summary": "", "factors": []}
    err = ""
    if spikes:
        try:
            factors = deduce_factors(spikes)
        except Exception as exc:  # noqa: BLE001 —— 推演失败也要落突刺清单
            err = str(exc)[:300]
            print(f"[spike-radar] deduce_factors failed: {err}")
    with engine.begin() as conn:
        conn.execute(text(
            f"""
            INSERT INTO {TABLE} (run_date, spikes_json, factors_json, summary)
            VALUES (CURDATE(), CAST(:sp AS JSON), CAST(:fa AS JSON), :su)
            ON DUPLICATE KEY UPDATE spikes_json=VALUES(spikes_json),
              factors_json=VALUES(factors_json), summary=VALUES(summary)
            """
        ), {
            "sp": json.dumps(spikes, ensure_ascii=False),
            "fa": json.dumps(factors.get("factors") or [], ensure_ascii=False),
            "su": factors.get("summary") or (f"因子推演失败: {err}" if err else ""),
        })
    print(f"[spike-radar] spikes={len(spikes)} factors={len(factors.get('factors') or [])}")
    return {"spikes": len(spikes), "factors": len(factors.get("factors") or []), "error": err or None}


def query_latest(engine: Engine) -> Dict[str, Any]:
    """最新一期(给前端「爆款信号」卡)。"""
    ensure_table(engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            f"SELECT run_date, spikes_json, factors_json, summary, expanded_json, updated_at "
            f"FROM {TABLE} ORDER BY run_date DESC LIMIT 1"
        )).mappings().first()
    if not row:
        return {"ok": True, "runDate": None, "spikes": [], "factors": [], "summary": "", "expanded": []}

    def _load(v: Any) -> Any:
        if v is None:
            return []
        try:
            return json.loads(v) if isinstance(v, (str, bytes)) else v
        except Exception:
            return []
    return {
        "ok": True,
        "runDate": str(row["run_date"]),
        "spikes": _load(row["spikes_json"]),
        "factors": _load(row["factors_json"]),
        "summary": row["summary"] or "",
        "expanded": _load(row["expanded_json"]),
        "updatedAt": str(row["updated_at"]),
    }


def expand_factor(
    engine: Engine,
    *,
    keywords: List[str],
    factor: str = "",
    country: str = "GB",
    per_keyword: int = 8,
    operator: str = "",
) -> Dict[str, Any]:
    """运营点「扩挖入池」:卖家精灵按关键词选品 → ingest_products 入 ai_product_pool。

    选品数据源=卖家精灵(真实月销 units;RapidAPI 已弃用)。走 ingest_products 全套硬
    过滤/避坑/同父去重,units 门槛/售价带/尺寸重量一并复核。池子唯一键 (marketplace, asin),
    重复 ASIN 刷新不重复入池。需配 SELLERSPRITE_SECRET_KEY(API 密钥,非 MCP 密钥)。
    """
    from listing.services import sellersprite_client as ss
    from listing.services import ai_product_pool as pool
    ensure_table(engine)
    kws = [str(k or "").strip() for k in (keywords or []) if str(k or "").strip()][:6]
    if not kws:
        raise ValueError("keywords 必填(最多 6 个)")
    if not ss.is_configured():
        raise RuntimeError(
            "选品数据源=卖家精灵 MCP(仅 Claude/agent 会话可调,后端无 API 不能自动扩挖)。"
            "补池请在 Claude 会话跑一轮 MCP 选品(product_research → ingest_products);"
            "若已购卖家精灵 OpenAPI,把 API 密钥配到 backend/.env 的 SELLERSPRITE_SECRET_KEY 即可自动化。"
        )
    market = ss.marketplace_for_country(country)
    added = updated = failed = 0
    details: List[Dict[str, Any]] = []
    for kw in kws:
        try:
            
            items = ss.research_products(
                kw, market,
                min_units=pool.MIN_UNITS,
                max_price=pool.PRICE_MAX,
                size=max(10, int(per_keyword) * 3),
                order_field="total_units", order_desc=True,
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            details.append({"keyword": kw, "error": str(exc)[:180]})
            continue
        try:
            res = pool.ingest_products(
                engine, items, source_keyword=f"spike:{kw}"[:120], marketplace=market,
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            details.append({"keyword": kw, "error": f"入池失败: {str(exc)[:150]}"})
            continue
        added += int(res.get("candidates") or 0)
        updated += int(res.get("written") or 0)
        details.append({
            "keyword": kw, "fetched": len(items),
            "candidates": res.get("candidates"), "rejected": res.get("rejected"),
            "written": res.get("written"),
        })
    
    entry = {"factor": (factor or "")[:80], "keywords": kws, "added": added,
             "updated": updated, "operator": (operator or "")[:64]}
    with engine.begin() as conn:
        conn.execute(text(
            f"""
            UPDATE {TABLE}
            SET expanded_json = JSON_ARRAY_APPEND(
                  COALESCE(expanded_json, JSON_ARRAY()), '$', CAST(:e AS JSON))
            WHERE run_date = (SELECT d FROM (SELECT MAX(run_date) d FROM {TABLE}) t)
            """
        ), {"e": json.dumps(entry, ensure_ascii=False)})
    return {"ok": True, "added": added, "updated": updated, "failed": failed, "details": details}


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「爆款突刺雷达」每日任务(零外部额度:SQL + MiniMax)。"""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_SPIKE_RADAR, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[spike-radar] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_spike_radar_job(get_db_engine())
                print(f"[spike-radar] completed {summary}")
            except Exception as exc:
                print(f"[spike-radar] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_SPIKE_RADAR),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:
        print(f"[spike-radar] register failed (non-fatal): {exc}")
