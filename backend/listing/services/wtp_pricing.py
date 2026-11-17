"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import sys
import json
import argparse
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.db import get_db_engine

TABLE = "selection_wtp_pricing"
LATERAL_TABLE = "selection_lateral_candidates"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id             BIGINT AUTO_INCREMENT PRIMARY KEY,
  lateral_id     BIGINT NOT NULL,
  batch_id       VARCHAR(64) NOT NULL,
  wtp_low        DECIMAL(10,2) DEFAULT NULL,
  wtp_high       DECIMAL(10,2) DEFAULT NULL,
  suggested_price DECIMAL(10,2) DEFAULT NULL,
  price_note     VARCHAR(255) DEFAULT NULL COMMENT '禁区回避/生死线等调价说明',
  fba_fee_est    DECIMAL(10,2) DEFAULT NULL,
  cost_ceiling_cny DECIMAL(10,2) DEFAULT NULL
                 COMMENT '毛利率>=20%时 采购+头程+包装+国内运费 的总上限',
  margin_target  DECIMAL(4,3) NOT NULL DEFAULT 0.200,
  formula_json   VARCHAR(1024) DEFAULT NULL,
  status         VARCHAR(24) NOT NULL DEFAULT 'pending_sourcing'
                 COMMENT 'pending_sourcing(待采购比价=闸门4)/rejected_low_wtp',
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_lateral (lateral_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


_FBA_LOW = float(os.environ.get("SELECTION_FBA_FEE_LOWPRICE", "1.73"))
_FBA_STD = float(os.environ.get("SELECTION_FBA_FEE_STANDARD", "2.10"))
_FX = float(os.environ.get("SELECTION_FX_CNY_GBP", "9"))
_MARGIN = float(os.environ.get("SELECTION_MARGIN_TARGET", "0.20"))

DEAD_ZONE = (9.99, 11.98)   
HARD_FLOOR = 8.0            


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))


def _snap99(p: float) -> float:
    """向下贴到 x.99（亚马逊心理价位）。"""
    import math
    v = math.floor(p) - 0.01
    return round(v if v >= 0.99 else 0.99, 2)


def pick_price(wtp_low: Optional[float], wtp_high: Optional[float]) -> Dict[str, Any]:
    """统一规则：取 WTP 区间 75 分位（吃溢价、不押 AI 估计的最大值），
    贴 x.99，再套两条硬规则（生死线 / 低价档禁区）。"""
    if not wtp_high or wtp_high <= 0:
        return {"price": None, "note": "无WTP区间"}
    lo = float(wtp_low or 0)
    hi = float(wtp_high)
    if hi < HARD_FLOOR:
        return {"price": None, "note": f"WTP上限£{hi}<生死线£{HARD_FLOOR},UK铺货实证此价位带毛利活不下来"}
    p = _snap99(lo + 0.75 * (hi - lo))
    note = "WTP区间75分位"
    if DEAD_ZONE[0] <= p <= DEAD_ZONE[1]:
        if hi >= 12.99:
            p, note = 12.99, "75分位落9.99~11.98禁区,上跳£12.99(零负毛利带)"
        else:
            p, note = 9.98, "75分位落禁区且WTP不够上跳,贴低价档天花板£9.98(省FBA费£0.30~0.38)"
    if p < HARD_FLOOR and hi >= HARD_FLOOR:
        p, note = _snap99(hi), f"75分位低于生死线£{HARD_FLOOR},取WTP上限"
    return {"price": p, "note": note}


def cost_ceiling(price: float, *, margin: float = _MARGIN) -> Dict[str, Any]:
    fba = _FBA_LOW if price < 9.99 else _FBA_STD
    commission = 0.15 * price
    withdrawal = 0.02 * (fba + commission)
    vat = 0.17 * price
    net = price - fba - commission - withdrawal - vat
    ceiling = _FX * (net - margin * price)
    return {"fba": fba, "net_gbp": round(net, 2), "ceiling_cny": round(ceiling, 2),
            "formula": {"price": price, "fba": fba, "commission": round(commission, 2),
                        "withdrawal": round(withdrawal, 2), "vat": round(vat, 2),
                        "fx": _FX, "margin_target": margin}}


def run_batch(engine: Engine, *, limit: int = 20, batch_id: str = "") -> Dict[str, Any]:
    ensure_table(engine)
    batch_id = batch_id or f"S4-{datetime.now():%Y%m%d-%H%M}"
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT l.id, l.est_wtp_low, l.est_wtp_high
            FROM {LATERAL_TABLE} l
            WHERE l.status = 'pending_review'
              AND l.dedup_status IN ('new', 'in_pool')  -- in_pool=外部有人卖,是需求验证不是排除项;we_sell_it 才跳过
              AND l.excluded_reason IS NULL
              AND l.id NOT IN (SELECT lateral_id FROM {TABLE})
            ORDER BY FIELD(l.maslow_level,'情绪','必需','浅层'), l.capture_est_units DESC
            LIMIT :lim
        """), {"lim": limit}).mappings().all()
    if not rows:
        return {"batch_id": batch_id, "priced": 0, "note": "无待定价横向候选"}
    priced, rejected = 0, 0
    with engine.begin() as conn:
        for r in rows:
            pick = pick_price(r["est_wtp_low"], r["est_wtp_high"])
            if pick["price"] is None:
                rejected += 1
                conn.execute(text(f"""
                    INSERT INTO {TABLE} (lateral_id, batch_id, wtp_low, wtp_high,
                        price_note, status) VALUES (:lid,:b,:wl,:wh,:note,'rejected_low_wtp')
                """), {"lid": r["id"], "b": batch_id, "wl": r["est_wtp_low"],
                       "wh": r["est_wtp_high"], "note": pick["note"]})
                continue
            cc = cost_ceiling(pick["price"])
            conn.execute(text(f"""
                INSERT INTO {TABLE} (lateral_id, batch_id, wtp_low, wtp_high,
                    suggested_price, price_note, fba_fee_est, cost_ceiling_cny,
                    margin_target, formula_json)
                VALUES (:lid,:b,:wl,:wh,:p,:note,:fba,:cc,:m,:fj)
            """), {"lid": r["id"], "b": batch_id, "wl": r["est_wtp_low"],
                   "wh": r["est_wtp_high"], "p": pick["price"], "note": pick["note"],
                   "fba": cc["fba"], "cc": cc["ceiling_cny"], "m": _MARGIN,
                   "fj": json.dumps(cc["formula"], ensure_ascii=False)})
            priced += 1
    return {"batch_id": batch_id, "priced": priced, "rejected_low_wtp": rejected}


def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p_run = sub.add_parser("run")
    p_run.add_argument("--limit", type=int, default=20)
    p_run.add_argument("--batch-id", default="")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        print(json.dumps(run_batch(get_db_engine(), limit=args.limit,
                                   batch_id=args.batch_id), ensure_ascii=False))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
