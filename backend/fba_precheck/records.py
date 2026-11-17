"""同人同店同内容复用记录；短事务领取批次，外部查询期间释放数据库连接。"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from fba_precheck.models import PrecheckRecord
from fba_precheck.schemas import RecordBatch, RecordDetail, RecordSummary

LOCAL_TZ = timezone(timedelta(hours=8))
LEASE_DURATION = timedelta(minutes=15)


def now():
    return datetime.now(LOCAL_TZ).replace(tzinfo=None)


def timestamp(value):
    return value.replace(tzinfo=LOCAL_TZ).isoformat(timespec="seconds") if value else None


def is_running(record):
    return bool(record.lease_token and record.lease_until and record.lease_until > now())


def summary(record):
    return RecordSummary(
        **{key: getattr(record, key) for key in (
            "id", "store_id", "shop_name", "file_name", "total_rows", "checked_rows", "completed_rows",
        )},
        created_at=timestamp(record.created_at), updated_at=timestamp(record.updated_at),
        last_checked_at=timestamp(record.last_checked_at), running=is_running(record),
    )


def detail(record, *, reused=False):
    return RecordDetail(
        **summary(record).model_dump(), items=record.plan_json["items"],
        skipped_zero=record.plan_json["skipped_zero"], results=list(record.results_json.values()),
        active_rows=record.active_rows if is_running(record) else [], reused=reused,
    )


def batch_detail(record, rows):
    return RecordBatch(**summary(record).model_dump(),
                       results=[record.results_json[str(row)] for row in rows])


def get_or_create(db, user_id, plan, filename):
    payload = plan.model_dump(mode="json")
    
    fingerprint = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":")).encode("utf-8")).hexdigest()
    query = db.query(PrecheckRecord).filter_by(user_id=user_id, store_id=plan.store_id, fingerprint=fingerprint)
    existing = query.first()
    if existing:
        return detail(existing, reused=True)
    record = PrecheckRecord(
        id=str(uuid4()), user_id=user_id, store_id=plan.store_id, shop_name=plan.shop_name,
        file_name=filename.replace("\\", "/").rsplit("/", 1)[-1][:255], fingerprint=fingerprint,
        plan_json=payload, results_json={}, total_rows=len(plan.items), checked_rows=0, completed_rows=0,
        created_at=now(), updated_at=now(), active_rows=[],
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = query.first()
        if existing is None:
            raise
        return detail(existing, reused=True)
    return detail(record)


def claim(db, record_id, row_numbers, *, refresh):
    token, moment = str(uuid4()), now()
    changed = db.query(PrecheckRecord).filter(
        PrecheckRecord.id == record_id,
        or_(PrecheckRecord.lease_token.is_(None), PrecheckRecord.lease_until <= moment),
    ).update({"lease_token": token, "lease_until": moment + LEASE_DURATION}, synchronize_session=False)
    if not changed:
        db.rollback()
        raise HTTPException(409, "该记录已有一批正在查询，请等待结果保存后再继续")
    record = db.query(PrecheckRecord).populate_existing().filter_by(id=record_id).one()
    rows = row_numbers if refresh else [row for row in row_numbers if str(row) not in record.results_json]
    
    record.results_json = {key: value for key, value in record.results_json.items() if int(key) not in rows}
    record.checked_rows = len(record.results_json)
    record.completed_rows = sum(value["complete"] for value in record.results_json.values())
    record.active_rows = rows
    record.updated_at = moment
    db.commit()
    return token, rows


def finish(db, record_id, token, results, *, response_rows=()):
    
    record = db.query(PrecheckRecord).populate_existing().filter_by(id=record_id, lease_token=token).with_for_update().first()
    if record is None:
        db.rollback()
        raise HTTPException(409, "本批查询已失效，请重新打开已保存记录")
    if results is not None:
        if {r.row_number for r in results} != set(record.active_rows) or len(results) != len(record.active_rows):
            db.rollback()
            raise ValueError("检查返回行号不完整")
        record.results_json = {**record.results_json, **{str(r.row_number): r.model_dump(mode="json") for r in results}}
        if results:
            record.last_checked_at = now()
    record.checked_rows = len(record.results_json)
    record.completed_rows = sum(value["complete"] for value in record.results_json.values())
    record.lease_token, record.lease_until, record.active_rows = None, None, []
    record.updated_at = now()
    
    response = batch_detail(record, response_rows)
    db.commit()
    return response
