"""选品五套系统 — S5 交付物之二：套娃自动广告结构生成器。

黄老师最强调的干货：
  常规做法：出价 0.3 建一个 AUTO 组
  套娃做法：0.01/0.02/…/0.30 建 30 个 AUTO 组，组名=出价；
  跑 7~14 天后逐层否词 —— 第 k 层否掉第 1..k-1 层已跑出曝光的词，
  结果每个词被锚定在【最低有曝光的出价】。
  ※对方数据：一天 $200 的自动广告最多只需 $60。

本模块只产【结构】（JSON，可转 Bulk 或走 API），不直接下发 ——
下发走 mwkj2 现有 Bulk→API 通道，且必须先过人工确认。
逐层否词依赖跑出来的 search term report，属运营期任务，这里同时产出规则说明。

纯本地计算，不花 token。

用法：python -m listing.services.ad_nesting gen --sku SKU --asin B0XXXX \
        [--bid-min 0.01] [--bid-max 0.30] [--budget 1.0] [--out FILE.json]
"""
from __future__ import annotations

import sys
import json
import argparse
from datetime import datetime
from typing import Any, Dict, List


def build_nesting(*, sku: str, asin: str, bid_min: float = 0.01, bid_max: float = 0.30,
                  step: float = 0.01, daily_budget: float = 1.0) -> Dict[str, Any]:
    n = int(round((bid_max - bid_min) / step)) + 1
    groups: List[Dict[str, Any]] = []
    for i in range(n):
        bid = round(bid_min + i * step, 2)
        name = f"{sku}-NEST-{bid:.2f}"
        groups.append({
            "campaign_name": name,
            "ad_group_name": name,
            "campaign_type": "SP-AUTO",
            "targeting": "AUTO",
            "daily_budget": daily_budget,
            "default_bid": bid,          
            "state": "PAUSED",           
            "sku": sku, "asin": asin,
            "layer": i + 1,
        })
    negation_rules = {
        "when": "上线后第 7~14 天起，每周一次",
        "rule": "第 k 层组，把第 1..k-1 层【已产生曝光】的 search term 加为否定精准",
        "effect": "每个词沉到最低有曝光的出价层；高层只接住低层接不到的词",
        "source": "search term report（SP v3 report API，mwkj2 已有拉取通道）",
        "note": "0.01 层不否任何词，预算可开满",
    }
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sku": sku, "asin": asin,
        "groups": groups, "group_count": n,
        "total_daily_budget": round(n * daily_budget, 2),
        "negation_rules": negation_rules,
        "rollout_note": "对照验证：同店留一个常规 0.30 单组 AUTO 做对照，两周比总花费/总转化",
    }


def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("gen")
    p.add_argument("--sku", required=True)
    p.add_argument("--asin", required=True)
    p.add_argument("--bid-min", type=float, default=0.01)
    p.add_argument("--bid-max", type=float, default=0.30)
    p.add_argument("--budget", type=float, default=1.0)
    p.add_argument("--out", default="")
    args = ap.parse_args(argv)
    if args.cmd == "gen":
        res = build_nesting(sku=args.sku, asin=args.asin, bid_min=args.bid_min,
                            bid_max=args.bid_max, daily_budget=args.budget)
        out = json.dumps(res, ensure_ascii=False, indent=1)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(out)
            print(f"written: {args.out} ({res['group_count']} groups, "
                  f"total budget {res['total_daily_budget']}/day)")
        else:
            print(out)
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
