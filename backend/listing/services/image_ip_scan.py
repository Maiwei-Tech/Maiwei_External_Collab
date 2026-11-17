
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLE = "listing_image_ip_scan"



DEFAULT_MAX_IMAGES = 3

DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  sku          VARCHAR(128) NOT NULL,
  images_sig   CHAR(32)     NOT NULL COMMENT '本次扫的那组图的指纹(md5 列表再 md5);图变了才重扫',
  verdict      VARCHAR(16)  NOT NULL DEFAULT 'clean' COMMENT 'clean / hit / error / skipped',
  hits_json    TEXT             NULL COMMENT '[{{kind,name,where,confidence,image}}]',
  images_json  TEXT             NULL COMMENT '本次真送去看的图 URL',
  model        VARCHAR(64)      NULL,
  note         VARCHAR(500)     NULL,
  scanned_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
               ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (sku),
  KEY idx_verdict (verdict, scanned_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='产品图第三方IP扫描结果(后台预扫,页面只读)'
"""


def ensure_schema(engine: Engine) -> None:
    """★ 只在显式初始化时调,**绝不放进请求路径**(见模块头 ①)。"""
    with engine.begin() as conn:
        conn.execute(text(DDL))



def artwork_of(engine: Engine, skus: List[str], *,
               limit_per_sku: int = DEFAULT_MAX_IMAGES) -> Dict[str, List[Dict[str, str]]]:
    """{sku: [{url, md5}, ...]},按 sort_order 取前 N 张美工图。"""
    from sqlalchemy import bindparam
    skus = [s for s in (skus or []) if s]
    if not skus:
        return {}
    stmt = text(f"""
        SELECT sku, image_url, COALESCE(image_md5, image_url_hash, image_url) AS sig,
               sort_order, id
        FROM listing_product_images
        WHERE sku IN :skus AND image_type='artwork' AND image_url LIKE 'http%'
        ORDER BY sku, sort_order, id
    """).bindparams(bindparam("skus", expanding=True))
    out: Dict[str, List[Dict[str, str]]] = {}
    with engine.connect() as conn:
        for r in conn.execute(stmt, {"skus": skus}).mappings():
            bucket = out.setdefault(r["sku"], [])
            if len(bucket) < max(1, int(limit_per_sku)):
                bucket.append({"url": r["image_url"], "md5": str(r["sig"] or "")})
    return out


def images_signature(images: List[Dict[str, str]]) -> str:
    """这组图的指纹。图没换 → 指纹不变 → 不重扫(见模块头 ②)。"""
    raw = "|".join(str(i.get("md5") or i.get("url") or "") for i in (images or []))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()



def flags_for_skus(engine: Engine, skus: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """{sku: [{kind, name, where, image}]} —— 只含真命中的。

    ★ 这个函数会被产品列表每次加载调用,所以它**只 SELECT 一张表**,不调模型、不写库。
    """
    from sqlalchemy import bindparam
    skus = [s for s in (skus or []) if s]
    if not skus:
        return {}
    stmt = text(f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku, hits_json
        FROM {TABLE} WHERE sku IN :skus AND verdict='hit'
    """).bindparams(bindparam("skus", expanding=True))
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        with engine.connect() as conn:
            for r in conn.execute(stmt, {"skus": skus}).mappings():
                try:
                    hits = json.loads(r["hits_json"] or "[]")
                except Exception:                                    # noqa: BLE001
                    continue
                if hits:
                    out[r["sku"]] = hits
    except Exception as exc:                                         # noqa: BLE001
        
        print(f"[image-ip] flags_for_skus skipped: {exc}")
        return {}
    return out



_PROMPT = """你是亚马逊品牌合规审核员。下面是同一个商品的 {n} 张商品图(主图在前)。

请只判断一件事:图里有没有**第三方知识产权**。我们因为这类问题被亚马逊移除过商品、
扣过账户健康,甚至停用过店铺,所以判断要准。

要报的六类:
1. brand_logo —— 别家品牌的 logo、标志、字样印在产品/包装/吊牌上(例:3M、Barbie、
   Marshall、Harley-Davidson、Titleist、Pirelli、Nike、迪士尼)。
2. character —— 影视/动漫/游戏角色形象(米老鼠、漫威英雄、小猪佩奇、宝可梦、Hello Kitty…)。
3. celebrity —— 真实名人的肖像/头像/剪影,包括做成背景图或印在产品上的
   (真实案例:某雷鬼音乐明星的大头被做进了主图背景)。
4. artwork_theft —— 图上带**别家店铺**的水印、店名、logo 或明显是从别处扒来的实拍图。
5. luxury_trade_dress —— 奢侈品牌的标志性图案/花纹(LV 老花、Burberry 格纹、
   Gucci 双G、Chanel 双C…)。
6. other_ip —— 其它明显的第三方 IP(球队队徽、大学校徽、乐队标志、知名赛事标志…)。

不要报的(这些不是侵权,报了会白白挡住正常商品):
· 我们自己的品牌名、SKU 号、店铺水印
· 通用图案:条纹、格子、圆点、花朵、星星、爱心、动物写实图案
· 通用形状的产品本身
· 模特的脸(只要不是可辨认的名人)
· 图片素材网站的通用摆拍场景

拿不准就**不要报**。宁可漏报一个,也不要误报把正常商品堵在提交口。

只输出 JSON,不要任何解释文字:
{{"hits":[{{"kind":"brand_logo","name":"具体是哪个品牌/角色/名人","where":"在第几张图的什么位置","confidence":"high|medium"}}]}}
图里没有第三方 IP 就输出:{{"hits":[]}}"""

_FENCE = re.compile(r"^```(?:json)?|```$", re.M)
_THINK = re.compile(r"<think>.*?</think>", re.S)



_BLIND = re.compile(
    r"无法(看到|查看|识别|读取|获取|分析).{0,6}(图片|图像|附件)|没有(收到|看到|提供).{0,6}图片|"
    r"(cannot|can'?t|unable to)\s+(see|view|access|process|analy[sz]e)\s+(the\s+)?"
    r"(image|picture|photo|attachment)|no\s+image\s+(was\s+)?(provided|attached|received)",
    re.I)


def _looks_blind(txt: str) -> bool:
    return bool(_BLIND.search(str(txt or "")))


def _parse(txt: str) -> Optional[List[Dict[str, Any]]]:
    s = _FENCE.sub("", _THINK.sub("", str(txt or ""))).strip()
    if not s:
        return None
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        data = json.loads(s[i:j + 1])
    except Exception:                                                # noqa: BLE001
        return None
    hits = data.get("hits")
    return hits if isinstance(hits, list) else None


def _clean_hits(hits: List[Dict[str, Any]], images: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """只留结构完整、且模型自己标了 high/medium 的;名字空的一律丢(没法给运营看)。"""
    out = []
    for h in hits or []:
        if not isinstance(h, dict):
            continue
        name = str(h.get("name") or "").strip()
        kind = str(h.get("kind") or "other_ip").strip()
        conf = str(h.get("confidence") or "").strip().lower()
        if not name or conf not in ("high", "medium"):
            continue
        out.append({"kind": kind, "name": name[:80],
                    "where": str(h.get("where") or "")[:120], "confidence": conf})
    return out[:6]


def scan_sku(engine: Engine, sku: str, *, images: Optional[List[Dict[str, str]]] = None,
             force: bool = False, log=print) -> Dict[str, Any]:
    """扫一个 SKU 的美工图。返回 {sku, verdict, hits, skipped}。**会调模型,别放请求路径。**"""
    imgs = images if images is not None else artwork_of(engine, [sku]).get(sku, [])
    if not imgs:
        return {"sku": sku, "verdict": "skipped", "hits": [], "note": "没有美工图"}
    sig = images_signature(imgs)

    if not force:
        with engine.connect() as conn:
            row = conn.execute(text(f"SELECT images_sig, verdict FROM {TABLE} WHERE sku=:s"),
                               {"s": sku}).mappings().first()
        if row and row["images_sig"] == sig and row["verdict"] in ("clean", "hit"):
            return {"sku": sku, "verdict": row["verdict"], "hits": [], "cached": True}

    
    
    from listing.services.ai_gemini import call_gemini, _get_api_key
    if not _get_api_key():
        return {"sku": sku, "verdict": "error", "hits": [],
                "note": "视觉模型没配密钥(LISTING_GEMINI_API_KEY)"}

    urls = [i["url"] for i in imgs]
    verdict, hits, note, model = "error", [], "", ""
    try:
        res = call_gemini(_PROMPT.format(n=len(urls)), image_urls=urls, timeout=120)
        model = str(res.get("model") or "")
        
        
        
        
        
        
        
        if int(res.get("imagesUsed") or 0) <= 0:
            note = "一张图都没送进模型(拉图失败?)"
        elif _looks_blind(res.get("text") or ""):
            note = "模型说它看不到图片 —— 当前模型可能不支持视觉,别把这个当成干净"
        else:
            parsed = _parse(res.get("text") or "")
            if parsed is None:
                note = "模型没回可解析的 JSON"
            else:
                hits = _clean_hits(parsed, imgs)
                verdict = "hit" if hits else "clean"
    except Exception as exc:                                         # noqa: BLE001
        note = f"{type(exc).__name__}: {str(exc)[:200]}"

    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {TABLE} (sku, images_sig, verdict, hits_json, images_json, model, note)
            VALUES (:s,:g,:v,:h,:i,:m,:n)
            ON DUPLICATE KEY UPDATE images_sig=VALUES(images_sig), verdict=VALUES(verdict),
              hits_json=VALUES(hits_json), images_json=VALUES(images_json),
              model=VALUES(model), note=VALUES(note)
        """), {"s": sku, "g": sig, "v": verdict,
               "h": json.dumps(hits, ensure_ascii=False) if hits else None,
               "i": json.dumps(urls, ensure_ascii=False), "m": model[:64],
               "n": (note or None) and note[:500]})
    if verdict == "hit":
        log(f"[image-ip] ★ {sku} 命中 " + "、".join(f"{h['kind']}:{h['name']}" for h in hits))
    return {"sku": sku, "verdict": verdict, "hits": hits, "note": note}


def pending_skus(engine: Engine, *, limit: int = 200) -> List[str]:
    """还没扫过、或者美工换过图的 SKU。

    ★ 只比对「有没有扫过」,图变没变留给 scan_sku 按指纹判 —— 在 SQL 里算指纹既慢又容易
      和 Python 侧算法算出不一样的值。
    """
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT i.sku FROM (
              SELECT DISTINCT sku FROM listing_product_images
              WHERE image_type='artwork' AND image_url LIKE 'http%'
            ) i
            LEFT JOIN {TABLE} s ON s.sku = i.sku
            WHERE s.sku IS NULL OR s.verdict='error'
            LIMIT :n
        """), {"n": int(limit)}).fetchall()
    return [r[0] for r in rows]


def scan_batch(engine: Engine, *, limit: int = 50, log=print) -> Dict[str, int]:
    """后台任务入口:扫一批没扫过的。"""
    skus = pending_skus(engine, limit=limit)
    if not skus:
        log("[image-ip] 没有待扫的 SKU")
        return {"scanned": 0, "hit": 0, "clean": 0, "error": 0, "skipped": 0}
    imgs = artwork_of(engine, skus)
    tally = {"scanned": 0, "hit": 0, "clean": 0, "error": 0, "skipped": 0}
    for sku in skus:
        r = scan_sku(engine, sku, images=imgs.get(sku), log=log)
        tally["scanned"] += 1
        tally[r["verdict"]] = tally.get(r["verdict"], 0) + 1
    log(f"[image-ip] 扫了 {tally['scanned']} 个:命中 {tally['hit']} · 干净 {tally['clean']} "
        f"· 出错 {tally['error']} · 跳过 {tally['skipped']}")
    return tally



KIND_LABEL = {
    "brand_logo": "品牌logo", "character": "IP角色", "celebrity": "名人肖像",
    "artwork_theft": "盗用他人图", "luxury_trade_dress": "奢侈品花纹", "other_ip": "第三方IP",
}


def describe(hits: List[Dict[str, Any]]) -> str:
    return "、".join(f"{KIND_LABEL.get(h.get('kind'), '第三方IP')}「{h.get('name')}」"
                    for h in (hits or []))


def check_before_submit(engine: Engine, sku: str) -> Tuple[List[str], List[str]]:
    """提交前查已有扫描结论。返回 (errors, warns)。

    ★ 只读**已有**结论,不现场调模型 —— 提交路径上多几秒就够运营骂街了,
      而且模型抖动会让同一次提交时成时败。没扫过就当没问题放行,由后台任务补扫。
    ★ 默认进 warns 不进 errors(见模块头 ③);要硬拦在 config 里打开 block。
    """
    hits = flags_for_skus(engine, [sku]).get(sku) or []
    if not hits:
        return [], []
    msg = ("产品图疑似含第三方知识产权:" + describe(hits)
           + " —— 这类问题亚马逊会移除商品并扣账户健康,严重的会停用店铺,请让美工换图")
    try:
        from config import config as _cfg
        block = bool(((_cfg.get("listing") or {}).get("image_ip_guard") or {}).get("block", False))
    except Exception:                                                # noqa: BLE001
        block = False
    return ([msg], []) if block else ([], [msg])


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_IMAGE_IP_SCAN, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[image-ip] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                from config import config as _cfg
                cfg = ((_cfg.get("listing") or {}).get("image_ip_guard") or {}).get("scan") or {}
                n = int(cfg.get("batch") or 120)
                res = scan_batch(get_db_engine(), limit=n)
                print(f"[image-ip] completed {res}")
            except Exception as exc:                                 # noqa: BLE001
                print(f"[image-ip] failed: {exc}")
                raise

        register_managed_job(scheduler, get_job_definition(JOB_ID_LISTING_IMAGE_IP_SCAN),
                             _managed_job, startup=startup, quiet=quiet)
    except Exception as exc:                                         # noqa: BLE001
        print(f"[image-ip] register failed: {exc}")
