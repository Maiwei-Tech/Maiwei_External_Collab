"""AI 选品池(SellerSprite MCP 直连)—— 表 `ai_product_pool` 的建表/清洗/写入/读取。

文档:Desktop `19_AI选品MCP直连选品流程交接文档.md`。
数据流:Agent 调卖家精灵 MCP(keyword_research + product_research)→ 把原始 items
交给本模块 `ingest_products`(硬过滤 + 避坑 + 同父去重 + 字段映射 + upsert)→ 前端
读 `query_pool`(经 /api/listing/sourcing/product-pool)渲染。

设计取舍:
- 不复用 `ai_sourcing_products`(那是每周 ABA 管线 run-scoped 的,读路径强制
  company-fit/visibility 过滤,会把简单 MCP 选品全隐藏)。本表是干净、去重、带
  status/grade 的独立池(文档 §8.2)。
- 硬逻辑全在 Python(可测、确定性);MCP 调用方只负责拉数 + 调 ingest。
- 计数字段统一存 int;缺尺寸/重量留空,不猜(猜尺寸会误算 FBA)。

CLI(给 MCP Agent 用):
    python -m listing.services.ai_product_pool ensure
    python -m listing.services.ai_product_pool ingest <items_json_file> <source_keyword> [marketplace]
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

try:  
    from listing.db import get_db_engine
except Exception:  
    get_db_engine = None  # type: ignore

try:
    from perf_cache import TTLCache
except Exception:  
    TTLCache = None  # type: ignore

TABLE = "ai_product_pool"




_POOL_STATS_CACHE = TTLCache(ttl=20.0, max_entries=128) if TTLCache else None


PRICE_MIN = 8.99
PRICE_MAX = 20.0
MIN_UNITS = 31           
MAX_LISTING_AGE_DAYS = 365


SEASONAL_MAX_LISTING_AGE_DAYS = 730


GRADE_PRIORITY = ("priority", 0.30, 0.80)   
GRADE_TESTABLE = ("testable", 0.18, 0.40)






SIZE_ENVELOPE_LWHG = (33.0, 23.0, 6.0, 960.0)   
SIZE_PARCEL_LWHG = (35.0, 25.0, 12.0, 400.0)


MAX_PER_DIRECTION = 10   



_AVOID_RULES: List[Tuple[str, List[str]]] = [
    ("电子带电", [
        "battery", "batteries", " charger", "power bank", "powerbank", " usb",
        "bluetooth", "wireless charg", "electronic", " adapter", "headphone",
        "earbud", "earphone", " speaker", " cable ", "rechargeable", " plug ",
        "power strip", "extension lead", "smart watch", "smartwatch",
    ]),
    ("玻璃易碎", [" glass ", "glassware", "glass jar", "glass bottle", "drinking glass"]),
    ("食品接触", [
        " food ", "drinking", "drink bottle", " mug ", " straw", " cutlery",
        " utensil", "lunch box", "bento", "teapot", "kettle", " cup ", " plate ",
        " bowl ", "ice cube", "ice tray", "baking", "food storage",
    ]),
    ("液体容器", ["water bottle", " jug ", "dispenser", " flask", "tumbler", "canister", " kettle"]),
    
    
    
    
    ("一次性卫生品", [
        "sanitary", "sanitary towel", "sanitary pad", "menstrual", "tampon",
        " diaper", " nappy", "period pant", "period underwear", "incontinence",
        "panty liner", "pantyliner",
    ]),
    ("季节性产品", [
        "christmas", "xmas", "halloween", "easter", "valentine", "advent",
        "santa", "snowman", "snowflake", "reindeer", "nativity", "wreath",
        "bauble", "tinsel", "pumpkin", "thanksgiving", "fireworks", "carnival",
        "mother's day", "father's day", "new year", "st patrick", "diwali",
        "ramadan", "graduation", "seasonal", "trick or treat", "stocking filler",
    ]),
    ("捏捏乐/侵权玩具", ["squishy", "squish", "fidget", "needoh", "stress ball", "pop it", "popit"]),
    ("PPE/医疗", ["face mask", "respirator", "medical", "first aid", "thermometer"]),
]



_AVOID_CATEGORY_TOP = [
    "electronics", "computers", "cell phones", "grocery",
    "health & personal care", "beauty", "video games",
]




def _to_int(v: Any) -> Optional[int]:
    try:
        if v is None or v == "":
            return None
        n = int(round(float(v)))
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None


def _to_float(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        n = float(v)
        return n
    except (TypeError, ValueError):
        return None


def _clean_str(v: Any, limit: int = 512) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    return s[:limit]


def _parse_weight_kg(weight: Any) -> Optional[float]:
    """'0.79 Kilograms' / '370 g' / '0.38 Kilograms' → kg。缺失/无法解析返回 None。"""
    s = str(weight or "").strip().lower()
    if not s:
        return None
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", s)
    if not m:
        return None
    val = float(m.group(1))
    if "kilogram" in s or re.search(r"\bkg\b", s):
        return round(val, 3)
    if "gram" in s or re.search(r"\bg\b", s):
        return round(val / 1000.0, 3)
    if "pound" in s or re.search(r"\blb", s):
        return round(val * 0.453592, 3)
    if "ounce" in s or re.search(r"\boz", s):
        return round(val * 0.0283495, 3)
    
    return round(val, 3)


def _parse_dims_cm(dimension: Any) -> Optional[str]:
    """'20.4L x 3.6W x 30H centimetres' → '20.4x3.6x30'。只取数字,顺序保持 L/W/H。"""
    s = str(dimension or "").strip()
    if not s:
        return None
    nums = re.findall(r"[0-9]+(?:\.[0-9]+)?", s)
    if len(nums) < 3:
        return None
    return "x".join(nums[:3])


def _dims_lwh_desc(dims_cm: Any) -> Optional[Tuple[float, float, float]]:
    """'20.4x3.6x30' → (30, 20.4, 3.6) 降序(长≥宽≥高)。
    卖家精灵 L/W/H 标注未必按大小排序,FBA 尺寸分段须按 长≥宽≥高,故统一降序。
    不足 3 个数返回 None。"""
    if not dims_cm:
        return None
    nums = [float(x) for x in re.findall(r"[0-9]+(?:\.[0-9]+)?", str(dims_cm))]
    if len(nums) < 3:
        return None
    nums.sort(reverse=True)
    return nums[0], nums[1], nums[2]


def _oversize_reason(dims_cm: Any, weight_kg: Any) -> Optional[str]:
    """体积"轻小"判定。按已知字段判:缺的字段按"可能合格"放行(best-case),
    但若已知的尺寸或重量本身就证明放不进任一档 → 剔除。
    只有尺寸+重量"全未知"才保留(真不可判,不误剔)。"""
    lwh = _dims_lwh_desc(dims_cm)
    grams = float(weight_kg) * 1000.0 if weight_kg is not None else None
    if lwh is None and grams is None:
        return None  
    el, ew, eh, eg = SIZE_ENVELOPE_LWHG
    pl, pw, ph, pg = SIZE_PARCEL_LWHG
    if lwh is None:
        env_dims = parcel_dims = True  
    else:
        length, width, height = lwh
        env_dims = length <= el and width <= ew and height <= eh
        parcel_dims = length <= pl and width <= pw and height <= ph
    env_wt = grams is None or grams <= eg
    parcel_wt = grams is None or grams <= pg
    if (env_dims and env_wt) or (parcel_dims and parcel_wt):
        return None
    return "超出小包裹(非轻小)"


def _epoch_ms_to_date(ms: Any) -> Optional[date]:
    n = _to_int(ms)
    if not n:
        return None
    try:
        return datetime.utcfromtimestamp(n / 1000.0).date()
    except (ValueError, OSError, OverflowError):
        return None


def _listing_age_days(d: Optional[date]) -> Optional[int]:
    if not d:
        return None
    try:
        return (date.today() - d).days
    except Exception:
        return None


def _badges(item: Dict[str, Any]) -> Optional[str]:
    badge = item.get("badge") or {}
    out: List[str] = []
    if str(badge.get("bestSeller") or "").strip() not in ("", "N"):
        out.append("BestSeller")
    if str(badge.get("amazonChoice") or "").strip() not in ("", "N"):
        out.append("AmazonChoice")
    if str(badge.get("newRelease") or "").strip() not in ("", "N"):
        out.append("NewRelease")
    return ",".join(out) or None




_RISK_REASON_CN = {
    "brand": "明确品牌词", "liquid": "液体容器", "electric": "电子带电",
    "ip_toy": "捏捏乐/IP侵权玩具", "audit_category": "高审核类目",
}


def _external_risk_reason(title: str) -> Optional[str]:
    """复用 ai_sourcing_weekly 的成熟避坑词库(品牌/液体/带电/IP玩具/高审核类目)。"""
    try:
        from listing.services.ai_sourcing_weekly import candidate_risk_rejection_reason
        r = candidate_risk_rejection_reason(title or "")
        return _RISK_REASON_CN.get(r) if r else None
    except Exception:
        return None


def _avoid_reason(title: str, node_path: str, *, allow_seasonal: bool = False) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    hay = f" {title.lower()} "
    node = node_path.lower()
    top = node.split(":")[0].strip() if node else ""
    for bad_top in _AVOID_CATEGORY_TOP:
        if top == bad_top:
            return f"避坑类目:{bad_top}"
    for reason, words in _AVOID_RULES:
        if allow_seasonal and reason == "季节性产品":
            continue
        for w in words:
            if w in hay or w.strip() in node:
                return reason
    return _external_risk_reason(title)




def _extract_subcategory(item: Dict[str, Any]) -> Tuple[Optional[int], Optional[str]]:
    """从 product_research 的 subcategories 数组取「小类(叶子类目)排名 + 名称」。
    bsr 是大类排名;小类排名只在 subcategories[].rank 里。优先取 code == 叶子 nodeId
    的那条(最精确),否则取第一条。需上游 returnFields 带上 subcategories(+nodeId)。"""
    subs = item.get("subcategories")
    if not isinstance(subs, list) or not subs:
        return None, None
    leaf_id = str(item.get("nodeId") or "").strip()
    chosen = None
    if leaf_id:
        chosen = next((s for s in subs if isinstance(s, dict) and str(s.get("code") or "").strip() == leaf_id), None)
    if chosen is None:
        chosen = next((s for s in subs if isinstance(s, dict)), None)
    if not chosen:
        return None, None
    rank = _to_int(chosen.get("rank"))
    label = _clean_str(html.unescape(str(chosen.get("label") or "")), 128) or None
    return rank, label


def _map_item(item: Dict[str, Any], *, source_keyword: str, marketplace: str,
              allow_seasonal: bool = False, price_min: Optional[float] = None,
              price_max: Optional[float] = None, skip_size: bool = False,
              max_age_days: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """真实 product_research item → ai_product_pool 行 dict。返回 None 表示无 asin 丢弃。"""
    asin = _clean_str(item.get("asin"), 20)
    if not asin:
        return None
    title = _clean_str(item.get("title"), 512) or ""
    node_path = _clean_str(item.get("nodeLabelPath"), 512) or ""
    price = _to_float(item.get("price") if item.get("price") not in (None, -1, -1.0) else item.get("averagePrice"))
    units = _to_int(item.get("units"))
    fulfillment = _clean_str(item.get("fulfillment"), 8)
    avail = _epoch_ms_to_date(item.get("availableDate"))
    sub_rank, sub_label = _extract_subcategory(item)

    row: Dict[str, Any] = {
        "marketplace": marketplace,
        "asin": asin,
        "parent_asin": _clean_str(item.get("parent"), 20),
        "title": title,
        "brand": _clean_str(item.get("brand"), 128),
        "image_url": _clean_str(item.get("imageUrl"), 512),
        "source_keyword": _clean_str(source_keyword, 128),
        "node_label_path": node_path or None,
        "price": price,
        "units": units,
        "revenue": _to_float(item.get("revenue")),
        "rating": _to_float(item.get("rating")),
        "ratings": _to_int(item.get("ratings")),
        "bsr": _to_int(item.get("bsr")),
        "bsr_sub": sub_rank,
        "bsr_sub_label": sub_label,
        "fba_fee": _to_float(item.get("fba")),
        "ss_profit_rate": _to_float(item.get("profit")),
        "units_growth": _to_float(item.get("unitsGr")),
        "weight_kg": _parse_weight_kg(item.get("weight")),
        "dims_cm": _parse_dims_cm(item.get("dimension")),
        "fulfillment": fulfillment,
        "seller_nation": _clean_str(item.get("sellerNation"), 16),
        "seller_name": _clean_str(item.get("sellerName"), 128),
        "lqs": _to_int(item.get("lqs")),
        "variations": _to_int(item.get("variations")),
        "badges": _badges(item),
        "available_date": avail,
        "listing_age_days": _listing_age_days(avail),
    }

    
    status, reason = _evaluate(row, allow_seasonal=allow_seasonal, price_min=price_min,
                               price_max=price_max, skip_size=skip_size, max_age_days=max_age_days)
    row["status"] = status
    row["reject_reason"] = reason
    row["grade"] = None  
    return row


def _evaluate(
    row: Dict[str, Any],
    *,
    allow_seasonal: bool = False,
    price_min: Optional[float] = None,
    price_max: Optional[float] = None,
    skip_size: bool = False,
    max_age_days: Optional[int] = None,
) -> Tuple[str, Optional[str]]:
    """硬过滤判定。默认走轻小池口径;季节性轨道可传 price_min/price_max/skip_size/max_age_days
    放宽(节日货偏大/偏便宜/装饰,轻小闸不适用),但 FBA/月销/避坑(电/液/食/玻璃)仍守。"""
    title = row.get("title") or ""
    node = row.get("node_label_path") or ""
    
    avoid = _avoid_reason(title, node, allow_seasonal=allow_seasonal)
    if avoid:
        return "rejected", avoid
    
    ful = (row.get("fulfillment") or "").upper()
    if ful and ful != "FBA":
        return "rejected", "非FBA配送"
    pmin = PRICE_MIN if price_min is None else price_min
    pmax = PRICE_MAX if price_max is None else price_max
    price = row.get("price")
    if price is None or price < pmin or price > pmax:
        return "rejected", f"售价{price}不在£{pmin}-{pmax}"
    units = row.get("units")
    if units is None or units < MIN_UNITS:
        return "rejected", "月销≤30"
    age = row.get("listing_age_days")
    if max_age_days is not None:
        age_cap = max_age_days
    else:
        age_cap = SEASONAL_MAX_LISTING_AGE_DAYS if allow_seasonal else MAX_LISTING_AGE_DAYS
    if age is not None and age > age_cap:
        
        return "rejected", f"上架超{age_cap // 30}月"
    
    if not skip_size:
        oversize = _oversize_reason(row.get("dims_cm"), row.get("weight_kg"))
        if oversize:
            return "rejected", oversize
    return "candidate", None






_profile_cache: Dict[str, Any] = {"loaded": False, "profile": None}


def load_profile(engine: Engine, *, refresh: bool = False):
    """加载并缓存公司货盘画像(488 个在售品的类目/英文文案/尺寸成本)。"""
    if refresh or not _profile_cache["loaded"]:
        try:
            from listing.services.ai_sourcing_weekly import load_company_product_profile
            _profile_cache["profile"] = load_company_product_profile(engine, limit=500)
        except Exception as exc:  # noqa: BLE001
            print(f"[ai_product_pool] load company profile failed: {exc}")
            _profile_cache["profile"] = None
        _profile_cache["loaded"] = True
    return _profile_cache["profile"]


def _score_fit(profile, title: str, node_path: str) -> Tuple[Optional[float], Optional[str], Optional[str]]:
    """对单个候选算货盘匹配:返回 (匹配分, 命中我们SKU的JSON, 匹配原因)。"""
    if not profile:
        return None, None, None
    try:
        from listing.services.ai_sourcing_weekly import _company_profile_match
        val = f"{title or ''} {node_path or ''}".strip()
        score, skus, reason = _company_profile_match(val, profile)
        score_v = round(float(score), 2) if score else None
        skus_json = json.dumps(list(skus or [])[:5], ensure_ascii=False) if skus else None
        return score_v, skus_json, (str(reason)[:512] if reason else None)
    except Exception as exc:  # noqa: BLE001
        print(f"[ai_product_pool] fit score failed: {exc}")
        return None, None, None


def catalog_seed_terms(engine: Engine, *, limit: int = 60) -> List[Dict[str, Any]]:
    """从我们货盘派生 Amazon 可搜种子词(驱动 product_research 拉相似品)。"""
    profile = load_profile(engine)
    if not profile:
        return []
    try:
        from listing.services.ai_sourcing_weekly import build_company_profile_seed_terms
        seeds = build_company_profile_seed_terms(profile, keyword_limit=limit)
    except Exception as exc:  # noqa: BLE001
        print(f"[ai_product_pool] build seed terms failed: {exc}")
        return []
    out: List[Dict[str, Any]] = []
    for s in seeds:
        out.append({
            "term": s.get("term"),
            "score": round(float(s.get("company_match_score") or 0), 1),
            "matchedSkus": (s.get("matched_internal_skus") or [])[:3],
            "reason": s.get("company_fit_reason"),
        })
    return out


def claim_taste_seeds(engine: Engine, *, limit: int = 40) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    import re
    from collections import Counter

    try:
        with engine.connect() as conn:
            claimed = conn.execute(text(
                "SELECT item_key FROM ai_selection_claims WHERE status='claimed'"
            )).mappings().all()
    except Exception:
        
        return {"seeds": [], "categories": [], "claimedAsins": 0, "matchedInPool": 0}

    def _asins(k: str) -> List[str]:
        k = str(k or "")
        if ":" not in k:
            return []
        body = k.split(":", 2)[-1] if k.startswith("combo:") else k.split(":", 1)[-1]
        return [t for t in body.replace("+", ":").split(":") if re.match(r"^B0[A-Z0-9]{8}$", t)]

    asins: List[str] = []
    for c in claimed:
        asins += _asins(c["item_key"])
    asins = list(dict.fromkeys(asins))
    if not asins:
        return {"seeds": [], "categories": [], "claimedAsins": 0, "matchedInPool": 0}

    placeholders = ", ".join(f":a{i}" for i in range(len(asins)))
    params = {f"a{i}": a for i, a in enumerate(asins)}
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT asin, source_keyword, node_label_path, price, units "
            f"FROM {TABLE} WHERE asin IN ({placeholders}) OR parent_asin IN ({placeholders})"
        ), params).mappings().all()

    kw_ctr: Counter = Counter()
    cat_ctr: Counter = Counter()
    for r in rows:
        kw = re.sub(r"^(taste|spike|seasonal):\s*", "", (r["source_keyword"] or "").strip())
        if kw:
            kw_ctr[kw] += 1
        leaf = (r["node_label_path"] or "").split(":")[-1].strip()
        if leaf:
            cat_ctr[leaf] += 1
    return {
        "seeds": [{"seed": k, "claims": n} for k, n in kw_ctr.most_common(limit)],
        "categories": [{"category": k, "claims": n} for k, n in cat_ctr.most_common(20)],
        "claimedAsins": len(asins),
        "matchedInPool": len(rows),
    }




_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id             BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
  marketplace    VARCHAR(8)   NOT NULL DEFAULT 'UK',
  asin           VARCHAR(20)  NOT NULL,
  parent_asin    VARCHAR(20)  NULL,
  title          VARCHAR(512) NULL,
  brand          VARCHAR(128) NULL,
  image_url      VARCHAR(512) NULL,
  source_keyword VARCHAR(128) NULL,
  node_label_path VARCHAR(512) NULL,
  price          DECIMAL(10,2) NULL,
  units          INT          NULL,
  revenue        DECIMAL(12,2) NULL,
  rating         DECIMAL(3,2) NULL,
  ratings        INT          NULL,
  bsr            INT          NULL,
  bsr_sub        INT          NULL,
  bsr_sub_label  VARCHAR(128) NULL,
  fba_fee        DECIMAL(10,2) NULL,
  ss_profit_rate DECIMAL(6,2) NULL,
  units_growth   DECIMAL(8,2) NULL,
  weight_kg      DECIMAL(8,3) NULL,
  dims_cm        VARCHAR(64)  NULL,
  fulfillment    VARCHAR(8)   NULL,
  seller_nation  VARCHAR(16)  NULL,
  seller_name    VARCHAR(128) NULL,
  lqs            INT          NULL,
  variations     INT          NULL,
  badges         VARCHAR(64)  NULL,
  available_date DATE         NULL,
  listing_age_days INT        NULL,
  cost_1688_rmb  DECIMAL(10,2) NULL,
  margin_rate    DECIMAL(6,4) NULL,
  profit_rmb     DECIMAL(10,2) NULL,
  roi            DECIMAL(6,4) NULL,
  grade          VARCHAR(16)  NULL,
  status         VARCHAR(16)  NOT NULL DEFAULT 'candidate',
  reject_reason  VARCHAR(128) NULL,
  profile_fit_score DECIMAL(8,2) NULL,
  matched_internal_skus VARCHAR(512) NULL,
  match_reason   VARCHAR(512) NULL,
  created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_market_asin (marketplace, asin),
  KEY idx_status (marketplace, status),
  KEY idx_grade (marketplace, grade),
  KEY idx_parent (marketplace, parent_asin),
  KEY idx_units (marketplace, status, units),
  KEY idx_fit (marketplace, status, profile_fit_score)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


_SELF_HEAL_COLS = {
    "profile_fit_score": "DECIMAL(8,2) NULL",
    "matched_internal_skus": "VARCHAR(512) NULL",
    "match_reason": "VARCHAR(512) NULL",
    "bsr_sub": "INT NULL",
    "bsr_sub_label": "VARCHAR(128) NULL",
}


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
        existing = {
            row[0] for row in conn.execute(text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
            ), {"t": TABLE})
        }
        for col, ddl in _SELF_HEAL_COLS.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE {TABLE} ADD COLUMN {col} {ddl}"))







_CURSOR_TABLE = "ai_product_pool_cursor"
_CURSOR_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {_CURSOR_TABLE} (
  marketplace    VARCHAR(8)   NOT NULL DEFAULT 'UK',
  source_keyword VARCHAR(128) NOT NULL,
  last_page      INT          NOT NULL DEFAULT 0,
  exhausted      TINYINT      NOT NULL DEFAULT 0,
  rounds         INT          NOT NULL DEFAULT 0,
  updated_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (marketplace, source_keyword)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def ensure_cursor_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CURSOR_CREATE_SQL))


def next_start_page(engine: Engine, *, marketplace: str, source_keyword: str) -> int:
    """该方向词下一轮该从第几页开始抓:没抓过 / 上轮抓尽(exhausted)→ 1;否则 last_page+1。"""
    ensure_cursor_table(engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            f"SELECT last_page, exhausted FROM {_CURSOR_TABLE} "
            f"WHERE marketplace=:mk AND source_keyword=:kw"
        ), {"mk": marketplace, "kw": source_keyword}).mappings().first()
    if not row or int(row.get("exhausted") or 0):
        return 1
    return int(row.get("last_page") or 0) + 1


def record_keyword_round(engine: Engine, *, marketplace: str, source_keyword: str,
                         last_page: int, exhausted: bool) -> None:
    """记录本轮该词抓到的最后页码 + 是否抓尽。exhausted=True 时 last_page 归 0(下轮从头扫)。"""
    ensure_cursor_table(engine)
    final_page = 0 if exhausted else max(0, int(last_page or 0))
    with engine.begin() as conn:
        conn.execute(text(
            f"INSERT INTO {_CURSOR_TABLE} (marketplace, source_keyword, last_page, exhausted, rounds) "
            f"VALUES (:mk, :kw, :lp, :ex, 1) "
            f"ON DUPLICATE KEY UPDATE last_page=:lp, exhausted=:ex, rounds=rounds+1"
        ), {"mk": marketplace, "kw": source_keyword, "lp": final_page, "ex": 1 if exhausted else 0})


_UPSERT_COLS = [
    "marketplace", "asin", "parent_asin", "title", "brand", "image_url",
    "source_keyword", "node_label_path", "price", "units", "revenue", "rating",
    "ratings", "bsr", "bsr_sub", "bsr_sub_label", "fba_fee", "ss_profit_rate", "units_growth", "weight_kg",
    "dims_cm", "fulfillment", "seller_nation", "seller_name", "lqs", "variations",
    "badges", "available_date", "listing_age_days", "status", "reject_reason",
    "profile_fit_score", "matched_internal_skus", "match_reason",
]


_UPDATE_ON_DUP = [
    "title", "brand", "image_url", "node_label_path", "price", "units", "revenue",
    "rating", "ratings", "bsr", "bsr_sub", "bsr_sub_label", "fba_fee", "ss_profit_rate", "units_growth",
    "weight_kg", "dims_cm", "fulfillment", "seller_nation", "seller_name", "lqs",
    "variations", "badges", "available_date", "listing_age_days",
    "status", "reject_reason", "profile_fit_score", "matched_internal_skus", "match_reason",
]


def _upsert_rows(engine: Engine, rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    placeholders = ", ".join(f":{c}" for c in _UPSERT_COLS)
    updates = ", ".join(f"{c}=VALUES({c})" for c in _UPDATE_ON_DUP)
    sql = text(
        f"INSERT INTO {TABLE} ({', '.join(_UPSERT_COLS)}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {updates}"
    )
    n = 0
    with engine.begin() as conn:
        for r in rows:
            conn.execute(sql, {c: r.get(c) for c in _UPSERT_COLS})
            n += 1
    return n


def _spapi_images_by_asin(engine: Engine, marketplace_code: str, asins: List[str],
                          *, default_mk: str = "UK") -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    if not asins:
        return {}
    try:
        from listing.services import schema_cache as sc
        from listing.services import sp_api_client as spa
        from listing.services import competitor_spapi as csp
    except Exception as exc:  # noqa: BLE001
        print(f"[pool-img-backfill] SP-API 模块不可用: {exc}")
        return {}
    mp = csp.marketplace_id_for_country(marketplace_code or default_mk)
    if not mp:
        print(f"[pool-img-backfill] {marketplace_code} 无 SP-API marketplace 映射,跳过")
        return {}
    out: Dict[str, str] = {}
    for i in range(0, len(asins), 20):  
        batch = asins[i:i + 20]
        try:
            cat = sc.call_with_marketplace_auth(
                engine, mp,
                lambda auth, _b=batch: spa.search_catalog_items(
                    refresh_token=auth["refresh_token"], marketplace_id=mp, region=auth.get("region"),
                    identifiers=",".join(_b), identifiers_type="ASIN",
                    included_data=csp._CATALOG_INCLUDED_DATA, page_size=len(_b)),
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[pool-img-backfill] SP-API 目录取图失败 mk={marketplace_code} n={len(batch)}: {exc}")
            continue
        for it in (cat.get("items") or []):
            norm = csp.normalize_catalog_competitor(it, mp) or {}
            a = _clean_str(norm.get("asin"), 20)
            imgs = norm.get("images") or []
            if a and imgs:
                out[a] = _clean_str(imgs[0], 512)
    return out


def backfill_missing_images(engine: Engine, *, marketplace_default: str = "UK",
                            limit: Optional[int] = 300) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    lim_sql = f" LIMIT {int(limit)}" if limit else ""
    with engine.begin() as conn:
        rows = conn.execute(text(
            f"SELECT asin, marketplace FROM {TABLE} "
            f"WHERE (image_url IS NULL OR image_url = '') "
            f"AND asin IS NOT NULL AND asin <> ''{lim_sql}"
        )).mappings().all()
    if not rows:
        return {"scanned": 0, "updated": 0, "still_missing": 0}
    from collections import defaultdict
    by_mk: Dict[str, List[str]] = defaultdict(list)
    for r in rows:
        by_mk[(r["marketplace"] or marketplace_default)].append(r["asin"])
    img_map: Dict[tuple, str] = {}

    
    
    try:
        from listing.services import sellersprite_client as ss
        if ss.is_configured():
            for mk, asins in by_mk.items():
                for i in range(0, len(asins), 40):
                    batch = asins[i:i + 40]
                    try:
                        items = ss.competitor_lookup(batch, marketplace=mk)
                    except Exception as exc:  # noqa: BLE001 —— 单批失败不阻断其余
                        print(f"[pool-img-backfill] SellerSprite lookup 跳过 mk={mk} n={len(batch)}: {exc}")
                        continue
                    for it in items or []:
                        a = _clean_str(it.get("asin"), 20)
                        u = _clean_str(it.get("imageUrl"), 512)
                        if a and u:
                            img_map[(mk, a)] = u
    except Exception as exc:  # noqa: BLE001
        print(f"[pool-img-backfill] SellerSprite 不可用,跳过: {exc}")
    ss_filled = len(img_map)

    
    for mk, asins in by_mk.items():
        still = [a for a in asins if (mk, a) not in img_map]
        for a, u in _spapi_images_by_asin(engine, mk, still, default_mk=marketplace_default).items():
            img_map[(mk, a)] = u

    updated = 0
    with engine.begin() as conn:
        for r in rows:
            mk = r["marketplace"] or marketplace_default
            url = img_map.get((mk, r["asin"]))
            if url:
                conn.execute(text(
                    f"UPDATE {TABLE} SET image_url = :u "
                    f"WHERE asin = :a AND marketplace = :mk AND (image_url IS NULL OR image_url = '')"
                ), {"u": url, "a": r["asin"], "mk": mk})
                updated += 1
    spapi_filled = max(0, updated - ss_filled)
    print(f"[pool-img-backfill] scanned={len(rows)} updated={updated} "
          f"(SellerSprite~{ss_filled}, SP-API~{spapi_filled})")
    return {"scanned": len(rows), "updated": updated,
            "still_missing": len(rows) - updated,
            "via": {"sellersprite": ss_filled, "spapi": spapi_filled}}




def ingest_products(
    engine: Engine,
    raw_items: Iterable[Dict[str, Any]],
    *,
    source_keyword: str,
    marketplace: str = "UK",
    allow_seasonal: bool = False,
    price_min: Optional[float] = None,
    price_max: Optional[float] = None,
    skip_size: bool = False,
    max_age_days: Optional[int] = None,
) -> Dict[str, Any]:
    """把一次 product_research 的原始 items 清洗 + 避坑 + 同父去重 + upsert 入池。

    返回 {received, candidates, rejected, deduped, written}。
    同父去重:同一 parent 只留月销最高的代表变体(本批内 + 对库内已有候选比较)。

    季节性轨道:传 allow_seasonal=True + price_min/price_max/skip_size/max_age_days 放宽闸
    (节日货偏大/偏便宜/装饰);配合 SellerSprite month=去年同期 拉去年验证过的爆款。
    """
    ensure_table(engine)
    profile = load_profile(engine)
    mapped: List[Dict[str, Any]] = []
    rejected_rows: List[Dict[str, Any]] = []
    for item in raw_items or []:
        row = _map_item(item, source_keyword=source_keyword, marketplace=marketplace,
                        allow_seasonal=allow_seasonal, price_min=price_min, price_max=price_max,
                        skip_size=skip_size, max_age_days=max_age_days)
        if row is None:
            continue
        
        (row["profile_fit_score"], row["matched_internal_skus"],
         row["match_reason"]) = _score_fit(profile, row.get("title") or "", row.get("node_label_path") or "")
        if row["status"] == "rejected":
            rejected_rows.append(row)
        else:
            mapped.append(row)

    
    best_by_parent: Dict[str, Dict[str, Any]] = {}
    no_parent: List[Dict[str, Any]] = []
    deduped = 0
    for row in mapped:
        p = row.get("parent_asin")
        if not p:
            no_parent.append(row)
            continue
        key = f"{row['marketplace']}::{p}"
        cur = best_by_parent.get(key)
        if cur is None:
            best_by_parent[key] = row
        else:
            deduped += 1
            if (row.get("units") or 0) > (cur.get("units") or 0):
                best_by_parent[key] = row

    candidates = no_parent + list(best_by_parent.values())

    
    written = _upsert_rows(engine, candidates + rejected_rows)
    
    with engine.begin() as conn:
        deduped_homogeneous = _apply_direction_cap(
            conn, marketplace=marketplace, source_keyword=source_keyword,
            per_direction=MAX_PER_DIRECTION,
        )
    if _POOL_STATS_CACHE is not None:
        _POOL_STATS_CACHE.invalidate()  
    return {
        "received": len(list(mapped)) + len(rejected_rows),
        "candidates": len(candidates),
        "rejected": len(rejected_rows),
        "deduped": deduped,
        "deduped_homogeneous": deduped_homogeneous,
        "written": written,
    }




_SELECT_COLS = [
    "id", "marketplace", "asin", "parent_asin", "title", "brand", "image_url",
    "source_keyword", "node_label_path", "price", "units", "revenue", "rating",
    "ratings", "bsr", "bsr_sub", "bsr_sub_label", "fba_fee", "ss_profit_rate", "units_growth", "weight_kg",
    "dims_cm", "fulfillment", "seller_nation", "seller_name", "lqs", "variations",
    "badges", "available_date", "listing_age_days", "cost_1688_rmb", "margin_rate",
    "profit_rmb", "roi", "grade", "status", "reject_reason",
    "profile_fit_score", "matched_internal_skus", "match_reason",
    "created_at", "updated_at",
]


def query_pool(
    engine: Engine,
    *,
    marketplace: str = "UK",
    status: str = "candidate",
    grade: str = "",
    search: str = "",
    priced: str = "",
    min_fit: Any = "",
    page: int = 1,
    page_size: int = 60,
    sort: str = "units",
) -> Dict[str, Any]:
    """读池子给前端。status 支持 candidate/rejected/priced/all;min_fit 按货盘匹配分过滤。"""
    ensure_table(engine)
    mk = (marketplace or "UK").strip().upper()
    conds = ["marketplace = :mk"]
    params: Dict[str, Any] = {"mk": mk}
    st = (status or "").strip().lower()
    if st and st != "all":
        conds.append("status = :st")
        params["st"] = st
    gr = (grade or "").strip().lower()
    if gr and gr != "all":
        conds.append("grade = :gr")
        params["gr"] = gr
    pr = (priced or "").strip().lower()
    if pr == "priced":
        conds.append("cost_1688_rmb IS NOT NULL")
    elif pr == "unpriced":
        conds.append("cost_1688_rmb IS NULL")
    try:
        mf = float(min_fit) if str(min_fit).strip() not in ("", "none") else None
    except (TypeError, ValueError):
        mf = None
    if mf is not None:
        conds.append("profile_fit_score >= :mf")
        params["mf"] = mf
    s = (search or "").strip()
    if s:
        conds.append("(title LIKE :kw OR asin LIKE :kw OR source_keyword LIKE :kw OR brand LIKE :kw OR matched_internal_skus LIKE :kw)")
        params["kw"] = f"%{s}%"
    where = "WHERE " + " AND ".join(conds)

    order_col, order_dir = {
        "units": ("units", "DESC"),
        "price": ("price", "DESC"),
        "revenue": ("revenue", "DESC"),
        "rating": ("rating", "DESC"),
        "newest": ("created_at", "DESC"),
        "margin": ("margin_rate", "DESC"),
        "fit": ("profile_fit_score", "DESC"),
    }.get((sort or "units").strip().lower(), ("units", "DESC"))
    
    order = f"({order_col} IS NULL), {order_col} {order_dir}, id DESC"

    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 60)))
    offset = (page - 1) * page_size

    with engine.connect() as conn:
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM {TABLE} {where}"), params
        ).scalar() or 0
        rows = conn.execute(
            text(
                f"SELECT {', '.join(_SELECT_COLS)} FROM {TABLE} {where} "
                f"ORDER BY {order} LIMIT :lim OFFSET :off"
            ),
            {**params, "lim": page_size, "off": offset},
        ).mappings().all()

    items = [_row_to_json(r) for r in rows]

    
    def _compute_stats() -> Dict[str, int]:
        stat_conds = ["marketplace = :mk"]
        stat_params: Dict[str, Any] = {"mk": mk}
        if s:
            stat_conds.append("(title LIKE :kw OR asin LIKE :kw OR source_keyword LIKE :kw OR brand LIKE :kw)")
            stat_params["kw"] = f"%{s}%"
        stat_where = "WHERE " + " AND ".join(stat_conds)
        with engine.connect() as sconn:
            srow = sconn.execute(text(
                f"""SELECT
                  SUM(status='candidate') AS candidate,
                  SUM(status='rejected') AS rejected,
                  SUM(status='priced') AS priced,
                  SUM(grade='priority') AS priority,
                  SUM(grade='testable') AS testable,
                  SUM(grade='caution') AS caution,
                  SUM(cost_1688_rmb IS NOT NULL) AS priced_done,
                  SUM(status='candidate' AND matched_internal_skus IS NOT NULL) AS fit_matched,
                  SUM(status='candidate' AND profile_fit_score >= 60) AS high_fit,
                  COUNT(*) AS total
                FROM {TABLE} {stat_where}"""
            ), stat_params).mappings().first() or {}
        return {k: int(srow.get(k) or 0) for k in
                ("candidate", "rejected", "priced", "priority", "testable", "caution",
                 "priced_done", "fit_matched", "high_fit", "total")}

    if _POOL_STATS_CACHE is not None:
        stats = _POOL_STATS_CACHE.get_or_set((mk, s), _compute_stats)
    else:
        stats = _compute_stats()
    return {
        "ok": True,
        "marketplace": mk,
        "items": items,
        "total": int(total),
        "page": page,
        "pageSize": page_size,
        "stats": stats,
    }


def _row_to_json(r: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k in _SELECT_COLS:
        v = r.get(k)
        if isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        elif hasattr(v, "__float__") and k in (
            "price", "revenue", "rating", "fba_fee", "ss_profit_rate", "units_growth",
            "weight_kg", "cost_1688_rmb", "margin_rate", "profit_rmb", "roi", "profile_fit_score",
        ):
            out[k] = float(v) if v is not None else None
        else:
            out[k] = v
    
    try:
        out["matched_internal_skus"] = json.loads(r.get("matched_internal_skus")) if r.get("matched_internal_skus") else []
    except (TypeError, ValueError):
        out["matched_internal_skus"] = []
    return out


def rescore_existing(engine: Engine, *, marketplace: str = "UK") -> Dict[str, Any]:
    """回填存量行的货盘匹配分(首批采集时还没接货盘匹配,这里补算)。"""
    ensure_table(engine)
    profile = load_profile(engine, refresh=True)
    if not profile:
        return {"updated": 0, "note": "company profile 为空,跳过"}
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT id, title, node_label_path FROM {TABLE} WHERE marketplace = :mk"),
            {"mk": marketplace},
        ).mappings().all()
    updated = 0
    upd = text(
        f"UPDATE {TABLE} SET profile_fit_score=:s, matched_internal_skus=:k, match_reason=:r WHERE id=:id"
    )
    with engine.begin() as conn:
        for r in rows:
            score, skus, reason = _score_fit(profile, r.get("title") or "", r.get("node_label_path") or "")
            conn.execute(upd, {"s": score, "k": skus, "r": reason, "id": r["id"]})
            updated += 1
    if _POOL_STATS_CACHE is not None:
        _POOL_STATS_CACHE.invalidate()  
    return {"updated": updated, "total": len(rows)}


def _apply_direction_cap(
    conn: Any,
    *,
    marketplace: str,
    source_keyword: str,
    per_direction: int = MAX_PER_DIRECTION,
) -> int:
    """同方向去同质:同一 source_keyword 的候选只留 货盘匹配分→月销 最高的 N 个,
    其余降级为 rejected(reason 记同方向择优)。返回被降级数。"""
    kw = (source_keyword or "").strip()
    if not kw or per_direction < 1:
        return 0
    rows = conn.execute(
        text(
            f"SELECT id FROM {TABLE} "
            f"WHERE marketplace=:mk AND source_keyword=:kw AND status='candidate' "
            f"ORDER BY (profile_fit_score IS NULL), profile_fit_score DESC, "
            f"(units IS NULL), units DESC, id ASC"
        ),
        {"mk": marketplace, "kw": kw},
    ).all()
    excess = [int(r[0]) for r in rows][per_direction:]
    if not excess:
        return 0
    conn.execute(
        text(f"UPDATE {TABLE} SET status='rejected', reject_reason=:r WHERE id IN :ids")
        .bindparams(bindparam("ids", expanding=True)),
        {"r": f"同方向择优保留Top{per_direction}(去同质)", "ids": excess},
    )
    return len(excess)


def recompute_pool(
    engine: Engine,
    *,
    marketplace: str = "UK",
    per_direction: int = MAX_PER_DIRECTION,
) -> Dict[str, Any]:
    """对存量池整体重判(幂等,可反复跑):
    ① 按当前规则(避坑+硬过滤+体积轻小)重算每行 status;
    ② 每个方向词只保留 Top-N 候选(去同质)。
    不动 status='priced'(阶段 B 已核价的不回退)。"""
    ensure_table(engine)
    cols = ["id", "title", "node_label_path", "fulfillment", "price", "units",
            "listing_age_days", "dims_cm", "weight_kg", "status", "source_keyword"]
    with engine.begin() as conn:
        rows = conn.execute(
            text(f"SELECT {', '.join(cols)} FROM {TABLE} WHERE marketplace=:mk"),
            {"mk": marketplace},
        ).mappings().all()
        reevaluated = flipped = 0
        updates_batch = []
        for r in rows:
            if (r.get("status") or "") == "priced":
                continue
            status, reason = _evaluate(dict(r))
            if status != (r.get("status") or ""):
                flipped += 1
            updates_batch.append({"id": r["id"], "s": status, "r": reason})
            reevaluated += 1
        
        for i in range(0, len(updates_batch), 200):
            batch = updates_batch[i:i + 200]
            case_status = "CASE " + " ".join(f"WHEN id=:id_{j} THEN :s_{j}" for j in range(len(batch))) + " END"
            case_reason = "CASE " + " ".join(f"WHEN id=:id_{j} THEN :r_{j}" for j in range(len(batch))) + " END"
            params: Dict[str, Any] = {}
            for j, u in enumerate(batch):
                params[f"id_{j}"] = u["id"]
                params[f"s_{j}"] = u["s"]
                params[f"r_{j}"] = u["r"]
            id_list = ", ".join(f":id_{j}" for j in range(len(batch)))
            conn.execute(
                text(f"UPDATE {TABLE} SET status={case_status}, reject_reason={case_reason} "
                     f"WHERE id IN ({id_list})"),
                params,
            )
        kws = [k[0] for k in conn.execute(
            text(f"SELECT DISTINCT source_keyword FROM {TABLE} "
                 f"WHERE marketplace=:mk AND status='candidate' AND source_keyword IS NOT NULL"),
            {"mk": marketplace},
        ).all()]
        deduped = sum(
            _apply_direction_cap(conn, marketplace=marketplace, source_keyword=kw, per_direction=per_direction)
            for kw in kws
        )
        final = conn.execute(text(
            f"SELECT SUM(status='candidate') c, SUM(status='rejected') r, "
            f"SUM(status='priced') p, COUNT(*) t FROM {TABLE} WHERE marketplace=:mk"),
            {"mk": marketplace}).mappings().first() or {}
    if _POOL_STATS_CACHE is not None:
        _POOL_STATS_CACHE.invalidate()  
    return {
        "reevaluated": reevaluated,
        "flipped": flipped,
        "deduped_homogeneous": deduped,
        "candidate": int(final.get("c") or 0),
        "rejected": int(final.get("r") or 0),
        "priced": int(final.get("p") or 0),
        "total": int(final.get("t") or 0),
    }




def _main(argv: List[str]) -> int:
    if get_db_engine is None:
        print("ERROR: 必须在 backend cwd 下运行(import listing.db 失败)", file=sys.stderr)
        return 2
    if not argv:
        print(__doc__)
        return 0
    cmd = argv[0]
    engine = get_db_engine()
    if cmd == "ensure":
        ensure_table(engine)
        print(f"OK: {TABLE} ensured")
        return 0
    if cmd == "seeds":
        n = int(argv[1]) if len(argv) > 1 else 60
        print(json.dumps(catalog_seed_terms(engine, limit=n), ensure_ascii=False, indent=2))
        return 0
    if cmd == "rescore":
        print(json.dumps(rescore_existing(engine), ensure_ascii=False))
        return 0
    if cmd == "recompute":
        n = int(argv[1]) if len(argv) > 1 else MAX_PER_DIRECTION
        print(json.dumps(recompute_pool(engine, per_direction=n), ensure_ascii=False))
        return 0
    if cmd == "ingest":
        if len(argv) < 3:
            print("用法: ingest <items_json_file> <source_keyword> [marketplace]", file=sys.stderr)
            return 2
        path, kw = argv[1], argv[2]
        mk = argv[3] if len(argv) > 3 else "UK"
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        
        if isinstance(payload, dict):
            items = (payload.get("items")
                     or (payload.get("data") or {}).get("items")
                     or [])
        else:
            items = payload
        res = ingest_products(engine, items, source_keyword=kw, marketplace=mk)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    print(f"未知命令: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
