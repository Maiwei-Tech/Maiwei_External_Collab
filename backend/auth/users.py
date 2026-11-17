import logging
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload
from database import get_db
from auth.models import User, Role
from auth.schemas import (
    UserCreate, UserUpdate, UserResponse, UserWithRoleResponse, ApiResponse
)
from auth.utils import get_password_hash, is_admin
from auth.dependencies import get_current_active_user, require_admin

router = APIRouter(prefix="/api/users", tags=["用户管理"])
logger = logging.getLogger(__name__)


def wrap_response(data, msg: str = "success"):
    return ApiResponse(success=True, data=data, msg=msg)


def _build_head_maps(db: Session) -> tuple[dict, dict]:
    """一次扫 head_user_ids 非空的部门,建组长倒排(防列表循环里 N+1)。

    返回:
        head_by_dept: dept_id -> set(组长 user_id)
        head_depts_by_user: user_id -> [担任组长的 dept_id, ...]
    """
    from auth.models import Department
    head_by_dept: dict[int, set[int]] = {}
    head_depts_by_user: dict[int, list[int]] = {}
    for dep in db.query(Department).filter(Department.head_user_ids.isnot(None)).all():
        try:
            ids = {int(x) for x in (dep.head_user_ids or [])}
        except (TypeError, ValueError):
            continue  
        head_by_dept[dep.id] = ids
        for uid in ids:
            head_depts_by_user.setdefault(uid, []).append(dep.id)
    return head_by_dept, head_depts_by_user


@router.get("", response_model=ApiResponse[List[UserWithRoleResponse]])
def get_users(
    skip: int = 0,
    limit: int = 100000,  
    department_id: int = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    """列出员工,部门权威源是多对多 user_departments(过滤参数 department_id 也走多对多)。"""
    try:
        from auth.models import Department
        query = (
            db.query(User)
            .options(
                joinedload(User.role),
                joinedload(User.department),
                joinedload(User.departments),
            )
        )
        if department_id:
            
            query = query.filter(User.departments.any(Department.id == department_id))
        users = query.offset(skip).limit(limit).all()

        head_by_dept, head_depts_by_user = _build_head_maps(db)
        out: list[dict] = []
        for u in users:
            depts = list(u.departments or [])
            primary = depts[0] if depts else None
            d = {
                "id": u.id,
                "username": u.username,
                "full_name": u.full_name,
                "phone": u.phone,
                "role": u.role,
                "department": primary if primary else u.department,
                "departments": [
                    {
                        "id": x.id,
                        "name": x.name,
                        "is_head_here": u.id in head_by_dept.get(x.id, set()),
                    }
                    for x in depts
                ],
                "is_active": u.is_active,
                "created_at": u.created_at,
                "is_dept_head": u.id in head_depts_by_user,
                "head_dept_ids": head_depts_by_user.get(u.id, []),
                "must_change_password": bool(getattr(u, "must_change_password", False)),
            }
            out.append(d)
        return wrap_response([UserWithRoleResponse.model_validate(x) for x in out])
    except Exception as e:
        print(f"[ERROR] get_users failed: {e}")
        raise


@router.post("", status_code=status.HTTP_201_CREATED)
def create_user(
    user_data: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    existing_user = db.query(User).filter(
        User.username == user_data.username
    ).first()
    
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名已存在"
        )
    
    if user_data.role_id:
        role = db.query(Role).filter(Role.id == user_data.role_id).first()
        if not role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="角色不存在"
            )

    
    from auth.models import Department
    raw_ids = list(user_data.department_ids or [])
    if not raw_ids and user_data.department_id is not None:
        raw_ids = [user_data.department_id]
    dept_ids = list(dict.fromkeys([int(x) for x in raw_ids if x]))

    depts: list[Department] = []
    if dept_ids:
        depts = db.query(Department).filter(Department.id.in_(dept_ids)).all()
        if len(depts) != len(dept_ids):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="部分部门不存在"
            )

    new_user = User(
        username=user_data.username,
        hashed_password=get_password_hash(user_data.password),
        full_name=user_data.full_name,
        phone=user_data.phone,
        role_id=user_data.role_id,
        
        department_id=depts[0].id if depts else None,
        is_active=user_data.is_active
    )
    new_user.departments = depts

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return wrap_response(UserResponse.model_validate(new_user))


@router.get("/{user_id}")
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    user = (
        db.query(User)
        .options(
            joinedload(User.role),
            joinedload(User.department),
            joinedload(User.departments),
        )
        .filter(User.id == user_id)
        .first()
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="用户不存在"
        )
    depts = list(user.departments or [])
    primary = depts[0] if depts else user.department
    head_by_dept, head_depts_by_user = _build_head_maps(db)
    payload = {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "phone": user.phone,
        "role": user.role,
        "department": primary,
        "departments": [
            {
                "id": x.id,
                "name": x.name,
                "is_head_here": user.id in head_by_dept.get(x.id, set()),
            }
            for x in depts
        ],
        "is_active": user.is_active,
        "created_at": user.created_at,
        "is_dept_head": user.id in head_depts_by_user,
        "head_dept_ids": head_depts_by_user.get(user.id, []),
        "must_change_password": bool(getattr(user, "must_change_password", False)),
    }
    return wrap_response(UserWithRoleResponse.model_validate(payload))


@router.put("/{user_id}")
def update_user(
    user_id: int,
    user_data: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="用户不存在"
        )
    
    if user_data.full_name is not None:
        user.full_name = user_data.full_name
    
    if user_data.phone is not None:
        user.phone = user_data.phone
    
    if user_data.role_id is not None:
        role = db.query(Role).filter(Role.id == user_data.role_id).first()
        if not role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="角色不存在"
            )
        user.role_id = user_data.role_id
    
    
    from auth.models import Department
    new_dept_ids: List[int] | None = None
    if user_data.department_ids is not None:
        new_dept_ids = list(dict.fromkeys([int(x) for x in user_data.department_ids if x]))
    elif user_data.department_id is not None:
        
        new_dept_ids = [int(user_data.department_id)] if user_data.department_id else []

    if new_dept_ids is not None:
        depts = []
        if new_dept_ids:
            depts = db.query(Department).filter(Department.id.in_(new_dept_ids)).all()
            if len(depts) != len(new_dept_ids):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="部分部门不存在"
                )
        user.departments = depts
        
        user.department_id = depts[0].id if depts else None

    if user_data.is_active is not None:
        user.is_active = user_data.is_active
    
    db.commit()
    db.refresh(user)
    
    return wrap_response(UserResponse.model_validate(user))


@router.delete("/{user_id}")
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin)
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="用户不存在"
        )
    
    if user.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除自己的账户"
        )
    
    db.delete(user)
    db.commit()
    
    return wrap_response(None, "删除成功")



from pydantic import BaseModel
from typing import List as _List
from auth.models import UserAlias


class _AliasesPayload(BaseModel):
    aliases: _List[str]


@router.get("/{user_id}/aliases", response_model=_List[str])
def get_user_aliases(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    rows = db.query(UserAlias).filter(UserAlias.user_id == user_id).all()
    return [r.alias for r in rows]


@router.put("/{user_id}/aliases", response_model=_List[str])
def set_user_aliases(
    user_id: int,
    payload: _AliasesPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    user = db.query(User).get(user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    db.query(UserAlias).filter(UserAlias.user_id == user_id).delete()
    seen = set()
    for raw in payload.aliases or []:
        a = (raw or "").strip()
        if not a or a in seen:
            continue
        seen.add(a)
        db.add(UserAlias(user_id=user_id, alias=a[:60]))
    db.commit()
    return list(seen)




DEFAULT_PASSWORD = "REPLACE_ME_EXTERNAL_SECRET"


@router.post("/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """重置某员工密码为系统默认密码,并强制其下次登录修改。
    admin 看不到明文(明文是固定的 REPLACE_ME_EXTERNAL_SECRET)。"""
    user = db.query(User).get(user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    user.hashed_password = get_password_hash(DEFAULT_PASSWORD)
    user.must_change_password = True
    db.commit()
    return {
        "success": True,
        "msg": f"已重置「{user.full_name or user.username}」的密码为默认密码,该用户下次登录需修改",
    }




import re
from sqlalchemy import create_engine, text
from config import config
from auth.department import get_or_create_department_path


def _normalize_phone(raw: str) -> str:
    """See the collaboration README for environment and data scope."""
    if not raw:
        return ""
    s = re.sub(r"\D", "", raw)  
    if s.startswith("86") and len(s) > 11:
        s = s[2:]
    return s


def _split_full_name(raw: str) -> str:
    """See the collaboration README for environment and data scope."""
    if not raw:
        return ""
    return raw.split("|", 1)[0].strip()


@router.post("/sync-from-business")
def sync_users_from_business(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """从业务库 mwkj.user_ids 拉取所有员工,**只新增不修改**。

    - username = 联系手机去 +86
    - full_name = 姓名取 '|' 前
    - 部门 = 业务库的部门路径,跳过第一段(公司名),逐级 find_or_create
    - 密码 = bcrypt('REPLACE_ME_EXTERNAL_SECRET')
    - must_change_password = True
    - role_id = 默认 user 角色
    - 跳过条件:账号状态 != '正常' / 姓名空 / 联系手机空 / 门户 username 已存在
    """
    
    from db_url import build_board_db_url
    biz_eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)

    
    default_role = db.query(Role).filter(Role.code == 'user').first()
    default_role_id = default_role.id if default_role else None

    
    existing_usernames = {
        u for (u,) in db.query(User.username).all()
    }

    pwd_hash = get_password_hash(DEFAULT_PASSWORD)
    dept_stats = {'created': 0}

    created = 0
    skipped_existing: list[str] = []
    skipped_status: list[str] = []
    skipped_no_phone: list[str] = []
    skipped_no_name: list[str] = []
    skipped_dup_phone: set[str] = set()
    seen_phones: set[str] = set()

    with biz_eng.connect() as bc:
        rows = bc.execute(text("""
            SELECT `姓名` AS name, `联系手机` AS phone, `部门` AS dept,
                   `账号状态` AS status, `企业邮箱` AS email
            FROM user_ids
        """)).mappings().all()

    for r in rows:
        full_name = _split_full_name(r.get('name') or '')
        phone = _normalize_phone(r.get('phone') or '')
        biz_status = (r.get('status') or '').strip()
        dept_path = (r.get('dept') or '').strip()

        if biz_status and biz_status != '正常':
            skipped_status.append(full_name or phone or '?')
            continue
        if not full_name:
            skipped_no_name.append(phone or '?')
            continue
        
        if '公司' in full_name and dept_path and '/' not in dept_path:
            skipped_no_name.append(f"管理员:{full_name}")
            continue
        if not phone or len(phone) < 7:
            skipped_no_phone.append(full_name)
            continue
        if phone in seen_phones:
            skipped_dup_phone.add(f"{full_name}@{phone}")
            continue
        seen_phones.add(phone)
        if phone in existing_usernames:
            skipped_existing.append(f"{full_name}@{phone}")
            continue

        
        all_paths = [p.strip() for p in dept_path.split(',') if p.strip()] if dept_path else []
        all_depts = []
        for p in all_paths:
            d = get_or_create_department_path(db, p, dept_stats)
            if d and d not in all_depts:
                all_depts.append(d)

        u = User(
            username=phone,
            phone=phone,
            full_name=full_name,
            hashed_password=pwd_hash,
            role_id=default_role_id,
            
            department_id=all_depts[0].id if all_depts else None,
            is_active=True,
            must_change_password=True,
        )
        u.departments = all_depts
        db.add(u)
        created += 1
        existing_usernames.add(phone)

    db.commit()

    return {
        "success": True,
        "created": created,
        "departments_created": dept_stats.get('created', 0),
        "skipped_existing_count": len(skipped_existing),
        "skipped_existing": skipped_existing[:50],
        "skipped_status_count": len(skipped_status),
        "skipped_status": skipped_status[:20],
        "skipped_no_phone_count": len(skipped_no_phone),
        "skipped_no_phone": skipped_no_phone[:20],
        "skipped_no_name_count": len(skipped_no_name),
        "skipped_dup_phone_count": len(skipped_dup_phone),
        "skipped_dup_phone": list(skipped_dup_phone)[:20],
        "default_password_hint": DEFAULT_PASSWORD,
    }


@router.post("/sync/from-feishu")
def sync_users_from_feishu(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """飞书通讯录 → 业务库，再复用原有业务库 → 网站库同步。"""
    from feishu.contact_sync import ContactSnapshotError, sync_contacts_to_business
    from feishu.user_map import reset_user_map

    company_name = str((config.get("feishu") or {}).get("company_name") or "").strip()
    if not company_name:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "stage": "feishu_to_business",
                "business_updated": False,
                "message": "未配置 feishu.company_name",
            },
        )

    try:
        business_stats = sync_contacts_to_business(company_name)
    except ContactSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "stage": "feishu_to_business",
                "business_updated": False,
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        logger.exception("飞书通讯录写入业务库失败")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "stage": "feishu_to_business",
                "business_updated": False,
                "message": "飞书通讯录拉取或业务库写入失败，请查看后端日志",
            },
        ) from exc

    reset_user_map()
    try:
        portal_result = sync_users_from_business(db=db, _=_)
    except Exception as exc:
        db.rollback()
        logger.exception("业务库已更新，但同步到网站库失败")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "stage": "business_to_portal",
                "business_updated": True,
                "message": "业务库已更新，但同步到网站库失败；可再次点击安全重试",
                "feishu_to_business": business_stats,
            },
        ) from exc

    return {
        "success": True,
        "feishu_to_business": business_stats,
        "business_to_portal": portal_result,
    }




def _read_business_user_ids(rows) -> dict:
    """规范化业务库 user_ids 数据,返回 phone → row dict(只保留 phone+name 有效的)。
    每条带 _full_name / _phone / _dept(已 strip)。"""
    out: dict[str, dict] = {}
    seen = set()
    for r in rows:
        full_name = _split_full_name(r.get('name') or '')
        phone = _normalize_phone(r.get('phone') or '')
        dept_path = (r.get('dept') or '').strip()
        if not full_name or not phone or len(phone) < 7:
            continue
        
        if '公司' in full_name and dept_path and '/' not in dept_path:
            continue
        if phone in seen:
            continue
        seen.add(phone)
        d = dict(r)
        d['_full_name'] = full_name
        d['_phone'] = phone
        d['_dept'] = dept_path
        d['_status'] = (r.get('status') or '').strip()
        out[phone] = d
    return out


def _open_business_engine():
    
    from db_url import build_board_db_url
    return create_engine(build_board_db_url(charset=True), pool_pre_ping=True)


@router.get("/sync/preview")
def sync_preview(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """预览业务库 vs 门户的差异,**不写库**。

    返回:
        added[]   — 业务库有 + 门户没,且业务库 status='正常'
        changed[] — 同手机号,字段(姓名 / 部门集合)不一致
        missing[] — 门户有 + 业务库没了(或业务库 status≠'正常')
        biz_total / portal_total — 总览数字
    """
    biz_eng = _open_business_engine()
    with biz_eng.connect() as bc:
        rows = bc.execute(text("""
            SELECT `姓名` AS name, `联系手机` AS phone, `部门` AS dept,
                   `账号状态` AS status, `企业邮箱` AS email,
                   `职务` AS title, `直属上级` AS supervisor
            FROM user_ids
        """)).mappings().all()
    biz_all = _read_business_user_ids(rows)
    biz_active = {p: d for p, d in biz_all.items() if not d['_status'] or d['_status'] == '正常'}
    biz_inactive = {p: d for p, d in biz_all.items() if d['_status'] and d['_status'] != '正常'}

    from auth.department import find_department_path
    portal_users = (
        db.query(User)
        .options(joinedload(User.departments))
        .all()
    )
    portal_by_username = {u.username: u for u in portal_users}

    added: list[dict] = []
    changed: list[dict] = []
    missing: list[dict] = []

    
    for phone, biz in biz_active.items():
        if phone in portal_by_username:
            continue
        added.append({
            'phone': phone,
            'full_name': biz['_full_name'],
            'dept_path': biz['_dept'],
            'email': biz.get('email') or '',
            'title': biz.get('title') or '',
            'supervisor': biz.get('supervisor') or '',
        })

    
    for username, u in portal_by_username.items():
        if u.username == 'admin':
            continue  
        if username in biz_active:
            continue
        miss_reason = '业务库通讯录已移除'
        bz = biz_inactive.get(username)
        if bz:
            miss_reason = f"业务库账号状态={bz['_status']}"
        missing.append({
            'user_id': u.id,
            'username': u.username,
            'full_name': u.full_name,
            'phone': u.phone,
            'departments': [{'id': d.id, 'name': d.name} for d in (u.departments or [])],
            'is_active': u.is_active,
            'reason': miss_reason,
        })

    
    for username, u in portal_by_username.items():
        if username not in biz_active:
            continue
        biz = biz_active[username]
        diffs = []
        
        biz_name = biz['_full_name']
        portal_name = (u.full_name or '').strip()
        if portal_name != biz_name:
            diffs.append({
                'field': 'full_name',
                'label': '姓名',
                'before': portal_name,
                'after': biz_name,
            })
        
        biz_paths = [p.strip() for p in (biz['_dept'] or '').split(',') if p.strip()]
        biz_dept_objs = []
        for p in biz_paths:
            d = find_department_path(db, p)
            if d:
                biz_dept_objs.append(d)
        biz_dept_id_set = {d.id for d in biz_dept_objs}
        portal_dept_id_set = {d.id for d in (u.departments or [])}
        if biz_dept_id_set != portal_dept_id_set:
            diffs.append({
                'field': 'departments',
                'label': '部门',
                
                'before': sorted([d.name for d in (u.departments or [])]),
                'after': sorted([d.name for d in biz_dept_objs]),
                
                'before_ids': sorted(portal_dept_id_set),
                'after_ids': sorted(biz_dept_id_set),
                
                'after_missing_paths': [p for p in biz_paths if not find_department_path(db, p)],
            })
        if diffs:
            changed.append({
                'user_id': u.id,
                'username': u.username,
                'full_name': u.full_name,
                'phone': u.phone,
                'biz': {
                    'email': biz.get('email') or '',
                    'title': biz.get('title') or '',
                    'supervisor': biz.get('supervisor') or '',
                    'dept_path': biz['_dept'],
                },
                'diffs': diffs,
            })

    return wrap_response({
        'added': added,
        'changed': changed,
        'missing': missing,
        'biz_total': len(biz_active),
        'biz_inactive_total': len(biz_inactive),
        'portal_total': len([u for u in portal_users if u.username != 'admin']),
    })




class _ApplyChangesPayload(BaseModel):
    fields: List[str]  


@router.post("/{user_id}/apply-business-changes")
def apply_business_changes(
    user_id: int,
    payload: _ApplyChangesPayload,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """对单个用户从业务库重拉最新值,并应用 payload.fields 指定的字段到门户。

    支持的字段:
      - full_name:同步姓名
      - departments:解析业务库部门多路径 → 全部 find_or_create + 写入多对多
    """
    user = db.query(User).options(joinedload(User.departments)).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "用户不存在")

    biz_eng = _open_business_engine()
    with biz_eng.connect() as bc:
        
        target_phone = user.username  
        rows = bc.execute(text("""
            SELECT `姓名` AS name, `联系手机` AS phone, `部门` AS dept,
                   `账号状态` AS status
            FROM user_ids
        """)).mappings().all()
    biz_all = _read_business_user_ids(rows)
    biz = biz_all.get(target_phone)
    if not biz:
        raise HTTPException(404, "业务库已无此员工,无法应用变更")

    fields = set(payload.fields or [])
    applied = []

    if 'full_name' in fields:
        new_name = biz['_full_name']
        if new_name and (user.full_name or '').strip() != new_name:
            user.full_name = new_name
            applied.append('full_name')

    if 'departments' in fields:
        from auth.department import get_or_create_department_path
        all_paths = [p.strip() for p in (biz['_dept'] or '').split(',') if p.strip()]
        all_depts = []
        dept_stats = {'created': 0}
        for p in all_paths:
            d = get_or_create_department_path(db, p, dept_stats)
            if d and d not in all_depts:
                all_depts.append(d)
        user.departments = all_depts
        
        user.department_id = all_depts[0].id if all_depts else None
        applied.append('departments')

    db.commit()
    db.refresh(user)
    return wrap_response({
        'user_id': user.id,
        'applied': applied,
        'departments': [{'id': d.id, 'name': d.name} for d in (user.departments or [])],
        'full_name': user.full_name,
    })


@router.post("/{user_id}/deactivate")
def deactivate_user(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """停用员工(is_active=False)。员工立即无法登录,账号清单保留。"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "用户不存在")
    if user.username == 'admin':
        raise HTTPException(400, "不能停用 admin")
    user.is_active = False
    db.commit()
    return wrap_response({'user_id': user.id, 'is_active': False})


@router.post("/{user_id}/activate")
def activate_user(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """启用员工(is_active=True)。"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "用户不存在")
    user.is_active = True
    db.commit()
    return wrap_response({'user_id': user.id, 'is_active': True})




class _ChangePasswordPayload(BaseModel):
    old_password: str
    new_password: str


@router.post("/me/change-password")
def change_my_password(
    payload: _ChangePasswordPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """登录用户改自己的密码。改完清掉 must_change_password。"""
    from auth.utils import verify_password
    if not verify_password(payload.old_password, current_user.hashed_password):
        raise HTTPException(401, "原密码不正确")
    new_pwd = (payload.new_password or '').strip()
    if len(new_pwd) < 6:
        raise HTTPException(400, "新密码至少 6 位")
    if new_pwd == DEFAULT_PASSWORD:
        raise HTTPException(400, "新密码不能与默认密码相同")
    user = db.query(User).get(current_user.id)
    user.hashed_password = get_password_hash(new_pwd)
    user.must_change_password = False
    db.commit()
    return {"success": True, "msg": "密码已更新"}
