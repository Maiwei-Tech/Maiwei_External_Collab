"""See the collaboration README for environment and data scope."""
import argparse
import asyncio
import json
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .growth_cards import build_cards
from .growth_ranks import enrich
from .growth_sources import collect, configured_shops
from .weekly_rules import CN_TZ


def readonly_engine(url):
    args = {"connect_timeout": 5}
    if make_url(url).get_backend_name() == "postgresql":
        args["options"] = "-c statement_timeout=5000 -c default_transaction_read_only=on"
    else:
        args.update(read_timeout=8, write_timeout=8, init_command="SET SESSION TRANSACTION READ ONLY")
    return create_engine(url, poolclass=NullPool, connect_args=args)


async def preview(portal, business, shop, run_date, now, portal_url):
    if run_date > now.astimezone(CN_TZ).date():
        raise ValueError("不能试跑未来日期")
    with Session(portal) as db, business.connect() as conn:
        selected = configured_shops(db, shop)[0]
        result, auth = collect(db, conn, selected, run_date, now)
    await enrich(result, auth)
    person = result["route"].get("person") or "待核实运营"
    return {"mode": "preview_only", "generated_at": now.isoformat(), "bot": "雅典娜",
            "recipient": person, "result": result,
            "cards": build_cards(person, run_date, [result], portal_url)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop", required=True)
    parser.add_argument("--run-date", type=date.fromisoformat, default=datetime.now(CN_TZ).date())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from config import config
    from db_url import build_board_db_url, build_main_db_url

    portal, business = readonly_engine(build_main_db_url()), readonly_engine(build_board_db_url(charset=True))
    try:
        output = asyncio.run(preview(portal, business, args.shop, args.run_date, datetime.now(CN_TZ),
                                    (config.get("app") or {}).get("portal_base_url", "")))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"shop": args.shop, "matches": len(output["result"]["alerts"]),
                          "cards": len(output["cards"]), "ranking_missing": output["result"]["rank_missing_count"],
                          "problem": output["result"].get("problem"), "output": str(args.output)}, ensure_ascii=True))
    finally:
        portal.dispose()
        business.dispose()


if __name__ == "__main__":
    main()
