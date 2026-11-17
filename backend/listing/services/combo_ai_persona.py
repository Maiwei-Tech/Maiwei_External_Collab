"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Any, Dict, List

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

TABLE = "combo_ai_personas"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  pair_key CHAR(32) NOT NULL,
  source VARCHAR(20) NOT NULL DEFAULT 'online_online',
  title_a VARCHAR(255) NULL,
  title_b VARCHAR(255) NULL,
  persona VARCHAR(120) NULL,
  audience VARCHAR(255) NULL,
  combo_name_cn VARCHAR(120) NULL,
  reason VARCHAR(500) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_pair (pair_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False


def _ensure_table(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True


def _pair_key(a: str, b: str) -> str:
    lo, hi = sorted((str(a or "").strip().lower(), str(b or "").strip().lower()))
    return hashlib.md5(f"{lo}||{hi}".encode("utf-8")).hexdigest()


def _parse_json_array(raw: str) -> List[Dict[str, Any]]:
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw or "").strip())
    m = re.search(r"\[[\s\S]*\]", s)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
        return arr if isinstance(arr, list) else []
    except Exception:
        return []


def _build_prompt(entries: List[Dict[str, Any]]) -> str:
    lines = []
    for idx, e in enumerate(entries, start=1):
        hint = f"(方向: {e['hint']})" if e.get("hint") else ""
        lines.append(f"{idx}. {e['title_a'][:90]} || {e['title_b'][:90]} {hint}")
    return (
        "你是深耕欧洲(英国/欧盟)电商市场的选品运营,现在为一批「两件捆绑组合」生成人物画像标签。\n"
        "每行是一个组合的两个商品标题(A || B)。请结合欧洲消费者的生活场景、气候、节日与消费习惯,"
        "模拟最可能购买这对组合的人群,输出:\n"
        "- persona:「emoji 场景 / 人群细分」格式,如 \"🐱 养猫人 / 逗猫+日常护理\"、\"🛒 买菜出门 / 环保购物\"、\"⚽ 球迷 / 主场日装备\"\n"
        "- audience: 一句话目标人群(必须体现欧洲特征,如英国养宠家庭、爱尔兰节日聚会人群、北欧徒步爱好者)\n"
        "- comboNameCn: 中文组合名,格式「场景/人群 2件装」,如 \"养猫人 2件装\"\n"
        "- reason: 一句话说明为什么这对组合适合欧洲市场(气候/习惯/节日/场景依据)\n"
        "严格输出 JSON 数组,每项 {\"i\": 行号, \"persona\": \"...\", \"audience\": \"...\", \"comboNameCn\": \"...\", \"reason\": \"...\"},"
        "不要输出任何其它文字。\n\n组合列表:\n" + "\n".join(lines)
    )


_gen_lock = threading.Lock()          
_pending_keys: set = set()            


def _generate_batch(engine: Engine, entries: List[Dict[str, Any]], source: str) -> None:
    """后台线程:一批(≤12 对)打一次 MiniMax 并写缓存。M2.7 推理慢(单批可到 1-2 分钟),
    绝不能同步挡在页面请求里 —— 页面永远只读缓存,标签渐进补齐。"""
    try:
        from listing.services.ai_minimax import call_minimax
        res = call_minimax(_build_prompt(entries), max_tokens=8192,
                           temperature=0.5, timeout=150)
        arr = _parse_json_array(res.get("text") or "")
        by_i = {int(x.get("i") or 0): x for x in arr if isinstance(x, dict)}
        rows = []
        for idx, e in enumerate(entries, start=1):
            x = by_i.get(idx)
            if not x:
                continue
            rows.append({
                "pair_key": e["pkey"], "source": source,
                "title_a": e["title_a"][:255], "title_b": e["title_b"][:255],
                "persona": str(x.get("persona") or "").strip()[:120] or None,
                "audience": str(x.get("audience") or "").strip()[:255] or None,
                "combo_name_cn": str(x.get("comboNameCn") or "").strip()[:120] or None,
                "reason": str(x.get("reason") or "").strip()[:500] or None,
            })
        if rows:
            ins = text(f"""
                INSERT INTO {TABLE}
                  (pair_key, source, title_a, title_b, persona, audience, combo_name_cn, reason)
                VALUES (:pair_key, :source, :title_a, :title_b, :persona, :audience, :combo_name_cn, :reason)
                ON DUPLICATE KEY UPDATE
                  persona = VALUES(persona), audience = VALUES(audience),
                  combo_name_cn = VALUES(combo_name_cn), reason = VALUES(reason)
            """)
            with engine.begin() as conn:
                for row in rows:
                    conn.execute(ins, row)
        print(f"[combo_ai_persona] 后台画像 +{len(rows)}/{len(entries)}({source})")
    except Exception as e:  # noqa: BLE001
        print(f"[combo_ai_persona] 后台画像批失败: {e}")
    finally:
        for e in entries:
            _pending_keys.discard(e["pkey"])
        _gen_lock.release()


def enrich_pairs_with_personas(
    engine: Engine,
    pairs: List[Dict[str, Any]],
    *,
    source: str = "online_online",
    batch_size: int = 12,
) -> Dict[str, Any]:
    """就地给 pairs 应用 AI 画像:只读缓存(秒回),缺的标签排一个后台批渐进生成。

    pairs 需带 comp_a_name / comp_b_name(+可选 persona 作为方向提示)。
    返回 {"cached": n, "scheduled": n} 供调用方 log。
    """
    if not pairs:
        return {"cached": 0, "scheduled": 0}
    _ensure_table(engine)
    for p in pairs:
        p["_pkey"] = _pair_key(p.get("comp_a_name") or p.get("comp_a_sku") or "",
                               p.get("comp_b_name") or p.get("comp_b_sku") or "")
    keys = list({p["_pkey"] for p in pairs})
    cache: Dict[str, Dict[str, Any]] = {}
    q = text(f"SELECT pair_key, persona, audience, combo_name_cn, reason FROM {TABLE} "
             "WHERE pair_key IN :ks").bindparams(bindparam("ks", expanding=True))
    with engine.connect() as conn:
        for r in conn.execute(q, {"ks": keys}).mappings():
            cache[r["pair_key"]] = dict(r)

    missing: List[Dict[str, Any]] = []
    seen_missing: set = set()
    for p in pairs:
        k = p["_pkey"]
        if k in cache or k in seen_missing or k in _pending_keys:
            continue
        seen_missing.add(k)
        missing.append({
            "pkey": k,
            "title_a": str(p.get("comp_a_name") or p.get("comp_a_sku") or ""),
            "title_b": str(p.get("comp_b_name") or p.get("comp_b_sku") or ""),
            "hint": str(p.get("persona") or ""),
        })
    scheduled = 0
    batch = missing[:max(1, int(batch_size))]
    if batch and _gen_lock.acquire(blocking=False):  
        for e in batch:
            _pending_keys.add(e["pkey"])
        threading.Thread(
            target=_generate_batch, args=(engine, batch, source), daemon=True,
        ).start()
        scheduled = len(batch)

    hit = 0
    for p in pairs:
        c = cache.get(p.pop("_pkey", ""), None)
        if not c:
            continue
        hit += 1
        if c.get("persona"):
            p["persona"] = c["persona"]
        if c.get("combo_name_cn"):
            p["combo_name_cn"] = c["combo_name_cn"]
        if c.get("audience") or c.get("reason"):
            p["selling_point_en"] = " — ".join(
                x for x in (c.get("audience"), c.get("reason")) if x
            ) or p.get("selling_point_en")
        p["aiPersona"] = True
    return {"cached": hit, "scheduled": scheduled}
