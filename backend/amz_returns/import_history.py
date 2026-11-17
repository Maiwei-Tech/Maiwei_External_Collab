"""Explicit one-time receipt import. Default is a dry run; never invoked by startup."""
import argparse
import hashlib
import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from .models import ReturnsDelivery


def entry(source, shop, params, receipt, status):
    try:
        first = date.fromisoformat(params["start"][:10])
        last = date.fromisoformat(params["through"]) if params.get("through") else date.fromisoformat(params["end_exclusive"][:10])-timedelta(days=1)
        if first > last:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        first, last, status = date(1, 1, 1), date(9999, 12, 31), "blocked"
    return dict(id=hashlib.sha256(source.encode()).hexdigest()[:32], shop=shop, start=first.isoformat(), end=last.isoformat(), status=status, request_uuid="", origin="legacy-import", receipt={"source_sha256": hashlib.sha256(source.encode()).hexdigest(), "message_id": str(receipt.get("message_id", ""))[:100]})


def collect(sqlite_path, legacy_directory):
    rows = []
    if sqlite_path:
        source = Path(sqlite_path).resolve()
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as db:
            for (payload,) in db.execute("SELECT payload FROM jobs"):
                job = json.loads(payload)
                if job.get("status") not in ("SENT", "SENDING", "SEND_UNKNOWN") and not job.get("receipt"):
                    continue
                params = job["params"]
                shop = params["shop"]
                receipt = job.get("receipt") or {}
                rows.append(entry("sqlite:"+str(job["id"]), shop, params, receipt, "sent" if job.get("status") == "SENT" else "unknown"))
    if legacy_directory:
        root = Path(legacy_directory).resolve()
        if not root.is_dir():
            raise ValueError("旧回执目录不存在")
        for path in root.rglob("飞书发送回执.json"):
            folders = [x for x in path.relative_to(root).parts if re.fullmatch(r"[A-Z]{1,4}[0-9]+-(UK|AU|DE)_退货分析", x)]
            if len(folders) != 1:
                raise ValueError("旧回执无法匹配店铺，请人工核对：" + str(path))
            shop = folders[0].removesuffix("_退货分析")
            status, receipts, params = "sent", [], {}
            try:
                receipts = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(receipts, list) or any(not isinstance(x, dict) for x in receipts):
                    raise ValueError
                if not receipts:
                    continue
                params = json.loads(path.with_name("amazon_report_state.json").read_text(encoding="utf-8-sig"))
            except (ValueError, OSError):
                status = "blocked"
            rows.append(entry("file:"+path.relative_to(root).as_posix(), shop, params, receipts[0] if isinstance(receipts, list) and receipts and isinstance(receipts[0], dict) else {}, status))
    return rows


def apply(db, rows):
    for row in rows:
        existing = db.get(ReturnsDelivery, row["id"])
        if existing is None:
            db.add(ReturnsDelivery(**row))
        elif existing.shop != row["shop"] or existing.start != row["start"] or existing.end != row["end"]:
            raise ValueError("历史记录发生变化，请人工核对，不覆盖旧回执")
    db.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", help="旧系统停止后导出的 SQLite 一致性副本")
    parser.add_argument("--legacy-directory", help="旧命令行退货分析文件根目录")
    parser.add_argument("--apply", action="store_true", help="显式写入 Portal；缺省只输出核对清单")
    args = parser.parse_args()
    if not args.sqlite and not args.legacy_directory:
        parser.error("至少提供一种历史来源；上线前必须核对两类来源")
    rows = collect(args.sqlite, args.legacy_directory)
    print(json.dumps([{"shop": x["shop"], "start": x["start"], "end": x["end"], "status": x["status"]} for x in rows], ensure_ascii=False, indent=2))
    if args.apply:
        from database import SessionLocal
        with SessionLocal() as db:
            apply(db, rows)
    else:
        print("DRY RUN: 未写入数据库")


if __name__ == "__main__":
    main()
