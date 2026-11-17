
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from . import builder      

LESSON_TABLE = "listing_build_lesson"
EVENTS_TABLE = "amazon_listing_submission_events"
MISSING_ATTRIBUTE_CODES = {"90220", "99022"}


_RE_REQUIRED = re.compile(r"'([A-Za-z][^']{1,60})' is required but missing", re.I)
_RE_FIELD = re.compile(r"field\W{1,8}([a-z][a-z0-9_]*)", re.I)


NEVER_LEARN = {
    "item_name", "bullet_point", "product_description", "generic_keyword",
    "title_differentiation", "color", "size", "style", "material", "pattern",
    "fabric_type", "outer", "weave_type", "number_of_items", "unit_count",
    "item_dimensions", "item_package_dimensions", "item_package_weight",
    "model_name", "model_number", "part_number", "purchasable_offer", "list_price",
    "main_product_image_locator", "merchant_suggested_asin",
    "externally_assigned_product_identifier", "included_components",
    "parentage_level", "child_parent_sku_relationship", "variation_theme",
    "recommended_browse_nodes", "apparel_size",
}



HUMAN_ONLY_CODES = {
    
    
    
    
    
    
    
    
    "8560",
    "5665", "5461", "8541",   
    "99300",     
    "5886",      
}


HUMAN_GATE_ACTION = {
    "8560": "这个品牌在该类目没批 GTIN 豁免 —— 去 Seller Central 按「品牌 × 类目」"
            "申请豁免,或让采购提供真实 EAN/UPC 条码。补属性没用,重跑也没用。",
    "99300": "描述被判含虚假/促销宣称 —— 需要改文案(删掉绝对化、疗效、促销类说法)。",
    "8541": "撞上了已有 ASIN(品牌或数量与既有商品冲突)—— 该走「关联已有 ASIN」而不是建新品。",
    "5886": "该通用 ASIN 受限,本账号没有贡献权限 —— 需要申请类目/品牌权限。",
}

DDL = f"""
CREATE TABLE IF NOT EXISTS {LESSON_TABLE} (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  marketplace_id VARCHAR(32) NOT NULL,
  product_type   VARCHAR(128) NOT NULL,
  code           VARCHAR(32)  NOT NULL,
  attribute      VARCHAR(128) NOT NULL DEFAULT '',
  fail_count     INT NOT NULL DEFAULT 0,
  resolved_count INT NOT NULL DEFAULT 0,
  fix_kind       VARCHAR(32)  NOT NULL DEFAULT '',
  fix_note       VARCHAR(400) NOT NULL DEFAULT '',
  human_only     TINYINT(1) NOT NULL DEFAULT 0,
  sample_message VARCHAR(500) NOT NULL DEFAULT '',
  first_seen     DATETIME NULL,
  last_seen      DATETIME NULL,
  updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                 ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_lesson (marketplace_id, product_type, code, attribute),
  KEY idx_pt (product_type, marketplace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def ensure_tables(engine: Engine) -> None:
    """Runtime reads never initialize the business schema."""
    try:
        with engine.connect() as conn:
            conn.execute(text(f"SELECT 1 FROM {LESSON_TABLE} LIMIT 0"))
    except SQLAlchemyError as exc:
        raise RuntimeError("Listing lessons unavailable; operations must verify and run "
                           "the explicit business-DB migration 20260908_01") from exc



def attributes_in_issue(issue: Dict[str, Any]) -> List[str]:
    """一条 issue 点名了哪些属性。优先用结构化的 attributeNames,再退回文本抠。"""
    raw_names = issue.get("attributeNames") or [issue.get("attributeName")]
    if isinstance(raw_names, str):
        raw_names = [raw_names]
    names = [_attribute_name(x) for x in raw_names if x]
    names = [x for x in names if x]
    if names:
        return sorted({n for n in names})
    msg = str(issue.get("message") or "")
    out = set()
    for m in _RE_REQUIRED.finditer(msg):
        
        out.add(re.sub(r"[^a-z0-9]+", "_", m.group(1).strip().lower()).strip("_"))
    for m in _RE_FIELD.finditer(msg):
        out.add(m.group(1).lower())
    return sorted(out)


def _attribute_name(value: Any) -> str:
    """装饰路径先归一到根属性,保护字段不能靠数组下标或 JSON Pointer 绕过。"""
    value = str(value or "").strip()
    if value.startswith("/"):
        parts = [p for p in value.split("/") if p]
        if parts and parts[0] == "attributes":
            parts = parts[1:]
        value = parts[0] if parts else ""
    value = re.split(r"[.\[]", value, maxsplit=1)[0]
    return value if re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value) else ""


def lessons_from_issues(issues: Iterable[Dict[str, Any]], *, marketplace_id: str,
                        product_type: str) -> List[Dict[str, Any]]:
    """把一批 issue 摊平成台账行(每个 (码 × 属性) 一行;没点名属性的记空属性)。"""
    out: List[Dict[str, Any]] = []
    for it in issues or []:
        if str(it.get("severity", "ERROR")).upper() not in ("ERROR", ""):
            continue
        code = str(it.get("code") or "").strip()
        if not code:
            continue
        msg = str(it.get("message") or "")[:500]
        attrs = [a for a in attributes_in_issue(it) if a not in NEVER_LEARN] or [""]
        for a in attrs:
            out.append({"marketplace_id": marketplace_id, "product_type": product_type,
                        "code": code, "attribute": a, "sample_message": msg,
                        "human_only": 1 if code in HUMAN_ONLY_CODES else 0})
    return out


def record_failure(engine: Engine, *, marketplace_id: str, product_type: str,
                   issues: Iterable[Dict[str, Any]]) -> int:
    """一行失败了,把它的报错记进台账。返回写入的台账行数。"""
    rows = lessons_from_issues(issues, marketplace_id=marketplace_id,
                               product_type=product_type)
    if not rows:
        return 0
    ensure_tables(engine)
    with engine.begin() as conn:
        for r in rows:
            conn.execute(text(f"""
                INSERT INTO {LESSON_TABLE}
                  (marketplace_id, product_type, code, attribute, fail_count,
                   human_only, sample_message, first_seen, last_seen)
                VALUES (:mk, :pt, :code, :attr, 1, :ho, :msg, NOW(), NOW())
                ON DUPLICATE KEY UPDATE
                  fail_count = fail_count + 1,
                  last_seen = NOW(),
                  human_only = VALUES(human_only),
                  sample_message = IF(sample_message='', VALUES(sample_message), sample_message)
            """), {"mk": r["marketplace_id"], "pt": r["product_type"], "code": r["code"],
                   "attr": r["attribute"], "ho": r["human_only"], "msg": r["sample_message"]})
    return len(rows)


def record_fix(engine: Engine, *, marketplace_id: str, product_type: str,
               codes: Iterable[str], added: Dict[str, Any], fix_kind: str,
               note: str = "", issues: Optional[Iterable[Dict[str, Any]]] = None) -> int:
    """某个修法把这一行救回来了 —— 把「加了哪些属性」记成修法。

    ★ 只记**属性名和修法种类**,不记具体值 —— 值必须由 preapply 当场从 schema
      或店铺先例里取,否则就是把 A 商品的值安到 B 商品头上。
    """
    keys = sorted({_attribute_name(k) for k in (added or {})}
                  - NEVER_LEARN - {""})
    if not keys:
        return 0
    pairs = {(str(code), key) for code in codes if str(code).strip() for key in keys}
    if issues is not None:
        observed = {(str(issue.get("code") or ""), attr) for issue in issues
                    for attr in attributes_in_issue(issue)}
        pairs &= observed
    if not pairs:
        return 0
    ensure_tables(engine)
    n = 0
    with engine.begin() as conn:
        for code, key in sorted(pairs):
            n += conn.execute(text(f"""
                UPDATE {LESSON_TABLE}
                SET resolved_count = CASE
                        WHEN :kind='validated_ai_repair' AND fix_kind<>:kind THEN 1
                        ELSE resolved_count + 1 END,
                    fix_kind = :kind,
                    fix_note = IF(:note='', fix_note, :note)
                WHERE marketplace_id=:mk AND product_type=:pt AND code=:code
                  AND attribute=:attr
            """), {"kind": fix_kind, "note": note[:400], "mk": marketplace_id,
                   "pt": product_type, "code": code, "attr": key}).rowcount
    return n



def lessons_for(engine: Engine, *, marketplace_id: str,
                product_type: str) -> List[Dict[str, Any]]:
    """这个 (站点 × 类目) 历史上栽过哪些跟头。按踩坑次数排。"""
    ensure_tables(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT code, attribute, fail_count, resolved_count, fix_kind, fix_note,
                   human_only, sample_message
            FROM {LESSON_TABLE}
            WHERE marketplace_id=:mk AND product_type=:pt
            ORDER BY fail_count DESC, code
        """), {"mk": marketplace_id, "pt": product_type}).mappings().all()
    return [dict(r) for r in rows]


def missing_attributes_for(engine: Engine, *, marketplace_id: str,
                           product_type: str, min_fails: int = 1) -> List[str]:
    """这个 (站点 × 类目) 历史上被点名「缺」过的属性 —— 建之前先补上。"""
    return sorted({_attribute_name(r["attribute"]) for r in lessons_for(
        engine, marketplace_id=marketplace_id, product_type=product_type)
        if r["attribute"] and not r["human_only"] and r["fail_count"] >= min_fails
        and r["code"] in MISSING_ATTRIBUTE_CODES}
        - NEVER_LEARN - {""})


def repair_hints_for(engine: Engine, *, marketplace_id: str,
                     product_type: str, limit: int = 200) -> List[Dict[str, Any]]:
    """只读复用历史拒因与已验证修法;不回放任务、不复制商品值、不重复累加旧台账。

    历史返回仅包含错误码、属性名和受控策略标签。报错原文、payload、
    店铺/商品身份及具体属性值均不进跨商品修复上下文。
    """
    hints: Dict[Tuple[str, str], Dict[str, Any]] = {}
    strategies = {
        "neutral_subfield": "Complete missing structural subfields using current schema enums.",
        "validated_ai_repair": "A corrected schema shape passed Amazon VALIDATION_PREVIEW.",
    }
    try:
        rows = lessons_for(engine, marketplace_id=marketplace_id, product_type=product_type)
    except (SQLAlchemyError, RuntimeError):
        rows = []
    for row in rows:
        attr = _attribute_name(row.get("attribute"))
        code = str(row.get("code") or "")
        if not attr or attr in NEVER_LEARN or row.get("human_only"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", code):
            continue
        
        resolved = (max(0, int(row.get("resolved_count") or 0))
                    if row.get("fix_kind") == "validated_ai_repair" else 0)
        hints[(code, attr)] = {
            "code": code, "attribute": attr,
            "observedFailures": max(0, int(row.get("fail_count") or 0)),
            "validatedRepairs": resolved,
            "strategy": strategies.get(row.get("fix_kind"), "") if resolved else "",
        }
    try:
        with engine.connect() as conn:
            events = conn.execute(text(f"""
                SELECT /*+ MAX_EXECUTION_TIME(3000) */ issues_json
                FROM {EVENTS_TABLE}
                WHERE marketplace_id=:mk AND product_type=:pt
                  AND operation IN ('VALIDATION_PREVIEW', 'SUBMIT')
                  AND status IN ('INVALID', 'REJECTED')
                ORDER BY id DESC LIMIT :n
            """), {"mk": marketplace_id, "pt": product_type,
                   "n": max(1, min(int(limit), 500))}).mappings().all()
        counts: Counter = Counter()
        for event in events:
            for row in lessons_from_issues(_issues_of(event), marketplace_id=marketplace_id,
                                          product_type=product_type):
                if row["attribute"] and not row["human_only"]:
                    counts[(row["code"], row["attribute"])] += 1
        for (code, attr), count in counts.items():
            if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", code):
                continue
            hint = hints.setdefault((code, attr), {
                "code": code, "attribute": attr, "observedFailures": 0,
                "validatedRepairs": 0, "strategy": "",
            })
            
            hint["observedFailures"] = max(count, hint["observedFailures"])
    except SQLAlchemyError:
        pass  
    return sorted(hints.values(), key=lambda r: (
        -r["validatedRepairs"], -r["observedFailures"], r["code"], r["attribute"]))[:20]


def human_gates_for(engine: Engine, *, marketplace_id: str,
                    product_type: str) -> List[Dict[str, Any]]:
    """这个 (站点 × 类目) 上**代码修不了**的闸(资格/审核/内容合规)——
    提前告诉运营,别等跑完批才发现。"""
    return [r for r in lessons_for(engine, marketplace_id=marketplace_id,
                                   product_type=product_type) if r["human_only"]]



def bootstrap_from_history(engine: Engine, *, limit: int = 5000) -> Dict[str, int]:
    """See the collaboration README for environment and data scope."""
    ensure_tables(engine)
    stats = Counter()
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT marketplace_id, product_type, issues_json, response_json, created_at
            FROM {EVENTS_TABLE}
            WHERE status <> 'ACCEPTED'
              AND product_type IS NOT NULL AND product_type <> ''
              AND marketplace_id IS NOT NULL AND marketplace_id <> ''
            ORDER BY id DESC LIMIT :n
        """), {"n": int(limit)}).mappings().all()
    for r in rows:
        issues = _issues_of(r)
        if not issues:
            stats["无可解析报文"] += 1
            continue
        n = record_failure(engine, marketplace_id=r["marketplace_id"],
                           product_type=r["product_type"], issues=issues)
        stats["事件"] += 1
        stats["台账行"] += n
    return dict(stats)


def _issues_of(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    for key in ("issues_json", "response_json"):
        raw = row.get(key)
        if not raw:
            continue
        try:
            d = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:                                         # noqa: BLE001
            continue
        if isinstance(d, list):
            return [x for x in d if isinstance(x, dict)]
        if isinstance(d, dict) and isinstance(d.get("issues"), list):
            return [x for x in d["issues"] if isinstance(x, dict)]
    return []


def preapply(engine: Engine, attrs: Dict[str, Any], *, marketplace_id: str,
             product_type: str, props: Dict[str, Any], mk_lang: Tuple[str, str],
             log=print) -> Tuple[List[str], List[str]]:
    """See the collaboration README for environment and data scope."""
    from .runner import _NEUTRAL_SUBFIELD_VALUES

    mk, lang = mk_lang
    filled: List[str] = []
    warn: List[str] = []
    try:
        rows = lessons_for(engine, marketplace_id=marketplace_id, product_type=product_type)
    except Exception as e:                                        # noqa: BLE001
        log(f"    (查失败台账跳过:{type(e).__name__}: {str(e)[:80]})")
        return filled, warn

    for r in rows:
        if r["human_only"]:
            warn.append(f"[{r['code']}] {str(r['sample_message'])[:90]}")
            continue
        name = r["attribute"]
        if not name or name in NEVER_LEARN or r["code"] not in MISSING_ATTRIBUTE_CODES:
            continue

        
        if name in props and name not in attrs:
            node = ((props.get(name) or {}).get("items") or {}).get("properties") or {}
            enum = [str(v) for v in ((node.get("value") or {}).get("enum") or [])]
            if len(enum) == 1:
                attrs[name] = ([{"value": enum[0], "marketplace_id": mk, "language_tag": lang}]
                               if "language_tag" in node
                               else [{"value": enum[0], "marketplace_id": mk}])
                filled.append(f"{name}={enum[0]}(schema 唯一合法值)")
                continue

        
        for owner, sub in _owners_of(props, name):
            items = attrs.get(owner)
            if not isinstance(items, list) or not items:
                continue
            enum = [str(v) for v in ((sub.get(name) or {}).get("enum") or [])]
            pick = next((v for v in _NEUTRAL_SUBFIELD_VALUES if v in enum), "")
            if not pick:
                continue
            hit = False
            for it in items:
                
                
                if isinstance(it, dict) and not builder.subfield_filled(it, name):
                    it[name] = pick
                    hit = True
            if hit:
                filled.append(f"{owner}.{name}={pick}(中性值,表示不分档)")

    if filled:
        log(f"    按失败台账预填:{', '.join(filled)}")
    if warn:
        log(f"    ⚠ 这个类目历史上有 {len(warn)} 条**代码修不了**的闸:{warn[0][:80]}")
    return filled, warn


def _owners_of(props: Dict[str, Any], field: str):
    """哪些复合属性的子字段里有 field。"""
    for owner, node in (props or {}).items():
        sub = ((node or {}).get("items") or {}).get("properties") or {}
        if field in sub:
            yield owner, sub


_RE_BANNED_HIT = re.compile(r"含违禁词[::]\s*(.+)$")


def banned_words_seen(engine: Engine, *, top: int = 40) -> List[Tuple[str, int]]:
    """See the collaboration README for environment and data scope."""
    ensure_tables(engine)
    cnt: Counter = Counter()
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT sample_message, fail_count FROM {LESSON_TABLE}
            WHERE code LIKE 'BR_%BANNED%' AND sample_message <> ''
        """)).mappings().all()
    for r in rows:
        m = _RE_BANNED_HIT.search(str(r["sample_message"]))
        if not m:
            continue
        for w in re.split(r"[,,]", m.group(1)):
            w = w.strip().strip("。.")
            if w:
                cnt[w.lower()] += int(r["fail_count"] or 1)
    return cnt.most_common(top)


def summary(engine: Engine, *, top: int = 30) -> List[Dict[str, Any]]:
    """给人看的台账总览:哪些 (类目 × 码) 最常拦人、修没修得好。"""
    ensure_tables(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT product_type, code, attribute, SUM(fail_count) fails,
                   SUM(resolved_count) resolved, MAX(human_only) human_only,
                   COUNT(DISTINCT marketplace_id) sites,
                   MIN(fix_kind) fix_kind, MIN(sample_message) sample_message
            FROM {LESSON_TABLE}
            GROUP BY product_type, code, attribute
            ORDER BY fails DESC LIMIT :n
        """), {"n": int(top)}).mappings().all()
    return [dict(r) for r in rows]
