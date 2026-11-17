"""Explicit operator command: python -m listing.reconcile_lingxing --help."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from listing.services.lingxing_reconcile import apply_plan, build_plan, load_scope


def main():
    parser = argparse.ArgumentParser(description="Verify a bounded developer scope against Lingxing; default read-only")
    parser.add_argument("--developer", action="append", required=True)
    parser.add_argument("--report", type=Path, required=True, help="New local JSON file for evidence and pre-change backup")
    parser.add_argument("--apply", action="store_true", help="Write verification markers, never delete product history")
    parser.add_argument("--actor", help="Required audit identity when applying")
    args = parser.parse_args()
    if args.apply and not args.actor:
        parser.error("--apply requires --actor")
    if args.report.exists():
        parser.error("Report path already exists; choose a new file")
    from listing.db import get_db_engine
    from supply_chain.registration_gateway import Gateway

    engine = get_db_engine()
    rows = load_scope(engine, developers=args.developer)
    if not rows:
        print(json.dumps({"updated": 0, "reason": "empty_scope"}))
        return
    plan = build_plan(rows, Gateway())
    args.report.parent.mkdir(parents=True, exist_ok=True)
    
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(plan, stream, ensure_ascii=False, indent=2, default=str)
    result = apply_plan(engine, plan, actor=args.actor) if args.apply else {"dry_run": True, "counts": plan["counts"]}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
