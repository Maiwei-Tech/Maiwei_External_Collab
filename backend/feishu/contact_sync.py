"""飞书官方通讯录到业务库 ``user_ids`` 的同步逻辑。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import create_engine, text


class ContactSnapshotError(RuntimeError):
    """飞书通讯录快照不完整或不安全，禁止覆盖业务库。"""


USER_FIELDS = (
    "user_id",
    "name",
    "mobile",
    "department_ids",
    "email",
    "enterprise_email",
    "employee_no",
    "gender",
    "city",
    "leader_user_id",
    "employee_type",
    "work_station",
    "join_time",
    "mobile_visible",
    "job_title",
    "nickname",
    "status",
)


def _normalize_phone(value: Any) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("86") and len(digits) > 11:
        digits = digits[2:]
    return digits


def _nonempty(value: Any) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _status_value(status: Any, key: str) -> Any:
    if isinstance(status, dict):
        return status.get(key)
    return getattr(status, key, None)


def _business_status(status: Any) -> str:
    if _status_value(status, "is_resigned") or _status_value(status, "is_exited"):
        return "离职"
    if _status_value(status, "is_frozen"):
        return "冻结"
    if _status_value(status, "is_activated") is False:
        return "停用"
    return "正常"


def _gender(value: Any) -> Any:
    mapping = {0: "保密", 1: "男", 2: "女", "0": "保密", "1": "男", "2": "女"}
    return mapping.get(value, value)


def _employee_type(value: Any) -> Any:
    mapping = {
        1: "正式",
        2: "实习",
        3: "外包",
        4: "劳务",
        5: "顾问",
        "1": "正式",
        "2": "实习",
        "3": "外包",
        "4": "劳务",
        "5": "顾问",
    }
    return mapping.get(value, value)


def _join_date(value: Any) -> Any:
    if not _nonempty(value):
        return None
    try:
        return datetime.fromtimestamp(int(value)).date().isoformat()
    except (TypeError, ValueError, OSError):
        return value


def _department_paths(departments: dict[str, dict[str, Any]], company_name: str) -> dict[str, str]:
    cache: dict[str, str] = {}

    def resolve(department_id: str, stack: set[str]) -> str:
        if department_id in cache:
            return cache[department_id]
        department = departments.get(department_id)
        if department is None:
            raise ContactSnapshotError(f"用户引用了未知部门：{department_id}")
        if department_id in stack:
            raise ContactSnapshotError(f"部门层级存在循环：{department_id}")

        name = str(department.get("name") or "").strip()
        if not name:
            raise ContactSnapshotError(f"部门缺少名称：{department_id}")
        parent_id = department.get("parent_id")
        prefix = company_name
        if parent_id and parent_id not in {"0", "od-0"}:
            prefix = resolve(str(parent_id), stack | {department_id})
        cache[department_id] = f"{prefix}/{name}"
        return cache[department_id]

    for dep_id in departments:
        resolve(dep_id, set())
    return cache


def _validate_users(users: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    validated = list(users)
    if not validated:
        raise ContactSnapshotError("飞书通讯录快照为空，拒绝覆盖业务库")

    seen_ids: set[str] = set()
    phones: dict[str, str] = {}
    for user in validated:
        user_id = str(user.get("user_id") or "").strip()
        name = str(user.get("name") or "").strip()
        phone = _normalize_phone(user.get("mobile"))
        if not user_id:
            raise ContactSnapshotError("飞书用户缺少 user_id")
        if user_id in seen_ids:
            raise ContactSnapshotError(f"飞书用户 ID 重复：{user_id}")
        if not name:
            raise ContactSnapshotError(f"飞书用户缺少姓名：{user_id}")
        if not phone:
            raise ContactSnapshotError(f"飞书用户缺少手机号：{name}")
        if phone in phones:
            raise ContactSnapshotError(f"飞书手机号重复：{phones[phone]}、{name}")
        seen_ids.add(user_id)
        phones[phone] = name
    return validated


def _ensure_api_success(response: Any, action: str) -> Any:
    code = getattr(response, "code", -1)
    if code != 0:
        message = getattr(response, "msg", None) or "未知错误"
        raise ContactSnapshotError(f"飞书{action}失败（{code}）：{message}")
    data = getattr(response, "data", None)
    if data is None:
        raise ContactSnapshotError(f"飞书{action}未返回数据")
    return data


def fetch_contact_snapshot(client: Any = None) -> dict[str, Any]:
    """读取根部门、全部子部门及其直属用户，返回去重后的完整快照。"""
    if client is None:
        from feishu.client import get_client

        client = get_client()

    from lark_oapi.api.contact.v3 import ChildrenDepartmentRequest, ListUserRequest

    department_items: list[Any] = []
    page_token = None
    while True:
        builder = (
            ChildrenDepartmentRequest.builder()
            .department_id("0")
            .department_id_type("open_department_id")
            .fetch_child(True)
            .page_size(50)
        )
        if page_token:
            builder = builder.page_token(page_token)
        response = client.contact.v3.department.children(builder.build())
        data = _ensure_api_success(response, "读取部门")
        department_items.extend(getattr(data, "items", None) or [])
        if not getattr(data, "has_more", False):
            break
        page_token = getattr(data, "page_token", None)
        if not page_token:
            raise ContactSnapshotError("飞书部门分页缺少 page_token")

    raw_to_open: dict[str, str] = {}
    open_ids: set[str] = set()
    for item in department_items:
        open_id = str(getattr(item, "open_department_id", None) or "").strip()
        raw_id = str(getattr(item, "department_id", None) or "").strip()
        if not open_id:
            raise ContactSnapshotError("飞书部门缺少 open_department_id")
        if open_id in open_ids:
            raise ContactSnapshotError(f"飞书部门 ID 重复：{open_id}")
        open_ids.add(open_id)
        if raw_id:
            raw_to_open[raw_id] = open_id

    departments: dict[str, dict[str, Any]] = {}
    for item in department_items:
        open_id = str(getattr(item, "open_department_id")).strip()
        raw_parent = str(getattr(item, "parent_department_id", None) or "").strip()
        parent_id = None
        if raw_parent and raw_parent not in {"0", "od-0"}:
            parent_id = raw_parent if raw_parent in open_ids else raw_to_open.get(raw_parent)
            if not parent_id:
                raise ContactSnapshotError(f"飞书部门父级无法解析：{raw_parent}")
        departments[open_id] = {
            "name": str(getattr(item, "name", None) or "").strip(),
            "parent_id": parent_id,
        }

    users_by_id: dict[str, dict[str, Any]] = {}
    for department_id in ["0", *departments.keys()]:
        page_token = None
        while True:
            builder = (
                ListUserRequest.builder()
                .department_id(department_id)
                .department_id_type("open_department_id")
                .user_id_type("user_id")
                .page_size(50)
            )
            if page_token:
                builder = builder.page_token(page_token)
            response = client.contact.v3.user.list(builder.build())
            data = _ensure_api_success(response, f"读取部门 {department_id} 用户")
            for item in getattr(data, "items", None) or []:
                user = {field: getattr(item, field, None) for field in USER_FIELDS}
                user_id = str(user.get("user_id") or "").strip()
                if not user_id:
                    raise ContactSnapshotError(f"部门 {department_id} 返回了无 user_id 用户")
                department_ids = [
                    raw_to_open.get(str(dep_id), str(dep_id))
                    for dep_id in (user.get("department_ids") or [])
                ]
                if department_id != "0" and department_id not in department_ids:
                    department_ids.append(department_id)
                user["department_ids"] = list(dict.fromkeys(department_ids))
                previous = users_by_id.get(user_id)
                if previous:
                    previous["department_ids"] = list(dict.fromkeys([
                        *(previous.get("department_ids") or []),
                        *user["department_ids"],
                    ]))
                    for field in USER_FIELDS:
                        if field != "department_ids" and _nonempty(user.get(field)):
                            previous[field] = user[field]
                else:
                    users_by_id[user_id] = user

            if not getattr(data, "has_more", False):
                break
            page_token = getattr(data, "page_token", None)
            if not page_token:
                raise ContactSnapshotError(f"飞书部门 {department_id} 用户分页缺少 page_token")

    snapshot = {"departments": departments, "users": list(users_by_id.values())}
    _validate_users(snapshot["users"])
    _department_paths(departments, "__company__")
    return snapshot


def merge_business_rows(
    existing_rows: Iterable[dict[str, Any]],
    columns: Iterable[str],
    snapshot: dict[str, Any],
    company_name: str,
) -> dict[str, Any]:
    """合并飞书字段与旧业务字段，最终行集合严格等同飞书用户集合。"""
    company_name = str(company_name or "").strip()
    if not company_name:
        raise ContactSnapshotError("未配置 feishu.company_name")

    column_names = list(columns)
    departments = snapshot.get("departments") or {}
    users = _validate_users(snapshot.get("users") or [])
    paths = _department_paths(departments, company_name)

    existing_by_id: dict[str, dict[str, Any]] = {}
    for old_row in existing_rows:
        user_id = str(old_row.get("用户 ID") or "").strip()
        if not user_id:
            continue
        if user_id in existing_by_id:
            raise ContactSnapshotError(f"业务库用户 ID 重复：{user_id}")
        existing_by_id[user_id] = dict(old_row)

    users_by_id = {
        str(user.get("user_id") or "").strip(): user
        for user in users
    }
    final_rows: list[dict[str, Any]] = []
    inserted = 0
    updated = 0
    unchanged = 0

    for user in sorted(users, key=lambda item: str(item.get("user_id") or "")):
        user_id = str(user["user_id"]).strip()
        old = existing_by_id.get(user_id)
        row = {column: None for column in column_names}
        if old:
            row.update({column: old.get(column) for column in column_names})

        department_ids = [
            str(dep_id) for dep_id in (user.get("department_ids") or [])
            if str(dep_id) not in {"0", "od-0"}
        ]
        department_values = list(dict.fromkeys(paths[dep_id] for dep_id in department_ids))
        required_values = {
            "用户 ID": user_id,
            "姓名": str(user["name"]).strip(),
            "联系手机": str(user["mobile"]).strip(),
            "部门": ",".join(department_values) if department_values else company_name,
            "账号状态": _business_status(user.get("status")),
        }
        for column, value in required_values.items():
            if column in row:
                row[column] = value

        leader_id = str(user.get("leader_user_id") or "").strip()
        leader = users_by_id.get(leader_id) or {}
        leader_name = str(leader.get("name") or "").strip()
        leader_mobile = str(leader.get("mobile") or "").strip()
        leader_value = (
            f"{leader_name}({leader_mobile})"
            if leader_name and leader_mobile
            else leader_name or None
        )
        optional_values = {
            "工作邮箱": user.get("email"),
            "企业邮箱": user.get("enterprise_email"),
            "工号": user.get("employee_no"),
            "性别": _gender(user.get("gender")) if user.get("gender") is not None else None,
            "工作城市": user.get("city"),
            "直属上级": leader_value,
            "人员类型": _employee_type(user.get("employee_type")) if user.get("employee_type") is not None else None,
            "工位": user.get("work_station"),
            "入职日期": _join_date(user.get("join_time")),
            "手机号是否可见": (
                "是" if user.get("mobile_visible") is True else "否"
                if user.get("mobile_visible") is False else None
            ),
            "职务": user.get("job_title"),
            "别名": user.get("nickname"),
        }
        for column, value in optional_values.items():
            if column in row and _nonempty(value):
                row[column] = value.strip() if isinstance(value, str) else value

        if old is None:
            inserted += 1
        elif any(row.get(column) != old.get(column) for column in column_names):
            updated += 1
        else:
            unchanged += 1
        final_rows.append(row)

    deleted = len(set(existing_by_id) - {str(user["user_id"]).strip() for user in users})
    return {
        "rows": final_rows,
        "stats": {
            "fetched": len(users),
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "deleted": deleted,
        },
    }


def replace_business_table(engine: Any, snapshot: dict[str, Any], company_name: str) -> dict[str, int]:
    """在一个 InnoDB 事务中锁定并完整替换业务库 ``user_ids``。"""
    with engine.begin() as connection:
        column_rows = connection.execute(text("SHOW COLUMNS FROM `user_ids`")).mappings().all()
        columns = [str(row["Field"]) for row in column_rows]
        required = {"用户 ID", "姓名", "联系手机", "部门", "账号状态"}
        missing = required - set(columns)
        if missing:
            raise ContactSnapshotError(f"业务库 user_ids 缺少必要列：{', '.join(sorted(missing))}")

        existing_rows = [
            dict(row)
            for row in connection.execute(
                text("SELECT * FROM `user_ids` FOR UPDATE")
            ).mappings().all()
        ]
        merged = merge_business_rows(existing_rows, columns, snapshot, company_name)
        final_rows = merged["rows"]

        connection.execute(text("DELETE FROM `user_ids`"))
        placeholders = ", ".join(f":c{index}" for index in range(len(columns)))
        quoted_columns = ", ".join(f"`{column.replace('`', '``')}`" for column in columns)
        insert_statement = text(
            f"INSERT INTO `user_ids` ({quoted_columns}) VALUES ({placeholders})"
        )
        parameters = [
            {f"c{index}": row.get(column) for index, column in enumerate(columns)}
            for row in final_rows
        ]
        connection.execute(insert_statement, parameters)

        final_count = connection.execute(
            text("SELECT COUNT(*) FROM `user_ids`")
        ).scalar_one()
        if int(final_count) != len(final_rows):
            raise RuntimeError(
                f"业务库写入行数校验失败：期望 {len(final_rows)}，实际 {final_count}"
            )
        return merged["stats"]


def sync_contacts_to_business(
    company_name: str,
    *,
    client: Any = None,
    engine: Any = None,
) -> dict[str, int]:
    """先完整拉取飞书，再以事务方式写入业务库。"""
    snapshot = fetch_contact_snapshot(client)
    if engine is None:
        from db_url import build_board_db_url

        engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=3600,
        )
    return replace_business_table(engine, snapshot, company_name)
