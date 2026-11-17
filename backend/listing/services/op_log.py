"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import uuid
from typing import Any, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

TABLE = "listing_product_events"


class EventType:
    
    OPS_ARTWORK_REQUIRED = "OPS_ARTWORK_REQUIRED"              
    OPS_ARTWORK_REQUIRED_BATCH = "OPS_ARTWORK_REQUIRED_BATCH"  
    LISTING_SUBMIT = "LISTING_SUBMIT"                          
    LISTING_PATCH = "LISTING_PATCH"                            
    GROUP_CREATE = "GROUP_CREATE"                              
    GROUP_UPDATE = "GROUP_UPDATE"                              
    GROUP_DELETE = "GROUP_DELETE"                              
    GROUP_ASSIGN = "GROUP_ASSIGN"                              
    REASSIGN = "REASSIGN"                                      
    OPS_COPY_EDIT = "OPS_COPY_EDIT"                            
    OPS_CLICK = "OPS_CLICK"                                    
    
    ARTWORK_UPLOAD = "ARTWORK_UPLOAD"
    ARTWORK_REVISION = "ARTWORK_REVISION"
    ARTWORK_CLICK = "ARTWORK_CLICK"                            



MODULE_PREFIXES = {
    "artwork": ["ARTWORK"],
    "ops": ["OPS", "LISTING", "GROUP", "AI_", "REASSIGN"],
}


EVENT_LABELS = {
    "OPS_ARTWORK_REQUIRED": "标记要作图/套数",
    "OPS_ARTWORK_REQUIRED_BATCH": "批量标记要作图/套数",
    "LISTING_SUBMIT": "SP-API 提交上架",
    "LISTING_PATCH": "SP-API 改属性",
    "GROUP_CREATE": "新建关联组",
    "GROUP_UPDATE": "修改关联组",
    "GROUP_DELETE": "删除关联组",
    "GROUP_ASSIGN": "整组分配美工",
    "REASSIGN": "改派开发/美工",
    "OPS_COPY_EDIT": "运营编辑文案",
    "OPS_CLICK": "运营台点击",
    "OPS_ARTWORK_DELIVERY_DUE": "设置最晚交付时间",
    "ARTWORK_ASSIGN": "分配美工",
    "ARTWORK_RETURNED": "打回运营",
    "ARTWORK_UPLOAD": "上传成品图",
    "ARTWORK_REVISION": "修图",
    "ARTWORK_CLICK": "美工台点击",
    "MAIN_IMAGE_REPLACED": "替换主图",
    "ARTWORK_TASK_REMOVED": "移除作图任务",
    "LINGXING_IMPORT": "领星导入",
    "LINGXING_UPLOAD": "领星上传",
    "FS_DATA_SYNC": "飞书同步",
    "AI_GENERATE": "AI 生成文案",
    
    "ARTWORK_STATUS_IMPORT": "作图状态导入",
    "ARTWORK_NOT_REQUIRED": "标记不作图",
    "ARTWORK_NOT_REQUIRED_BATCH": "批量标记不作图",
    "ARTWORK_ASSIGN_REVERT": "分配回退",
    "ARTWORK_DEFAULT_QUEUE": "自动入作图队列",
    "ARTWORK_UNASSIGN": "取消分配",
    "ARTWORK_REQUEUE": "重新入作图队列",
    "PRODUCT_DEVELOPER_TRANSFER": "开发人移交",
    "REVISION_CREDIT": "跨人修图计套",
    "INFO_UPDATE": "编辑 SKU 资料",
    "ARTWORK_IMAGE_DELETE": "删除美工图",
    "ARTWORK_NOTE_IMAGE": "上传备注参考图",
    "ARTWORK_SETS_EDIT": "修正完成套数",
    "AI_SELECT_CLAIM": "认领选品",
    "AI_SELECT_RELEASE": "释放选品认领",
}


def module_of(event_type: Optional[str]) -> Optional[str]:
    """按 event_type 前缀推断所属工作台:artwork / ops / None(系统同步等)。"""
    if not event_type:
        return None
    for mod, prefixes in MODULE_PREFIXES.items():
        for p in prefixes:
            if event_type.startswith(p):
                return mod
    return None


def ensure_op_log_schema(engine: Engine) -> None:
    """人工历史兼容：幂等补列 + 索引；失败仅打日志。"""
    try:
        with engine.begin() as conn:
            def _col(c: str) -> bool:
                return bool(conn.execute(text(
                    "SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:t AND COLUMN_NAME=:c"),
                    {"t": TABLE, "c": c}).scalar())

            def _idx(i: str) -> bool:
                return bool(conn.execute(text(
                    "SELECT COUNT(*) FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:t AND INDEX_NAME=:i"),
                    {"t": TABLE, "i": i}).scalar())

            if not _col("group_id"):
                conn.execute(text(
                    f"ALTER TABLE {TABLE} ADD COLUMN group_id BIGINT NULL "
                    f"COMMENT '关联组ID(组级操作对象)' AFTER sku"))
            if not _col("actor_uid"):
                conn.execute(text(
                    f"ALTER TABLE {TABLE} ADD COLUMN actor_uid VARCHAR(64) NULL "
                    f"COMMENT '操作人uid(current_user.id;来源系统写的行为 NULL)' AFTER actor"))
            if not _idx("idx_lpe_group_time"):
                conn.execute(text(
                    f"ALTER TABLE {TABLE} ADD INDEX idx_lpe_group_time (group_id, occurred_at), "
                    f"ALGORITHM=INPLACE, LOCK=NONE"))
    except Exception as e:  # noqa: BLE001
        print(f"[op_log] ensure_op_log_schema failed (non-fatal): {e}")


def actor_of(current_user: Any) -> Tuple[Optional[str], Optional[str]]:
    """从 current_user 取 (显示名, uid_str)。口径对齐 artwork_assign。"""
    if current_user is None:
        return (None, None)
    name = (getattr(current_user, "full_name", None) or getattr(current_user, "username", None) or "").strip() or None
    uid = getattr(current_user, "id", None)
    return (name, (str(uid) if uid is not None else None))


def log_event(
    engine: Engine,
    *,
    event_type: str,
    actor: Optional[str] = None,
    actor_uid: Optional[Any] = None,
    sku: Optional[str] = None,
    group_id: Optional[int] = None,
    title: Optional[str] = None,
    detail: Optional[Any] = None,
    occurred_at: Optional[Any] = None,
    source_key: Optional[str] = None,
) -> None:
    """统一写一条操作日志到 listing_product_events。

    - detail 传 dict 会 json.dumps;传 str 原样存(须是合法 JSON)。
    - source_key 不传则自动生成(event_type:对象:uuid)保证唯一;用 INSERT IGNORE 兜底并发/重放。
    - 全程 try/except,任何异常只打日志,绝不阻断调用方业务。
    """
    try:
        payload: Optional[str]
        if detail is None:
            payload = None
        elif isinstance(detail, str):
            payload = detail
        else:
            payload = json.dumps(detail, ensure_ascii=False, default=str)

        if not source_key:
            key_obj = sku or (f"g{group_id}" if group_id is not None else "-")
            source_key = f"{event_type}:{key_obj}:{uuid.uuid4()}"

        with engine.begin() as conn:
            conn.execute(text(
                f"""
                INSERT IGNORE INTO {TABLE}
                    (sku, group_id, event_type, source_key, actor, actor_uid,
                     event_title, event_detail, occurred_at)
                VALUES
                    (:sku, :group_id, :event_type, :source_key, :actor, :actor_uid,
                     :title, :detail, COALESCE(:occurred_at, NOW()))
                """),
                {
                    "sku": (sku or ""),
                    "group_id": group_id,
                    "event_type": event_type,
                    "source_key": source_key,
                    "actor": actor,
                    "actor_uid": (str(actor_uid) if actor_uid is not None else None),
                    "title": title,
                    "detail": payload,
                    "occurred_at": occurred_at,
                },
            )
    except Exception as e:  # noqa: BLE001
        print(f"[op_log] log_event failed (non-fatal) type={event_type}: {e}")
