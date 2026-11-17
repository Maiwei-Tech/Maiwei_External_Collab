"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from feishu.user_map import get_feishu_uid


LIVE_APPROVAL_STATUS = "PENDING"


DEAD_APPROVAL_STATUSES = ("CANCELED", "REJECTED")


class ApprovalError(RuntimeError):
    """审批相关的失败。消息直接给运营看。"""


class ApprovalNotFound(ApprovalError):
    pass


class ApprovalNotOwned(ApprovalError):
    """审批存在,但不是当前登录用户发起的。"""


class ApprovalIdentityUnknown(ApprovalError):
    """当前登录用户在飞书里映射不到人,没法判断归属。"""


@dataclass(frozen=True)
class Approval:
    serial_number: str
    initiator: Optional[str]
    initiator_uid: Optional[str]
    instance_code: Optional[str]
    approval_name: Optional[str]
    status: Optional[str]
    delivery_store: Optional[str]
    delivery_country: Optional[str]
    delivery_date: Optional[date]
    transport_mode: Optional[str]
    
    
    department: Optional[str] = None
    initiator_department: Optional[str] = None

    @property
    def is_live(self) -> bool:
        return (self.status or "").upper() == LIVE_APPROVAL_STATUS

    @property
    def is_dead(self) -> bool:
        return (self.status or "").upper() in DEAD_APPROVAL_STATUSES


_SELECT = """
    SELECT serial_number, initiator, instance_code, approval_name, status,
           delivery_store, delivery_country, delivery_date, transport_mode,
           department, initiator_department,
           JSON_UNQUOTE(JSON_EXTRACT(raw_data, '$.data.user_id')) AS initiator_uid
    FROM shipping_process
"""


def _row_to_approval(row: Any) -> Approval:
    return Approval(
        serial_number=row["serial_number"],
        initiator=row["initiator"],
        initiator_uid=row["initiator_uid"],
        instance_code=row["instance_code"],
        approval_name=row["approval_name"],
        status=row["status"],
        delivery_store=row["delivery_store"],
        delivery_country=row["delivery_country"],
        delivery_date=row["delivery_date"],
        transport_mode=row["transport_mode"],
        department=row["department"],
        initiator_department=row["initiator_department"],
    )


def current_user_feishu_uid(username: str) -> str:
    """门户 username(手机号)→ 飞书 user_id。映射不到就抛,不返回 None。

    ★ 返回 None 会让调用方写出 `if uid == approval.initiator_uid` 这种比较,
      两边都是 None 时就变成「谁都能操作谁的单」。所以这里宁可抛。
    """
    uid = get_feishu_uid((username or "").strip())
    if not uid:
        raise ApprovalIdentityUnknown(
            "没有在飞书通讯录里找到你的账号,无法确认这张审批是不是你发起的。"
            "请联系管理员核对你的手机号是否与飞书一致。"
        )
    return uid


def fetch_approval(engine: Engine, serial_number: str) -> Approval:
    """按审批编号取审批。取不到就抛出运营看得懂的话。"""
    cleaned = (serial_number or "").strip()
    if not cleaned:
        raise ApprovalNotFound("请填写审批编号。")
    with engine.connect() as conn:
        row = (
            conn.execute(text(_SELECT + " WHERE serial_number = :sn"), {"sn": cleaned})
            .mappings()
            .first()
        )
    if row is None:
        raise ApprovalNotFound(
            f"审批编号 {cleaned} 在发货流程表里不存在,请核对后重填。"
        )
    return _row_to_approval(row)


def assert_initiated_by(engine: Engine, serial_number: str, username: str) -> Approval:
    """校验这张审批确实是 `username` 发起的,返回审批本身。

    Raises:
        ApprovalNotFound: 审批不存在。
        ApprovalIdentityUnknown: 当前用户在飞书里映射不到人。
        ApprovalNotOwned: 审批是别人发起的。
    """
    uid = current_user_feishu_uid(username)
    approval = fetch_approval(engine, serial_number)
    if not approval.initiator_uid:
        
        raise ApprovalNotOwned(
            f"审批 {approval.serial_number} 没有记录发起人信息,无法确认归属,"
            "不能对它做 FBA 补货入库操作。"
        )
    if approval.initiator_uid != uid:
        
        raise ApprovalNotOwned(
            f"审批 {approval.serial_number} 不是你发起的,不能对它做 FBA 补货入库操作。"
        )
    return approval


def resolve_approval(
    engine: Engine, serial_number: str, username: str, *, as_admin: bool = False
) -> Approval:
    """取审批。`as_admin=True` 跳过发起人校验 —— 管理员可以操作任何人的审批。

    ★ 只有这一个函数决定「查不查发起人」。别在调用方自己写 if/else 分叉,
      那样迟早会有一条路忘了校验。
    """
    if as_admin:
        return fetch_approval(engine, serial_number)
    return assert_initiated_by(engine, serial_number, username)


def owner_key(user: Any) -> str:
    """See the collaboration README for environment and data scope."""
    from auth.utils import is_admin  

    try:
        return current_user_feishu_uid(getattr(user, "username", ""))
    except ApprovalIdentityUnknown:
        if is_admin(user):
            return f"portal:{getattr(user, 'username', '')}".strip()
        raise


def list_my_approvals(
    engine: Engine,
    username: str,
    *,
    limit: int = 50,
    only_live: bool = False,
    keyword: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """列出当前登录用户**自己发起**的发货审批。

    过滤写在 SQL 的 WHERE 里,不是取回来再筛 —— 别人的审批一行都不会离开数据库。
    """
    uid = current_user_feishu_uid(username)
    params: Dict[str, Any] = {"uid": uid, "limit": max(1, min(int(limit), 200))}
    where = ["JSON_UNQUOTE(JSON_EXTRACT(raw_data, '$.data.user_id')) = :uid"]
    if only_live:
        where.append("status = :live")
        params["live"] = LIVE_APPROVAL_STATUS
    if keyword:
        where.append("(serial_number LIKE :kw OR delivery_store LIKE :kw)")
        params["kw"] = f"%{keyword.strip()}%"
    sql = f"{_SELECT} WHERE {' AND '.join(where)} ORDER BY serial_number DESC LIMIT :limit"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return [
        {
            "serialNumber": r["serial_number"],
            "approvalName": r["approval_name"],
            "status": r["status"],
            "deliveryStore": r["delivery_store"],
            "deliveryCountry": r["delivery_country"],
            "deliveryDate": r["delivery_date"].isoformat() if r["delivery_date"] else None,
            "transportMode": r["transport_mode"],
        }
        for r in rows
    ]


def store_matches(approval: Approval, shop_name: str) -> bool:
    """按店铺代码比较，兼容审批末尾的数字备注，如 DEMO-F0C2-AU(19)。

    人工页用于提示，自动服务用于拦截；不改变原店铺值、权限或同票指纹。
    """
    store = (approval.delivery_store or "").strip()
    shop = (shop_name or "").strip()
    if not store or not shop:
        return False
    if store.casefold() == shop.casefold():
        return True
    annotated = re.fullmatch(
        r"([A-Za-z]{1,4}[0-9]+-[A-Za-z]{2})\s*(?:\(\s*[0-9]+\s*\)|（\s*[0-9]+\s*）)", store
    )
    return bool(annotated and annotated.group(1).casefold() == shop.casefold())
