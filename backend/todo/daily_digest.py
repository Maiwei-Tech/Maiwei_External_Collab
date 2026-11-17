"""Todo 每日推送(飞书 8:30 CST)。

被 `scheduler.py` 的 cron job 调用,也被 `todo/router.py` 的 admin
`POST /api/todos/daily-digest/run` 端点调用(手动 / dry_run 测试)。

内容:
- 🔴 已过期:`due_at < now` 且 `status='pending'`
- 🟡 今日截止:`due_at` 在 [now, 今天 23:59] 且 `status='pending'`
- ⚪ 无截止时间:`due_at` 为空且 `status='pending'`

策略:
- 三组都空 → **不发**(除非 target_user_id 测试,要看空状态)
- 发送前实时核验雅典娜身份；失败不回退其他应用
- 没绑飞书 user_id → 跳过 + log
- 单个用户失败 → 不阻断剩余;最后 log 一行统计

时区:服务器在 +08(中国),代码用 `datetime.now()`(naive) 即北京时间。
"""
from datetime import datetime
from typing import List, Optional, Dict, Any

from sqlalchemy.orm import Session

from config import config
from auth.models import User
from todo.models import Todo, TodoList
from feishu.service import send_post
from feishu.client import get_verified_athena_client
from feishu.user_map import get_feishu_uid




def humanize_overdue(due_at: datetime, now: datetime) -> str:
    """已过期文案:'昨天 18:00 · 已逾期 15 小时' / '3 天前 09:00 · 已逾期 3 天'。

    日历差(`date()` 减法)而不是 `timedelta.days`,后者在 <24h 但跨日时为 0,
    会把昨晚的 due_at 当成今天显示。
    """
    delta = now - due_at
    cal_days = (now.date() - due_at.date()).days
    total_sec = delta.total_seconds()
    if cal_days == 0:
        hours = int(total_sec // 3600)
        if hours >= 1:
            return f"今天 {due_at.strftime('%H:%M')} · 已逾期 {hours} 小时"
        minutes = max(1, int(total_sec // 60))
        return f"今天 {due_at.strftime('%H:%M')} · 已逾期 {minutes} 分钟"
    if cal_days == 1:
        hours_late = int(total_sec // 3600)
        return f"昨天 {due_at.strftime('%H:%M')} · 已逾期 {hours_late} 小时"
    return f"{cal_days} 天前 {due_at.strftime('%H:%M')} · 已逾期 {cal_days} 天"


def humanize_today(due_at: datetime, now: datetime) -> str:
    """今日截止文案:'今天 18:00' / 紧迫时附剩余 '今天 18:00(剩 2 小时)'。"""
    if due_at < now:
        return humanize_overdue(due_at, now)  
    remaining = (due_at - now).total_seconds()
    if remaining < 3600:
        minutes = max(1, int(remaining // 60))
        return f"今天 {due_at.strftime('%H:%M')}(剩 {minutes} 分钟)"
    if remaining < 4 * 3600:
        hours = int(remaining // 3600)
        return f"今天 {due_at.strftime('%H:%M')}(剩 {hours} 小时)"
    return f"今天 {due_at.strftime('%H:%M')}"




def query_overdue(db: Session, user_id: int) -> List[Todo]:
    now = datetime.now()
    return (
        db.query(Todo)
        .filter(
            Todo.user_id == user_id,
            Todo.status == 'pending',
            Todo.due_at.isnot(None),
            Todo.due_at < now,
        )
        .order_by(Todo.due_at.asc())
        .all()
    )


def query_today_due(db: Session, user_id: int) -> List[Todo]:
    now = datetime.now()
    today_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    return (
        db.query(Todo)
        .filter(
            Todo.user_id == user_id,
            Todo.status == 'pending',
            Todo.due_at.isnot(None),
            Todo.due_at >= now,
            Todo.due_at <= today_end,
        )
        .order_by(Todo.due_at.asc())
        .all()
    )


def query_no_due(db: Session, user_id: int) -> List[Todo]:
    """无截止时间的 pending todo,按 created_at 倒序(新建在前)。"""
    return (
        db.query(Todo)
        .filter(
            Todo.user_id == user_id,
            Todo.status == 'pending',
            Todo.due_at.is_(None),
        )
        .order_by(Todo.created_at.desc())
        .all()
    )


def query_list_map(db: Session, user_id: int) -> Dict[int, str]:
    """{list_id: name} — 用于在 todo 行显示所属清单名。"""
    rows = db.query(TodoList).filter(TodoList.user_id == user_id).all()
    return {l.id: l.name for l in rows}




def _list_md_block(
    todos: List[Todo],
    list_map: Dict[int, str],
    humanize_fn,
    now: datetime,
) -> str:
    """把一组 todo 拼成一段 md 有序列表文本(`1. item\\n2. item\\n...`)。

    飞书 post 富文本的 md 标签会把 `N.` 前缀渲染成真有序列表(自动对齐 / 缩进),
    每组(已过期 / 今日截止)各自从 1 开始编号。每行:
    `**标题**  ·  *清单名*  ·  *时间文案*`。
    """
    lines: List[str] = []
    for idx, t in enumerate(todos, start=1):
        list_name = list_map.get(t.list_id)
        time_text = humanize_fn(t.due_at, now)
        suffix_parts: List[str] = []
        if list_name:
            suffix_parts.append(f"*{list_name}*")
        suffix_parts.append(f"*{time_text}*")
        suffix = "  ·  ".join(suffix_parts)
        lines.append(f"{idx}. **{t.title}**  ·  {suffix}")
    return "\n".join(lines)


_WEEKDAY_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _no_due_list_md_block(todos: List[Todo], list_map: Dict[int, str]) -> str:
    """无截止 todo 拼有序列表 — 只显示标题 + 清单(没时间信息)。"""
    lines: List[str] = []
    for idx, t in enumerate(todos, start=1):
        list_name = list_map.get(t.list_id)
        if list_name:
            lines.append(f"{idx}. **{t.title}**  ·  *{list_name}*")
        else:
            lines.append(f"{idx}. **{t.title}**")
    return "\n".join(lines)


def build_post_content(
    overdue_items: List[Todo],
    today_items: List[Todo],
    no_due_items: List[Todo],
    list_map: Dict[int, str],
    public_url: str,
    now: datetime,
) -> Dict[str, Any]:
    """组装 post 富文本 zh_cn dict(send_post 会包 zh_cn 外层)。

    三组都空也能渲染(target_user_id 测试用)— 标题 + 空状态提示。
    """
    title = f"📋 今日 TODO 待办 · {now.strftime('%Y-%m-%d')} {_WEEKDAY_ZH[now.weekday()]}"
    content: List[List[dict]] = []
    first_block = True

    if overdue_items:
        content.append([{"tag": "md", "text": f"**🔴 已过期 ({len(overdue_items)})**"}])
        content.append([{"tag": "md", "text": _list_md_block(overdue_items, list_map, humanize_overdue, now)}])
        first_block = False

    if today_items:
        if not first_block:
            content.append([{"tag": "hr"}])
        content.append([{"tag": "md", "text": f"**🟡 今日截止 ({len(today_items)})**"}])
        content.append([{"tag": "md", "text": _list_md_block(today_items, list_map, humanize_today, now)}])
        first_block = False

    if no_due_items:
        if not first_block:
            content.append([{"tag": "hr"}])
        content.append([{"tag": "md", "text": f"**⚪ 无截止时间 ({len(no_due_items)})**"}])
        content.append([{"tag": "md", "text": _no_due_list_md_block(no_due_items, list_map)}])
        first_block = False

    if first_block:
        
        content.append([{"tag": "md", "text": "*今日无待办事项 🎉*"}])

    
    content.append([{"tag": "hr"}])
    content.append([{
        "tag": "md",
        "text": "*请到公司内网处理待办。*",
    }])

    return {"title": title, "content": content}




def _do_run(db: Session, dry_run: bool, target_user_id: Optional[int]) -> List[Dict[str, Any]]:
    """单进程内顺序跑全员推送 / 单用户测试。返回逐用户结果列表。"""
    public_url = (config.get('app') or {}).get('public_url', 'http://localhost:5173')
    now = datetime.now()

    q = db.query(User).filter(User.is_active == True)  # noqa: E712
    if target_user_id is not None:
        q = q.filter(User.id == target_user_id)
    users = q.all()

    results: List[Dict[str, Any]] = []
    athena_client = None
    for user in users:
        r: Dict[str, Any] = {
            'user_id': user.id,
            'full_name': user.full_name,
            'sent': False,
        }
        overdue = query_overdue(db, user.id)
        today = query_today_due(db, user.id)
        no_due = query_no_due(db, user.id)

        
        if not overdue and not today and not no_due and target_user_id is None:
            r['skipped_reason'] = 'no_due_today'
            results.append(r)
            continue

        feishu_uid = get_feishu_uid(user.username or '')
        if not feishu_uid:
            r['skipped_reason'] = 'no_feishu_uid'
            results.append(r)
            continue
        r['feishu_uid'] = feishu_uid

        list_map = query_list_map(db, user.id)
        try:
            payload = build_post_content(overdue, today, no_due, list_map, public_url, now)
        except Exception as e:
            r['error'] = f'build_post 异常: {e}'
            results.append(r)
            continue

        
        r['counts'] = {'overdue': len(overdue), 'today': len(today), 'no_due': len(no_due)}
        r['payload'] = payload

        if dry_run:
            r['skipped_reason'] = 'dry_run'
            results.append(r)
            continue

        try:
            if athena_client is None:
                athena_client = get_verified_athena_client()
            res = send_post(feishu_uid, payload, receive_id_type='user_id', client=athena_client)
            r['sent'] = bool(res.get('ok'))
            if not res.get('ok'):
                r['error'] = res.get('error')
            else:
                r['message_id'] = res.get('message_id')
        except Exception as e:
            r['error'] = f'send_post 异常: {e}'

        results.append(r)

    
    n_total = len(results)
    n_sent = sum(1 for r in results if r.get('sent'))
    n_no_due = sum(1 for r in results if r.get('skipped_reason') == 'no_due_today')
    n_no_feishu = sum(1 for r in results if r.get('skipped_reason') == 'no_feishu_uid')
    n_error = sum(1 for r in results if r.get('error'))
    print(
        f"[daily_digest] users={n_total} sent={n_sent} no_due={n_no_due} "
        f"no_feishu={n_no_feishu} error={n_error} dry_run={dry_run} "
        f"target={target_user_id}"
    )
    return results


def run_daily_push_sync(
    dry_run: bool = False,
    target_user_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """同步实现 — 给端点 / 手动测试调用。自管 Session 生命周期。"""
    
    from database import SessionLocal
    db = SessionLocal()
    try:
        return _do_run(db, dry_run, target_user_id)
    finally:
        db.close()


def summarize_results(results: List[Dict[str, Any]]) -> Dict[str, int]:
    """逐用户结果 → 概要计数。供 cron 入口与手动端点共用。"""
    return {
        "total": len(results),
        "sent": sum(1 for r in results if r.get('sent')),
        "skipped_no_due": sum(1 for r in results if r.get('skipped_reason') == 'no_due_today'),
        "skipped_no_feishu_uid": sum(1 for r in results if r.get('skipped_reason') == 'no_feishu_uid'),
        "errors": sum(1 for r in results if r.get('error')),
    }


async def run_daily_push_job() -> Dict[str, Any]:
    """apscheduler cron 触发的入口 — async wrapper,把同步 ORM 放 thread pool 跑。

    返回 {summary, results}(results 含逐人结果 + 推送原文 payload)。scheduler_admin
    的 _guard_job 会把这个 dict 落进执行记录 details,供 /system/scheduler 执行记录内页查看。
    异常不在此吞掉 — 抛给 _guard_job 记成 failed 一行,apscheduler 不会因单次失败停后续触发。
    """
    import asyncio
    results = await asyncio.to_thread(run_daily_push_sync, False, None)
    return {"summary": summarize_results(results), "results": results}
