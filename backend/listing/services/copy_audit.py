
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


TITLE_HARD_MAX = 200
BULLET_HARD_MAX = 700
BULLET_MAX_ITEMS = 10
ST_HARD_MAX_BYTES = 250          


TITLE_MAX = 75                   
HIGHLIGHTS_MAX = 125
BULLET_MAX = 255                 
BULLET_MIN = 10
BULLET_MIN_ITEMS = 3             
DESCRIPTION_MAX = 2000
TITLE_MAX_WORD_REPEAT = 2


TITLE_BANNED_CHARS = set('!$?_{}^¬¦~#<>|*;•·●▪★☆©®™')









REGULATED_CLAIMS: List[str] = [
    "waterproof", "water-proof", "fireproof", "flameproof", "fire-resistant", "fire resistant",
    "bulletproof", "shatterproof", "unbreakable", "indestructible",
    "antibacterial", "anti-bacterial", "antimicrobial", "anti-microbial", "sterilize", "sterilizing",
    "kills germs", "kills bacteria", "kills viruses", "antiviral", "disinfect", "disinfecting",
    "medical grade", "medical-grade", "fda approved", "fda-approved", "ce certified",
    "ul certified", "clinically proven", "doctor recommended", "dermatologist tested",
    "hypoallergenic", "non-toxic", "nontoxic", "food grade", "food-grade", "bpa free", "bpa-free",
    "mosquito proof", "mosquito-proof", "anti-mosquito", "mosquito repellent", "insect repellent",
    "bug proof", "bug-proof", "pest control", "cures", "heals", "prevents disease",
    "chemical-free", "chemical free", "eco-friendly", "eco friendly", "biodegradable",
    "recyclable", "organic", "100% natural", "sustainable",
]












ABSOLUTE_CLAIMS: List[str] = [
    
    
    
    "best seller", "bestseller", "amazon's choice", "amazons choice",
    "100% satisfaction", "money back guarantee",
    
    "best in class", "best-in-class", "world's best", "world's leading", "number one",
    "no.1", "no. 1", "#1", "top rated", "top-rated", "highest quality", "the finest",
    "unbeatable", "unrivalled", "unrivaled", "unmatched", "superior to", "outperforms",
    "better than any", "the best on the market",
    
    "guaranteed", "guarantee", "money back", "money-back", "risk free", "risk-free",
    "lifetime warranty", "lifetime guarantee", "lasts forever", "lasts a lifetime",
    
    "completely eliminates", "totally eliminates", "never slips", "never slides",
    "will not slip", "will not slide", "won't slip", "won't slide", "will not move",
    "won't move", "will never", "will not fall", "won't fall", "will not budge",
    "stays put all day", "works on any", "works on all", "fits all", "fits any",
    "suitable for all", "instantly removes", "instantly eliminates", "zero effort",
    "maintenance free", "maintenance-free", "100% effective", "100% guaranteed",
]

PROMO_CLAIMS: List[str] = [
    
    "free shipping", "free delivery", "on sale", "sale price", "best price", "lowest price",
    "cheapest", "buy now", "order now", "limited time", "limited offer", "clearance sale",
    "hot sale", "hot item", "best seller", "bestseller", "new arrival",
    "satisfaction guaranteed", "as seen on tv", "money back guarantee",
]





SOFT_CLAIMS: List[str] = [
    "perfect", "perfectly", "ultimate", "flawless", "revolutionary", "miracle",
    "say goodbye to", "no more", "the best",
    "breathable", "highly elastic", "ultra soft", "super soft", "extra durable",
    "long lasting", "long-lasting", "lasting comfort", "all-day comfort", "all day comfort",
    "securely", "secure fit", "snug fit", "stays in place", "molds to", "moulds to",
    "ergonomic", "premium quality", "high quality", "heavy duty", "heavy-duty",
    "professional grade", "professional-grade", "odor resistant", "odour resistant",
]



_NEG_WINDOW = 44
_NEGATION = re.compile(
    r"(?:\bnot\b|\bno\b|\bnever\b|\bwithout\b|\bavoid\b|\bdoes ?n[o']t\b|\bis ?n[o']t\b|"
    r"\bare ?n[o']t\b|\bdon[o']?t\b|\bcannot\b|\bcan[o']?t\b|\bnon-|\bless\b)", re.I)

_re_cache: Dict[str, "re.Pattern[str]"] = {}


def _phrase_re(phrase: str) -> "re.Pattern[str]":
    """与 trademark_blocklist._phrase_regex 同口径:ASCII 词边界 + 词内空格/连字符可变。
    这样 'will not slip' 能匹配 'will-not-slip','#1' 这种含非字母的也能过(边界只挡字母数字)。"""
    key = str(phrase or "").strip().lower()
    rx = _re_cache.get(key)
    if rx is not None:
        return rx
    tokens = [re.escape(t) for t in re.split(r"[\s\-]+", key) if t]
    body = r"[\s\-]+".join(tokens)
    rx = re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)
    _re_cache[key] = rx
    return rx


def find_claims(textval: str, lexicon: Sequence[str], *, respect_negation: bool = True) -> List[str]:
    """See the collaboration README for environment and data scope."""
    if not textval:
        return []
    out, seen = [], set()
    for w in lexicon:
        k = w.lower()
        if k in seen:
            continue
        for m in _phrase_re(w).finditer(textval):
            if respect_negation:
                left = textval[max(0, m.start() - _NEG_WINDOW):m.start()]
                if _NEGATION.search(left):
                    continue          
            seen.add(k)
            out.append(w)
            break
    return out





_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿️⬀-⯿]")
_TEMPLATE_JUNK = ["Product Description", "Product Feature", "[Brand Name]",
                  "【", "】", "以下是", "希望对您有帮助"]


def audit_artifacts(fields: Dict[str, str]) -> List["Finding"]:
    """生成残渣:emoji / 模板抬头。都是确定性可清的。"""
    out: List[Finding] = []
    for label, val in fields.items():
        if not isinstance(val, str) or not val.strip():
            continue
        em = sorted(set(_EMOJI.findall(val)))
        if em:
            out.append(Finding("EMOJI", "warn", "auto", label,
                               "含表情符号(官方风格指南禁止):" + " ".join(em[:6])))
        junk = [j for j in _TEMPLATE_JUNK if j in val]
        if junk:
            out.append(Finding("TEMPLATE_JUNK", "error", "regen", label,
                               "残留生成模板/中文提示:" + ", ".join(junk[:4])))
    return out



def split_bullets(raw: Any) -> List[str]:
    """五点在库里有两种存法:JSON 数组字符串,或换行分隔的纯文本。两种都要认。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    s = str(raw).strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            import json
            j = json.loads(s)
            if isinstance(j, list):
                return [str(x).strip() for x in j if str(x).strip()]
        except Exception:
            pass
    return [x.strip() for x in re.split(r"\n+", s) if x.strip()]


def st_bytes(terms: str) -> int:
    return len(str(terms or "").encode("utf-8"))



class Finding(dict):
    """{code, severity, fix, field, detail} —— 用 dict 是为了直接 JSON 化进库/进接口。"""

    def __init__(self, code: str, severity: str, fix: str, field: str, detail: str, **extra):
        super().__init__(code=code, severity=severity, fix=fix, field=field, detail=detail, **extra)


def audit_title(title: str) -> List[Finding]:
    out: List[Finding] = []
    t = (title or "").strip()
    if not t:
        return [Finding("TITLE_MISSING", "error", "regen", "标题", "没有标题")]
    n = len(t)
    if n > TITLE_HARD_MAX:
        out.append(Finding("TITLE_HARD", "error", "regen", "标题",
                           f"{n} 字符 > SP-API 硬上限 {TITLE_HARD_MAX},Amazon 会直接拒", length=n))
    elif n > TITLE_MAX:
        out.append(Finding("TITLE_LONG", "error", "regen", "标题",
                           f"{n} 字符 > {TITLE_MAX}(2026-07-27 新规),会被搜索压制降权", length=n))
    bad = sorted(set(t) & TITLE_BANNED_CHARS)
    if bad:
        out.append(Finding("TITLE_BANNED_CHAR", "error", "regen", "标题",
                           "含禁用字符 " + " ".join(bad)))
    words = [w for w in re.findall(r"[A-Za-z']+", t.lower()) if len(w) > 2]
    rep = sorted({w for w in words if words.count(w) > TITLE_MAX_WORD_REPEAT})
    if rep:
        out.append(Finding("TITLE_WORD_REPEAT", "warn", "regen", "标题",
                           f"词重复超 {TITLE_MAX_WORD_REPEAT} 次:{', '.join(rep)}"))
    return out






_HL_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "for", "with", "to", "in", "on", "at",
    "by", "from", "as", "is", "are", "be", "it", "its", "this", "that",
    "your", "you", "each", "per", "into", "onto", "up", "out", "off", "no", "not",
})


def highlights_word_repeats(hl: str) -> List[str]:
    """亮点里出现超过 TITLE_MAX_WORD_REPEAT 次的实词(虚词不算)。"""
    words = [w for w in re.findall(r"[A-Za-z']+", (hl or "").lower())
             if w not in _HL_STOPWORDS]
    return sorted({w for w in words if words.count(w) > TITLE_MAX_WORD_REPEAT})


def audit_highlights(hl: str) -> List[Finding]:
    h = (hl or "").strip()
    if not h:
        return [Finding("HL_MISSING", "warn", "regen", "亮点", "没有 Item Highlights(可搜索字段,空着浪费流量)")]
    out: List[Finding] = []
    if len(h) > HIGHLIGHTS_MAX:
        out.append(Finding("HL_LONG", "error", "regen", "亮点",
                           f"{len(h)} 字符 > {HIGHLIGHTS_MAX},超出部分不展示", length=len(h)))
    rep = highlights_word_repeats(h)
    if rep:
        out.append(Finding("HL_WORD_REPEAT", "error", "regen", "亮点",
                           f"实词重复超 {TITLE_MAX_WORD_REPEAT} 次:{', '.join(rep)}"
                           " —— Amazon 100470 会拒收整次提交,必须换说法"))
    return out


def audit_bullets(bullets: Any) -> List[Finding]:
    out: List[Finding] = []
    bs = split_bullets(bullets)
    if not bs:
        return [Finding("BULLET_MISSING", "error", "regen", "五点", "没有五点")]
    if len(bs) < BULLET_MIN_ITEMS:
        out.append(Finding("BULLET_FEW", "error", "regen", "五点",
                           f"只有 {len(bs)} 条,官方要求至少 {BULLET_MIN_ITEMS} 条"))
    if len(bs) > BULLET_MAX_ITEMS:
        out.append(Finding("BULLET_MANY", "error", "regen", "五点",
                           f"{len(bs)} 条 > schema maxItems {BULLET_MAX_ITEMS}"))
    longest = max(len(b) for b in bs)
    if longest > BULLET_HARD_MAX:
        out.append(Finding("BULLET_HARD", "error", "regen", "五点",
                           f"最长 {longest} 字符 > schema 硬上限 {BULLET_HARD_MAX},Amazon 会拒", length=longest))
    elif longest > BULLET_MAX:
        out.append(Finding("BULLET_LONG", "warn", "regen", "五点",
                           f"最长 {longest} 字符 > 风格指南 {BULLET_MAX}(Amazon 不拒,但移动端会截断)",
                           length=longest))
    if any(len(b) < BULLET_MIN for b in bs):
        out.append(Finding("BULLET_SHORT", "warn", "regen", "五点", f"有条目短于 {BULLET_MIN} 字符"))
    return out


_P_TAG = re.compile(r"</?p[\s>]", re.I)
_B_TAG = re.compile(r"</?(?:b|strong|i|em|h[1-6]|div|span)[\s>]", re.I)
_BR_TAG = re.compile(r"<br\s*/?>", re.I)


def audit_description(desc: str) -> List[Finding]:
    out: List[Finding] = []
    d = (desc or "").strip()
    if not d:
        return [Finding("DESC_MISSING", "error", "regen", "描述", "没有描述")]
    n = len(d)
    if n > DESCRIPTION_MAX:
        out.append(Finding("DESC_LONG", "error", "regen", "描述",
                           f"{n} 字符 > {DESCRIPTION_MAX},超出部分详情页不展示", length=n))
    
    
    
    if _P_TAG.search(d):
        out.append(Finding("DESC_P_TAG", "error", "auto", "描述",
                           "用了 <p> —— 实测 <p> 在详情页不换行,必须换成 <br>"))
    if _B_TAG.search(d):
        out.append(Finding("DESC_STRIPPED_TAG", "warn", "auto", "描述",
                           "含 <b>/<strong> 等标签 —— Amazon 会剥掉,字还在但样式没了"))
    if not _BR_TAG.search(d) and (len(d) > 300):
        out.append(Finding("DESC_NO_BR", "error", "auto", "描述",
                           "整段没有 <br>,详情页会渲染成一整坨(纯 \\n 不保留)"))
    return out


def _norm_words(s: str) -> List[str]:
    return re.findall(r"[a-z0-9']+", re.sub(r"<[^>]+>", " ", str(s or "")).lower())


def audit_description_vs_bullets(desc: str, bullets: Any) -> List[Finding]:
    """描述 = 五点原样复制。实证 DEMO-SKU-46fe9bee:描述整段就是五点带 emoji 的复制粘贴。
    这种「有描述」其实等于没描述 —— 详情页把同样的话说两遍,白白浪费一屏转化位。
    ★ 判定用**词序列覆盖率**而不是字符串相等:模板抬头、emoji、换行都会让字符串不等。"""
    bs = split_bullets(bullets)
    if not bs or not str(desc or "").strip():
        return []
    dw, bw = _norm_words(desc), _norm_words("\n".join(bs))
    if len(dw) < 30 or len(bw) < 30:
        return []
    bset = set(bw)
    cover = sum(1 for w in dw if w in bset) / len(dw)
    
    dset = set(dw)
    back = sum(1 for w in bw if w in dset) / len(bw)
    if cover >= 0.92 and back >= 0.85:
        return [Finding("DESC_DUP_BULLETS", "error", "regen", "描述",
                        f"描述与五点重复度 {cover:.0%}/{back:.0%} —— 基本是五点的复制粘贴,等于没有描述")]
    return []


def audit_search_terms(terms: str, title: str = "") -> List[Finding]:
    out: List[Finding] = []
    s = (terms or "").strip()
    if not s:
        return [Finding("ST_MISSING", "warn", "regen", "Search Terms", "后台搜索词是空的")]
    b = st_bytes(s)
    if b > ST_HARD_MAX_BYTES:
        out.append(Finding("ST_BYTES", "error", "auto", "Search Terms",
                           f"{b} 字节 > 官方上限 {ST_HARD_MAX_BYTES},超出部分**整体不被索引**", length=b))
    words = [w for w in re.split(r"[\s,]+", s.lower()) if w]
    dup = sorted({w for w in words if words.count(w) > 1})
    if dup:
        out.append(Finding("ST_DUP", "warn", "auto", "Search Terms",
                           f"重复词(零收益纯占字节):{', '.join(dup[:8])}"))
    if "," in s:
        out.append(Finding("ST_COMMA", "warn", "auto", "Search Terms", "含逗号,官方要求空格分隔"))
    if s != s.lower():
        out.append(Finding("ST_CASE", "warn", "auto", "Search Terms", "含大写,官方要求全小写"))
    tw = {w for w in re.findall(r"[a-z0-9']+", (title or "").lower()) if len(w) > 3}
    over = sorted({w for w in words if w in tw})
    if over:
        out.append(Finding("ST_TITLE_OVERLAP", "warn", "auto", "Search Terms",
                           f"与标题重复(前台已索引,后台是补位不是复读):{', '.join(over[:8])}"))
    return out


def audit_trademarks(fields: Dict[str, str], words: Sequence[str],
                     own_brand: Optional[str] = None) -> List[Finding]:
    """商标命中。★ 命中位置决定怎么修:只在 Search Terms 里 → 确定性剥词就行(auto);
    出现在标题/亮点/五点/描述里 → 剥了会破句,必须重写(regen)。"""
    from .trademark_blocklist import find_hits
    out: List[Finding] = []
    for label, val in fields.items():
        if not isinstance(val, str) or not val.strip():
            continue
        hits = find_hits(val, list(words), own_brand=own_brand)
        if hits:
            fix = "auto" if label == "Search Terms" else "regen"
            out.append(Finding("TRADEMARK", "error", fix, label,
                               "第三方商标:" + ", ".join(hits), words=hits))
    return out








_PROMPT_ONLY_BAN = [
    "best", "mhra", "cure", "treats", "heals",
    "top-rated", "top rated", "cheapest", "lowest price",
]


def prompt_banned_words() -> List[str]:
    """See the collaboration README for environment and data scope."""
    out: List[str] = []
    for lex in (REGULATED_CLAIMS, ABSOLUTE_CLAIMS, PROMO_CLAIMS, _PROMPT_ONLY_BAN):
        for w in lex:
            w = str(w).strip()
            if w and w.lower() not in {x.lower() for x in out}:
                out.append(w)
    return out


def audit_claims(fields: Dict[str, str]) -> List[Finding]:
    out: List[Finding] = []
    for label, val in fields.items():
        if not isinstance(val, str) or not val.strip():
            continue
        for code, lex, sev in (("CLAIM_REGULATED", REGULATED_CLAIMS, "error"),
                               ("CLAIM_ABSOLUTE", ABSOLUTE_CLAIMS, "error"),
                               ("CLAIM_PROMO", PROMO_CLAIMS, "error"),
                               ("CLAIM_SOFT", SOFT_CLAIMS, "warn")):
            hits = find_claims(val, lex)
            if hits:
                out.append(Finding(code, sev, "regen", label,
                                   {"CLAIM_REGULATED": "受监管功效宣称(无检测报告即合规风险)",
                                    "CLAIM_ABSOLUTE": "绝对化/保证式表述(无法验证)",
                                    "CLAIM_PROMO": "促销交易类词(官方禁止出现在标题/五点)",
                                    "CLAIM_SOFT": "功能性形容词(建议改客观描述)"}[code]
                                   + ":" + ", ".join(hits), words=hits))
    return out



def audit_copy(copy: Dict[str, Any], *, trademark_words: Sequence[str] = (),
               own_brand: Optional[str] = None) -> Dict[str, Any]:
    """copy = {title, highlights, bullets, description, search_terms}。
    返回 {findings, errors, warns, need_regen, auto_fixable, codes}。"""
    title = str(copy.get("title") or "")
    hl = str(copy.get("highlights") or "")
    bullets = copy.get("bullets")
    desc = str(copy.get("description") or "")
    st = str(copy.get("search_terms") or "")

    fs: List[Finding] = []
    fs += audit_title(title)
    fs += audit_highlights(hl)
    fs += audit_bullets(bullets)
    fs += audit_description(desc)
    fs += audit_description_vs_bullets(desc, bullets)
    fs += audit_search_terms(st, title)

    text_fields = {"标题": title, "亮点": hl,
                   "五点": "\n".join(split_bullets(bullets)),
                   "描述": desc, "Search Terms": st}
    if trademark_words:
        fs += audit_trademarks(text_fields, trademark_words, own_brand=own_brand)
    fs += audit_claims(text_fields)
    fs += audit_artifacts(text_fields)

    errors = [f for f in fs if f["severity"] == "error"]
    return {
        "findings": fs,
        "errors": len(errors),
        "warns": len(fs) - len(errors),
        
        "need_regen": any(f["fix"] == "regen" for f in errors),
        "auto_only": bool(errors) and all(f["fix"] == "auto" for f in errors),
        "codes": sorted({f["code"] for f in fs}),
        "error_codes": sorted({f["code"] for f in errors}),
    }





_SCAN_SQL = """
SELECT /*+ MAX_EXECUTION_TIME(5000) */ m.sku AS sku, m.brand_name AS brand,
       COALESCE(cvm.title, m.final_title, cv.title) AS title,
       COALESCE(cvm.item_highlights, m.final_item_highlights, cv.item_highlights) AS highlights,
       COALESCE(cvm.bullets, m.final_bullets, cv.bullets) AS bullets,
       COALESCE(m.final_description, cv.description) AS description,
       COALESCE(m.search_terms, cv.keywords) AS search_terms,
       (f.sku IS NOT NULL) AS in_queue,
       (m.sku LIKE '%-%') AS child_like
FROM listing_product_master m
LEFT JOIN listing_copy_versions cv
  ON cv.sku = m.sku COLLATE utf8mb4_0900_ai_ci AND cv.is_current = 1 AND cv.source_type <> 'manual'
LEFT JOIN listing_copy_versions cvm
  ON cvm.sku = m.sku COLLATE utf8mb4_0900_ai_ci AND cvm.is_current = 1 AND cvm.source_type = 'manual'
LEFT JOIN fs_data f ON f.sku = m.sku COLLATE utf8mb4_0900_ai_ci
WHERE m.sku IN :skus
"""


_CODE_LABEL = {
    "TITLE_MISSING": "缺标题", "TITLE_HARD": "标题超硬限", "TITLE_LONG": "标题超75",
    "TITLE_BANNED_CHAR": "标题禁用字符", "HL_LONG": "亮点超125",
    "BULLET_MISSING": "缺五点", "BULLET_FEW": "五点不足3条", "BULLET_HARD": "五点超硬限",
    "BULLET_MANY": "五点超10条",
    "DESC_MISSING": "缺描述", "DESC_LONG": "描述超2000", "DESC_NO_BR": "描述不分行",
    "DESC_P_TAG": "描述用了<p>", "DESC_DUP_BULLETS": "描述抄五点",
    "ST_BYTES": "搜索词超250字节", "TRADEMARK": "第三方商标",
    "CLAIM_REGULATED": "受监管功效宣称", "CLAIM_ABSOLUTE": "绝对化/保证式宣称",
    "CLAIM_PROMO": "促销违禁词", "TEMPLATE_JUNK": "残留生成模板",
}


def scan_skus(engine, skus: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import bindparam, text
    from .trademark_blocklist import all_words

    skus = [s for s in (skus or []) if s]
    if not skus:
        return {}
    try:
        words = all_words(engine)
        stmt = text(_SCAN_SQL).bindparams(bindparam("skus", expanding=True))
        out: Dict[str, Dict[str, Any]] = {}
        with engine.connect() as conn:
            for r in conn.execute(stmt, {"skus": skus}).mappings():
                
                
                
                
                
                
                
                
                
                empty = not any(str(r.get(k) or "").strip()
                                for k in ("title", "highlights", "bullets", "description", "search_terms"))
                if empty and (not r.get("in_queue") or r.get("child_like")):
                    continue

                res = audit_copy(
                    {"title": r.get("title"), "highlights": r.get("highlights"),
                     "bullets": r.get("bullets"), "description": r.get("description"),
                     "search_terms": r.get("search_terms")},
                    trademark_words=words, own_brand=r.get("brand"))
                if not res["errors"]:
                    continue
                codes = res["error_codes"]
                out[r["sku"]] = {
                    "errors": res["errors"], "warns": res["warns"], "codes": codes,
                    "labels": [_CODE_LABEL.get(c, c) for c in codes],
                    "details": [f"{f['field']}:{f['detail']}"
                                for f in res["findings"] if f["severity"] == "error"][:8],
                }
        return out
    except Exception:
        return {}



_JUNK_HEAD = re.compile(
    r"^\s*(?:product\s+description|product\s+feature|产品描述|产品特点)\s*[:：]?\s*$", re.I)


def strip_template_junk(textval: str) -> str:
    """清掉生成器留下的模板抬头行(「Product Description」「📝 Product Feature」)。

    ★ 只删**独占一行的抬头**,不碰正文里同样的字。这是生成器残渣不是运营写的字,
      所以清它不违反「禁止静默改写运营输入」;但边界必须收死 —— 只认整行匹配。
    """
    s = str(textval or "")
    if not s.strip():
        return s
    lines = re.split(r"\r?\n", s)
    kept = [ln for ln in lines if not _JUNK_HEAD.match(_EMOJI.sub("", ln).strip())]
    out = "\n".join(kept)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def strip_emoji(textval: str) -> str:
    """删表情符号(官方风格指南禁止),顺手收掉因此产生的多余空格。一个字都不改。"""
    s = _EMOJI.sub("", str(textval or ""))
    s = re.sub(r"[ \t]{2,}", " ", s)
    return re.sub(r"(?m)^[ \t]+", "", s).strip()


def fix_description_breaks(desc: str) -> str:
    """把「换行/<p>」的分段意图落成 Amazon 唯一认的 <br>。不改一个字,只改分隔符。
    ★ 禁止在这里做任何删改文字的事 —— 那是重写的活,不是修格式的活。"""
    d = str(desc or "")
    if not d.strip():
        return d
    d = re.sub(r"</p\s*>\s*<p[^>]*>", "\n\n", d, flags=re.I)   
    d = re.sub(r"</?p[^>]*>", "", d, flags=re.I)               
    d = re.sub(r"<br\s*/?>", "\n", d, flags=re.I)              
    d = re.sub(r"</?(?:b|strong|i|em|h[1-6]|div|span)[^>]*>", "", d, flags=re.I)
    parts = [p.strip() for p in re.split(r"\n\s*\n", d) if p.strip()]
    if len(parts) <= 1:
        parts = [p.strip() for p in d.split("\n") if p.strip()]
        return "<br>".join(parts) if len(parts) > 1 else d.strip()
    out = []
    for p in parts:
        lines = [x.strip() for x in p.split("\n") if x.strip()]
        out.append("<br>".join(lines))
    return "<br><br>".join(out)



_NOT_PLURAL_TAIL = ("ss", "us", "is", "os", "as")


def st_stem(word: str) -> str:
    """See the collaboration README for environment and data scope."""
    w = str(word or "").strip().lower()
    if len(w) < 5 or w.endswith(_NOT_PLURAL_TAIL):
        return w
    
    
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith("es") and (w[-4:-2] in ("ch", "sh") or w[-3] in "sxz"):
        return w[:-2]           
    if w.endswith("s"):
        return w[:-1]           
    return w


def _title_keys(title: str) -> set:
    """See the collaboration README for environment and data scope."""
    toks = [w for w in re.findall(r"[a-z0-9']+", (title or "").lower()) if len(w) > 3]
    keys = {st_stem(w) for w in toks}
    short = [w for w in re.findall(r"[a-z0-9']+", (title or "").lower())]
    for a, b in zip(short, short[1:]):
        if len(a) + len(b) >= 6:
            keys.add(st_stem(a + b))
    return keys


def fix_search_terms(terms: str, title: str = "", *, trademark_words: Sequence[str] = (),
                     max_bytes: int = ST_HARD_MAX_BYTES) -> str:
    """剔商标 → 去 ASIN → 小写 → 去标点 → 去重 → 剔标题已有词 → 按**字节**在词边界截断。

    ★ 必须按字节截断:DE/FR/JP 站一个字符可能占 2~3 字节,按字符截会超。
    ★ 去重与「标题已有」的比对都走 st_stem 弱词干 + 标题连写形式,但**输出保留原词**。
    """
    from .trademark_blocklist import find_hits, _phrase_regex
    s = str(terms or "")
    if not s.strip():
        return ""
    for w in find_hits(s, list(trademark_words)):
        s = _phrase_regex(w).sub(" ", s)
    s = re.sub(r"\bB0[A-Z0-9]{8}\b", " ", s, flags=re.I)
    s = re.sub(r"[^\w\s\-]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip().lower()

    title_words = _title_keys(title)
    seen, kept = set(), []
    for w in s.split(" "):
        w = w.strip("-")
        if not w:
            continue
        k = st_stem(w)
        if k in seen or k in title_words:
            continue
        seen.add(k)
        kept.append(w)          

    out, used = [], 0
    for w in kept:
        add = len(w.encode("utf-8")) + (1 if out else 0)
        if used + add > max_bytes:
            continue          
        out.append(w)
        used += add
    return " ".join(out)
