"""Resolve the digital-team alias from Portal settings and the employee directory."""
from collections import Counter, defaultdict

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .errors import TaskError
from .models import DEFAULT_DIGITAL_RECIPIENTS, ReturnsSetting


def configured_names(setting):
    if setting is None:
        return list(DEFAULT_DIGITAL_RECIPIENTS)
    names = setting.digital_recipients
    if (not isinstance(names, list) or len(names) > 20
            or any(not isinstance(n, str) or not n or n != n.strip() or n == "数字化" for n in names)
            or len(set(names)) != len(names)):
        return []
    return list(names)


def directory_accounts(names=None):
    """Return only exact, unambiguous names for normal employees with a Feishu ID."""
    if names == []:
        return {}
    from listing.db import get_db_engine
    
    
    query = text("SELECT TRIM(`姓名`) AS person, `账号状态` AS status, `用户 ID` AS user_id FROM user_ids")
    try:
        with get_db_engine().connect() as conn:
            rows = conn.execute(query).mappings().all()
    except SQLAlchemyError:
        raise TaskError("directory_unavailable", "暂时无法读取收件人目录，请稍后重试", retry_seconds=120) from None
    by_name = defaultdict(list)
    account_counts = Counter()
    for row in rows:
        uid = str(row["user_id"] or "").strip()
        by_name[row["person"]].append((str(row["status"] or "").strip(), uid))
        account_counts[uid] += 1
    return {name: entries[0][1] for name, entries in by_name.items()
            if name and (names is None or name in names) and name != "数字化"
            and len(entries) == 1 and entries[0][0] == "正常"
            and entries[0][1] and account_counts[entries[0][1]] == 1}


def resolve_route(db, gateway, shop):
    
    
    db.commit()
    route, auth = gateway.directory(shop)
    if route["person"] != "数字化":
        return route, auth
    names = configured_names(db.get(ReturnsSetting, 1))
    db.commit()
    accounts = directory_accounts(names)
    return {**route, "user_id": "", "recipients": [
        {"person": name, "user_id": accounts.get(name, "")} for name in names
    ]}, auth


def recipient_view(db, job):
    route = job.route
    person = route.get("person", "")
    if person != "数字化":
        return {"person": person, "names": [person] if person else [], "configured": bool(route.get("user_id"))}
    people = route.get("recipients", [])
    names = [p["person"] for p in people]
    if not people and job.stage == "delivery" and job.status == "paused" and job.error_code == "recipient" and not route.get("user_id"):
        
        names = configured_names(db.get(ReturnsSetting, 1))
    return {"person": person, "names": names, "configured": bool(people) and all(p.get("user_id") for p in people)}
