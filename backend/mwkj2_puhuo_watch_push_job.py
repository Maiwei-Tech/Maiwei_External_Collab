
"""铺货预警 周推送(独立脚本)。

供 PM2 **每周一 08:30** 调用一次:
    <venv-python> backend/mwkj2_puhuo_watch_push_job.py

按负责人分组,各发各的;无人需要介入则不发(防打扰)。
只读业务库 + 发飞书消息,不写库、不消费队列、不注册 scheduler。

收件链路:负责人中文名 → portal User.full_name → username(手机号) → 飞书 user_id。
"""
import os
import sys
import traceback
from collections import defaultdict
from datetime import date, datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "mwkj2_api"))


def _is_scheduled_run(now: datetime) -> bool:
    return now.weekday() == 0 and now.hour == 8 and 25 <= now.minute <= 40


def main(*, force: bool = False) -> int:
    now = datetime.now()
    if not force and not _is_scheduled_run(now):
        print(f"[puhuo-watch-push] {now:%Y-%m-%d %H:%M} 非周一 08:30 时段，跳过初始启动")
        return 0

    from config import config
    from db_url import build_main_db_url
    import database

    database.init_db(build_main_db_url(config["database"], charset=False))
    db = database.SessionLocal()
    try:
        from auth.models import User
        from feishu.service import send_post
        from feishu.ops_client import EXPECTED_BOT_NAME, get_ops_client
        from feishu.user_map import get_feishu_uid
        from mwkj2_api import inventory_router as ir

        ops_client = get_ops_client()
        print(f"[puhuo-watch-push] sender={EXPECTED_BOT_NAME}")

        today = date.today()
        eng = ir._get_engine()
        with ir.connect_with_retry(eng) as conn:
            as_of = ir._scorecard_data_as_of(conn, today)
            monthly = [dict(r) for r in conn.execute(ir.text(f"""
                SELECT operator_name, `year`, `month`, profit_cny, assess_month
                FROM {ir.OPERATOR_SCORE_MONTHLY_TABLE}
            """)).mappings().all()]

        operators = ir._compute_operator_scorecard(
            None, today, ir._fetch_exam_total_scores(db), db
        )
        rows = ir._build_watchlist(operators, monthly, as_of)

        by_leader = defaultdict(list)
        for r in rows:
            if r.get("leader"):
                by_leader[r["leader"]].append(r)

        sent = skipped = 0
        for leader, group in by_leader.items():
            post = ir._watch_push_post(leader, group, ir._fmt_date(as_of))
            if post is None:
                skipped += 1
                continue
            users = db.query(User).filter(User.full_name == leader, User.is_active.is_(True)).all()
            if len(users) > 1:
                print(f"[puhuo-watch-push] 跳过 {leader}: 找到 {len(users)} 个同名用户,无法确认收件人")
                skipped += 1
                continue
            user = users[0] if users else None
            uid = get_feishu_uid(user.username) if user else None
            if not uid:
                print(f"[puhuo-watch-push] 跳过 {leader}: 未解析到飞书 user_id")
                skipped += 1
                continue
            try:
                result = send_post(
                    uid,
                    {"title": post["title"], "content": post["content"]},
                    client=ops_client,
                )
                if not result.get("ok"):
                    raise RuntimeError(result.get("error") or "飞书返回发送失败")
                sent += 1
            except Exception as exc:
                print(f"[puhuo-watch-push] 发送失败 {leader}: {exc!r}")
                skipped += 1
        print(f"[puhuo-watch-push] {today} sent={sent} skipped={skipped}")
        return 0
    except Exception as exc:
        print(f"[puhuo-watch-push] FAILED: {exc!r}\n{traceback.format_exc()}")
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main(force="--force" in sys.argv[1:]))
