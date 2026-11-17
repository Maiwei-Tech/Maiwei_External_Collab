"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

MIN_UNITS = 50               
MIN_UNITS_PER_VARIATION = 30 
                             
                             
AI_BATCH = 40                
GRADE_SEASONAL = "seasonal"  
GRADE_OK = "ok"              


def reject_low_units(
    engine: Engine,
    *,
    min_units: int = MIN_UNITS,
    min_units_per_variation: int = MIN_UNITS_PER_VARIATION,
) -> int:
    """月销硬门槛:父体 units < min_units,或单变体折算(units/变体数)<
    min_units_per_variation 的 candidate 直接淘汰。返回淘汰数。"""
    with engine.begin() as conn:
        res = conn.execute(text(
            """
            UPDATE ai_product_pool
            SET status='rejected', reject_reason=:rr, updated_at=NOW()
            WHERE status='candidate' AND units IS NOT NULL AND units < :mu
            """
        ), {"rr": f"质检:月销<{int(min_units)}", "mu": int(min_units)})
        n = int(res.rowcount or 0)
        res2 = conn.execute(text(
            """
            UPDATE ai_product_pool
            SET status='rejected', reject_reason=:rr, updated_at=NOW()
            WHERE status='candidate' AND units IS NOT NULL
              AND units / GREATEST(COALESCE(variations, 1), 1) < :mv
            """
        ), {"rr": f"质检:单变体月销<{int(min_units_per_variation)}(父体销量被变体摊薄)",
            "mv": int(min_units_per_variation)})
        return n + int(res2.rowcount or 0)


def _parse_json_block(raw: str) -> Optional[Dict[str, Any]]:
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


_BULKY_PROMPT = (
    "你是跨境电商物流质检员。判断下面每个 Amazon 商品是否【大件/长条/异形,不适合和别的商品捆绑成2件套】。\n"
    "判 bulky 的:超长条状(浴帘杆/晾衣杆/窗帘杆 curtain/shower/tension rod/pole、伞、长柄工具)、"
    "大尺寸铺开件(大地毯/浴室大垫 large rug/mat >0.8m、瑜伽垫、床品被子)、"
    "易碎大件(镜子 mirror、玻璃制品、相框)、家具/货架(shelf/rack/furniture)、"
    "超大或异形导致打包困难的。\n"
    "不判 bulky 的:小件配饰、化妆包、餐具小物、装饰小件、可折叠压缩的软货、常规尺寸日用品。\n"
    "严格输出 JSON:{\"items\": [{\"id\": <原样id>, \"bulky\": true/false}]}。所有条目都要出现。\n\n商品清单:\n"
)

_AI_PROMPT_HEAD = (
    "你是跨境电商合规与选品质检员。逐条判断下面的 Amazon 商品标题,输出每条的标签。\n"
    "标签定义(可多选,没有问题就给空数组):\n"
    "- electric: 商品本体带电/含电池/电子元件(如 LED 灯串、电动玩具、充电设备、"
    "太阳能灯/太阳能地插灯 solar lights 也算——有电池和 LED)。"
    "注意:衣架、收纳、印花图案里提到 light/power 之类的不算。\n"
    "- liquid: 商品本体是液体/膏体/滴剂/喷雾/精油(化妆品、清洁剂、药剂、"
    "宠物滴剂药水如 antiseptic/antibiotic drops、香薰精油等都算)。"
    "注意:密封凝胶降温垫(cooling gel mat/pad)是固态商品,不算液体!\n"
    "- apparel: 日常穿着的服装鞋袜(T恤/卫衣/牛仔裤/连衣裙/鞋)。"
    "注意:派对装扮/角色扮演/万圣节服装(costume/cosplay/fancy dress/dress-up)不算;"
    "衣架、收纳袋、行李打包袋等提到服装词的不算。\n"
    "- seasonal: 强季节性/节日限定商品(圣诞/万圣节/复活节装饰、夏季降温、沙滩泳池专用等),"
    "全年可卖的通用派对用品不算。\n\n"
    "严格输出 JSON(不要任何其他文字):{\"items\": [{\"id\": <原样id>, \"flags\": [\"electric\"...]}]}"
    "。所有条目都要出现在输出里,没问题的 flags 给 []。\n\n商品清单:\n"
)


def _audit_batch_with_ai(batch: List[Dict[str, Any]], *, timeout: int = 180) -> Dict[int, List[str]]:
    """一批 (id,title) → {id: [flags]}。解析失败抛异常由上层跳过该批。"""
    from listing.services import ai_minimax as aim
    lines = [f"{r['id']}: {str(r['title'] or '')[:150]}" for r in batch]
    res = aim.call_minimax(_AI_PROMPT_HEAD + "\n".join(lines), timeout=timeout, max_tokens=16384)
    obj = _parse_json_block(res.get("text", ""))
    if not obj or not isinstance(obj.get("items"), list):
        raise RuntimeError(f"AI 质检输出无法解析: {str(res.get('text'))[:150]}")
    out: Dict[int, List[str]] = {}
    valid = {"electric", "liquid", "apparel", "seasonal"}
    for it in obj["items"]:
        try:
            _id = int(it.get("id"))
        except (TypeError, ValueError):
            continue
        flags = [f for f in (it.get("flags") or []) if f in valid]
        out[_id] = flags
    return out


_REJECT_LABEL = {"electric": "带电", "liquid": "液体/膏体", "apparel": "日常服装"}


def audit_categories_with_ai(
    engine: Engine,
    *,
    batch_size: int = AI_BATCH,
    max_batches: int = 0,
    sleep_between: float = 0.5,
) -> Dict[str, Any]:
    """MiniMax 语义质检 candidate 池(只审 grade IS NULL 的,幂等可重跑)。

    electric/liquid/apparel → rejected;seasonal → grade='seasonal';
    无问题 → grade='ok'(防下轮重复送审)。
    """
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, title FROM ai_product_pool "
            "WHERE status='candidate' AND grade IS NULL ORDER BY id"
        )).mappings().all()
    todo = [dict(r) for r in rows]
    rejected = seasonal = ok = failed_batches = 0
    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    if max_batches:
        batches = batches[:max_batches]
    for bi, batch in enumerate(batches):
        try:
            flags_by_id = _audit_batch_with_ai(batch)
        except Exception as exc:  # noqa: BLE001 —— 单批失败跳过,下轮重跑会补
            failed_batches += 1
            print(f"[pool-quality] batch {bi + 1}/{len(batches)} failed: {str(exc)[:120]}")
            continue
        with engine.begin() as conn:
            for r in batch:
                flags = flags_by_id.get(int(r["id"]))
                if flags is None:
                    continue  
                hard = [f for f in flags if f in _REJECT_LABEL]
                if hard:
                    conn.execute(text(
                        "UPDATE ai_product_pool SET status='rejected', reject_reason=:rr, "
                        "updated_at=NOW() WHERE id=:id AND status='candidate'"
                    ), {"rr": "质检AI:" + "+".join(_REJECT_LABEL[f] for f in hard), "id": r["id"]})
                    rejected += 1
                elif "seasonal" in flags:
                    conn.execute(text(
                        "UPDATE ai_product_pool SET grade=:g, updated_at=NOW() WHERE id=:id"
                    ), {"g": GRADE_SEASONAL, "id": r["id"]})
                    seasonal += 1
                else:
                    conn.execute(text(
                        "UPDATE ai_product_pool SET grade=:g, updated_at=NOW() WHERE id=:id"
                    ), {"g": GRADE_OK, "id": r["id"]})
                    ok += 1
        if bi % 5 == 4:
            print(f"[pool-quality] 进度 {bi + 1}/{len(batches)} 批: "
                  f"rejected={rejected} seasonal={seasonal} ok={ok}")
        if sleep_between:
            time.sleep(sleep_between)
    return {"audited": len(todo), "rejected": rejected, "seasonal": seasonal,
            "ok": ok, "failedBatches": failed_batches, "batches": len(batches)}


def ensure_bulky_column(engine: Engine) -> None:
    """幂等加 is_bulky 列(大件/长条/异形·不进组合配对)。"""
    with engine.begin() as conn:
        exists = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='ai_product_pool' AND COLUMN_NAME='is_bulky'"
        )).scalar()
        if not exists:
            conn.execute(text("ALTER TABLE ai_product_pool ADD COLUMN is_bulky TINYINT DEFAULT 0"))


def _bulky_batch_with_ai(batch: List[Dict[str, Any]], *, timeout: int = 180) -> Dict[int, bool]:
    from listing.services import ai_minimax as aim
    lines = [f"{r['id']}: {str(r['title'] or '')[:150]}" for r in batch]
    res = aim.call_minimax(_BULKY_PROMPT + "\n".join(lines), timeout=timeout, max_tokens=16384)
    obj = _parse_json_block(res.get("text", ""))
    if not obj or not isinstance(obj.get("items"), list):
        raise RuntimeError(f"bulky 质检输出无法解析: {str(res.get('text'))[:150]}")
    out: Dict[int, bool] = {}
    for it in obj["items"]:
        try:
            out[int(it.get("id"))] = bool(it.get("bulky"))
        except (TypeError, ValueError):
            continue
    return out


def audit_bulky(engine: Engine, *, batch_size: int = AI_BATCH, sleep_between: float = 0.5) -> Dict[str, Any]:
    """MiniMax 判 candidate 池的大件/长条/异形,写 is_bulky=1(不删,单品仍可推,只是不进组合)。

    只审 is_bulky IS NULL 的(幂等可重跑);默认 0 的老行视为未判 → 一次性全判后置 0/1。
    """
    ensure_bulky_column(engine)
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(
            "SELECT id, title FROM ai_product_pool WHERE status='candidate' ORDER BY id")).mappings().all()]
    bulky = 0
    batches = [rows[i:i + batch_size] for i in range(0, len(rows), batch_size)]
    for bi, batch in enumerate(batches):
        try:
            flags = _bulky_batch_with_ai(batch)
        except Exception as exc:  # noqa: BLE001
            print(f"[pool-quality] bulky batch {bi+1}/{len(batches)} failed: {str(exc)[:100]}")
            continue
        with engine.begin() as conn:
            for r in batch:
                v = flags.get(int(r["id"]))
                if v is None:
                    continue
                conn.execute(text("UPDATE ai_product_pool SET is_bulky=:b, updated_at=NOW() WHERE id=:id"),
                             {"b": 1 if v else 0, "id": r["id"]})
                if v:
                    bulky += 1
        if sleep_between:
            time.sleep(sleep_between)
    print(f"[pool-quality] bulky 判定: candidate {len(rows)} → 大件 {bulky}")
    return {"audited": len(rows), "bulky": bulky, "batches": len(batches)}


def run_pool_quality_audit(engine: Engine, *, max_batches: int = 0) -> Dict[str, Any]:
    """完整质量闸:低销硬门槛 + AI 语义质检。幂等可重跑。"""
    low = reject_low_units(engine)
    ai = audit_categories_with_ai(engine, max_batches=max_batches)
    out = {"lowUnitsRejected": low, **ai}
    print(f"[pool-quality] done {out}")
    return out
