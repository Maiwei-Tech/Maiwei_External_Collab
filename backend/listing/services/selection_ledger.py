"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import json
from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLE = "selection_token_ledger"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  batch_id      VARCHAR(64)  NOT NULL,
  stage         VARCHAR(8)   NOT NULL COMMENT 'S2/S3/S4/S5',
  ref_key       VARCHAR(255) NOT NULL COMMENT 'asin 或候选标识；批量调用为逗号串',
  ref_count     INT          NOT NULL DEFAULT 1 COMMENT '本次调用覆盖几个候选（分摊用）',
  model         VARCHAR(64)  DEFAULT NULL,
  prompt_tokens     INT      DEFAULT NULL,
  completion_tokens INT      DEFAULT NULL,
  estimated     TINYINT      NOT NULL DEFAULT 0 COMMENT '1=字符估算,0=API返回usage',
  cost_cny      DECIMAL(10,4) DEFAULT NULL,
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_batch (batch_id),
  KEY idx_stage (stage)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))


def estimate_tokens(s: str) -> int:
    if not s:
        return 0
    cn = len(re.findall(r"[一-鿿]", s))
    other = len(s) - cn
    return int(cn * 0.6 + other / 3.8)


def log_llm(
    engine: Engine,
    *,
    batch_id: str,
    stage: str,
    ref_key: str,
    ref_count: int = 1,
    prompt: str = "",
    completion: str = "",
    model: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
) -> None:
    """usage 优先取 API 真实值（MiniMax OpenAI-compatible: prompt_tokens/completion_tokens）。"""
    if usage and (usage.get("prompt_tokens") or usage.get("completion_tokens")):
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        est = 0
    else:
        pt = estimate_tokens(prompt)
        ct = estimate_tokens(completion)
        est = 1
    cost = None
    try:
        pin = os.environ.get("SELECTION_PRICE_IN_CNY_PER_M")
        pout = os.environ.get("SELECTION_PRICE_OUT_CNY_PER_M")
        if pin and pout:
            cost = round(pt * float(pin) / 1e6 + ct * float(pout) / 1e6, 4)
    except (TypeError, ValueError):
        cost = None
    ensure_table(engine)
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {TABLE} (batch_id, stage, ref_key, ref_count, model,
                                 prompt_tokens, completion_tokens, estimated, cost_cny)
            VALUES (:b, :s, :r, :n, :m, :pt, :ct, :e, :c)
        """), {"b": batch_id, "s": stage, "r": ref_key[:255], "n": ref_count,
               "m": model, "pt": pt, "ct": ct, "e": est, "c": cost})


def batch_summary(engine: Engine, batch_id: str) -> Dict[str, Any]:
    """回答"这一批选品花了多少 token / 单品多少"。"""
    ensure_table(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT stage, COUNT(*) calls, SUM(ref_count) refs,
                   SUM(prompt_tokens) pt, SUM(completion_tokens) ct,
                   SUM(cost_cny) cost, MAX(estimated) any_est
            FROM {TABLE} WHERE batch_id = :b GROUP BY stage ORDER BY stage
        """), {"b": batch_id}).mappings().all()
    stages = [dict(r) for r in rows]
    total_refs = sum(int(r["refs"] or 0) for r in stages)
    total_tokens = sum(int(r["pt"] or 0) + int(r["ct"] or 0) for r in stages)
    total_cost = sum(float(r["cost"]) for r in stages if r["cost"] is not None)
    return {
        "batch_id": batch_id,
        "stages": stages,
        "total_tokens": total_tokens,
        "total_cost_cny": round(total_cost, 4) if total_cost else None,
        "per_candidate_tokens": round(total_tokens / total_refs) if total_refs else None,
        "per_candidate_cost_cny": round(total_cost / total_refs, 4) if (total_cost and total_refs) else None,
    }


def parse_json_block(raw: str):
    """LLM 输出里抠 JSON（对象或数组），失败返 None。"""
    if not raw:
        return None
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    if m:
        raw = m.group(1)
    for pat in (r"\[[\s\S]*\]", r"\{[\s\S]*\}"):
        m = re.search(pat, raw)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None
