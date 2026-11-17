"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLE = "listing_trademark_blocklist"



SEED: List[str] = [
    
    "Titleist", "Callaway", "TaylorMade", "FootJoy", "Srixon", "Mizuno", "Yonex", "Babolat",
    "Wilson", "Speedminton",  
    "Nike", "Adidas", "Reebok", "Asics", "Under Armour", "New Balance", "Slazenger",
    
    "Stranger Things", "Disney", "Pixar", "Marvel", "Avengers", "Star Wars", "Harry Potter",
    "Hogwarts", "Pokemon", "Pokémon", "Nintendo", "Super Mario", "Minecraft", "PlayStation",
    "Xbox", "Fortnite", "Roblox", "Squid Game", "Netflix", "Peppa Pig", "Bluey", "Paw Patrol",
    "Spider-Man", "Spiderman", "Batman", "Superman", "Hello Kitty", "Sanrio", "Barbie", "Lego",
    "Funko", "Dragon Ball", "Studio Ghibli", "Winnie the Pooh", "Mickey Mouse", "Minions",
    "My Little Pony", "Gundam", "Teletubbies", "Naruto", "Sonic the Hedgehog", "Grinch",
    
    "iPhone", "iPad", "AirPods", "MacBook", "Samsung", "Sony", "Bose", "GoPro", "Dyson",
    "DeWalt", "Makita", "Nespresso", "KitchenAid",
    
    "Gucci", "Louis Vuitton", "Chanel", "Prada", "Hermès", "Hermes", "Rolex", "Cartier",
    "Burberry", "Versace", "Balenciaga", "Yeezy", "Swarovski", "Ray-Ban",
    "Oakley", "The North Face", "Patagonia", "Carhartt", "Levi's", "Crocs", "UGG",
    "Havaianas",  
                  
                  
                  
    
    "Coca-Cola", "Pepsi", "Starbucks", "Nutella", "Oreo", "Kleenex", "Tupperware",
    "Hydro Flask", "Le Creuset", "Stanley Cup",
    
    
    "Lycra",            
    "Ziploc", "ziplock", "zip lock",   
    "Esky",             
    "Dopp",             
    "Diamond Dotz", "dotz",            
    "Kindle",           
    "Velcro",           
    
    
    "Mylar",            
    "CrossFit",         
    "Coachella",        
    "Shark Week",       
    "World Book Day",   
    "Hoover",           
                        
    "Oyster",           
                        
    
    
    
    "Twilly",           
    "Interrail",        
    "AGA",              
                        
                        
    
    
    
    
    "OXO",              
    
    
    
    "3M",               
    "Marshall",         
    "Harley-Davidson", "Harley Davidson",   
    "Pirelli",          
]


_TEXT_FIELDS = {
    "item_name": "标题",
    "bullet_point": "五点描述",
    "product_description": "商品描述",
    "generic_keyword": "Search Terms",
}

_re_cache: Dict[str, "re.Pattern[str]"] = {}


def _phrase_regex(phrase: str) -> "re.Pattern[str]":
    key = str(phrase or "").strip().lower()
    cached = _re_cache.get(key)
    if cached is not None:
        return cached
    tokens = [re.escape(t) for t in re.split(r"[\s\-]+", key) if t]
    body = r"[\s\-]+".join(tokens)
    
    rx = re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)
    _re_cache[key] = rx
    return rx










_AMBIGUOUS: Dict[str, "re.Pattern[str]"] = {
    
    "stitch": re.compile(r"lilo|ohana|experiment\s*626|disney|angel\s*&\s*stitch", re.I),
    
    
    
    
    
    
    "3m": re.compile(r"3m\s*(?:vhb|command|scotch|dual\s*lock|micropore|tegaderm|di-noc)|"
                     r"3m\s*(?:adhesive|double[\s-]?sided|mounting|masking)\s*"
                     r"(?:tape|strip|hook|film)|"
                     r"(?:adhesive|glue|mounting|masking)\s*(?:tape|strip)?\s*(?:by\s*)?3m|"
                     r"3m\s*(?:brand|company|corporation)", re.I),
    
    
    
    
    "oyster": re.compile(r"oyster\s*card|travel|transport|tfl|london|commut|contactless|"
                         r"bus\s*pass|tube|underground|debit|credit", re.I),
}


def find_hits(textval: str, words: List[str], own_brand: Optional[str] = None) -> List[str]:
    if not textval:
        return []
    own = (own_brand or "").strip().lower()
    body = str(textval)
    out = []
    for w in words:
        key = w.strip().lower()
        if own and key == own:
            continue
        if not _phrase_regex(w).search(body):
            continue
        ctx = _AMBIGUOUS.get(key)
        if ctx is not None and not ctx.search(body):
            continue          
        out.append(w)
    return out












SAFE_ALTERNATIVES: Dict[str, str] = {
    
    "twilly": "skinny scarf",            
    "lycra": "elastane",                 
    "ziploc": "resealable",
    "ziplock": "resealable",
    "zip lock": "resealable",
    "esky": "cool box",                  
    "dopp": "toiletry bag",
    "diamond dotz": "diamond painting",
    "dotz": "diamond painting",
    "kindle": "e reader",
    "velcro": "hook and loop",           
    "mylar": "foil",                     
    "crossfit": "cross training",
    "coachella": "festival",
    "shark week": "shark themed",
    "world book day": "storybook",
    "hoover": "vacuum cleaner",
    "oyster": "travel card",             
    "interrail": "rail pass",
    "aga": "range cooker",
    "oxo": "kitchen utensil",
    
    "crocs": "clog",
    "ugg": "sheepskin boot",
    "havaianas": "flip flop",
    "hydro flask": "insulated bottle",
    "le creuset": "cast iron",
    "tupperware": "food container",
    "kleenex": "tissue",
    "nespresso": "coffee capsule",
    "ray-ban": "sunglasses",
    "swarovski": "crystal",
    "yeti": "insulated cooler",
    "dyson": "cordless vacuum",
    "airpods": "wireless earbuds",
    "iphone": "smartphone",
    "ipad": "tablet",
    "macbook": "laptop",
    "gopro": "action camera",
    "nintendo": "game console",
    "playstation": "game console",
    "xbox": "game console",
}


def safe_alternative(word: str) -> str:
    """这个商标词有没有安全通用替代?没有返回空串(= 该删)。"""
    return SAFE_ALTERNATIVES.get(str(word or "").strip().lower(), "")


def substitute(textval: str, words: List[str], *, own_brand: Optional[str] = None,
               for_prose: bool = False) -> Tuple[str, List[Dict[str, str]]]:
    """把文本里命中的第三方商标换成安全通用词;没有替代词的删掉。

    返回 (新文本, [{"word": 原词, "replacement": 替代词或 ""}]);replacement 为空 = 被删。

    for_prose=True:标题 / 五点 / 描述这类**给人读的句子** —— 一律删不换。
      往句子里塞替代词会写出病句,而且那等于替运营改文案(铁律:禁止静默改写运营输入)。
      正文命中的正确处理是报错让人改,这里只做兜底删除。

    ★ 走 find_hits 而不是自己再写一遍匹配 —— 那里带着 _AMBIGUOUS 上下文豁免,
      绕过去就会把「oyster mushroom 平菇」「cross stitch 十字绣」当商标删掉。
    """
    if not textval:
        return textval, []
    out = str(textval)
    changes: List[Dict[str, str]] = []
    for w in find_hits(out, words, own_brand=own_brand):
        rep = "" if for_prose else safe_alternative(w)
        out = _phrase_regex(w).sub(f" {rep} " if rep else " ", out)
        changes.append({"word": w, "replacement": rep})
    if changes:
        out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out, changes


def ensure_table(engine: Engine) -> None:
    """See the collaboration README for environment and data scope."""
    with engine.begin() as conn:
        conn.execute(text(
            f"""CREATE TABLE IF NOT EXISTS {TABLE} (
              id INT AUTO_INCREMENT PRIMARY KEY,
              word VARCHAR(191) NOT NULL,
              note VARCHAR(255) NULL,
              added_by VARCHAR(100) NULL,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_word (word)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        ))


def list_words(engine: Engine) -> List[str]:
    """See the collaboration README for environment and data scope."""
    try:
        with engine.connect() as conn:
            return [r[0] for r in conn.execute(text(f"SELECT word FROM {TABLE} ORDER BY word")).fetchall()]
    except Exception:
        return []


def add_word(engine: Engine, word: str, *, note: Optional[str] = None,
             added_by: Optional[str] = None) -> Dict[str, Any]:
    word = (word or "").strip()
    if not word:
        return {"ok": False, "error": "empty"}
    
    with engine.begin() as conn:
        conn.execute(text(
            f"INSERT IGNORE INTO {TABLE} (word, note, added_by) VALUES (:w, :n, :b)"),
            {"w": word, "n": (note or None), "b": (added_by or None)})
    return {"ok": True, "word": word}


def remove_word(engine: Engine, word: str) -> Dict[str, Any]:
    """撤掉误报的词(比如某个兼通用义的词被加进来后误伤)。"""
    word = (word or "").strip()
    if not word:
        return {"ok": False, "error": "empty"}
    
    with engine.begin() as conn:
        n = conn.execute(text(f"DELETE FROM {TABLE} WHERE word = :w"), {"w": word}).rowcount
    return {"ok": True, "word": word, "removed": int(n or 0)}


def all_words(engine: Engine) -> List[str]:
    """静态种子 + 表里动态补充,去重(大小写不敏感)。前端 GET / 服务端咽喉守卫都用它。"""
    try:
        dynamic = list_words(engine)
    except Exception:
        dynamic = []
    seen, out = set(), []
    for w in [*SEED, *dynamic]:
        k = str(w or "").strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(str(w).strip())
    return out












_TM_REJECT_CODE = "5561"
_BRACKET = re.compile(r"\[([^\]]{1,60})\]")
_SPLIT_TERMS = re.compile(r"[,;/]|\band\b", re.I)


def harvest_rejected_trademarks(engine: Engine, *, apply: bool = False,
                                events_table: str = "amazon_listing_submission_events",
                                limit: int = 2000) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    import json as _json
    known = {w.strip().lower() for w in all_words(engine)}
    acc: Dict[str, set] = {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                f"SELECT sku, issues_json FROM {events_table} "
                f"WHERE issues_json LIKE :p ORDER BY created_at DESC LIMIT :n"),
                {"p": f"%{_TM_REJECT_CODE}%", "n": int(limit)}).fetchall()
    except Exception:
        return []
    for sku, issues in rows:
        try:
            items = _json.loads(issues or "[]")
        except Exception:
            continue
        for it in (items if isinstance(items, list) else []):
            if not isinstance(it, dict) or str(it.get("code") or "") != _TM_REJECT_CODE:
                continue
            for group in _BRACKET.findall(str(it.get("message") or "")):
                for tkn in _SPLIT_TERMS.split(group):
                    tkn = tkn.strip(" '\"")
                    
                    if len(tkn) < 2 or tkn.isdigit():
                        continue
                    acc.setdefault(tkn, set()).add(sku)

    out = [{"word": w, "skus": sorted(s), "hits": len(s), "known": w.lower() in known}
           for w, s in acc.items()]
    out.sort(key=lambda x: (-x["hits"], x["word"].lower()))
    if apply:
        for r in out:
            if not r["known"]:
                add_word(engine, r["word"],
                         note=f"Amazon {_TM_REJECT_CODE} 判定;命中 {r['hits']} 个 SKU",
                         added_by="auto:harvest_rejected_trademarks")
                r["known"] = True
                r["added"] = True
    return out


def _texts_from_attrs(attrs: Dict[str, Any]) -> List[Tuple[str, str]]:
    """从 SP-API attributes 里抽标题/五点/描述/Search Terms 文本。"""
    out: List[Tuple[str, str]] = []
    for key, label in _TEXT_FIELDS.items():
        v = attrs.get(key)
        if not v:
            continue
        items = v if isinstance(v, list) else [v]
        for it in items:
            if isinstance(it, dict):
                t = it.get("value")
            else:
                t = it
            if isinstance(t, str) and t.strip():
                out.append((label, t))
    return out


def _own_brand_from_attrs(attrs: Dict[str, Any]) -> Optional[str]:
    b = attrs.get("brand")
    if isinstance(b, list) and b:
        b0 = b[0]
        return b0.get("value") if isinstance(b0, dict) else (b0 if isinstance(b0, str) else None)
    if isinstance(b, str):
        return b
    return None


def scan_attributes(engine: Engine, attrs: Dict[str, Any]) -> List[Tuple[str, str]]:
    """扫提交 payload 的文本字段,返回 [(字段标签, 命中的第三方商标)];自有品牌不算。
    去重(同一商标在同一字段只报一次)。"""
    words = all_words(engine)
    own = _own_brand_from_attrs(attrs)
    hits: List[Tuple[str, str]] = []
    seen = set()
    for label, textval in _texts_from_attrs(attrs):
        for tm in find_hits(textval, words, own_brand=own):
            k = (label, tm.lower())
            if k not in seen:
                seen.add(k)
                hits.append((label, tm))
    return hits


def _value_texts(v: Any) -> List[str]:
    out = []
    for it in (v if isinstance(v, list) else [v]):
        t = it.get("value") if isinstance(it, dict) else it
        if isinstance(t, str) and t.strip():
            out.append(t)
    return out



_MASTER_TABLE = "listing_product_master"
_COPY_TABLE = "listing_copy_versions"






_EFFECTIVE_COPY_FIELDS = {
    "title": "标题",
    "item_highlights": "商品亮点",
    "bullets": "五点",
    "description": "描述",
    "keywords": "Search Terms",
}


def scan_product_copy(engine: Engine, skus: List[str]) -> Dict[str, List[Dict[str, str]]]:
    """扫一批 SKU 的**有效文案**(会真正展示/提交到 Amazon 的那份,同产品详情口径),
    返回 {sku: [{field, word}, ...]} —— 只含真命中第三方商标的 SKU。给运营看板红标用。

    只扫 COALESCE(cvm→master.final→cv) 的有效文案,不扫 fs_data 原始镜像等草稿源,
    避免「镜像里有竞品牌但根本不提交」的误报。真正提交前的硬拦在 scan_attributes(带自有品牌豁免)。
    """
    from sqlalchemy import bindparam
    skus = [s for s in (skus or []) if s]
    if not skus:
        return {}
    words = all_words(engine)
    acc: Dict[str, set] = {}

    stmt = text(
        f"""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ m.sku AS sku,
               COALESCE(cvm.title, m.final_title, cv.title) AS title,
               COALESCE(cvm.item_highlights, m.final_item_highlights, cv.item_highlights) AS item_highlights,
               COALESCE(cvm.bullets, m.final_bullets, cv.bullets) AS bullets,
               COALESCE(m.final_description, cv.description) AS description,
               COALESCE(m.search_terms, cv.keywords) AS keywords
        FROM {_MASTER_TABLE} m
        LEFT JOIN {_COPY_TABLE} cv
          ON cv.sku = m.sku COLLATE utf8mb4_0900_ai_ci AND cv.is_current = 1 AND cv.source_type <> 'manual'
        LEFT JOIN {_COPY_TABLE} cvm
          ON cvm.sku = m.sku COLLATE utf8mb4_0900_ai_ci AND cvm.is_current = 1 AND cvm.source_type = 'manual'
        WHERE m.sku IN :skus
        """
    ).bindparams(bindparam("skus", expanding=True))

    with engine.connect() as conn:
        for r in conn.execute(stmt, {"skus": skus}).mappings():
            sku = r.get("sku")
            if not sku:
                continue
            for col, label in _EFFECTIVE_COPY_FIELDS.items():
                val = r.get(col)
                if not isinstance(val, str) or not val.strip():
                    continue
                for tm in find_hits(val, words):
                    acc.setdefault(sku, set()).add((label, tm))

    out: Dict[str, List[Dict[str, str]]] = {}
    for sku, hitset in acc.items():
        
        by_tm: Dict[str, set] = {}
        for label, tm in hitset:
            by_tm.setdefault(tm, set()).add(label)
        out[sku] = [{"word": tm, "field": "/".join(sorted(labels))}
                    for tm, labels in sorted(by_tm.items())]
    return out


def scan_patches(engine: Engine, patches: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """扫 JSON Patch(在线编辑 listing 用)里针对文本字段的 value,同 scan_attributes 口径。"""
    words = all_words(engine)
    own = None
    for p in (patches or []):
        if isinstance(p, dict) and "brand" in str(p.get("path") or ""):
            for t in _value_texts(p.get("value")):
                own = t
                break
    hits: List[Tuple[str, str]] = []
    seen = set()
    for p in (patches or []):
        if not isinstance(p, dict):
            continue
        path = str(p.get("path") or "")
        label = next((lab for key, lab in _TEXT_FIELDS.items() if key in path), None)
        if not label:
            continue
        for textval in _value_texts(p.get("value")):
            for tm in find_hits(textval, words, own_brand=own):
                k = (label, tm.lower())
                if k not in seen:
                    seen.add(k)
                    hits.append((label, tm))
    return hits
