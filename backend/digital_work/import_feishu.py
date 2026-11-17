"""显式一次性导入；默认只预检，--apply 才写主库。不启动 Web、worker 或调度器。"""
import argparse
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from digital_work.models import Demand, DemandSource, Entry

BASE = "StNjbxXXYaIVoTsTxpvcUbSvneg"
TABLE = "tblONcNF4z8vSO0n"
SOURCE_URL = "https://example.invalid/demo-document"
STATES = {"已提交": "submitted", "待开发": "planned", "开发中": "developing", "完成开发": "acceptance", "已打回": "returned", "已取消": "cancelled"}
CYCLES = {"每天": "daily", "每周": "weekly", "每月": "monthly"}

CONFIRMED_NAMES = {"演示人员035": "demo_technical"}


def read_source(path):
    envelope = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    data = envelope["data"]
    if not envelope.get("ok") or data.get("has_more"):
        raise ValueError("源数据读取失败或分页未取完")
    ids = data["record_id_list"]
    if len(ids) != len(data["data"]) or len(set(ids)) != len(ids):
        raise ValueError("来源编号数量不符或重复")
    rows = []
    for rid, cells in zip(ids, data["data"]):
        if len(cells) != len(data["fields"]):
            raise ValueError("字段数量不符")
        rows.append((rid, dict(zip(data["fields"], cells))))
    return rows


def plan_import(rows, users):
    names = {}
    for user in users:
        if user.is_active:
            names.setdefault(user.full_name, []).append(user.id)
    planned = []
    for rid, raw in rows:
        warnings = []

        def person(field):
            people = raw.get(field) or []
            if len(people) != 1:
                warnings.append(f"{field}为空或多人，待主管确认")
                return None
            source_name = people[0]["name"]
            matches = names.get(CONFIRMED_NAMES.get(source_name, source_name), [])
            if len(matches) != 1:
                warnings.append(f"{field}「{people[0]['name']}」无唯一在职门户账号，待主管确认")
                return None
            return matches[0]

        requester_id, owner_id = person("需求负责人"), person("开发人")
        state = (raw.get("任务状态") or [None])[0]
        if state not in STATES:
            raise ValueError(f"{rid}: 未识别状态 {state}")
        title = str(raw.get("任务名称") or "").strip()
        if not title:
            raise ValueError(f"{rid}: 名称为空")
        original_title = title
        if len(title) > 200:
            title = re.sub(r"\[[^\]]*\]\([^)]*\)|https?://\S+", "", title).strip()
            title = (title or original_title)[:199] + "…"
            warnings.append("原任务名称含长链接，列表使用缩略名称；完整原文已保留在业务说明与来源记录")
        created = datetime.fromisoformat(raw["提交时间"]).astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
        if state == "完成开发":
            warnings.append("原表仅标记完成开发，尚无需求人验收记录；迁入待验收，不计为已交付")
        warnings.append("验收标准需责任人补全；原表时长（H）保存在来源记录，未计入实际工时")
        if raw.get("SOP附件") or raw.get("SOP录屏"):
            warnings.append("附件名称与来源标识已保留，文件本体仍在原飞书表，请按来源查阅并补充门户链接")
        description = raw.get("说明") or "历史需求未填写业务说明，请需求负责人补充。"
        if original_title != title:
            description = f"原任务名称：{original_title}\n\n{description}"
        data = dict(title=title, description=description,
                    requester_id=requester_id, owner_id=owner_id, status=STATES[state],
                    progress=max(0, min(100, round(float(raw.get("任务进度") or 0) * 100))),
                    cycle=CYCLES.get((raw.get("任务周期") or [None])[0], "once"),
                    cycle_note=raw.get("任务周期--补充内容") or "",
                    frequency=Decimal(str(raw.get("任务频次") or 1)),
                    created_at=created, updated_at=created)
        if len(data["cycle_note"]) > 500:
            raise ValueError(f"{rid}: 周期说明超长，请先人工核对")
        planned.append(dict(source_key=f"{BASE}/{TABLE}/{rid}", source_code=str(raw.get("自动编号") or rid),
                            snapshot=raw, warnings=warnings, demand=data))
    return planned


def apply_import(db, planned, operator):
    if not operator or not operator.is_active or not is_admin(operator):
        raise ValueError("导入操作人必须是有效管理员；不得冒用源记录提交人")
    existing = set(db.query(DemandSource.source_key).all())
    from digital_work.flow import intake_user_id
    coordinator_id = intake_user_id(db)
    added, skipped = 0, 0
    for item in planned:
        if (item["source_key"],) in existing:
            skipped += 1
            continue
        row = Demand(**item["demand"], created_by=operator.id, coordinator_id=coordinator_id)
        db.add(row)
        db.flush()
        db.add(DemandSource(demand_id=row.id, **{k: v for k, v in item.items() if k != "demand"}))
        db.add(Entry(demand_id=row.id, kind="audit", author_id=operator.id, author_name=operator.full_name,
                     content=f"由管理员迁入飞书历史需求 {item['source_code']}。原提交人、状态和附件信息见来源记录。\n" + "\n".join(item["warnings"]), link=SOURCE_URL))
        added += 1
    return {"inserted": added, "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--operator", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from config import config
    from db_url import build_main_db_url
    engine = create_engine(build_main_db_url(config["database"], charset=False))
    with Session(engine) as db:
        planned = plan_import(read_source(args.source), db.query(User).all())
        report = {"source_count": len(planned), "statuses": Counter(p["demand"]["status"] for p in planned),
                  "requester_unresolved": sum(p["demand"]["requester_id"] is None for p in planned),
                  "owner_unresolved": sum(p["demand"]["owner_id"] is None for p in planned)}
        if args.apply:
            report.update(apply_import(db, planned, db.get(User, args.operator)))
            db.commit()
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
