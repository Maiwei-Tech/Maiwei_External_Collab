"""显式导入飞书员工审批；默认仅预览，不在服务启动时执行。"""
import argparse
import json
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from auth.models import User
from digital_work.models import HistoricalReview
from digital_work.historical_reviews import historical_fields, EMPLOYEE_APPROVAL


def import_sources(db, sources, identity_map, actor_id):
    if not db.get(User, actor_id):
        raise ValueError("导入操作人不存在")
    report = {"inserted": [], "existing": [], "excluded": []}
    for source in sources:
        code = source["instance_code"]
        if source.get("definition_code") != EMPLOYEE_APPROVAL:
            raise ValueError("来源不属于员工绩效")
        if source.get("status") != "APPROVED":
            report["excluded"].append({"source_code": code, "status": source.get("status")})
            continue
        fields = historical_fields(source)
        
        approvers = [task for task in source["tasks"] if task.get("status") == "APPROVED" and task.get("node_name") == "审批"]
        if len(approvers) != 1:
            raise ValueError(f"主管身份需人工核对: {code}")
        subject_id = identity_map[source["user_id"]]
        reviewer_id = identity_map[approvers[0]["user_id"]]
        if not db.get(User, subject_id) or not db.get(User, reviewer_id):
            raise ValueError("来源身份没有对应门户用户")
        existing = db.query(HistoricalReview).filter_by(source_code=code).first()
        if existing:
            if existing.snapshot != source or existing.subject_id != subject_id or existing.reviewer_id != reviewer_id:
                raise ValueError(f"历史来源已有不同内容，禁止覆盖: {code}")
            report["existing"].append(code)
            continue
        db.add(HistoricalReview(source_code=code, month=fields["month"], subject_id=subject_id,
                                reviewer_id=reviewer_id, snapshot=source, imported_by=actor_id))
        db.flush()
        report["inserted"].append({"source_code": code, "month": fields["month"],
                                   "subject_id": subject_id, "original_value": fields["original_value"]})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("mapping", help="已经核对的飞书 open_id → 门户 user_id JSON")
    parser.add_argument("--actor-id", type=int, required=True)
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    from config import config
    from db_url import build_main_db_url
    engine = create_engine(build_main_db_url(config["database"], charset=False))
    with Session(engine) as db:
        result = import_sources(db, json.loads(Path(args.source).read_text(encoding="utf-8-sig")),
                                json.loads(Path(args.mapping).read_text(encoding="utf-8-sig")), args.actor_id)
        if args.commit:
            db.commit()
        else:
            db.rollback()
        print(json.dumps({"committed": args.commit, **result}, ensure_ascii=False, indent=2))
