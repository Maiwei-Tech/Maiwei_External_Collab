"""组合产品库(全场景 2 件装)—— 表 `combo_products` 的建表/导入/读取。

来源:Desktop `PH产品组合清单_全场景2件装_英文标题售价_带图.xlsx`
(170 行 / 169 个 2 件套,338 张嵌入图,锚定在 F 列=组件A、H 列=组件B)。

数据流:运营维护 Excel → `import_from_xlsx`(解析行 + 提取嵌入图存 public/combo-img + upsert)
→ 前端「组合产品」视图经 /api/listing/sourcing/combo-products 读库渲染。

图片落 `backend/listing/public/combo-img/`,经 StaticFiles 以 `/listing-app/combo-img/*` 公网展示。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

try:
    from listing.db import get_db_engine
except Exception:  
    get_db_engine = None  # type: ignore

TABLE = "combo_products"

COMBO_MAX_TOTAL_WEIGHT_KG = 1.5

_PUBLIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "public", "combo-img")
_IMG_URL_PREFIX = "/listing-app/combo-img"


_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id           INT          NOT NULL AUTO_INCREMENT,
  seq          INT          NOT NULL,
  persona      VARCHAR(255) NULL,
  combo_name_cn VARCHAR(255) NULL,
  title_en     VARCHAR(1024) NULL,
  selling_point_en TEXT     NULL,
  comp_a_sku   VARCHAR(64)  NULL,
  comp_a_name  VARCHAR(512) NULL,
  comp_a_cost  VARCHAR(96)  NULL,
  comp_a_image VARCHAR(255) NULL,
  comp_b_sku   VARCHAR(64)  NULL,
  comp_b_name  VARCHAR(512) NULL,
  comp_b_cost  VARCHAR(96)  NULL,
  comp_b_image VARCHAR(255) NULL,
  total_cost_gbp DECIMAL(10,2) NULL,
  suggested_price_gbp DECIMAL(10,2) NULL,
  created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_seq (seq),
  KEY idx_persona (persona)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


_lift_col_ready = False


def _ensure_lift_column(engine: Engine) -> None:
    """See the collaboration README for environment and data scope."""
    global _lift_col_ready
    if _lift_col_ready:
        return
    with engine.begin() as conn:
        n = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = 'lift_score'"
        ), {"t": TABLE}).scalar()
        if not n:
            conn.execute(text(
                f"ALTER TABLE {TABLE} ADD COLUMN lift_score DECIMAL(12,2) NULL "
                "COMMENT '组合提升分=√(A的30天销量×B的30天销量);backfill_lift 回填' "
                "AFTER suggested_price_gbp"
            ))
    _lift_col_ready = True


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensure_lift_column(engine)


def backfill_lift(engine: Engine) -> Dict[str, Any]:
    """回填 lift_score = √(组件A 30天销量 × 组件B 30天销量)。

    销量来自领星 listing 表 thirty_volume(按 local_sku 跨店求和,Python 端字典匹配,
    不做跨表 SQL JOIN —— 两表 collation 不同)。无销量组件按 0 计(lift=0 排序沉底)。
    幂等,可重复执行;领星销量每日同步后可重跑刷新。
    """
    ensure_table(engine)
    with engine.begin() as conn:
        vol: Dict[str, float] = {}
        for r in conn.execute(text(
            "SELECT local_sku, SUM(CAST(COALESCE(NULLIF(TRIM(thirty_volume), ''), '0') AS DECIMAL(14,2))) "
            "FROM listing WHERE local_sku IS NOT NULL AND local_sku <> '' "
            "AND (is_delete IS NULL OR is_delete IN ('0', '')) GROUP BY local_sku"
        )).all():
            vol[str(r[0]).strip()] = float(r[1] or 0)
        rows = conn.execute(text(f"SELECT id, comp_a_sku, comp_b_sku FROM {TABLE}")).all()
        nonzero = 0
        for cid, a, b in rows:
            va = vol.get(str(a or "").strip(), 0.0)
            vb = vol.get(str(b or "").strip(), 0.0)
            lift = round((va * vb) ** 0.5, 2)
            if lift > 0:
                nonzero += 1
            conn.execute(text(f"UPDATE {TABLE} SET lift_score = :l WHERE id = :i"), {"l": lift, "i": cid})
    return {"ok": True, "combos": len(rows), "withLift": nonzero}


def _num(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def _parse_component(cell_text: Any) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """'DEMO-SKU-7a3b03b7\n2pcs猫咪木天蓼啃咬玩具\n采购¥6.6 · 新品未上架' → (sku, name, cost_text)。"""
    s = str(cell_text or "").strip()
    if not s:
        return None, None, None
    lines = [ln.strip() for ln in s.split("\n") if ln.strip()]
    sku = lines[0] if lines else None
    name = lines[1] if len(lines) > 1 else None
    cost = lines[2] if len(lines) > 2 else None
    
    if sku and not re.match(r"^[A-Za-z0-9_-]{4,}$", sku):
        name = sku if not name else name
        sku = None
    return sku, name, cost


def _img_bytes(image) -> Optional[bytes]:
    ref = getattr(image, "ref", None)
    if ref is not None and hasattr(ref, "getvalue"):
        return ref.getvalue()
    try:
        return image._data()  # noqa: SLF001
    except Exception:
        return None


def import_from_xlsx(engine: Engine, xlsx_path: str) -> Dict[str, Any]:
    """解析 Excel + 提取嵌入图 + upsert。返回 {rows, images, written}。幂等(按 seq upsert)。"""
    import openpyxl  

    ensure_table(engine)
    os.makedirs(_PUBLIC_DIR, exist_ok=True)
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb[wb.sheetnames[0]]

    
    img_by_cell: Dict[Tuple[int, int], str] = {}
    for image in getattr(ws, "_images", []):
        frm = getattr(image.anchor, "_from", None)
        if frm is None:
            continue
        col0, row0 = frm.col, frm.row  
        excel_row = row0 + 1
        slot = "a" if col0 == 5 else ("b" if col0 == 7 else None)
        if slot is None:
            continue
        data = _img_bytes(image)
        if not data:
            continue
        fmt = (getattr(image, "format", None) or "png").lower()
        fname = f"combo_{excel_row}_{slot}.{fmt}"
        with open(os.path.join(_PUBLIC_DIR, fname), "wb") as f:
            f.write(data)
        img_by_cell[(excel_row, col0)] = f"{_IMG_URL_PREFIX}/{fname}"

    
    rows: List[Dict[str, Any]] = []
    for r in range(2, ws.max_row + 1):
        seq = ws.cell(r, 1).value
        title_en = ws.cell(r, 4).value
        if seq is None and not title_en:
            continue
        a_sku, a_name, a_cost = _parse_component(ws.cell(r, 7).value)
        b_sku, b_name, b_cost = _parse_component(ws.cell(r, 9).value)
        rows.append({
            "seq": int(seq) if seq is not None else r - 1,
            "persona": _clip(ws.cell(r, 2).value, 255),
            "combo_name_cn": _clip(ws.cell(r, 3).value, 255),
            "title_en": _clip(title_en, 1024),
            "selling_point_en": str(ws.cell(r, 5).value or "").strip() or None,
            "comp_a_sku": a_sku, "comp_a_name": _clip(a_name, 512), "comp_a_cost": _clip(a_cost, 96),
            "comp_a_image": img_by_cell.get((r, 5)),
            "comp_b_sku": b_sku, "comp_b_name": _clip(b_name, 512), "comp_b_cost": _clip(b_cost, 96),
            "comp_b_image": img_by_cell.get((r, 7)),
            "total_cost_gbp": _num(ws.cell(r, 10).value),
            "suggested_price_gbp": _num(ws.cell(r, 11).value),
        })

    written = _upsert(engine, rows)
    return {"rows": len(rows), "images": len(img_by_cell), "written": written}


def _clip(v: Any, n: int) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return s[:n] if s else None


def _hd_main_images(conn, skus: List[Optional[str]]) -> Dict[str, str]:
    """See the collaboration README for environment and data scope."""
    uniq = sorted({str(x).strip() for x in skus if x and str(x).strip()})
    if not uniq:
        return {}
    q = text(
        "SELECT sku, image_url FROM listing_product_images "
        "WHERE sku IN :sk AND image_type = 'main' "
        "AND image_url LIKE 'http%' AND image_url NOT LIKE '%feishu%' "
        "ORDER BY sku, is_primary DESC, (status = 'success') DESC, sort_order, id"
    ).bindparams(bindparam("sk", expanding=True))
    out: Dict[str, str] = {}
    for r in conn.execute(q, {"sk": uniq}).mappings():
        k = str(r["sku"]).strip()
        if k not in out:
            out[k] = r["image_url"]
    return out


_COLS = [
    "seq", "persona", "combo_name_cn", "title_en", "selling_point_en",
    "comp_a_sku", "comp_a_name", "comp_a_cost", "comp_a_image",
    "comp_b_sku", "comp_b_name", "comp_b_cost", "comp_b_image",
    "total_cost_gbp", "suggested_price_gbp",
]


def _upsert(engine: Engine, rows: List[Dict[str, Any]]) -> int:
    
    if not rows:
        return 0
    updates = ", ".join(f"{c}=VALUES({c})" for c in _COLS if c != "seq")
    batch_size = 20
    n = 0
    with engine.begin() as conn:
        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            placeholders_list = []
            params: Dict[str, Any] = {}
            for j, r in enumerate(batch):
                placeholders_list.append("(" + ", ".join(f":{c}_{j}" for c in _COLS) + ")")
                for c in _COLS:
                    params[f"{c}_{j}"] = r.get(c)
            sql = text(
                f"INSERT INTO {TABLE} ({', '.join(_COLS)}) VALUES {', '.join(placeholders_list)} "
                f"ON DUPLICATE KEY UPDATE {updates}"
            )
            conn.execute(sql, params)
            n += len(batch)
    return n


_SELECT_COLS = ["id"] + _COLS + ["lift_score", "created_at", "updated_at"]





_CAT_WORDS = ("猫", "cat", "kitten", "catnip", "kitty")
_DOG_WORDS = ("狗", "dog", "puppy", "canine", "doggie")
_PET_WORDS = ("宠物", "宠", "pet", "animal")


def _animal_tag(name: str, persona: str = "") -> str:
    s = (name or "").lower()
    has_cat = any(w in s for w in _CAT_WORDS)
    has_dog = any(w in s for w in _DOG_WORDS)
    if has_cat and has_dog:
        return "both"
    if has_cat:
        return "cat"
    if has_dog:
        return "dog"
    if any(w in s for w in _PET_WORDS):
        return "pet"
    ps = (persona or "").lower()  
    if any(w in ps for w in _CAT_WORDS):
        return "cat"
    if any(w in ps for w in _DOG_WORDS):
        return "dog"
    if any(w in ps for w in _PET_WORDS):
        return "pet"
    return ""


def _cn_bigrams(s: str) -> set:
    chars = re.findall(r"[一-鿿]", s or "")
    if len(chars) < 2:
        return set(chars)
    return {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}



_TITLE_NOISE_WORDS = {
    
    "black", "white", "grey", "gray", "pink", "blue", "red", "green", "yellow", "purple",
    "orange", "brown", "beige", "navy", "rose", "gold", "silver", "khaki", "teal", "coral",
    
    "size", "small", "medium", "large", "xs", "xl", "xxl", "pack", "pcs", "pc", "set",
    "for", "men", "women", "man", "woman", "kids", "child", "children", "unisex", "adult",
    "adults", "with", "and", "the", "of", "in", "to",
}


def _en_tokens(s: str) -> List[str]:
    return [w for w in re.findall(r"[a-z]+", (s or "").lower()) if len(w) >= 2 and w not in _TITLE_NOISE_WORDS]


def _title_family_key(title: str) -> str:
    """标题规范化 → 变体家族键:剔掉颜色/尺码/数量/人群噪声词后取前 6 个实义词。
    同款不同色(如 Steppli Water Shoes 灰/粉)归并同族;不同产品线自然分开。"""
    return " ".join(_en_tokens(title)[:6])


def _short_title(row: Dict[str, Any]) -> str:
    t = str(row.get("title") or row.get("asin") or "").strip()
    return " ".join(t.split()[:8])



_FUNC_KEYWORDS = {
    "玩具": ("玩具", "toy", "啃咬", "磨牙", "棉签", "逗", "catnip", "木天蓼", "球", "ball"),
    "梳毛除毛": ("梳", "除毛", "粘毛", "开结", "grooming", "comb", "brush", "滚筒", "脱毛", "毛刷"),
    "服饰穿戴": ("服装", "衣", "袜", "背心", "帽", "领结", "头箍", "围巾", "围脖", "outfit", "clothes", "sock", "bandana", "costume"),
    "牵引出行": ("背带", "牵引", "harness", "lead", "leash", "拾便", "便袋", "零食袋", "出行", "carrier", "pouch", "treat"),
    "降温清凉": ("降温", "散热", "清凉", "冰垫", "凉垫", "cooling"),
    "清洁打理": ("清洁", "拖把", "滤水", "水槽", "刷子", "纸巾", "湿巾", "吸尘", "clean"),
    "居住饲喂": ("笼", "窝", "围栏", "爬梯", "喂食", "干草", "饮水", "食盆", "cage", "feeder"),
    "护理健康": ("护理", "防护", "连体衣", "recovery", "牙", "dental", "指甲", "舒缓"),
}


def _func_tags(name: str) -> set:
    s = (name or "").lower()
    return {fn for fn, kws in _FUNC_KEYWORDS.items() if any(k in s for k in kws)}


def _relatedness(a_name: str, b_name: str, persona: str = "") -> Tuple[int, str]:
    """组件关联度(通用,跨全场景):基线 0.50(同一组合本就同场景)
    + 0.45×名称相似度(中文 bigram 重叠系数,抓「保鲜/蛋糕/购物/猫咪」等共享关键词,
      用 overlap coefficient 而非 Jaccard,避免被规格/数量/颜色噪声稀释;并叠加品类功能词)
    − 跨动物冲突惩罚(名称里一猫一狗,明显不搭)。"""
    ga, gb = _cn_bigrams(a_name), _cn_bigrams(b_name)
    if ga and gb:
        ovl = len(ga & gb) / max(1, min(len(ga), len(gb)))   
    else:
        ovl = 0.0
    
    ea, eb = set(_en_tokens(a_name)), set(_en_tokens(b_name))
    eovl = (len(ea & eb) / max(1, min(len(ea), len(eb)))) if (ea and eb) else 0.0
    fa, fb = _func_tags(a_name), _func_tags(b_name)
    func = (len(fa & fb) / len(fa | fb)) if (fa or fb) else 0.0
    sim = max(ovl, eovl, func)
    
    pa, pb = _animal_tag(a_name, persona), _animal_tag(b_name, persona)
    if pa and pb and pa == pb and pa != "both":
        theme_bonus = 0.12
    elif pa and pb and {pa, pb} <= {"cat", "dog", "pet", "both"}:
        theme_bonus = 0.05
    else:
        theme_bonus = 0.0
    ta, tb = _animal_tag(a_name), _animal_tag(b_name)        
    conflict = (ta == "cat" and tb == "dog") or (ta == "dog" and tb == "cat")
    score = 0.50 + 0.40 * sim + theme_bonus - (0.35 if conflict else 0.0)
    score = max(0.0, min(1.0, score))
    pct = int(round(score * 100))
    label = "强关联" if pct >= 70 else ("中关联" if pct >= 55 else "弱关联")
    return pct, label


def query_combos(
    engine: Engine,
    *,
    persona: str = "",
    search: str = "",
    page: int = 1,
    page_size: int = 60,
    sort: str = "seq",
) -> Dict[str, Any]:
    ensure_table(engine)
    conds = ["1=1"]
    params: Dict[str, Any] = {}
    p = (persona or "").strip()
    if p:
        conds.append("persona = :persona")
        params["persona"] = p
    s = (search or "").strip()
    if s:
        conds.append(
            "(title_en LIKE :kw OR combo_name_cn LIKE :kw OR persona LIKE :kw "
            "OR comp_a_sku LIKE :kw OR comp_b_sku LIKE :kw OR comp_a_name LIKE :kw OR comp_b_name LIKE :kw)"
        )
        params["kw"] = f"%{s}%"
    where = "WHERE " + " AND ".join(conds)
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 60)))
    offset = (page - 1) * page_size
    
    order_by = {
        "lift": "lift_score IS NULL, lift_score DESC, seq",
        "cost": "total_cost_gbp IS NULL, total_cost_gbp ASC, seq",
        "price": "suggested_price_gbp IS NULL, suggested_price_gbp DESC, seq",
    }.get((sort or "").strip().lower(), "seq")
    with engine.connect() as conn:
        total = conn.execute(text(f"SELECT COUNT(*) FROM {TABLE} {where}"), params).scalar() or 0
        rows = conn.execute(
            text(f"SELECT {', '.join(_SELECT_COLS)} FROM {TABLE} {where} ORDER BY {order_by} LIMIT :lim OFFSET :off"),
            {**params, "lim": page_size, "off": offset},
        ).mappings().all()
        personas = [
            {"persona": r[0], "count": int(r[1])}
            for r in conn.execute(text(
                f"SELECT persona, COUNT(*) FROM {TABLE} WHERE persona IS NOT NULL GROUP BY persona ORDER BY MIN(seq)"
            )).all()
        ]
        avg = conn.execute(text(
            f"SELECT COUNT(*), AVG(suggested_price_gbp), AVG(total_cost_gbp) FROM {TABLE}"
        )).first()
        hd_imgs = _hd_main_images(
            conn,
            [r["comp_a_sku"] for r in rows] + [r["comp_b_sku"] for r in rows],
        )
    items = []
    for r in rows:
        d = dict(r)
        for k in ("total_cost_gbp", "suggested_price_gbp", "lift_score"):
            d[k] = float(d[k]) if d.get(k) is not None else None
        
        for img_k, sku_k in (("comp_a_image", "comp_a_sku"), ("comp_b_image", "comp_b_sku")):
            hi = hd_imgs.get(str(d.get(sku_k) or "").strip())
            if hi:
                d[img_k] = hi
        
        
        ver = ""
        ua = d.get("updated_at")
        if ua:
            try:
                ver = "?v=" + str(int(ua.timestamp()))
            except Exception:
                ver = ""
        for k in ("comp_a_image", "comp_b_image"):
            val = d.get(k)
            
            
            if val and ver and str(val).startswith("/"):
                d[k] = f"{val}{ver}"
        for k in ("created_at", "updated_at"):
            d[k] = d[k].isoformat() if d.get(k) else None
        d["relatedness"], d["relatednessLabel"] = _relatedness(
            d.get("comp_a_name") or "", d.get("comp_b_name") or "", d.get("persona") or ""
        )
        d["source"] = "local_local"
        items.append(d)
    return {
        "ok": True,
        "items": items,
        "total": int(total),
        "page": page,
        "pageSize": page_size,
        "personas": personas,
        "stats": {
            "total": int(avg[0] or 0),
            "avgPrice": round(float(avg[1]), 2) if avg[1] is not None else None,
            "avgCost": round(float(avg[2]), 2) if avg[2] is not None else None,
        },
    }


def _node_leaf(row: Dict[str, Any]) -> str:
    segs = [x.strip() for x in str(row.get("node_label_path") or "").split(":") if x.strip()]
    return segs[-1] if segs else ""




_THEME_DEFS: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "cat": (("cat", "kitten", "catnip"), "养猫人"),
    "dog": (("dog", "puppy", "leash", "lead rope"), "养狗人"),
    "pet": (("pet",), "养宠家庭"),
    "party": (("party", "birthday", "balloon", "banner", "flag", "decoration", "wedding"), "派对/节庆"),
    "kitchen": (("kitchen", "baking", "cooking", "utensil", "tea towel"), "下厨人"),
    "bathroom": (("bathroom", "shower", "bath ", "toothbrush"), "卫浴收纳"),
    "bedroom": (("bed sheet", "fitted sheet", "duvet", "pillow", "mattress", "blanket"), "卧室睡眠"),
    "sport": (("sport", "gym", "running", "fitness", "yoga", "swim", "cycling"), "运动健身"),
    "beach": (("beach", "water shoes", "aqua", "snorkel", "pool"), "海边度假"),
    "travel": (("travel", "luggage", "suitcase", "packing", "passport"), "出行旅客"),
    "outdoor": (("camping", "hiking", "garden", "outdoor", "picnic"), "户外露营"),
    "craft": (("sewing", "craft", "diy", "knitting", "beads"), "手工爱好者"),
    "beauty": (("hair", "makeup", "beauty", "nail", "cosmetic"), "美妆护理"),
    "baby": (("baby", "toddler", "nursery", "pram"), "婴童家庭"),
    "office": (("office", "desk", "stationery", "notebook"), "办公学习"),
    "car": (("car ", "vehicle", "windscreen", "boot organiser"), "有车一族"),
}


def _theme_tags(row: Dict[str, Any]) -> set:
    """See the collaboration README for environment and data scope."""
    hay = " ".join(str(row.get(k) or "") for k in ("source_keyword", "node_label_path", "bsr_sub_label")).lower()
    return {name for name, (kws, _zh) in _THEME_DEFS.items() if any(k in hay for k in kws)}


def _online_pair_group_keys(row: Dict[str, Any]) -> List[str]:
    """配对分组键 = 类目父级 + 人群主题(不再用同关键词/同小类 —— 那是同类自配的根源)。"""
    keys: List[str] = []
    segs = [x.strip() for x in str(row.get("node_label_path") or "").split(":") if x.strip()]
    if len(segs) >= 2:
        keys.append(f"parent:{segs[-2].lower()}")
    for t in sorted(_theme_tags(row)):
        keys.append(f"theme:{t}")
    return keys




_TYPE_NOUN_SET = {
    "sock", "shoe", "slipper", "boot", "sheet", "flag", "towel", "glove", "hat", "cap",
    "beanie", "blanket", "harness", "leash", "collar", "toy", "brush", "comb", "bag",
    "backpack", "wallet", "purse", "umbrella", "mask", "curtain", "pillowcase", "pillow",
    "duvet", "sponge", "rack", "hook", "shelf", "mat", "rug", "bottle", "mug", "cup",
    "plate", "bowl", "banner", "balloon", "candle", "frame", "mirror", "clock", "lamp",
    "cable", "charger", "case", "cover", "stand", "holder", "organiser", "organizer",
    "basket", "pouch", "net", "rope", "strap", "belt", "scarf", "dress", "shirt",
    "short", "jacket", "coat", "apron", "wig", "clip", "pin", "headband", "necklace",
    "bracelet", "earring", "ring", "watch", "tent", "costume", "outfit",
}


def _type_nouns(title: str) -> set:
    out = set()
    for w in re.findall(r"[a-z]+", (title or "").lower()):
        for base in (w, w[:-1] if w.endswith("s") else w, w[:-2] if w.endswith("es") else w):
            if base in _TYPE_NOUN_SET:
                out.add(base)
                break
    return out


def _same_product_type(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """同类判定(任一命中即同类,不许互配 —— 精选组合全是互补件):
    ① 同来源关键词 / 同 BSR 小类 / 同类目叶子;② 两标题命中同一产品类型名词。"""
    for k in ("source_keyword", "bsr_sub_label"):
        va = str(a.get(k) or "").strip().lower()
        vb = str(b.get(k) or "").strip().lower()
        if va and va == vb:
            return True
    la, lb = _node_leaf(a).lower(), _node_leaf(b).lower()
    if la and la == lb:
        return True
    return bool(_type_nouns(str(a.get("title") or "")) & _type_nouns(str(b.get("title") or "")))


def _float_or_none(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_zero(value: Any) -> int:
    try:
        if value is None or value == "":
            return 0
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _price_text(prefix: str, value: Any, symbol: str = "£") -> Optional[str]:
    num = _float_or_none(value)
    if num is None:
        return None
    return f"{prefix}{symbol}{num:g}"


def _online_component_cost(row: Dict[str, Any]) -> str:
    parts = [
        _price_text("线上", row.get("price"), "£"),
        f"月销{_int_or_zero(row.get('units'))}" if _int_or_zero(row.get("units")) else None,
        _price_text("1688≈", row.get("cost_1688_rmb"), "¥"),
    ]
    return " · ".join(p for p in parts if p)


def _pair_matches_search(a: Dict[str, Any], b: Dict[str, Any], search: str) -> bool:
    s = (search or "").strip().lower()
    if not s:
        return True
    hay = " ".join(str(x or "") for x in (
        a.get("asin"), a.get("title"), a.get("source_keyword"), a.get("node_label_path"),
        b.get("asin"), b.get("title"), b.get("source_keyword"), b.get("node_label_path"),
    )).lower()
    return s in hay


def query_online_online_combos(
    engine: Engine,
    *,
    page: int = 1,
    page_size: int = 60,
    search: str = "",
    candidate_limit: int = 4000,   
    enrich: bool = True,           
) -> Dict[str, Any]:
    """Online x online combos from the AI product pool.

    The pairing is intentionally read-only and table-free: products sharing a source
    keyword, leaf category, or SellerSprite subcategory are paired and ranked by
    shared demand (sqrt monthly units) and average company-fit score.
    """
    page = max(1, int(page or 1))
    
    
    page_size = max(1, min(5000, int(page_size or 60)))
    offset = (page - 1) * page_size
    
    
    limit = max(page_size * 4, min(4000, int(candidate_limit or 4000)))
    with engine.connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(text("""
                SELECT p.id, p.asin, p.title, p.image_url, p.price, p.units, p.revenue,
                       p.cost_1688_rmb, p.node_label_path, p.source_keyword, p.bsr_sub_label,
                       p.profile_fit_score, p.match_reason, p.available_date, p.listing_age_days,
                       p.weight_kg
                FROM ai_product_pool p
                WHERE COALESCE(p.status, 'candidate') <> 'rejected'
                  AND p.asin IS NOT NULL AND p.asin <> ''
                  -- 质量闸(2026-07-09)低销/单变体摊薄的款不参与配对
                  AND (p.units IS NULL OR (p.units >= 50
                       AND p.units / GREATEST(COALESCE(p.variations, 1), 1) >= 30))
                  -- 大件闸(2026-07-09)AI 判 bulky(长条/大件/异形·如浴帘杆)不进组合配对
                  AND COALESCE(p.is_bulky, 0) = 0
                ORDER BY (p.profile_fit_score IS NULL), p.profile_fit_score DESC,
                         (p.units IS NULL), p.units DESC, p.id DESC
                LIMIT :lim
            """), {"lim": limit}).mappings()
        ]

    
    
    
    
    
    fam_counts: Dict[str, int] = {}
    for row in rows:
        row["_fam"] = _title_family_key(str(row.get("title") or "")) or str(row.get("asin") or "")
        fam_counts[row["_fam"]] = fam_counts.get(row["_fam"], 0) + 1
    rows = [r for r in rows if fam_counts[r["_fam"]] <= 5]

    
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        for key in _online_pair_group_keys(row):
            groups.setdefault(key, []).append(row)

    pair_seen: set[tuple[str, str]] = set()
    pairs: List[Dict[str, Any]] = []
    for key, group_rows in groups.items():
        if len(group_rows) < 2:
            continue
        ordered = sorted(
            group_rows,
            key=lambda r: (_float_or_none(r.get("profile_fit_score")) or 0, _int_or_zero(r.get("units")), str(r.get("asin") or "")),
            reverse=True,
        )[:24]  
        label_raw = key.split(":", 1)[1] if ":" in key else key
        
        label = _THEME_DEFS[label_raw][1] if key.startswith("theme:") and label_raw in _THEME_DEFS else label_raw
        for i, a in enumerate(ordered):
            for b in ordered[i + 1:]:
                asin_a = str(a.get("asin") or "").strip()
                asin_b = str(b.get("asin") or "").strip()
                if not asin_a or not asin_b or asin_a == asin_b:
                    continue
                if a.get("_fam") == b.get("_fam"):
                    continue  
                if _same_product_type(a, b):
                    continue  
                
                
                wa = _float_or_none(a.get("weight_kg")) or 0.0
                wb = _float_or_none(b.get("weight_kg")) or 0.0
                if wa + wb > COMBO_MAX_TOTAL_WEIGHT_KG:
                    continue
                
                
                pair_key = tuple(sorted((asin_a, asin_b)))
                if pair_key in pair_seen or not _pair_matches_search(a, b, search):
                    continue
                pair_seen.add(pair_key)
                fit_a = _float_or_none(a.get("profile_fit_score")) or 0.0
                fit_b = _float_or_none(b.get("profile_fit_score")) or 0.0
                avg_fit = (fit_a + fit_b) / 2.0
                heat = (_int_or_zero(a.get("units")) * _int_or_zero(b.get("units"))) ** 0.5
                lift = round(heat * max(avg_fit, 20.0) / 100.0, 1)
                related, related_label = _relatedness(
                    str(a.get("title") or ""), str(b.get("title") or ""), label
                )
                pairs.append({
                    "id": None,
                    "seq": 0,
                    "_famA": a.get("_fam"),
                    "_famB": b.get("_fam"),
                    "persona": label or "线上候选",
                    
                    "combo_name_cn": f"{label} 2件装" if label else "线上热卖 2件装",
                    "title_en": f"{_short_title(a)} + {_short_title(b)} Bundle Set – 2-Piece Kit",
                    "selling_point_en": (
                        f"Two popular {label or 'related'} picks paired together — buy as a set and save. "
                        f"(月销 {_int_or_zero(a.get('units'))} + {_int_or_zero(b.get('units'))})"
                    ),
                    "comp_a_sku": asin_a,
                    "comp_a_name": a.get("title"),
                    "comp_a_cost": _online_component_cost(a),
                    "comp_a_image": a.get("image_url"),
                    "comp_a_available_date": a.get("available_date"),
                    "comp_a_listing_age_days": a.get("listing_age_days"),
                    "comp_b_sku": asin_b,
                    "comp_b_name": b.get("title"),
                    "comp_b_cost": _online_component_cost(b),
                    "comp_b_image": b.get("image_url"),
                    "comp_b_available_date": b.get("available_date"),
                    "comp_b_listing_age_days": b.get("listing_age_days"),
                    "total_cost_gbp": None,
                    "suggested_price_gbp": None,
                    "lift_score": lift,
                    "fit": round(avg_fit, 1),
                    "onlineUnits": _int_or_zero(a.get("units")) + _int_or_zero(b.get("units")),
                    "onlineUnitsA": _int_or_zero(a.get("units")),
                    "onlineUnitsB": _int_or_zero(b.get("units")),
                    "compAAsin": asin_a,
                    "compBAsin": asin_b,
                    "amazonAsin": asin_a,
                    "relatedness": related,
                    "relatednessLabel": related_label,
                    "source": "online_online",
                })
    pairs.sort(key=lambda item: (item.get("lift_score") or 0, item.get("fit") or 0), reverse=True)
    
    
    
    
    _FAMILY_CAP = 3   
    _fam_pair_seen: set = set()
    _appear: Dict[str, int] = {}
    _kept: List[Dict[str, Any]] = []
    for item in pairs:
        fa = str(item.pop("_famA", "") or item.get("comp_a_sku") or "")
        fb = str(item.pop("_famB", "") or item.get("comp_b_sku") or "")
        fp = tuple(sorted((fa, fb)))
        if fp in _fam_pair_seen:
            continue
        if _appear.get(fa, 0) >= _FAMILY_CAP or _appear.get(fb, 0) >= _FAMILY_CAP:
            continue
        _fam_pair_seen.add(fp)
        _appear[fa] = _appear.get(fa, 0) + 1
        _appear[fb] = _appear.get(fb, 0) + 1
        _kept.append(item)
    pairs = _kept
    for idx, item in enumerate(pairs, start=1):
        item["seq"] = idx
    page_items = pairs[offset:offset + page_size]
    
    
    
    if enrich:
        try:
            from listing.services.combo_ai_persona import enrich_pairs_with_personas
            _ai = enrich_pairs_with_personas(engine, page_items, source="online_online")
            if _ai.get("scheduled"):
                print(f"[combo] online_online AI画像 后台排产{_ai['scheduled']} 缓存命中{_ai['cached']}")
        except Exception as _e:  # noqa: BLE001
            print(f"[combo] AI画像跳过: {_e}")
    return {
        "ok": True,
        "items": page_items,
        "total": len(pairs),
        "page": page,
        "pageSize": page_size,
        "personas": [],
        "stats": {"total": len(pairs), "avgPrice": None, "avgCost": None},
    }


def query_online_local_combos(
    engine: Engine,
    *,
    page: int = 1,
    page_size: int = 60,
    search: str = "",
    candidate_limit: int = 4000,   
    enrich: bool = True,           
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    page = max(1, int(page or 1))
    
    page_size = max(1, min(5000, int(page_size or 60)))
    offset = (page - 1) * page_size
    
    
    limit = max(page_size * 4, min(4000, int(candidate_limit or 4000)))
    with engine.connect() as conn:
        pool = [
            dict(r)
            for r in conn.execute(text("""
                SELECT p.asin, p.title, p.image_url, p.price, p.units, p.revenue, p.cost_1688_rmb,
                       p.node_label_path, p.profile_fit_score, p.match_reason, p.matched_internal_skus,
                       p.source_keyword, p.bsr_sub_label, p.available_date, p.listing_age_days,
                       p.weight_kg
                FROM ai_product_pool p
                WHERE COALESCE(p.status, 'candidate') <> 'rejected'
                  AND p.asin IS NOT NULL AND p.asin <> ''
                  -- 质量闸 + 大件闸(2026-07-09)与线上x线上同口径
                  AND (p.units IS NULL OR (p.units >= 50
                       AND p.units / GREATEST(COALESCE(p.variations, 1), 1) >= 30))
                  AND COALESCE(p.is_bulky, 0) = 0
                ORDER BY (p.profile_fit_score IS NULL), p.profile_fit_score DESC,
                         (p.units IS NULL), p.units DESC, p.asin
                LIMIT :lim
            """), {"lim": limit}).mappings()
        ]

    
    fam_counts: Dict[str, int] = {}
    for r in pool:
        r["_fam"] = _title_family_key(str(r.get("title") or "")) or str(r.get("asin") or "")
        fam_counts[r["_fam"]] = fam_counts.get(r["_fam"], 0) + 1
    pool = [r for r in pool if fam_counts[r["_fam"]] <= 5]

    
    twins: Dict[str, Dict[str, Any]] = {}
    for r in pool:
        if (_float_or_none(r.get("profile_fit_score")) or 0) <= 0:
            continue
        try:
            arr = json.loads(r.get("matched_internal_skus") or "[]")
        except Exception:
            arr = []
        lsku = str(arr[0]).strip() if arr else ""
        if lsku and lsku not in twins:
            twins[lsku] = r

    
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in pool:
        for key in _online_pair_group_keys(r):
            groups.setdefault(key, []).append(r)
    top_of: Dict[str, List[Dict[str, Any]]] = {
        key: sorted(
            grp,
            key=lambda r: (_float_or_none(r.get("profile_fit_score")) or 0,
                           _int_or_zero(r.get("units")), str(r.get("asin") or "")),
            reverse=True,
        )[:16]
        for key, grp in groups.items()
    }

    s = (search or "").strip().lower()
    pair_seen: set = set()
    pairs: List[Dict[str, Any]] = []
    for lsku, a in twins.items():
        asin_a = str(a.get("asin") or "").strip()
        for key in _online_pair_group_keys(a):
            label_raw = key.split(":", 1)[1] if ":" in key else key
            label = _THEME_DEFS[label_raw][1] if key.startswith("theme:") and label_raw in _THEME_DEFS else label_raw
            for b in top_of.get(key, []):
                asin_b = str(b.get("asin") or "").strip()
                if not asin_b or asin_b == asin_a:
                    continue
                if b.get("_fam") == a.get("_fam"):
                    continue  
                if _same_product_type(a, b):
                    continue  
                
                
                wa = _float_or_none(a.get("weight_kg")) or 0.0
                wb = _float_or_none(b.get("weight_kg")) or 0.0
                if wa + wb > COMBO_MAX_TOTAL_WEIGHT_KG:
                    continue
                
                
                
                pkey = (lsku, asin_b)
                if pkey in pair_seen:
                    continue
                if s:
                    hay = " ".join(str(x or "") for x in (
                        lsku, asin_a, a.get("title"), a.get("source_keyword"), a.get("node_label_path"),
                        asin_b, b.get("title"), b.get("source_keyword"), b.get("node_label_path"),
                    )).lower()
                    if s not in hay:
                        continue
                pair_seen.add(pkey)
                fit_a = _float_or_none(a.get("profile_fit_score")) or 0.0
                fit_b = _float_or_none(b.get("profile_fit_score")) or 0.0
                avg_fit = (fit_a + fit_b) / 2.0
                
                heat = (_int_or_zero(a.get("units")) * _int_or_zero(b.get("units"))) ** 0.5
                pairs.append({
                    "_lsku": lsku, "_twin": a, "_partner": b, "_label": label,
                    "lift": round(heat * max(avg_fit, 20.0) / 100.0, 1),
                    "fit": round(avg_fit, 1),
                })

    pairs.sort(key=lambda p: (p["lift"], p["fit"]), reverse=True)
    
    
    fam_local_seen: set = set()
    appear_local: Dict[str, int] = {}
    appear_fam: Dict[str, int] = {}
    kept: List[Dict[str, Any]] = []
    for p in pairs:
        fb = str(p["_partner"].get("_fam") or "")
        fkey = (p["_lsku"], fb)
        if fkey in fam_local_seen:
            continue
        if appear_local.get(p["_lsku"], 0) >= 2 or appear_fam.get(fb, 0) >= 2:
            continue
        fam_local_seen.add(fkey)
        appear_local[p["_lsku"]] = appear_local.get(p["_lsku"], 0) + 1
        appear_fam[fb] = appear_fam.get(fb, 0) + 1
        kept.append(p)
    total = len(kept)
    page_pairs = kept[offset:offset + page_size]

    
    local_skus: List[str] = []
    for p in page_pairs:
        if p["_lsku"] not in local_skus:
            local_skus.append(p["_lsku"])
    local_info: Dict[str, Dict[str, Any]] = {}
    hd_imgs: Dict[str, str] = {}
    if local_skus:
        with engine.connect() as conn:
            q = text(
                "SELECT sku, product_name, main_image_url FROM listing_product_master WHERE sku IN :s"
            ).bindparams(bindparam("s", expanding=True))
            for lr in conn.execute(q, {"s": local_skus}).mappings():
                local_info[str(lr["sku"])] = dict(lr)
            q2 = text(
                "SELECT sku, cg_price FROM productList WHERE sku IN :s AND cg_price IS NOT NULL"
            ).bindparams(bindparam("s", expanding=True))
            for lr in conn.execute(q2, {"s": local_skus}).mappings():
                info = local_info.setdefault(str(lr["sku"]), {})
                info.setdefault("cg_price", float(lr["cg_price"]))
            
            hd_imgs = _hd_main_images(conn, local_skus)

    items: List[Dict[str, Any]] = []
    for i, p in enumerate(page_pairs):
        a, b, lsku, label = p["_twin"], p["_partner"], p["_lsku"], p["_label"]
        info = local_info.get(lsku, {})
        cg = info.get("cg_price")
        items.append({
            "id": None,
            "seq": offset + i + 1,
            "persona": label or "本地×线上",
            
            "combo_name_cn": f"{label} 2件装" if label else "本地×线上 2件装",
            "title_en": f"{_short_title(a)} + {_short_title(b)} Bundle Set – 2-Piece Kit",
            "selling_point_en": (
                f"In-stock local pick paired with a hot online {label or 'related'} match — buy as a set and save. "
                f"(线上月销 {_int_or_zero(a.get('units'))} + {_int_or_zero(b.get('units'))})"
            ),
            "comp_a_sku": lsku,
            "comp_a_name": info.get("product_name"),
            "comp_a_cost": f"采购¥{cg:g}" if cg is not None else None,
            "comp_a_image": hd_imgs.get(lsku) or info.get("main_image_url"),
            "comp_b_sku": str(b.get("asin") or ""),
            "comp_b_name": b.get("title"),
            "comp_b_cost": _online_component_cost(b),
            "comp_b_image": b.get("image_url"),
            "comp_b_available_date": b.get("available_date"),
            "comp_b_listing_age_days": b.get("listing_age_days"),
            "total_cost_gbp": None,
            "suggested_price_gbp": None,
            "lift_score": p["lift"],
            "fit": p["fit"],
            "onlineUnits": _int_or_zero(a.get("units")) + _int_or_zero(b.get("units")),
            "onlineUnitsA": _int_or_zero(a.get("units")),
            "onlineUnitsB": _int_or_zero(b.get("units")),
            "amazonAsin": str(b.get("asin") or ""),
            "compBAsin": str(b.get("asin") or ""),
            "source": "online_local",
        })
    
    
    if enrich:
        try:
            from listing.services.combo_ai_persona import enrich_pairs_with_personas
            _ai = enrich_pairs_with_personas(engine, items, source="online_local")
            if _ai.get("scheduled"):
                print(f"[combo] online_local AI画像 后台排产{_ai['scheduled']} 缓存命中{_ai['cached']}")
        except Exception as _e:  # noqa: BLE001
            print(f"[combo] AI画像跳过: {_e}")
    return {
        "ok": True, "items": items, "total": int(total),
        "page": page, "pageSize": page_size, "personas": [],
        "stats": {"total": int(total), "avgPrice": None, "avgCost": None},
    }


def upload_images_to_bed(engine: Engine, *, limit: int = 0) -> Dict[str, Any]:
    """把本地 combo-img 图片传到 Superbed/imgdd 国际图床,DB 改存公网 URL(让外网可访问)。

    幂等:已是图床(http)URL 的跳过;本地文件保留作源/兜底。`_upload_to_superbed`
    自带全局节流,逐张稳传。limit>0 时最多传 N 张(分批/试跑)。
    返回 {uploaded, skipped, failed}。
    """
    ensure_table(engine)
    from listing.services.artwork_upload import _upload_to_superbed, _is_image_bed_url

    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT id, seq, comp_a_image, comp_b_image FROM {TABLE} ORDER BY seq")
        ).mappings().all()
    uploaded = skipped = failed = 0
    for r in rows:
        for col in ("comp_a_image", "comp_b_image"):
            cur = str(r.get(col) or "")
            if not cur:
                continue
            base = cur.split("?")[0]
            if base.startswith("http") or _is_image_bed_url(base):
                skipped += 1
                continue
            if not base.startswith(_IMG_URL_PREFIX):
                skipped += 1
                continue
            fname = base.rsplit("/", 1)[-1]
            path = os.path.join(_PUBLIC_DIR, fname)
            if not os.path.exists(path):
                failed += 1
                continue
            with open(path, "rb") as f:
                buf = f.read()
            url = _upload_to_superbed(fname, buf, "image/png")
            if url and _is_image_bed_url(url):
                
                with engine.begin() as conn:
                    conn.execute(
                        text(f"UPDATE {TABLE} SET {col} = :url WHERE id = :id"),
                        {"url": url, "id": r["id"]},
                    )
                uploaded += 1
            else:
                failed += 1
            if limit and uploaded >= limit:
                return {"uploaded": uploaded, "skipped": skipped, "failed": failed, "note": f"hit limit {limit}"}
    return {"uploaded": uploaded, "skipped": skipped, "failed": failed}


def _main(argv: List[str]) -> int:
    if get_db_engine is None:
        print("ERROR: 必须在 backend cwd 下运行")
        return 2
    engine = get_db_engine()
    if argv and argv[0] == "import":
        path = argv[1] if len(argv) > 1 else r"C:\Users\Administrator\Desktop\PH产品组合清单_全场景2件装_英文标题售价_带图.xlsx"
        import json
        print(json.dumps(import_from_xlsx(engine, path), ensure_ascii=False))
        return 0
    if argv and argv[0] == "ensure":
        ensure_table(engine)
        print(f"OK: {TABLE} ensured")
        return 0
    if argv and argv[0] == "upload-bed":
        import json
        limit = int(argv[1]) if len(argv) > 1 else 0
        print(json.dumps(upload_images_to_bed(engine, limit=limit), ensure_ascii=False))
        return 0
    print("用法: import [xlsx路径] | ensure | upload-bed [limit]")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
