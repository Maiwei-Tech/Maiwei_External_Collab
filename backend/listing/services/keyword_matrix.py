"""选品五套系统 — S5 交付物之一：150 核心关键词（15 维度 × 10 词）。

现有 ABA 万词捡漏是"从词找品"；这里是反过来 —— 品定了之后，把
产品/定价/人群/场景/任务全部描述给 AI，按 15 个维度各出 10 个词。
埋到：标题、描述、A+、广告。

用法：python -m listing.services.keyword_matrix gen --lateral-id 123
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
from listing.services.selection_ledger import log_llm, parse_json_block

TABLE = "selection_keyword_matrix"

DIMENSIONS = [
    "场景词", "人群词", "任务词", "产品属性词", "材质词", "尺寸规格词",
    "风格词", "场合节日词", "情绪利益词", "问题解决词", "同义变体词",
    "长尾修饰词", "高转化意图词", "低频精准词", "竞品替代词",
]

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  lateral_id  BIGINT NOT NULL,
  batch_id    VARCHAR(64) NOT NULL,
  matrix_json MEDIUMTEXT NOT NULL COMMENT '{{维度: [10词]}} × 15',
  word_count  INT DEFAULT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_lateral (lateral_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))


def generate(engine: Engine, lateral_id: int, *, batch_id: str = "") -> Dict[str, Any]:
    ensure_table(engine)
    batch_id = batch_id or f"S5-{datetime.now():%Y%m%d-%H%M}"
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT l.*, w.suggested_price, p.scene, p.persona, p.task
            FROM selection_lateral_candidates l
            LEFT JOIN selection_wtp_pricing w ON w.lateral_id = l.id
            LEFT JOIN selection_demand_persona p ON p.id = l.persona_id
            WHERE l.id = :id
        """), {"id": lateral_id}).mappings().first()
    if not row:
        return {"error": f"lateral_id {lateral_id} 不存在"}

    dims = "、".join(DIMENSIONS)
    prompt = f"""为一个即将在 Amazon UK 上架的产品生成 150 个核心关键词（英文）。

产品概念: {row['concept_en']} ({row['concept_cn']})
计划售价: £{row.get('suggested_price') or row.get('est_wtp_high')}
特定场景: {row.get('scene')}
特定人群: {row.get('persona')}
特定任务: {row.get('task')}
已知搜索词: {row.get('keywords_en')}

按以下 15 个维度，每个维度正好 10 个词/短语（英式拼写，英国消费者真实搜索习惯）：
{dims}

只输出 JSON 对象，键=维度中文名，值=10 个英文词的数组。"""

    from listing.services.ai_minimax import call_minimax
    res = call_minimax(prompt, max_tokens=8192, temperature=0.5, timeout=300)
    log_llm(engine, batch_id=batch_id, stage="S5", ref_key=f"lateral:{lateral_id}",
            prompt=prompt, completion=res.get("text") or "",
            model=res.get("model"), usage=res.get("usage"))
    obj = parse_json_block(res.get("text") or "")
    if not isinstance(obj, dict):
        return {"error": "JSON 解析失败"}
    count = sum(len(v) for v in obj.values() if isinstance(v, list))
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {TABLE} (lateral_id, batch_id, matrix_json, word_count)
            VALUES (:lid, :b, :mj, :n)
            ON DUPLICATE KEY UPDATE matrix_json=VALUES(matrix_json),
                word_count=VALUES(word_count), batch_id=VALUES(batch_id)
        """), {"lid": lateral_id, "b": batch_id,
               "mj": json.dumps(obj, ensure_ascii=False), "n": count})
    return {"lateral_id": lateral_id, "word_count": count,
            "dims": {k: len(v) for k, v in obj.items() if isinstance(v, list)}}


def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p_gen = sub.add_parser("gen")
    p_gen.add_argument("--lateral-id", type=int, required=True)
    p_gen.add_argument("--batch-id", default="")
    args = ap.parse_args(argv)
    if args.cmd == "gen":
        print(json.dumps(generate(get_db_engine(), args.lateral_id,
                                  batch_id=args.batch_id), ensure_ascii=False))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
