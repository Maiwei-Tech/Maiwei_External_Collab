"""审批评论发送占用；人工和自动入口共用，缺少保护表时拒绝发送。"""
from __future__ import annotations

import uuid

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from fba_inbound.db_retry import retry_deadlock

from . import guard, jobs
from .tables import deliveries


def send(engine, instance, kind, digest, submit):
    if not guard.schema_available(engine):
        from fba_inbound.feishu_comment import FeishuCommentError
        raise FeishuCommentError("评论发送保护表尚未就绪，请联系运维完成迁移后重试")
    identity = (
        deliveries.c.instance_code == instance, deliveries.c.kind == kind,
        deliveries.c.file_sha256 == digest,
    )
    delivery_id, marker, claimed = _reserve(engine, instance, kind, digest, identity)
    if not claimed:
        return marker, False
    try:
        guard.assert_actor(engine)
        comment_id = submit(marker)
    except Exception as error:
        state = "UNKNOWN" if getattr(error, "unknown", True) else "FAILED"
        with engine.begin() as conn:
            conn.execute(update(deliveries).where(deliveries.c.id == delivery_id).values(
                state=state, error_message="审批评论结果不明" if state == "UNKNOWN" else "审批评论发送失败",
                updated_at=jobs.db_now(conn),
            ))
        raise
    with engine.begin() as conn:
        conn.execute(update(deliveries).where(deliveries.c.id == delivery_id).values(
            state="SENT", comment_id=comment_id, error_message=None, updated_at=jobs.db_now(conn),
        ))
    return comment_id, True


@retry_deadlock
def _reserve(engine, instance, kind, digest, identity):
    """只重试评论占用事务；真正的远端发送不在重试范围内。"""
    try:
        with engine.begin() as conn:
            row = conn.execute(select(deliveries).where(*identity).with_for_update()).mappings().first()
            if row and row["state"] == "SENT":
                return None, row["comment_id"], False
            if row and row["state"] != "FAILED":
                _unknown()
            marker = "FBA-AUTO:" + str(guard.current_job()) + ":" + kind + ":" + digest[:16] if guard.current_job() else ""
            if row:
                delivery_id = row["id"]
                changed = conn.execute(update(deliveries).where(
                    deliveries.c.id == delivery_id, deliveries.c.state == "FAILED",
                ).values(state="SENDING", marker=marker, updated_at=jobs.db_now(conn))).rowcount
                if not changed:
                    _unknown()
            else:
                delivery_id = str(uuid.uuid4())
                conn.execute(insert(deliveries).values(
                    id=delivery_id, job_id=guard.current_job(), instance_code=instance,
                    kind=kind, file_sha256=digest, state="SENDING", marker=marker,
                    updated_at=jobs.db_now(conn),
                ))
    except IntegrityError:
        _unknown()
    return delivery_id, marker, True


def _unknown():
    from fba_inbound.feishu_comment import FeishuCommentError
    raise FeishuCommentError("这份附件的评论正在发送或结果不明，请先核实，不能重复发送", unknown=True)
