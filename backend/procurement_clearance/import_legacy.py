"""Explicit, idempotent import of this module's pre-history file indexes for one owner.

Run manually: python -m procurement_clearance.import_legacy --user-id <portal-user-id>
No DDL, worker, external calls, or other owners' directories are involved.
"""
import argparse
import hashlib
import json
import uuid
from datetime import datetime

from procurement_clearance import storage, records
from procurement_clearance.models import ClearanceConversion


def import_owner(uid):
    count = 0
    for path in (storage.root() / str(int(uid))).glob("*/result.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        run_id = str(uuid.UUID(path.parent.name))
        if data["id"] != run_id:
            raise ValueError("历史记录ID与目录不符")
        with records.SessionLocal() as db:
            if db.query(ClearanceConversion).filter_by(id=run_id).first():
                continue
            for key in storage.LABELS:
                if not (path.parent / f"{key}.xlsx").is_file():
                    raise ValueError("历史记录缺少产物文件")
            created = datetime.fromisoformat(data["createdAt"])
            def fingerprint(name):
                source = path.parent / name
                return hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else ""
            db.add(ClearanceConversion(id=run_id, user_id=uid, created_at=created, completed_at=created,
                status="succeeded", inventory_name="历史库存文件（原文件名未记录）", prices_name="历史均价文件（原文件名未记录）",
                inventory_sha256=fingerprint("inventory.xlsx"), prices_sha256=fingerprint("prices.xlsx"),
                overrides={}, summary=data["summary"], files=data["files"], issues_count=len(data["issues"]), error=""))
            db.commit()
            count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, required=True)
    args = parser.parse_args()
    from config import config
    from database import init_db
    from db_url import build_main_db_url
    init_db(build_main_db_url(config["database"], charset=False))
    print(f"Imported {import_owner(args.user_id)} legacy records")
