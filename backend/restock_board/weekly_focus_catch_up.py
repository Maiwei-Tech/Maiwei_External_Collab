"""Explicit weekly notification recovery; dry-run by default, never generates lists.

Run from backend: python -m restock_board.weekly_focus_catch_up --week YYYY-MM-DD
Add --send only after reviewing recipients and the complete preview.
"""
import argparse
import json
from datetime import datetime, date
from zoneinfo import ZoneInfo

from restock_board.weekly_focus import week_start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week", type=date.fromisoformat, required=True)
    parser.add_argument("--owner-id", type=int, action="append")
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if args.week != week_start(today):
        parser.error("Only the current week can be recovered; stale reminders must not be sent")
    import database
    if database.SessionLocal is None:
        from db_url import build_main_db_url
        database.init_db(build_main_db_url(charset=False))
    from database import SessionLocal
    from auth.models import User
    from messages.models import Message
    from portal.menu_access import require_any_menu
    from restock_board.weekly_focus_jobs import owner_ids
    from restock_board.weekly_focus_notifications import pending_for_owner, build_digest, notify_owner
    with SessionLocal() as db:
        ids = owner_ids(db)
    if args.owner_id:
        ids = [uid for uid in ids if uid in args.owner_id]
    for uid in ids:
        try:
            with SessionLocal() as db:
                user = db.get(User, uid)
                if not user or not user.is_active:
                    continue
                require_any_menu("amz_restock_workbench", "amz")(current_user=user, db=db)
                if args.send:
                    print(json.dumps({"owner_id": uid, "status": notify_owner(db, user, today=today, catch_up=True)}, ensure_ascii=False))
                    continue
                existing = db.query(Message).filter(Message.title.startswith(
                    f"【本周待判断】{args.week:%Y-%m-%d} · "), Message.recipient_type == "user").all()
                receipt = next((m for m in existing if m.recipient_ids == [uid]), None)
                if receipt:
                    status = "sent" if receipt.feishu_pushed_at else "unconfirmed-do-not-resend"
                    print(json.dumps({"owner_id": uid, "status": status}))
                    continue
                rows = pending_for_owner(db, user)
                title, content, path = build_digest(user, rows, today)
                print(json.dumps({"owner_id": uid, "name": user.full_name,
                    "pending": len(rows), "title": title, "content": content,
                    "path": path, "status": "preview" if rows else "empty"}, ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"owner_id": uid, "status": "failed", "error_type": type(exc).__name__}))


if __name__ == "__main__":
    main()
