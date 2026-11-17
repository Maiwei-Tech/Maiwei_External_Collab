"""Read the human-facing serial only after Feishu has confirmed creation."""
import logging

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from restock_board import supply_dispatch_feishu as fs

log = logging.getLogger(__name__)


def read_number(access, instance_code, payload):
    detail = fs.recover(access, instance_code, timeout=4)
    if (detail.get("instance_code") != instance_code or not payload.get("approval_code")
            or detail.get("approval_code") != payload["approval_code"] or not payload.get("user_id")
            or detail.get("user_id") != payload["user_id"]):
        raise HTTPException(409, "审批回执与原计划不匹配，请管理员核对。")
    number = detail.get("serial_number")
    if not isinstance(number, str) or not number.strip():
        raise HTTPException(409, "飞书已创建审批，暂未返回审批编号。")
    return number.strip()


def remember_number(db, row, access, instance_code, payload):
    
    try:
        number = read_number(access, instance_code, payload)
        row.result = {**row.result, "serial_number": number}
        db.commit()
    except (HTTPException, SQLAlchemyError) as exc:
        db.rollback()
        log.warning("shipping receipt number unavailable instance=%s reason=%s", instance_code, type(exc).__name__)
