"""See the collaboration README for environment and data scope."""
import logging
from typing import Optional, List, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import Response, JSONResponse
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_

from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user, oauth2_scheme
from auth.utils import decode_access_token
from portal.menu_access import require_menu
from utils.xlsx import make_template_xlsx, read_xlsx_to_dicts

from employee_accounts.models import EmployeeAccount
from employee_accounts.schemas import (
    EmployeeAccountOut,
    EmployeeAccountPasswordOut,
    EmployeeAccountCreate,
    EmployeeAccountUpdate,
    EmployeeAccountBulkCreate,
    EmployeeAccountBulkCreateResponse,
    EmployeeAccountBulkDelete,
    EmployeeAccountBulkDeleteResponse,
)
from employee_accounts.constants import ACCOUNT_NAME_PRESETS

router = APIRouter(tags=["员工账号分发"])
audit_logger = logging.getLogger("employee_accounts.audit")


_admin_dep = require_menu("account_admin")


def _to_out(row: EmployeeAccount) -> EmployeeAccountOut:
    return EmployeeAccountOut(
        id=row.id,
        owner_user_id=row.owner_user_id,
        owner_name=(row.owner.full_name if row.owner else "—"),
        name=row.name,
        login_url=row.login_url,
        username=row.username,
        notes=row.notes,
        sort=row.sort or 0,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _password_response(row: EmployeeAccount, current_user: User, token: str, scope: str):
    
    payload = decode_access_token(token) or {}
    actor_id = (payload.get("act") or {}).get("sub") if payload.get("imp") else None
    audit_logger.info(
        "event=employee_accounts.password_reveal actor_id=%s user_id=%s "
        "owner_id=%s account_id=%s access_scope=%s outcome=allowed",
        int(actor_id) if actor_id else current_user.id,
        current_user.id, row.owner_user_id, row.id, scope,
    )
    return JSONResponse(
        {"password": row.password},
        headers={"Cache-Control": "private, no-store", "Pragma": "no-cache"},
    )




@router.get("/api/my-accounts", response_model=List[EmployeeAccountOut])
def list_my_accounts(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """取当前登录用户被分配的所有账号 — SQL 强制 owner_user_id 过滤。"""
    rows = (
        db.query(EmployeeAccount)
        .options(joinedload(EmployeeAccount.owner))
        .filter(EmployeeAccount.owner_user_id == current_user.id)
        .order_by(EmployeeAccount.sort, EmployeeAccount.id)
        .all()
    )
    return [_to_out(r) for r in rows]


@router.post("/api/my-accounts/{aid}/reveal", response_model=EmployeeAccountPasswordOut)
def reveal_my_account_password(
    aid: int,
    current_user: User = Depends(get_current_active_user),
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    row = db.query(EmployeeAccount).filter(
        EmployeeAccount.id == aid,
        EmployeeAccount.owner_user_id == current_user.id,
    ).first()
    if not row:
        raise HTTPException(404, "账号记录不存在")
    return _password_response(row, current_user, token, "owner")




@router.post("/api/admin/employee-accounts/{aid}/reveal", response_model=EmployeeAccountPasswordOut)
def admin_reveal_account_password(
    aid: int,
    current_user: User = Depends(_admin_dep),
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    row = db.query(EmployeeAccount).filter(EmployeeAccount.id == aid).first()
    if not row:
        raise HTTPException(404, "账号记录不存在")
    return _password_response(row, current_user, token, "account_admin")

@router.get("/api/admin/employee-accounts", response_model=List[EmployeeAccountOut])
def admin_list_accounts(
    owner_user_id: Optional[int] = Query(None),
    keyword: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(_admin_dep),
):
    q = db.query(EmployeeAccount).options(joinedload(EmployeeAccount.owner))
    if owner_user_id is not None:
        q = q.filter(EmployeeAccount.owner_user_id == owner_user_id)
    if keyword:
        kw = f"%{keyword.strip()}%"
        q = q.filter(or_(
            EmployeeAccount.name.like(kw),
            EmployeeAccount.username.like(kw),
            EmployeeAccount.login_url.like(kw),
            EmployeeAccount.notes.like(kw),
        ))
    rows = q.order_by(
        EmployeeAccount.owner_user_id,
        EmployeeAccount.sort,
        EmployeeAccount.id,
    ).all()
    return [_to_out(r) for r in rows]


@router.get("/api/admin/employee-accounts/owners")
def list_owner_candidates(
    db: Session = Depends(get_db),
    _: User = Depends(_admin_dep),  
):
    """See the collaboration README for environment and data scope."""
    from auth.models import Department  # noqa: F401  — 触发关系预加载
    users = (
        db.query(User)
        .options(joinedload(User.departments))
        .filter(User.is_active == True)
        .order_by(User.id)
        .all()
    )
    out = []
    for u in users:
        depts = list(u.departments or [])
        primary = depts[0] if depts else None
        out.append({
            "id": u.id,
            "username": u.username,
            "full_name": u.full_name or "",
            "is_active": bool(u.is_active),
            "department": (
                {"id": primary.id, "name": primary.name} if primary else None
            ),
        })
    return out


@router.post("/api/admin/employee-accounts", response_model=EmployeeAccountOut)
def admin_create_account(
    payload: EmployeeAccountCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(_admin_dep),
):
    
    owner = db.query(User).filter(User.id == payload.owner_user_id).first()
    if not owner:
        raise HTTPException(400, "归属员工不存在")

    row = EmployeeAccount(
        owner_user_id=payload.owner_user_id,
        name=payload.name.strip(),
        login_url=(payload.login_url or None),
        username=payload.username.strip(),
        password=payload.password,
        notes=payload.notes,
        sort=payload.sort or 0,
        created_by=current_user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    
    row = (
        db.query(EmployeeAccount)
        .options(joinedload(EmployeeAccount.owner))
        .filter(EmployeeAccount.id == row.id)
        .first()
    )
    return _to_out(row)


@router.post("/api/admin/employee-accounts/bulk", response_model=EmployeeAccountBulkCreateResponse)
def admin_bulk_create_accounts(
    payload: EmployeeAccountBulkCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(_admin_dep),
):
    """批量分发:为多个员工各自创建一条独立的账号记录(内容相同,owner 不同)。"""
    uniq_ids = list(dict.fromkeys(payload.owner_user_ids))  
    if not uniq_ids:
        raise HTTPException(400, "请至少选择一个员工")

    
    valid = {
        u.id for u in db.query(User.id).filter(User.id.in_(uniq_ids)).all()
    }
    missing = [uid for uid in uniq_ids if uid not in valid]
    if missing:
        raise HTTPException(400, f"以下员工不存在: {missing}")

    rows = []
    for uid in uniq_ids:
        rows.append(EmployeeAccount(
            owner_user_id=uid,
            name=payload.name.strip(),
            login_url=(payload.login_url or None),
            username=payload.username.strip(),
            password=payload.password,
            notes=payload.notes,
            sort=payload.sort or 0,
            created_by=current_user.id,
        ))
    db.add_all(rows)
    db.commit()
    return EmployeeAccountBulkCreateResponse(
        created=len(rows),
        ids=[r.id for r in rows],
    )





_BULK_IMPORT_HEADERS = [
    "员工姓名",
    "账号名称",
    "登录地址",
    "登录账号",
    "密码",
    "备注",
]


@router.get("/api/admin/employee-accounts/import-template")
def admin_import_template(_: User = Depends(_admin_dep)):
    """下载账号分发批量导入 .xlsx 模板。

    - 账号名称列带下拉(ACCOUNT_NAME_PRESETS),允许自定义(跟前端 allow-create 一致)
    - 示例 2 行斜体灰字提示「示例,可删」
    """
    xlsx_bytes = make_template_xlsx(
        headers=_BULK_IMPORT_HEADERS,
        sample_rows=[],
        dropdowns={"账号名称": ACCOUNT_NAME_PRESETS},
        instruction=(
            "红色列名为必填项。员工姓名按系统中真实姓名填写(不考虑重名);"
            "账号名称可从下拉选常用预设,也可自定义其他名称。"
        ),
        required_headers=["员工姓名", "账号名称", "登录账号", "密码"],
    )
    filename = "账号分发模板.xlsx"
    
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition},
    )


@router.post("/api/admin/employee-accounts/bulk-import")
async def admin_bulk_import(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(_admin_dep),
):
    """批量导入:1 行 = 1 员工的 1 个账号。**全部回滚**:任一行校验失败整批不入库。

    校验失败返回 HTTP 400 + `{ok:false, errors:[{row, field, value, error}], inserted:0}`。
    成功返回 `{ok:true, inserted:N}`。

    员工姓名匹配:`User.full_name == 姓名 AND is_active=True`,公司不考虑重名 —
    查到 0 个或 ≥2 个都按错误处理(后者防御:未来若出现真重名会立刻暴露)。
    """
    content = await file.read()
    if not content:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": "文件为空"}], "inserted": 0},
            status_code=400,
        )

    rows, header_errors = read_xlsx_to_dicts(content, _BULK_IMPORT_HEADERS)
    if header_errors:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 1, "error": e} for e in header_errors], "inserted": 0},
            status_code=400,
        )
    if not rows:
        return JSONResponse(
            {"ok": False, "errors": [{"row": 0, "error": "模板没有数据行(只有表头)"}], "inserted": 0},
            status_code=400,
        )

    
    fullname_to_ids: dict[str, list[int]] = {}
    for uid, fn in (
        db.query(User.id, User.full_name)
        .filter(User.is_active == True, User.full_name.isnot(None))
        .all()
    ):
        fn = (fn or "").strip()
        if not fn:
            continue
        fullname_to_ids.setdefault(fn, []).append(uid)

    errors: list[dict[str, Any]] = []
    new_rows: list[EmployeeAccount] = []

    for idx, row in enumerate(rows, start=2):  
        full_name = row.get("员工姓名")
        name = row.get("账号名称")
        login_url = row.get("登录地址")
        username = row.get("登录账号")
        password = row.get("密码")
        notes = row.get("备注")

        
        if not full_name or not isinstance(full_name, str):
            errors.append({"row": idx, "field": "员工姓名", "value": full_name, "error": "员工姓名必填"})
            continue
        if not name:
            errors.append({"row": idx, "field": "账号名称", "value": None, "error": "账号名称必填"})
            continue
        if not username:
            errors.append({"row": idx, "field": "登录账号", "value": None, "error": "登录账号必填"})
            continue
        if not password:
            errors.append({"row": idx, "field": "密码", "value": None, "error": "密码必填"})
            continue

        
        candidates = fullname_to_ids.get(full_name.strip(), [])
        if len(candidates) == 0:
            errors.append({"row": idx, "field": "员工姓名", "value": full_name, "error": "员工不存在或已停用"})
            continue
        if len(candidates) >= 2:
            errors.append({
                "row": idx, "field": "员工姓名", "value": full_name,
                "error": f"员工姓名重复 (找到 {len(candidates)} 个),请在 admin 后台改名后重传"
            })
            continue
        owner_user_id = candidates[0]

        new_rows.append(EmployeeAccount(
            owner_user_id=owner_user_id,
            name=str(name).strip(),
            login_url=(str(login_url).strip() or None) if login_url else None,
            username=str(username).strip(),
            password=str(password),
            notes=(str(notes).strip() or None) if notes else None,
            sort=0,
            created_by=current_user.id,
        ))

    if errors:
        return JSONResponse(
            {"ok": False, "errors": errors, "inserted": 0},
            status_code=400,
        )

    db.add_all(new_rows)
    db.commit()
    return {"ok": True, "inserted": len(new_rows)}


@router.put("/api/admin/employee-accounts/{aid}", response_model=EmployeeAccountOut)
def admin_update_account(
    aid: int,
    payload: EmployeeAccountUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(_admin_dep),
):
    row = (
        db.query(EmployeeAccount)
        .options(joinedload(EmployeeAccount.owner))
        .filter(EmployeeAccount.id == aid)
        .first()
    )
    if not row:
        raise HTTPException(404, "账号记录不存在")

    data = payload.dict(exclude_unset=True)
    nullable_str_fields = {"login_url", "notes"}
    for field, val in data.items():
        if field == "password" and (val is None or not val.strip()):
            continue
        if isinstance(val, str) and field in {"name", "username"}:
            val = val.strip()
        
        if field in nullable_str_fields and val == "":
            val = None
        setattr(row, field, val)
    db.commit()
    db.refresh(row)
    return _to_out(row)


@router.post("/api/admin/employee-accounts/bulk-delete", response_model=EmployeeAccountBulkDeleteResponse)
def admin_bulk_delete_accounts(
    payload: EmployeeAccountBulkDelete,
    db: Session = Depends(get_db),
    _: User = Depends(_admin_dep),
):
    """批量删除账号(忽略不存在的 id,返回实际删除条数)。"""
    uniq_ids = list(dict.fromkeys(payload.ids))
    if not uniq_ids:
        raise HTTPException(400, "请至少选择一条账号")

    deleted = (
        db.query(EmployeeAccount)
        .filter(EmployeeAccount.id.in_(uniq_ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return EmployeeAccountBulkDeleteResponse(deleted=deleted)


@router.delete("/api/admin/employee-accounts/{aid}")
def admin_delete_account(
    aid: int,
    db: Session = Depends(get_db),
    _: User = Depends(_admin_dep),
):
    row = db.query(EmployeeAccount).filter(EmployeeAccount.id == aid).first()
    if not row:
        raise HTTPException(404, "账号记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}
