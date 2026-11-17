"""Explicit historical import. No network, DDL, worker, or notification on import."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from auth.models import User, UserAlias
from ops_opening.models import OpeningPlan as Plan, OpeningPlanItem as Item, OpeningActiveDay as Active, OpeningPlanEvent as Event

BASE = "QYDEbxn2naYvXVs44AZcnsRbn5g"
TABLE = "tblVyaUpDKPgDVJi"
TABLES = (Plan.__table__, Item.__table__, Active.__table__, Event.__table__)
ZONE = ZoneInfo("Asia/Shanghai")
ACTIONS = ("feishu_imported", "feishu_unmatched")


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def digest(value):
    return sha256(encoded(value).encode("utf-8")).hexdigest()


def snapshot(db):
    return {table.name: [dict(r) for r in db.execute(select(table).order_by(*table.primary_key.columns)).mappings()]
            for table in TABLES}


def target(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("目标不能是布尔值")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("目标必须为整数") from None
    if not number.is_finite() or number < 0 or number > 10000 or number != number.to_integral_value():
        raise ValueError("目标必须为 0 至 10000 的整数")
    return int(number)


def prepare(source, users, aliases, decisions, through_week):
    if source.get("base") != BASE or source.get("table") != TABLE or source.get("complete") is not True:
        raise ValueError("不是已完整读取的指定飞书目标表")
    today = datetime.now(ZONE).date()
    if through_week.weekday() or through_week > today - timedelta(days=today.weekday()):
        raise ValueError("截止周必须是本周或更早的周一")
    people = {u["id"]: u for u in users}
    names = defaultdict(set)
    for person in users:
        names[person["name"].strip().casefold()].add(person["id"])
    for uid, alias in aliases:
        names[alias.strip().casefold()].add(uid)
    records, seen_ids, seen_days, future = [], set(), set(), []
    for row in source["records"]:
        rid = row["record_id"]
        if not rid or rid in seen_ids:
            raise ValueError("源记录编号缺失或重复")
        seen_ids.add(rid)
        raw = row["fields"]
        stamp = raw.get("日期")
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            raise ValueError(f"{rid}: 日期不是毫秒时间戳")
        day = datetime.fromtimestamp(stamp / 1000, ZONE).date()
        if day > through_week + timedelta(days=6):
            future.append(rid)
            continue
        owners = raw.get("店铺人员") or []
        if len(owners) != 1 or not owners[0].get("id") or not owners[0].get("name"):
            raise ValueError(f"{rid}: 员工不是唯一人员字段")
        owner = {key: owners[0][key].strip() for key in ("id", "name")}
        decision = decisions.get(owner["id"])
        matches = names[owner["name"].casefold()]
        uid = next(iter(matches)) if len(matches) == 1 else None
        if decision:
            if decision["name"] != owner["name"] or not decision.get("evidence"):
                raise ValueError(f"{rid}: 身份核对依据与源员工不符")
            uid = decision.get("employee_id")
            if uid is not None and uid not in matches:
                raise ValueError(f"{rid}: 身份映射不属于同名/已登记别名账号")
        if uid is None and not (decision and decision.get("archive_only")):
            raise ValueError(f"{rid}: 员工 {owner['name']} 无唯一匹配，需人工核对")
        if uid is not None and uid not in people:
            raise ValueError(f"{rid}: 门户员工不存在")
        if uid is not None and not people[uid]["active"] and day >= today:
            raise ValueError(f"{rid}: 停用员工不能接收今日及未来任务")
        key = (uid if uid is not None else owner["id"], day)
        if key in seen_days:
            raise ValueError(f"{rid}: 同员工同日期存在重复目标")
        seen_days.add(key)
        item = {"source_key": f"{BASE}/{TABLE}/{rid}", "record_id": rid, "source_person": owner,
                "employee_id": uid, "work_date": day.isoformat(), "target_count": target(raw.get("每日开品目标"))}
        item["target_sha256"] = digest(item)
        item["source_fields"] = {**raw, "店铺人员": [owner]}
        item["employee_name"] = people[uid]["name"] if uid is not None else owner["name"]
        item["team_name"] = people[uid]["team_name"] if uid is not None else ""
        item["archive_reason"] = decision["evidence"] if uid is None else ""
        records.append(item)
    if not records:
        raise ValueError("截止范围内没有记录")
    records.sort(key=lambda r: (r["work_date"], r["source_key"]))
    return {"base": BASE, "table": TABLE, "through_week": through_week.isoformat(),
            "source_fetched_at": source["fetched_at"], "records": records, "future_record_ids": sorted(future)}


def existing_sources(db):
    found = {}
    for event in db.query(Event).filter(Event.action.in_(ACTIONS)).all():
        envelope = json.loads(event.note)
        if envelope.get("base") != BASE or envelope.get("table") != TABLE:
            continue
        for row in envelope["records"]:
            if row["source_key"] in found:
                raise ValueError("数据库已有重复来源，请人工核对")
            found[row["source_key"]] = row["target_sha256"]
    return found


def pending(db, prepared):
    existing = existing_sources(db)
    result = []
    for row in prepared["records"]:
        old = existing.get(row["source_key"])
        if old and old != row["target_sha256"]:
            raise ValueError(f"{row['record_id']}: 已导入目标或身份变化，禁止覆盖，请走修订")
        if not old:
            result.append(row)
    keys = {(r["employee_id"], date.fromisoformat(r["work_date"])) for r in result if r["employee_id"] is not None}
    for row in db.query(Active).all():
        if (row.employee_id, row.work_date) in keys:
            raise ValueError("ERP 已有同员工同日期有效目标，禁止覆盖")
    return result


def write_import(db, prepared, operator):
    from auth.utils import is_admin
    if not operator or not operator.is_active or not is_admin(operator):
        raise ValueError("导入操作人必须为有效管理员，不能冒用原发布人")
    rows = pending(db, prepared)
    if not rows:
        return {"plans_inserted": 0, "items_inserted": 0, "archived_unmatched": 0, "skipped": len(prepared["records"])}
    weeks, archived = defaultdict(list), []
    for row in rows:
        if row["employee_id"] is None:
            archived.append(row)
        else:
            day = date.fromisoformat(row["work_date"])
            weeks[day - timedelta(days=day.weekday())].append(row)
    if archived and not weeks:
        raise ValueError("仅有未匹配档案时需指定既有导入批次，不创建无员工的假计划")
    imported_at = datetime.now(ZONE).replace(tzinfo=None)
    batch = digest(prepared)
    last_plan = None

    def archive(plan, action, values):
        note = {"base": BASE, "table": TABLE, "batch_sha256": batch, "source_fetched_at": prepared["source_fetched_at"],
                "records": values, "notice": "飞书历史来源存档；公式完成数不是ERP审核实绩，团队为导入时快照。"}
        db.add(Event(plan_id=plan.id, action=action, actor_id=operator.id, actor_name=operator.full_name,
                     note=encoded(note), created_at=imported_at))

    for week, members in sorted(weeks.items()):
        plan = Plan(week_start=week, title=f"飞书历史开品计划 {week.isoformat()}", owner_id=operator.id,
                    state="published", version=1, reason="管理员迁入已下发的飞书日目标；创建与发布时间为迁入时间，原始目标日期保留。",
                    created_at=imported_at, updated_at=imported_at, published_at=imported_at)
        db.add(plan)
        db.flush()
        items = []
        for row in members:
            item = Item(plan_id=plan.id, employee_id=row["employee_id"], employee_name=row["employee_name"], team_name=row["team_name"],
                        work_date=date.fromisoformat(row["work_date"]), target_count=row["target_count"],
                        note=f"飞书历史目标；来源 {row['record_id']}。未将原表公式完成数计为审核实绩。")
            db.add(item)
            items.append(item)
        db.flush()
        for item in items:
            db.add(Active(employee_id=item.employee_id, work_date=item.work_date, plan_id=plan.id, item_id=item.id))
        archive(plan, "feishu_imported", members)
        last_plan = plan
    if archived:
        archive(last_plan, "feishu_unmatched", archived)
    db.flush()
    return {"plans_inserted": len(weeks), "items_inserted": sum(map(len, weeks.values())),
            "archived_unmatched": len(archived), "skipped": len(prepared["records"]) - len(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--through-week", type=date.fromisoformat, required=True)
    parser.add_argument("--operator", type=int, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-plan-sha")
    parser.add_argument("--expected-db-sha")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if args.report.exists() or (args.backup and args.backup.exists()):
        parser.error("Report and backup paths must be new; existing evidence is not overwritten")
    if args.apply and not all((args.expected_plan_sha, args.expected_db_sha, args.backup)):
        parser.error("--apply requires reviewed plan/database hashes and a new backup path")
    from config import config
    from db_url import build_main_db_url
    from auth.utils import is_admin
    source = json.loads(args.source.read_text(encoding="utf-8-sig"))
    decisions = json.loads(args.decisions.read_text(encoding="utf-8-sig"))
    engine = create_engine(build_main_db_url(config["database"], charset=False), connect_args={"connect_timeout": 10})
    if engine.dialect.name != "postgresql":
        raise ValueError("生产迁入入口仅允许已部署的 PostgreSQL 主库")
    with Session(engine) as db:
        if args.apply:
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            db.execute(text("SET LOCAL statement_timeout = '60s'"))
            db.execute(text("LOCK TABLE ops_opening_plans, ops_opening_plan_items, ops_opening_active_days, ops_opening_plan_events IN SHARE ROW EXCLUSIVE MODE"))
        else:
            db.execute(text("SET TRANSACTION READ ONLY"))
        operator = db.get(User, args.operator)
        if not operator or not operator.is_active or not is_admin(operator):
            raise ValueError("无有效管理员导入身份")
        users = [{"id": u.id, "name": u.full_name, "active": u.is_active,
                  "team_name": " / ".join(d.name for d in sorted(u.departments, key=lambda d: d.id))} for u in db.query(User).all()]
        prepared = prepare(source, users, db.query(UserAlias.user_id, UserAlias.alias).all(), decisions, args.through_week)
        before = snapshot(db)
        new = pending(db, prepared)
        report = {"plan_sha256": digest(prepared), "database_sha256": digest(before), "source_count": len(prepared["records"]),
                  "matched": sum(r["employee_id"] is not None for r in prepared["records"]),
                  "unmatched": sum(r["employee_id"] is None for r in prepared["records"]), "new_records": len(new),
                  "future_excluded": len(prepared["future_record_ids"]), "weeks": {}}
        for row in prepared["records"]:
            day = date.fromisoformat(row["work_date"])
            week = str(day - timedelta(days=day.weekday()))
            totals = report["weeks"].setdefault(week, {"records": 0, "matched": 0, "target": 0})
            totals["records"] += 1
            totals["matched"] += row["employee_id"] is not None
            totals["target"] += row["target_count"] or 0
        if args.apply:
            if report["plan_sha256"] != args.expected_plan_sha or report["database_sha256"] != args.expected_db_sha:
                raise ValueError("预检后目标、身份或数据库内容已变化，请重新核对")
            backup = {"database": {k: config["database"][k] for k in ("host", "port", "database")}, "tables": before,
                      "prepared": prepared, "operator_id": operator.id, "saved_at": datetime.now(ZONE).isoformat()}
            args.backup.parent.mkdir(parents=True, exist_ok=True)
            with args.backup.open("x", encoding="utf-8") as stream:
                stream.write(encoded(backup))
                stream.flush()
                os.fsync(stream.fileno())
            if digest(json.loads(args.backup.read_text(encoding="utf-8"))) != digest(backup):
                raise ValueError("备份回读校验失败")
            report["backup_sha256"] = digest(backup)
            report["result"] = write_import(db, prepared, operator)
            db.commit()
            report["after_sha256"] = digest(snapshot(db))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False))
    engine.dispose()


if __name__ == "__main__":
    main()
