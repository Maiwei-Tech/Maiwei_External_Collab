
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import text

FLAG_TABLE = "listing_image_opt_flag"
_LOG = logging.getLogger(__name__)




SITE_WINDOW_DAYS: Dict[str, int] = {
    "UK": 7, "DE": 7, "FR": 7, "IT": 7, "ES": 7, "NL": 7, "BE": 7,
    "IE": 7, "PL": 7, "SE": 7,
    "AU": 15, "CA": 15,
}
DEFAULT_WINDOW_DAYS = 15          

MIN_IMPRESSIONS = 300             
CTR_MAIN_IMAGE = 0.003            


V_MAIN_IMAGE = "main_image"       
V_DETAIL = "detail"               
V_NO_ADS = "no_ads"               
V_THIN = "thin_data"              


ACTIONABLE = (V_MAIN_IMAGE, V_DETAIL)

DDL = f"""
CREATE TABLE IF NOT EXISTS {FLAG_TABLE} (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  sku           VARCHAR(128) NOT NULL COMMENT '领星 SKU,对应 productList.sku',
  asin          VARCHAR(32)      NULL,
  msku          VARCHAR(128)     NULL,
  shop_name     VARCHAR(64)      NULL,
  site          VARCHAR(8)       NULL,
  shelf_date    DATE             NULL COMMENT '上架日',
  window_days   INT          NOT NULL DEFAULT 7 COMMENT '该站点的判定窗口',
  sales_in_win  INT          NOT NULL DEFAULT 0 COMMENT '窗口内销量(件)',
  impressions   INT          NOT NULL DEFAULT 0 COMMENT '窗口内广告曝光',
  clicks        INT          NOT NULL DEFAULT 0,
  ad_cost       DECIMAL(12,2)    NULL,
  ctr           DECIMAL(8,5)     NULL COMMENT '点击率,clicks/impressions',
  verdict       VARCHAR(16)  NOT NULL COMMENT 'main_image/detail/no_ads/thin_data',
  reason        VARCHAR(255)     NULL COMMENT '给运营看的一句话',
  status        VARCHAR(16)  NOT NULL DEFAULT 'open'
                COMMENT 'open=待处理 / analyzing=竞品分析中 / optimizing=已派作图 / done=已优化 / dismissed=运营忽略',
  analysis_json MEDIUMTEXT       NULL COMMENT '竞品图片分析结果',
  analyzed_at   DATETIME         NULL,
  status_by     VARCHAR(64)      NULL,
  status_at     DATETIME         NULL,
  computed_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sku_shop (sku, shop_name),
  KEY idx_verdict_status (verdict, status),
  KEY idx_sku (sku)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='二次优化雷达:广告有流量却零成交'
"""


def ensure_schema(engine) -> None:
    """建表。★ 只在定时任务/显式初始化里调,绝不放请求路径。"""
    with engine.begin() as conn:
        conn.execute(text(DDL))


def window_days_for(site: str) -> int:
    return SITE_WINDOW_DAYS.get((site or "").upper(), DEFAULT_WINDOW_DAYS)


def _classify(sales: int, impressions: int, clicks: int) -> tuple:
    """→ (verdict, reason)。判据顺序要紧:先排除流量问题,再谈图片。"""
    if sales > 0:
        return "", ""
    if impressions <= 0:
        return V_NO_ADS, "窗口内没有广告曝光 —— 先解决流量(开广告/提竞价),不是图片问题"
    if impressions < MIN_IMPRESSIONS:
        return V_THIN, f"窗口内仅 {impressions} 次曝光,样本太小判不了图片好坏 —— 先把广告跑起来"
    ctr = clicks / impressions
    if ctr < CTR_MAIN_IMAGE:
        return V_MAIN_IMAGE, (
            f"广告正常在跑({impressions} 曝光)但点击率仅 {ctr * 100:.2f}%"
            f"(健康线 0.3%)—— 人看到主图没点进来,主图该优化")
    return V_DETAIL, (
        f"点击率 {ctr * 100:.2f}% 正常({clicks} 次点击)却 0 成交 —— "
        f"人点进来了没买,问题在详情页/价格/评价,不只是主图")


def _window_sales(row: Dict[str, Any]) -> int:
    win = row["win"]
    return int(row["s7"] if win <= 7 else row["s14"] if win <= 14 else
               row["s21"] if win <= 21 else row["s30"])


def _candidate_ad_query(candidates, limit_days):
    """Keep the original shop-set/day aggregation, but read only needed windows.

    EXISTS prevents overlapping windows or duplicate monitor rows from multiplying ads.
    Per-day sums stay intact, including the original cost rounding order in Python.
    """
    shops = sorted({r["shop_name"] for r in candidates if r["shop_name"]})
    windows = sorted({(r["asin"], r["shelf_date"],
                       r["shelf_date"] + datetime.timedelta(days=r["win"]))
                      for r in candidates if _window_sales(r) <= 0})
    if not shops or not windows:
        return None, {}, 0
    params = {f"shop{i}": shop for i, shop in enumerate(shops)}
    shop_slots = ",".join(f":shop{i}" for i in range(len(shops)))
    selects = []
    for i, (asin, lo, hi) in enumerate(windows):
        selects.append(f"SELECT :asin{i} AS asin, :lo{i} AS date_from, :hi{i} AS date_to")
        params.update({f"asin{i}": asin, f"lo{i}": lo, f"hi{i}": hi})
    params.update(d=int(limit_days) + 40, date_from=min(w[1] for w in windows),
                  date_to=max(w[2] for w in windows))
    return text(f"""
        SELECT a.asin_info AS asin, a.report_date AS d,
               SUM(a.impressions) AS imp, SUM(a.clicks) AS clk, SUM(a.cost) AS cost
        FROM sp_report_daily a
        WHERE a.shop_name IN ({shop_slots}) AND a.entity_level = '商品广告'
          AND a.report_date >= DATE_SUB(CURDATE(), INTERVAL :d DAY)
          AND a.report_date BETWEEN :date_from AND :date_to
          AND EXISTS (
              SELECT 1 FROM ({' UNION ALL '.join(selects)}) candidate_window
              WHERE a.asin_info = candidate_window.asin
                AND a.report_date BETWEEN candidate_window.date_from AND candidate_window.date_to
          )
        GROUP BY a.asin_info, a.report_date
    """), params, len(windows)


def scan(engine, *, limit_days: int = 180) -> Dict[str, Any]:
    """全量扫一遍并写回 flag 表。给定时任务用。

    limit_days:只看这些天内上架的新品 —— 上架半年以上的产品该走产品诊断那套
    (生命周期、库存、利润),不是「新品早期没起量」这个场景。
    """
    today = datetime.date.today()
    started = time.monotonic()
    scan_id = f"{os.getpid()}-{time.monotonic_ns()}"
    _LOG.info("image_opt_radar.scan.started scan=%s pid=%s limit_days=%s", scan_id, os.getpid(), int(limit_days))
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text("""
            SELECT n.sku, n.asin, n.msk AS msku, n.shop_name, n.shelf_date,
                   COALESCE(n.sales_7d, 0)  AS s7,
                   COALESCE(n.sales_14d, 0) AS s14,
                   COALESCE(n.sales_21d, 0) AS s21,
                   COALESCE(n.sales_30d, 0) AS s30
            FROM new_arrival_monitoring_history n
            WHERE n.shelf_date IS NOT NULL
              AND n.asin IS NOT NULL AND n.asin <> ''
              AND n.shelf_date >= DATE_SUB(CURDATE(), INTERVAL :d DAY)
        """), {"d": int(limit_days)}).mappings()]

        
        cand = []
        for r in rows:
            site = str(r["shop_name"] or "")[-2:].upper()
            win = window_days_for(site)
            if (today - r["shelf_date"]).days < win:
                continue          
            r["site"], r["win"] = site, win
            cand.append(r)
        if not cand:
            _LOG.info("image_opt_radar.scan.completed scan=%s pid=%s candidates=0 elapsed_s=%.3f",
                      scan_id, os.getpid(), time.monotonic() - started)
            return {"scanned": 0, "flagged": 0, "skipped": "没有窗口跑满的新品"}

        
        ad: Dict[str, List[Dict[str, Any]]] = {}
        query, params, window_count = _candidate_ad_query(cand, limit_days)
        ad_rows = 0
        if query is not None:
            for a in conn.execute(query, params).mappings():
                ad.setdefault(a["asin"], []).append(dict(a))
                ad_rows += 1
        _LOG.info("image_opt_radar.ads.completed scan=%s pid=%s candidates=%s windows=%s rows=%s elapsed_s=%.3f",
                  scan_id, os.getpid(), len(cand), window_count, ad_rows, time.monotonic() - started)

    out: List[Dict[str, Any]] = []
    stats = {V_MAIN_IMAGE: 0, V_DETAIL: 0, V_NO_ADS: 0, V_THIN: 0, "has_sales": 0}
    for r in cand:
        win = r["win"]
        
        sales = _window_sales(r)
        d0 = r["shelf_date"]
        d1 = d0 + datetime.timedelta(days=win)
        rec = [x for x in ad.get(r["asin"], []) if d0 <= x["d"] <= d1]
        imp = sum(int(x["imp"] or 0) for x in rec)
        clk = sum(int(x["clk"] or 0) for x in rec)
        cost = sum(float(x["cost"] or 0) for x in rec)
        verdict, reason = _classify(int(sales), imp, clk)
        if not verdict:
            stats["has_sales"] += 1
            continue
        stats[verdict] += 1
        out.append({
            "sku": r["sku"], "asin": r["asin"], "msku": r["msku"],
            "shop_name": r["shop_name"], "site": r["site"],
            "shelf_date": d0, "window_days": win, "sales_in_win": int(sales),
            "impressions": imp, "clicks": clk, "ad_cost": round(cost, 2),
            "ctr": round(clk / imp, 5) if imp else None,
            "verdict": verdict, "reason": reason,
        })

    
    
    with engine.begin() as conn:
        for o in out:
            conn.execute(text(f"""
                INSERT INTO {FLAG_TABLE}
                  (sku, asin, msku, shop_name, site, shelf_date, window_days,
                   sales_in_win, impressions, clicks, ad_cost, ctr, verdict, reason, computed_at)
                VALUES (:sku, :asin, :msku, :shop_name, :site, :shelf_date, :window_days,
                        :sales_in_win, :impressions, :clicks, :ad_cost, :ctr, :verdict, :reason, NOW())
                ON DUPLICATE KEY UPDATE
                  asin = VALUES(asin), msku = VALUES(msku), site = VALUES(site),
                  shelf_date = VALUES(shelf_date), window_days = VALUES(window_days),
                  sales_in_win = VALUES(sales_in_win), impressions = VALUES(impressions),
                  clicks = VALUES(clicks), ad_cost = VALUES(ad_cost), ctr = VALUES(ctr),
                  verdict = VALUES(verdict), reason = VALUES(reason), computed_at = NOW()
            """), o)
        
        conn.execute(text(f"""
            UPDATE {FLAG_TABLE} SET status = 'done', status_by = 'system',
                   status_at = NOW()
            WHERE status IN ('open', 'analyzing')
              AND sku IN (SELECT sku FROM (
                    SELECT n.sku FROM new_arrival_monitoring_history n
                    WHERE COALESCE(n.sales_30d, 0) > 0
                  ) t)
        """))

    _LOG.info("image_opt_radar.scan.completed scan=%s pid=%s candidates=%s flagged=%s elapsed_s=%.3f",
              scan_id, os.getpid(), len(cand), len(out), time.monotonic() - started)
    return {
        "scanned": len(cand), "flagged": len(out),
        "main_image": stats[V_MAIN_IMAGE], "detail": stats[V_DETAIL],
        "no_ads": stats[V_NO_ADS], "thin_data": stats[V_THIN],
        "has_sales": stats["has_sales"],
    }


def _job() -> Dict[str, Any]:
    """scheduler 触发的无参入口。★ 建表放在这里 —— 绝不放请求路径。"""
    from listing.db import get_db_engine
    engine = get_db_engine()
    ensure_schema(engine)
    stats = scan(engine)
    print(f"[image-opt-radar] done: {stats}")
    return stats


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册到门户 scheduler。失败不阻塞 lifespan(照 copy_gen_job 的范式)。"""
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_IMAGE_OPT_RADAR, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[image-opt-radar] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_IMAGE_OPT_RADAR),
            _job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:                                     # noqa: BLE001
        print(f"[image-opt-radar] register failed (non-fatal): {e}")


def flags_for_skus(engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """产品列表按 SKU 批量取标签。★ 纯 SELECT,不建表、不扫描。"""
    skus = [s for s in (skus or []) if s][:500]
    if not skus:
        return {}
    ph = ", ".join(f":k{i}" for i in range(len(skus)))
    params = {f"k{i}": s for i, s in enumerate(skus)}
    try:
        with engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(text(f"""
                SELECT sku, asin, shop_name, site, shelf_date, window_days,
                       sales_in_win, impressions, clicks, ctr, verdict, reason,
                       status, analyzed_at
                FROM {FLAG_TABLE}
                WHERE sku IN ({ph}) AND verdict IN ('main_image', 'detail')
                  AND status <> 'dismissed'
            """), params).mappings()]
    except Exception:                                          # noqa: BLE001
        
        return {}
    
    
    
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        
        prev = out.get(r["sku"])
        if prev and prev["verdict"] == V_MAIN_IMAGE and r["verdict"] != V_MAIN_IMAGE:
            continue
        out[r["sku"]] = {
            "sku": r["sku"],
            "asin": r["asin"],
            "shopName": r["shop_name"],
            "site": r["site"],
            "shelfDate": str(r["shelf_date"]) if r["shelf_date"] else None,
            "windowDays": r["window_days"],
            "salesInWin": r["sales_in_win"],
            "impressions": r["impressions"],
            "clicks": r["clicks"],
            "ctr": float(r["ctr"]) if r["ctr"] is not None else None,
            "verdict": r["verdict"],
            "reason": r["reason"],
            "status": r["status"],
            "analyzedAt": str(r["analyzed_at"]) if r["analyzed_at"] else None,
        }
    return out


def set_status(engine, *, sku: str, shop_name: Optional[str], status: str,
               actor: str) -> int:
    if status not in ("open", "analyzing", "optimizing", "done", "dismissed"):
        raise ValueError(f"不认识的状态:{status}")
    sql = f"UPDATE {FLAG_TABLE} SET status = :st, status_by = :by, status_at = NOW() WHERE sku = :sku"
    params: Dict[str, Any] = {"st": status, "by": actor, "sku": sku}
    if shop_name:
        sql += " AND shop_name = :shop"
        params["shop"] = shop_name
    with engine.begin() as conn:
        return conn.execute(text(sql), params).rowcount


def save_analysis(engine, *, sku: str, shop_name: Optional[str],
                  analysis: Dict[str, Any]) -> int:
    sql = (f"UPDATE {FLAG_TABLE} SET analysis_json = :a, analyzed_at = NOW(), "
           f"status = CASE WHEN status = 'open' THEN 'analyzing' ELSE status END "
           f"WHERE sku = :sku")
    params: Dict[str, Any] = {"a": json.dumps(analysis, ensure_ascii=False), "sku": sku}
    if shop_name:
        sql += " AND shop_name = :shop"
        params["shop"] = shop_name
    with engine.begin() as conn:
        return conn.execute(text(sql), params).rowcount












_ANALYZE_PROMPT = """你是 Amazon 主图优化专家。下面第 1 张是我们的主图,后面几张是同类目在卖的竞品主图。

我们这条 listing 的实际表现:{perf}

请只围绕**主图为什么没人点**来分析,输出严格的 JSON(不要 markdown 代码块):
{{
  "competitor_strengths": ["竞品主图强在哪,3-5 条,每条说清是什么手法以及为什么能提高点击"],
  "our_weaknesses": ["我们的主图差在哪,3-5 条,要具体到看得见的东西(留白/主体占比/角度/配件/背景/文字)"],
  "actions": ["具体怎么改,3-5 条,按优先级排,每条必须是美工能直接执行的动作"],
  "verdict_one_line": "一句话结论,给运营看"
}}

硬性要求:
- 只说图片里**真实存在**的东西,看不清就别写,不要编造你没看到的细节。
- Amazon 主图规则不能违反:纯白底、无文字/logo/水印/边框、主体占画面 85% 以上。
  凡是建议加文字、加角标、加促销语的一律不要提 —— 那会被判违规下架。
- 中文输出。"""


_AMZ_SIZE_RE = None    


def _full_size_image(url: str) -> str:
    """See the collaboration README for environment and data scope."""
    global _AMZ_SIZE_RE
    import re as _re
    if _AMZ_SIZE_RE is None:
        
        
        _AMZ_SIZE_RE = _re.compile(r"\._[A-Za-z0-9_,]+_(?=\.(?:jpg|jpeg|png|webp)$)", _re.I)
    u = str(url or "").strip()
    if not u or "media-amazon.com" not in u and "images-amazon.com" not in u:
        return u
    return _AMZ_SIZE_RE.sub("._SL1600_", u)


def _our_main_image(engine, sku: str, asin: str) -> str:
    """我们的主图:优先新品监控表(那是上架当时抓的),回落 productList。"""
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT image_url FROM new_arrival_monitoring_history
            WHERE sku = :s AND image_url IS NOT NULL AND image_url <> ''
            ORDER BY event_date DESC LIMIT 1
        """), {"s": sku}).first()
        if row and row[0]:
            return _full_size_image(str(row[0]))
        row = conn.execute(text("SELECT pic_url FROM productList WHERE sku = :s LIMIT 1"),
                           {"s": sku}).first()
        return _full_size_image(str(row[0])) if row and row[0] else ""


def analyze_competitor_images(engine, *, sku: str, shop_name: Optional[str] = None,
                              max_competitors: int = 3) -> Dict[str, Any]:
    """抓同类目竞品主图,和我们的主图一起做对比分析。返回结构化建议。"""
    from listing.services import ai_minimax as aim
    from listing.services import sp_api_client as spa
    from listing.services.schema_cache import get_auth_for_shop

    with engine.connect() as conn:
        sql = (f"SELECT sku, asin, shop_name, site, impressions, clicks, ctr, verdict, reason "
               f"FROM {FLAG_TABLE} WHERE sku = :s")
        params: Dict[str, Any] = {"s": sku}
        if shop_name:
            sql += " AND shop_name = :shop"
            params["shop"] = shop_name
        flag = conn.execute(text(sql + " ORDER BY impressions DESC LIMIT 1"),
                            params).mappings().first()
        if not flag:
            raise ValueError(f"{sku} 不在二次优化清单里")
        shop = conn.execute(text("""
            SELECT id, marketplace_id FROM amz_shop_list
            WHERE Shop_Name = :n AND Store_status LIKE '%正常%' ORDER BY id DESC LIMIT 1
        """), {"n": flag["shop_name"]}).mappings().first()
        title_row = conn.execute(text("""
            SELECT item_name FROM listing WHERE local_sku = :s AND item_name IS NOT NULL
            LIMIT 1
        """), {"s": sku}).first()
        pname = conn.execute(text("SELECT product_name FROM productList WHERE sku = :s LIMIT 1"),
                             {"s": sku}).first()

    ours = _our_main_image(engine, sku, flag["asin"])
    if not ours:
        raise ValueError(f"{sku} 取不到我们自己的主图,没法对比")

    
    keywords = str((title_row[0] if title_row else "") or (pname[0] if pname else "") or "").strip()
    comps: List[Dict[str, Any]] = []
    if shop and keywords:
        try:
            auth = get_auth_for_shop(engine, int(shop["id"]))
            res = spa.search_catalog_items(
                refresh_token=auth["refresh_token"],
                marketplace_id=auth["marketplace_id"], region=auth.get("region"),
                keywords=keywords[:200], page_size=10,
                included_data="summaries,images")
            for it in (res.get("items") or []):
                if str(it.get("asin") or "") == str(flag["asin"] or ""):
                    continue          
                imgs = (it.get("images") or [{}])[0].get("images") or []
                main = next((i.get("link") for i in imgs
                             if str(i.get("variant") or "") == "MAIN" and i.get("link")), "")
                if not main:
                    continue
                s0 = (it.get("summaries") or [{}])[0]
                comps.append({"asin": it.get("asin"), "title": s0.get("itemName"),
                              "brand": s0.get("brand"), "image": _full_size_image(main)})
                if len(comps) >= max_competitors:
                    break
        except Exception as e:                                 # noqa: BLE001
            
            print(f"[image-opt] {sku} 竞品抓取失败,降级为单图分析:{type(e).__name__}: {str(e)[:120]}")

    ctr = float(flag["ctr"]) if flag["ctr"] is not None else 0.0
    perf = (f"{flag['shop_name']} 上架后广告曝光 {flag['impressions']} 次、点击 {flag['clicks']} 次,"
            f"点击率 {ctr * 100:.2f}%(健康线 0.3%),零成交")
    prompt = _ANALYZE_PROMPT.format(perf=perf)
    if not comps:
        prompt += "\n\n注意:这次没有取到竞品图,只有我们自己的主图,请只分析我们的图有什么问题。"

    
    
    
    
    
    from listing.services import copy_gen_job as _cg
    img_urls = [ours] + [c["image"] for c in comps]
    parts = [{"type": "text", "text": prompt}]
    for u in img_urls:
        part = _cg._build_image_content_part(u)
        if part:
            parts.append(part)
    images_sent = len(parts) - 1
    raw = ""
    if images_sent:
        raw = str(_cg._apinebula_chat(
            [{"role": "user", "content": parts}], label="竞品主图分析") or "").strip()
    if not raw:
        
        out = aim.call_minimax(prompt, image_urls=img_urls, max_tokens=4096, timeout=120)
        raw = str(out.get("text") or "").strip()
        images_sent = out.get("imagesUsed") or 0
    out = {"imagesUsed": images_sent, "model": _cg.MODEL_NAME}
    parsed: Dict[str, Any]
    try:
        body = raw
        if body.startswith("```"):
            body = body.split("```")[1]
            body = body[body.index("\n"):] if "\n" in body else body
            body = body.replace("json", "", 1).strip()
        parsed = json.loads(body[body.index("{"):body.rindex("}") + 1])
    except Exception:                                          # noqa: BLE001
        
        
        parsed = {"verdict_one_line": (raw.splitlines()[0][:120] if raw else "模型没有返回内容"),
                  "raw": raw}

    analysis = {
        "ourImage": ours,
        "competitors": comps,
        "performance": perf,
        "analysis": parsed,
        "imagesUsed": out.get("imagesUsed"),
        "model": out.get("model"),
    }
    save_analysis(engine, sku=sku, shop_name=flag["shop_name"], analysis=analysis)
    return analysis
