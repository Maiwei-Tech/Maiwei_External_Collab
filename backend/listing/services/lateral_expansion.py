"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import sys
import json
import argparse
from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.db import get_db_engine
from listing.services.selection_candidates import catalog_overlap
from listing.services.selection_ledger import log_llm, parse_json_block

TABLE = "selection_lateral_candidates"
PERSONA_TABLE = "selection_demand_persona"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  batch_id      VARCHAR(64)  NOT NULL,
  persona_id    BIGINT       NOT NULL,
  source_asin   VARCHAR(16)  NOT NULL,
  expand_axis   VARCHAR(16)  NOT NULL COMMENT 'task/persona/scene',
  concept_cn    VARCHAR(255) NOT NULL,
  concept_en    VARCHAR(255) DEFAULT NULL,
  keywords_en   VARCHAR(512) DEFAULT NULL COMMENT '逗号分隔,查重与后续验证用',
  rationale     VARCHAR(512) DEFAULT NULL,
  est_wtp_low   DECIMAL(10,2) DEFAULT NULL,
  est_wtp_high  DECIMAL(10,2) DEFAULT NULL,
  maslow_level  VARCHAR(8)   DEFAULT NULL,
  scene_share   DECIMAL(4,3) DEFAULT NULL,
  capture_rate  DECIMAL(4,3) DEFAULT NULL,
  capture_est_units INT      DEFAULT NULL COMMENT '源月销×scene_share×抢占比;备货公式输入',
  dedup_status  VARCHAR(16)  DEFAULT NULL COMMENT 'new/we_sell_it/in_pool',
  dedup_evidence VARCHAR(1024) DEFAULT NULL,
  excluded_reason VARCHAR(64) DEFAULT NULL COMMENT '装扮类/禁做类命中时写原因',
  verify_status VARCHAR(16)  NOT NULL DEFAULT 'pending'
                COMMENT 'pending/verified/no_seller/rejected — Sorftime环节回填',
  status        VARCHAR(16)  NOT NULL DEFAULT 'pending_review' COMMENT '闸门3=运营+选品',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_batch (batch_id),
  KEY idx_persona (persona_id),
  KEY idx_status (status, verify_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


_COSTUME_RE = re.compile(
    r"fancy dress|costume|cosplay|dress.?up|wig|bald cap|poncho|toga|flapper|"
    r"leg warmer|fishnet|装扮|角色扮演|假发|斗篷|披风|戏服|cos服", re.I)


_BANNED_RE = re.compile(
    r"magnet|battery|batteries|liquid|gel|cream|spray|aerosol|knife|blade|"
    r"baby|infant|toddler|磁|电池|液体|膏体|喷雾|刀|婴儿|幼儿|"
    r"powder|粉末|激素|hormone|线虫|nematode|活体|diatomaceous|硅藻土|"
    r"毒饵|poison|rodenticide|杀虫剂|pesticide|农药", re.I)


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))


def _build_prompt(p: Dict[str, Any]) -> str:
    return f"""你是亚马逊英国站的选品策略师。已知一个卖得好的竞品的需求画像：

源商品: {(p.get('title') or '')[:150]}
售价: £{p.get('price')} | 月销: {p.get('monthly_units')}
特定场景: {p.get('scene')}
特定人群: {p.get('persona')}
特定任务: {p.get('task')}
需求层级: {p.get('maslow_level')}

策略是"不跟它做同款，绕过去"：找同一需求下的【其他产品】。三路发散：
- task 轴: 完成这个任务，这个人还会用到什么其他产品？有没有完成得更好的产品？
- persona 轴: 这类人群在同一时期还会买什么？
- scene 轴: 这个场景下还需要什么别的东西？

每路给最多 3 个概念，共不超过 9 个。要求：
1. 不要给源商品的同款/变体/颜色款式版（那是纵向，不是横向）
2. 排除:化妆服装类(fancy dress/costume/假发/斗篷)、磁性、带电、液体膏体、婴幼儿用品、刀具
3. 优先能卖到 £10 以上的（低客单在英国站毛利活不下来）
4. 每个概念给 2~4 个英文搜索词（英国消费者会怎么搜它）
5. est_wtp_low/high: 这类人群为这个概念愿付的价格区间（英镑）

只输出 JSON 数组：
[{{"expand_axis":"task|persona|scene","concept_cn":"...","concept_en":"...",
"keywords_en":["...","..."],"rationale":"为什么这群人需要它(一句话)",
"est_wtp_low":9.99,"est_wtp_high":16.99}}]"""


def _load_personas(engine: Engine, *, limit: int, emotional_first: bool,
                   include_pending: bool) -> List[Dict[str, Any]]:
    status_cond = "('approved','pending_review')" if include_pending else "('approved')"
    order = "FIELD(p.maslow_level,'情绪','必需','浅层'), p.monthly_units DESC" if emotional_first \
        else "p.monthly_units DESC"
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT p.* FROM {PERSONA_TABLE} p
            WHERE p.status IN {status_cond}
              AND p.id NOT IN (SELECT DISTINCT persona_id FROM {TABLE})
            ORDER BY {order} LIMIT :lim
        """), {"lim": limit}).mappings().all()
    return [dict(r) for r in rows]


def run_batch(engine: Engine, *, limit: int = 10, batch_id: str = "",
              emotional_first: bool = True, include_pending: bool = True) -> Dict[str, Any]:
    ensure_table(engine)
    batch_id = batch_id or f"S3-{datetime.now():%Y%m%d-%H%M}"
    capture_rate = float(os.environ.get("SELECTION_CAPTURE_RATE", "0.6"))
    personas = _load_personas(engine, limit=limit, emotional_first=emotional_first,
                              include_pending=include_pending)
    if not personas:
        return {"batch_id": batch_id, "personas": 0, "note": "无待发散画像"}

    from listing.services.ai_minimax import call_minimax

    saved, excluded, dup = 0, 0, 0
    for p in personas:
        prompt = _build_prompt(p)
        try:
            res = call_minimax(prompt, max_tokens=8192, temperature=0.6, timeout=300)
        except Exception as e:
            print(f"  [S3] LLM 失败(persona {p['id']}): {e}", file=sys.stderr)
            continue
        log_llm(engine, batch_id=batch_id, stage="S3", ref_key=p["asin"],
                prompt=prompt, completion=res.get("text") or "",
                model=res.get("model"), usage=res.get("usage"))
        arr = parse_json_block(res.get("text") or "")
        if not isinstance(arr, list):
            print(f"  [S3] JSON 解析失败(persona {p['id']})", file=sys.stderr)
            continue
        cap_units = None
        if p.get("monthly_units") and p.get("scene_share"):
            cap_units = int(float(p["monthly_units"]) * float(p["scene_share"]) * capture_rate)
        with engine.begin() as conn:
            for o in arr[:9]:
                if not isinstance(o, dict):
                    continue
                blob = f"{o.get('concept_cn')} {o.get('concept_en')} {' '.join(o.get('keywords_en') or [])}"
                reason = None
                if _COSTUME_RE.search(blob):
                    reason = "装扮类(输出排除)"
                elif _BANNED_RE.search(blob):
                    reason = "A119禁做类"
                kw = [str(k) for k in (o.get("keywords_en") or []) if k][:4]
                if reason:
                    overlap = {"status": None, "evidence": []}
                    excluded += 1
                else:
                    overlap = catalog_overlap(engine, kw)
                    if overlap["status"] != "new":
                        dup += 1
                conn.execute(text(f"""
                    INSERT INTO {TABLE} (batch_id, persona_id, source_asin, expand_axis,
                        concept_cn, concept_en, keywords_en, rationale,
                        est_wtp_low, est_wtp_high, maslow_level, scene_share,
                        capture_rate, capture_est_units, dedup_status, dedup_evidence,
                        excluded_reason, status)
                    VALUES (:b,:pid,:asin,:ax,:ccn,:cen,:kw,:rat,:wl,:wh,:ml,:ss,
                            :cr,:cu,:ds,:de,:ex,:st)
                """), {
                    "b": batch_id, "pid": p["id"], "asin": p["asin"],
                    "ax": str(o.get("expand_axis") or "task")[:16],
                    "ccn": str(o.get("concept_cn") or "")[:255],
                    "cen": str(o.get("concept_en") or "")[:255],
                    "kw": ",".join(kw)[:512],
                    "rat": str(o.get("rationale") or "")[:512],
                    "wl": o.get("est_wtp_low"), "wh": o.get("est_wtp_high"),
                    "ml": p.get("maslow_level"), "ss": p.get("scene_share"),
                    "cr": capture_rate, "cu": cap_units,
                    "ds": overlap["status"], "de": ";".join(overlap["evidence"])[:1024] or None,
                    "ex": reason,
                    "st": "rejected" if reason else "pending_review",
                })
                saved += 1
    return {"batch_id": batch_id, "personas": len(personas), "concepts": saved,
            "excluded": excluded, "already_have": dup, "capture_rate": capture_rate}


def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p_run = sub.add_parser("run")
    p_run.add_argument("--limit", type=int, default=10)
    p_run.add_argument("--batch-id", default="")
    p_run.add_argument("--approved-only", action="store_true",
                       help="只发散闸门2已批准的画像(生产模式);默认试跑连 pending 一起")
    args = ap.parse_args(argv)
    engine = get_db_engine()
    if args.cmd == "run":
        res = run_batch(engine, limit=args.limit, batch_id=args.batch_id,
                        include_pending=not args.approved_only)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
