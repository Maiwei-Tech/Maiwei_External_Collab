"""选品五套系统 — S2 需求画像（新建，方案里最大的缺口）。

对闸门1 通过的每个 ASIN 反问三个问题（黄老师方法论原文）：
  1. 这个 ASIN 在亚马逊卖得好，满足了【哪个特定场景】？
  2. 是【哪类特定人群】在买？
  3. 他们在完成【什么特定任务】？

外加两个落成字段的设计点：
  - maslow_level 马斯洛分层（浅层/必需/情绪）——情绪层优先进下一层，是溢价抓手
  - scene_share  场景占比 —— 备货公式的关键输入。录音里没讲清怎么算，
    先 AI 估计 + 人工校准（闸门2），实际结果回写做校验。⚠ 已列为必须向黄老师问清的问题。

闸门2（运营审）判什么："画像是否清晰具体（不是'送礼''家用'这种宽泛描述）"
—— 宽泛词先由 _too_generic() 自动打回 needs_rework，省一道人工。

用法（backend 目录下）：
  python -m listing.services.demand_persona run --limit 10 [--batch-id X] [--dry-run]
  python -m listing.services.demand_persona summary --batch-id X
"""
from __future__ import annotations

import sys
import json
import argparse
from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.db import get_db_engine
from listing.services.selection_candidates import load_candidates
from listing.services.selection_ledger import log_llm, parse_json_block, batch_summary

TABLE = "selection_demand_persona"
BATCH_CALL_SIZE = 5  

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  batch_id      VARCHAR(64)  NOT NULL,
  source        VARCHAR(16)  NOT NULL COMMENT 'mcp_pool / aba_weekly',
  marketplace   VARCHAR(8)   NOT NULL DEFAULT 'UK',
  asin          VARCHAR(16)  NOT NULL,
  title         VARCHAR(512) DEFAULT NULL,
  price         DECIMAL(10,2) DEFAULT NULL,
  monthly_units INT          DEFAULT NULL,
  scene         VARCHAR(255) DEFAULT NULL COMMENT '特定场景',
  persona       VARCHAR(255) DEFAULT NULL COMMENT '特定人群',
  task          VARCHAR(255) DEFAULT NULL COMMENT '特定任务',
  maslow_level  VARCHAR(8)   DEFAULT NULL COMMENT '浅层/必需/情绪',
  scene_share   DECIMAL(4,3) DEFAULT NULL COMMENT '该场景占总销量估计占比 0~1，AI估计待人工校准',
  scene_share_reason VARCHAR(512) DEFAULT NULL,
  confidence    DECIMAL(4,3) DEFAULT NULL,
  status        VARCHAR(16)  NOT NULL DEFAULT 'pending_review'
                COMMENT 'pending_review/approved/rejected/needs_rework(闸门2=运营)',
  raw_json      TEXT,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_mk_asin (marketplace, asin),
  KEY idx_batch (batch_id),
  KEY idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


_GENERIC_WORDS = ("送礼", "礼物", "日常", "家用", "通用", "居家", "方便", "实用",
                  "多功能", "gift", "everyday", "general", "home use", "daily use")


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))


def _too_generic(scene: str, persona: str, task: str) -> bool:
    blob = f"{scene} {persona} {task}".lower()
    hits = sum(1 for w in _GENERIC_WORDS if w in blob)
    
    return hits >= 1 and len(blob) < 45


def _build_prompt(cands: List[Dict[str, Any]]) -> str:
    lines = []
    for i, c in enumerate(cands, 1):
        lines.append(
            f"{i}. ASIN={c['asin']} | 售价£{c.get('price')} | 月销{c.get('monthly_units')} | "
            f"类目路径: {c.get('node_label_path') or '未知'}\n   标题: {(c.get('title') or '')[:200]}"
        )
    items = "\n".join(lines)
    return f"""你是亚马逊英国站(Amazon UK)的消费洞察分析师。以下 {len(cands)} 个 ASIN 在英国站卖得不错。
对每一个，回答三个问题并给出估计：

1. scene 特定场景：它在【哪个具体场景】被使用？必须具体到"什么时间/什么地点/什么事件"，
   禁止"日常使用""家庭场景"这类宽泛描述。英国本地文化场景优先考虑
   （如 hen party、Sunday roast、allotment、赛马日、school uniform 规定等）。
2. persona 特定人群：【谁】在买？年龄段/角色/身份要具体，禁止"普通消费者"。
3. task 特定任务：买它是为了完成【什么任务】？用"动词+宾语+约束"表述
   （如"让不会表达的孩子指出自己的情绪"），这是后续横向找品的支点，必须精确。

另外：
4. maslow_level：需求层级，三选一：浅层 / 必需 / 情绪。
   "情绪"指买家愿意为情感价值多付钱（形象焦虑/仪式感/身份认同/愧疚补偿）。
5. scene_share：主场景占该 ASIN 总销量的估计占比（0~1 小数）。
   给出你的推理依据 scene_share_reason（一句话，比如从标题定位、类目、评论画像推断）。
6. confidence：你对整组判断的置信度（0~1）。

商品清单：
{items}

只输出 JSON 数组，不要多余文字。每个元素：
{{"asin":"...","scene":"...","persona":"...","task":"...","maslow_level":"浅层|必需|情绪",
"scene_share":0.35,"scene_share_reason":"...","confidence":0.8}}"""


def run_batch(engine: Engine, *, limit: int = 10, batch_id: str = "",
              dry_run: bool = False) -> Dict[str, Any]:
    ensure_table(engine)
    batch_id = batch_id or f"S2-{datetime.now():%Y%m%d-%H%M}"
    cands = load_candidates(engine, limit=limit, exclude_asins_in=TABLE)
    if not cands:
        return {"batch_id": batch_id, "processed": 0, "note": "无新候选"}
    if dry_run:
        print(_build_prompt(cands[:BATCH_CALL_SIZE]))
        return {"batch_id": batch_id, "processed": 0, "note": "dry-run 只打印 prompt"}

    from listing.services.ai_minimax import call_minimax

    done, flagged, failed = 0, 0, 0
    for i in range(0, len(cands), BATCH_CALL_SIZE):
        chunk = cands[i:i + BATCH_CALL_SIZE]
        prompt = _build_prompt(chunk)
        try:
            res = call_minimax(prompt, max_tokens=8192, temperature=0.4, timeout=300)
        except Exception as e:
            print(f"  [S2] LLM 调用失败({chunk[0]['asin']}...): {e}", file=sys.stderr)
            failed += len(chunk)
            continue
        log_llm(engine, batch_id=batch_id, stage="S2",
                ref_key=",".join(c["asin"] for c in chunk), ref_count=len(chunk),
                prompt=prompt, completion=res.get("text") or "",
                model=res.get("model"), usage=res.get("usage"))
        arr = parse_json_block(res.get("text") or "")
        if not isinstance(arr, list):
            print(f"  [S2] JSON 解析失败({chunk[0]['asin']}...)", file=sys.stderr)
            failed += len(chunk)
            continue
        by_asin = {str(o.get("asin")): o for o in arr if isinstance(o, dict)}
        with engine.begin() as conn:
            for c in chunk:
                o = by_asin.get(c["asin"])
                if not o:
                    failed += 1
                    continue
                scene = str(o.get("scene") or "")[:255]
                persona = str(o.get("persona") or "")[:255]
                task = str(o.get("task") or "")[:255]
                generic = _too_generic(scene, persona, task)
                if generic:
                    flagged += 1
                conn.execute(text(f"""
                    INSERT INTO {TABLE} (batch_id, source, marketplace, asin, title, price,
                        monthly_units, scene, persona, task, maslow_level, scene_share,
                        scene_share_reason, confidence, status, raw_json)
                    VALUES (:b,:src,'UK',:asin,:title,:price,:mu,:scene,:persona,:task,
                            :ml,:ss,:ssr,:conf,:st,:raw)
                    ON DUPLICATE KEY UPDATE batch_id=VALUES(batch_id), scene=VALUES(scene),
                        persona=VALUES(persona), task=VALUES(task),
                        maslow_level=VALUES(maslow_level), scene_share=VALUES(scene_share),
                        scene_share_reason=VALUES(scene_share_reason),
                        confidence=VALUES(confidence), status=VALUES(status),
                        raw_json=VALUES(raw_json)
                """), {
                    "b": batch_id, "src": c["source"], "asin": c["asin"],
                    "title": (c.get("title") or "")[:512], "price": c.get("price"),
                    "mu": c.get("monthly_units"),
                    "scene": scene, "persona": persona, "task": task,
                    "ml": str(o.get("maslow_level") or "")[:8],
                    "ss": o.get("scene_share"), "ssr": str(o.get("scene_share_reason") or "")[:512],
                    "conf": o.get("confidence"),
                    "st": "needs_rework" if generic else "pending_review",
                    "raw": json.dumps(o, ensure_ascii=False)[:60000],
                })
                done += 1
    return {"batch_id": batch_id, "processed": done, "too_generic": flagged, "failed": failed}


def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p_run = sub.add_parser("run")
    p_run.add_argument("--limit", type=int, default=10)
    p_run.add_argument("--batch-id", default="")
    p_run.add_argument("--dry-run", action="store_true")
    p_sum = sub.add_parser("summary")
    p_sum.add_argument("--batch-id", required=True)
    args = ap.parse_args(argv)
    engine = get_db_engine()
    if args.cmd == "run":
        res = run_batch(engine, limit=args.limit, batch_id=args.batch_id, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if args.cmd == "summary":
        print(json.dumps(batch_summary(engine, args.batch_id), ensure_ascii=False, default=str))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
