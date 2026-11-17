"""
店铺 API。

- 管理员:CRUD + 任意分配店铺-用户授权
- 普通用户:GET /api/stores/me/visible 拿到自己可见的店铺
- 双向编辑:
  - PUT /api/stores/{store_id}/users           设置某店铺的可访问用户列表
  - PUT /api/users/{user_id}/stores            (在 auth.users 里另开,见 stores_router_user)
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from database import get_db
from auth.models import User, UserAlias
from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from stores.models import Store, user_store_acl
from stores.schemas import (
    StoreCreate, StoreUpdate, StoreOut, UserMini, UserStoreAssign
)
from stores.acl import get_user_visible_stores

router = APIRouter(prefix="/api/stores", tags=["店铺"])


from portal.menu_access import require_menu
require_admin = require_menu("admin_center")


def _norm_name(s) -> str:
    """See the collaboration README for environment and data scope."""
    return (s or '').split('|')[0].strip()


def _select_sync_user(candidates):
    """同名时优先唯一在职账号；仍无法唯一判定时拒绝猜测。"""
    unique = {u.id: u for u in candidates}.values()
    active = [u for u in unique if bool(u.is_active)]
    if len(active) == 1:
        return active[0]
    if len(active) > 1:
        return None
    inactive = list(unique)
    return inactive[0] if len(inactive) == 1 else None


def _build_sync_user_index(all_users, aliases):
    """构建业务人名 → 门户账号映射，并返回无法安全判定的重名。"""
    users_by_id = {u.id: u for u in all_users}
    alias_candidates = {}
    for ua in aliases:
        user = users_by_id.get(ua.user_id)
        alias = _norm_name(ua.alias)
        if user and alias:
            alias_candidates.setdefault(alias, []).append(user)

    full_name_candidates = {}
    for user in all_users:
        full_name = _norm_name(user.full_name)
        if full_name:
            full_name_candidates.setdefault(full_name, []).append(user)

    name_to_user = {}
    ambiguous_names = set()
    for name, candidates in alias_candidates.items():
        selected = _select_sync_user(candidates)
        if selected:
            name_to_user[name] = selected
        else:
            ambiguous_names.add(name)

    
    for name, candidates in full_name_candidates.items():
        selected = _select_sync_user(candidates)
        if selected:
            name_to_user[name] = selected
            ambiguous_names.discard(name)
        else:
            name_to_user.pop(name, None)
            ambiguous_names.add(name)
    return name_to_user, sorted(ambiguous_names)


def _to_out(s: Store) -> StoreOut:
    return StoreOut(
        id=s.id, name=s.name, code=s.code, platform=s.platform, region=s.region,
        description=s.description, owner_user_id=s.owner_user_id, status=s.status,
        user_ids=[u.id for u in s.users],
        users=[UserMini.model_validate(u) for u in s.users],
        owner=UserMini.model_validate(s.owner) if s.owner else None,
    )


@router.get("", response_model=List[StoreOut])
def list_stores(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    rows = (
        db.query(Store)
          .options(selectinload(Store.users), selectinload(Store.owner))
          .order_by(Store.id)
          .all()
    )
    return [_to_out(s) for s in rows]


@router.get("/me/visible", response_model=List[StoreOut])
def list_my_visible(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """当前用户可见的店铺(给 BI 数据范围用)。"""
    return [_to_out(s) for s in get_user_visible_stores(user, db)]


@router.post("", response_model=StoreOut)
def create_store(payload: StoreCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    s = Store(
        name=payload.name, code=payload.code, platform=payload.platform,
        region=payload.region, description=payload.description,
        owner_user_id=payload.owner_user_id, status=payload.status,
    )
    if payload.user_ids:
        s.users = db.query(User).filter(User.id.in_(payload.user_ids)).all()
    db.add(s)
    db.commit()
    db.refresh(s)
    return _to_out(s)


@router.put("/{store_id}", response_model=StoreOut)
def update_store(store_id: int, payload: StoreUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    s = db.query(Store).get(store_id)
    if not s:
        raise HTTPException(404, "店铺不存在")
    s.name = payload.name
    s.code = payload.code
    s.platform = payload.platform
    s.region = payload.region
    s.description = payload.description
    s.owner_user_id = payload.owner_user_id
    s.status = payload.status
    s.users = db.query(User).filter(User.id.in_(payload.user_ids)).all() if payload.user_ids else []
    db.commit()
    db.refresh(s)
    return _to_out(s)


@router.delete("/{store_id}")
def delete_store(store_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    s = db.query(Store).get(store_id)
    if not s:
        raise HTTPException(404, "店铺不存在")
    db.delete(s)
    db.commit()
    return {"success": True}


@router.post("/sync-from-business")
def sync_from_business(
    db: Session = Depends(get_db), _: User = Depends(require_admin),
):
    """从业务库 amz_shop_list 同步店铺到门户 stores 表(admin 手动触发)。

    周期化自动版见 stores.sync_job.register_scheduled_job(每日跑一次)。
    """
    return sync_stores_from_business(db)


def sync_stores_from_business(db: Session) -> dict:
    """核心同步逻辑(endpoint 与 scheduler 共用)。

    - Shop_Name → Store.name(也写到 code 上方便后续匹配)
    - Country_name_where_the_mall_is_located → region
    - Merchandising(运营)→ 找 portal User.full_name/别名 一致的用户做 owner_user_id
    - Merchandising + person_in_charge 都自动加到 user_store_acl

    幂等:已存在(name 一致)的店铺会强制覆盖 owner_user_id 和 region。
    """
    from sqlalchemy import create_engine, text
    from db_url import build_board_db_url

    
    biz_eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)

    
    with biz_eng.connect() as bc:
        biz_rows = bc.execute(text("""
            SELECT Shop_Name, person_in_charge, Merchandising,
                   Country_name_where_the_mall_is_located AS country,
                   Store_status
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
        """)).mappings().all()

    
    
    all_users = db.query(User).all()
    name_to_user, ambiguous_user_names = _build_sync_user_index(
        all_users,
        db.query(UserAlias).all(),
    )

    
    country_zh_to_code = {
        '英国': 'UK', '美国': 'US', '德国': 'DE', '法国': 'FR', '西班牙': 'ES',
        '意大利': 'IT', '加拿大': 'CA', '日本': 'JP', '墨西哥': 'MX',
        '澳大利亚': 'AU', '比利时': 'BE', '荷兰': 'NL', '阿联酋': 'AE',
        '瑞典': 'SE', '波兰': 'PL', '土耳其': 'TR', '印度': 'IN', '巴西': 'BR',
    }

    created = 0
    updated = 0
    acl_added = 0
    skipped_no_user = []

    for r in biz_rows:
        shop_name = (r['Shop_Name'] or '').strip()
        if not shop_name:
            continue
        country_zh = (r.get('country') or '').strip()
        region = country_zh_to_code.get(country_zh, country_zh[:8] if country_zh else None)

        
        pic = _norm_name(r.get('person_in_charge'))
        merch = _norm_name(r.get('Merchandising'))
        owner_user = name_to_user.get(merch)

        
        biz_status = (r.get('Store_status') or '').strip()
        active = '正常' in biz_status or biz_status == ''

        
        existing = db.query(Store).filter(Store.name == shop_name).first()
        if existing:
            existing.code = shop_name  
            existing.region = region
            
            existing.owner_user_id = owner_user.id if owner_user else None
            existing.status = 'active' if active else 'archived'
            updated += 1
            store = existing
        else:
            store = Store(
                name=shop_name,
                code=shop_name,
                platform='Amazon',
                region=region,
                owner_user_id=owner_user.id if owner_user else None,
                status='active' if active else 'archived',
            )
            db.add(store)
            db.flush()  
            created += 1

        
        for nm in (pic, merch):
            if not nm:
                continue
            u = name_to_user.get(nm)
            if not u:
                skipped_no_user.append(f"{nm}@{shop_name}")
                continue
            
            exists = db.execute(
                user_store_acl.select().where(
                    (user_store_acl.c.user_id == u.id) &
                    (user_store_acl.c.store_id == store.id)
                )
            ).first()
            if not exists:
                db.execute(user_store_acl.insert().values(user_id=u.id, store_id=store.id))
                acl_added += 1

    db.commit()
    return {
        "success": True,
        "created": created,
        "updated": updated,
        "acl_added": acl_added,
        "skipped_no_matching_user": list(set(skipped_no_user))[:50],  
        "skipped_count": len(set(skipped_no_user)),
        "ambiguous_user_names": ambiguous_user_names,
    }


@router.put("/{store_id}/users", response_model=StoreOut)
def set_store_users(
    store_id: int, payload: UserStoreAssign,
    db: Session = Depends(get_db), _: User = Depends(require_admin),
):
    """店铺侧分配:把这个店铺的可访问用户重置为 store_ids 中传入的(误用名,实为 user_ids)。"""
    s = db.query(Store).get(store_id)
    if not s:
        raise HTTPException(404, "店铺不存在")
    user_ids = payload.store_ids  
    s.users = db.query(User).filter(User.id.in_(user_ids)).all() if user_ids else []
    db.commit()
    db.refresh(s)
    return _to_out(s)




user_router = APIRouter(prefix="/api/users", tags=["店铺"])


@user_router.get("/{user_id}/stores", response_model=List[int])
def get_user_stores(user_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    rows = db.execute(
        user_store_acl.select().where(user_store_acl.c.user_id == user_id)
    ).fetchall()
    return [r.store_id for r in rows]


@user_router.put("/{user_id}/stores", response_model=List[int])
def set_user_stores(
    user_id: int, payload: UserStoreAssign,
    db: Session = Depends(get_db), _: User = Depends(require_admin),
):
    """用户侧分配:把这个员工绑定的店铺集合重置为 store_ids。"""
    user = db.query(User).get(user_id)
    if not user:
        raise HTTPException(404, "用户不存在")
    
    db.execute(user_store_acl.delete().where(user_store_acl.c.user_id == user_id))
    
    for sid in payload.store_ids or []:
        db.execute(user_store_acl.insert().values(user_id=user_id, store_id=sid))
    db.commit()
    return list(payload.store_ids or [])
