"""
门户核心 API:
- 工具 (Tool) 的维护 API,按部门授权
- 用户自定义链接 (UserLink)
- 用户首页布局 (UserHomepage)
- 门户聚合接口:/me/portal 一次性返回当前用户可见的所有工具、个人链接及首页布局
"""

import json
import re
from typing import List, Optional
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import or_, func
from sqlalchemy.orm import Session, joinedload, selectinload

from database import get_db
from perf_cache import TTLCache
from auth.models import User, Department
from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from portal.acl import user_can_see
from portal.models import Tool, UserLink, UserHomepage, UserSetting, IframeApp, Announcement, AnnouncementRead, MenuRouteIcon
from portal.menu_registry import MENU_LABELS, MENU_KEYS
from portal.menu_settings import get_effective_menu_settings, upsert_menu_setting
from portal.permission_registry import PERMISSION_NODES, RENDER_GROUP_OVERRIDES
from portal.image_display import ImageDisplayRequest, ImageDisplayResponse, resolve_public_images
from auth.models import Role
from portal.schemas import (
    ToolCreate, ToolUpdate, ToolOut,
    UserLinkCreate, UserLinkUpdate, UserLinkOut,
    HomepageLayout, UserSettingBody,
    IframeAppCreate, IframeAppUpdate, IframeAppOut,
    MenuItemOut, MenuAclUpdate, MenuRouteIconUpdate,
    ViewerOut,
    MoveRequest,
    AnnouncementCreate, AnnouncementUpdate, AnnouncementOut,
    AnnouncementReadsOut, AnnouncementReadUser,
)

router = APIRouter(prefix="/api/portal", tags=["门户"])


@router.post("/image-display/resolve", response_model=ImageDisplayResponse)
def resolve_image_display(payload: ImageDisplayRequest, _: User = Depends(get_current_active_user)):
    return resolve_public_images(payload.urls)


def _tool_to_out(t: Tool) -> ToolOut:
    return ToolOut(
        id=t.id, name=t.name, url=t.url, icon=t.icon,
        category=t.category, description=t.description, sort=t.sort,
        pinned_to_menu=t.pinned_to_menu, open_mode=t.open_mode,
        iframe_app_id=t.iframe_app_id,
        route=t.route,
        department_ids=[d.id for d in t.departments],
        user_ids=[u.id for u in t.users],
    )


_user_can_see = user_can_see  



def _norm_route(route: Optional[str]) -> str:
    return (route or "").strip()


def _assert_tool_route_unique(db: Session, open_mode: str, route: Optional[str], exclude_id: Optional[int] = None):
    
    if open_mode != "internal":
        return
    r = _norm_route(route)
    if not r:
        return
    q = db.query(Tool.id).filter(Tool.route == r, Tool.open_mode == "internal")
    if exclude_id is not None:
        q = q.filter(Tool.id != exclude_id)
    if db.query(q.exists()).scalar():
        raise HTTPException(409, f"内部工具路由「{r}」已被占用,请换一个路由")



def _swap_sort(db: Session, model, item, neighbor):
    
    
    
    
    
    for rank, row in enumerate(db.query(model).order_by(model.sort, model.id).all()):
        row.sort = rank
    item.sort, neighbor.sort = neighbor.sort, item.sort
    db.commit()
    db.refresh(item)
    return item



@router.get("/tools", response_model=List[ToolOut])
def list_tools(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    tools = db.query(Tool).order_by(Tool.sort, Tool.id).all()
    return [_tool_to_out(t) for t in tools]


@router.post("/tools", response_model=ToolOut)
def create_tool(payload: ToolCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    _assert_tool_route_unique(db, payload.open_mode, payload.route)
    tool = Tool(
        name=payload.name, url=payload.url, icon=payload.icon,
        category=payload.category, description=payload.description, sort=payload.sort,
        pinned_to_menu=payload.pinned_to_menu, open_mode=payload.open_mode,
        iframe_app_id=payload.iframe_app_id,
        route=_norm_route(payload.route),
    )
    if payload.department_ids:
        tool.departments = db.query(Department).filter(Department.id.in_(payload.department_ids)).all()
    if payload.user_ids:
        tool.users = db.query(User).filter(User.id.in_(payload.user_ids)).all()
    db.add(tool)
    db.commit()
    db.refresh(tool)
    return _tool_to_out(tool)


@router.put("/tools/{tool_id}", response_model=ToolOut)
def update_tool(tool_id: int, payload: ToolUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    tool = db.query(Tool).get(tool_id)
    if not tool:
        raise HTTPException(404, "工具不存在")
    _assert_tool_route_unique(db, payload.open_mode, payload.route, exclude_id=tool_id)
    tool.name = payload.name
    tool.url = payload.url
    tool.icon = payload.icon
    tool.category = payload.category
    tool.description = payload.description
    tool.sort = payload.sort
    tool.pinned_to_menu = payload.pinned_to_menu
    tool.open_mode = payload.open_mode
    tool.iframe_app_id = payload.iframe_app_id
    tool.route = _norm_route(payload.route)
    tool.departments = db.query(Department).filter(Department.id.in_(payload.department_ids)).all() if payload.department_ids else []
    tool.users = db.query(User).filter(User.id.in_(payload.user_ids)).all() if payload.user_ids else []
    db.commit()
    db.refresh(tool)
    return _tool_to_out(tool)


@router.delete("/tools/{tool_id}")
def delete_tool(tool_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    tool = db.query(Tool).get(tool_id)
    if not tool:
        raise HTTPException(404, "工具不存在")
    db.delete(tool)
    db.commit()
    return {"success": True}


@router.post("/tools/{tool_id}/move", response_model=ToolOut)
def move_tool(tool_id: int, payload: MoveRequest, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    item = db.query(Tool).get(tool_id)
    neighbor = db.query(Tool).get(payload.neighbor_id)
    if not item or not neighbor:
        raise HTTPException(404, "工具不存在")
    return _tool_to_out(_swap_sort(db, Tool, item, neighbor))



@router.get("/me/links", response_model=List[UserLinkOut])
def list_my_links(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    return db.query(UserLink).filter(UserLink.user_id == user.id).order_by(UserLink.sort, UserLink.id).all()


@router.post("/me/links", response_model=UserLinkOut)
def create_my_link(payload: UserLinkCreate, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    link = UserLink(user_id=user.id, **payload.model_dump())
    db.add(link)
    db.commit()
    db.refresh(link)
    return link


@router.put("/me/links/{link_id}", response_model=UserLinkOut)
def update_my_link(link_id: int, payload: UserLinkUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    link = db.query(UserLink).filter(UserLink.id == link_id, UserLink.user_id == user.id).first()
    if not link:
        raise HTTPException(404, "链接不存在")
    for k, v in payload.model_dump().items():
        setattr(link, k, v)
    db.commit()
    db.refresh(link)
    return link


@router.delete("/me/links/{link_id}")
def delete_my_link(link_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    link = db.query(UserLink).filter(UserLink.id == link_id, UserLink.user_id == user.id).first()
    if not link:
        raise HTTPException(404, "链接不存在")
    db.delete(link)
    db.commit()
    return {"success": True}



@router.get("/me/daily-tasks")
def get_my_daily_tasks(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    from portal.daily_tasks import get_daily_tasks

    return get_daily_tasks(db, user)


@router.get("/me/homepage", response_model=HomepageLayout)
def get_my_homepage(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    hp = db.query(UserHomepage).filter(UserHomepage.user_id == user.id).first()
    if not hp or not hp.layout_json:
        return HomepageLayout()
    try:
        return HomepageLayout(**json.loads(hp.layout_json))
    except Exception:
        return HomepageLayout()


@router.put("/me/homepage", response_model=HomepageLayout)
def save_my_homepage(payload: HomepageLayout, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    hp = db.query(UserHomepage).filter(UserHomepage.user_id == user.id).first()
    layout_str = json.dumps(payload.model_dump(), ensure_ascii=False)
    if not hp:
        hp = UserHomepage(user_id=user.id, layout_json=layout_str)
        db.add(hp)
    else:
        hp.layout_json = layout_str
    db.commit()
    return payload




_SETTING_NS_RE = re.compile(r"^[a-z0-9._-]{1,64}$")
_SETTING_MAX_BYTES = 40000


def _valid_namespace(ns: str) -> None:
    if not _SETTING_NS_RE.match(ns or ""):
        raise HTTPException(400, "非法配置命名空间")


@router.get("/me/settings/{namespace}")
def get_my_setting(
    namespace: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    _valid_namespace(namespace)
    row = (
        db.query(UserSetting)
        .filter(UserSetting.user_id == user.id, UserSetting.namespace == namespace)
        .first()
    )
    if not row:
        return {"value": None}
    try:
        return {"value": json.loads(row.value_json)}
    except Exception:
        return {"value": None}


@router.put("/me/settings/{namespace}")
def save_my_setting(
    namespace: str,
    body: UserSettingBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    _valid_namespace(namespace)
    payload = json.dumps(body.value, ensure_ascii=False)
    if len(payload.encode("utf-8")) > _SETTING_MAX_BYTES:
        raise HTTPException(413, "配置过大")
    row = (
        db.query(UserSetting)
        .filter(UserSetting.user_id == user.id, UserSetting.namespace == namespace)
        .first()
    )
    if not row:
        row = UserSetting(user_id=user.id, namespace=namespace, value_json=payload)
        db.add(row)
    else:
        row.value_json = payload
    db.commit()
    return {"value": body.value}



@router.get("/me/portal")
def get_my_portal(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """一次性返回:可见工具 + 个人链接 + 首页布局。前端首页只需一次请求。"""
    
    tools = [
        t for t in db.query(Tool)
        .options(selectinload(Tool.departments), selectinload(Tool.users))
        .order_by(Tool.sort, Tool.id).all()
        if _user_can_see(user, t.departments, t.users)
    ]
    links = db.query(UserLink).filter(UserLink.user_id == user.id).order_by(UserLink.sort, UserLink.id).all()

    hp = db.query(UserHomepage).filter(UserHomepage.user_id == user.id).first()
    layout = HomepageLayout()
    if hp and hp.layout_json:
        try:
            layout = HomepageLayout(**json.loads(hp.layout_json))
        except Exception:
            pass

    return {
        "tools": [_tool_to_out(t) for t in tools],
        "links": [UserLinkOut.model_validate(l) for l in links],
        "homepage": layout,
    }



@router.get("/iframe-apps", response_model=List[IframeAppOut])
def list_iframe_apps(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return db.query(IframeApp).order_by(IframeApp.id).all()


@router.post("/iframe-apps", response_model=IframeAppOut)
def create_iframe_app(payload: IframeAppCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    app = IframeApp(**payload.model_dump())
    db.add(app)
    db.commit()
    db.refresh(app)
    return app


@router.put("/iframe-apps/{app_id}", response_model=IframeAppOut)
def update_iframe_app(app_id: int, payload: IframeAppUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    app = db.query(IframeApp).get(app_id)
    if not app:
        raise HTTPException(404, "嵌入应用不存在")
    for k, v in payload.model_dump().items():
        setattr(app, k, v)
    db.commit()
    db.refresh(app)
    return app


@router.delete("/iframe-apps/{app_id}")
def delete_iframe_app(app_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    app = db.query(IframeApp).get(app_id)
    if not app:
        raise HTTPException(404, "嵌入应用不存在")
    db.delete(app)
    db.commit()
    return {"success": True}



@router.get("/iframe-apps/{app_id}/url")
def get_iframe_app_url(
    app_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    app = db.query(IframeApp).get(app_id)
    if not app:
        raise HTTPException(404, "嵌入应用不存在")
    return {"url": app.url, "name": app.name}



def _menu_item_out(item, department_ids: list[int], user_ids: list[int]) -> MenuItemOut:
    node = PERMISSION_NODES[item.key]
    return MenuItemOut(
        key=item.key,
        label=item.label,
        default_label=item.default_label,
        display_label=item.display_label,
        icon=item.icon,
        sort=item.sort,
        default_sort=item.default_sort,
        acl_managed=item.acl_managed,
        department_ids=department_ids,
        user_ids=user_ids,
        parent_key=node.parent_key,
        route=node.route,
        visibility_mode=node.visibility_mode.value,
        surface=node.surface.value,
        grantable=node.grantable,
        system_condition=node.system_gate,
        permission_notes=node.notes,
        covered_by_parent_grant=node.covered_by_parent_grant,
        render_group=RENDER_GROUP_OVERRIDES.get(item.key),
    )


@router.get("/menu-route-icons")
def list_menu_route_icons(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """按路由 path 配的图标覆盖。侧栏里没有 menu key 的子页靠它配图标。"""
    return {row.route: row.icon for row in db.query(MenuRouteIcon).all()}


@router.put("/menu-route-icons")
def save_menu_route_icons(
    payload: MenuRouteIconUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """增量更新:只处理 payload 里出现的 path;空值删除该覆盖(回落默认图标)。

    不做全量替换 —— 管理员一次只在一个模块下改几行,全量替换会把别处配好的抹掉。
    """
    for route, icon in (payload.icons or {}).items():
        route = (route or "").strip()
        if not route:
            continue
        value = (icon or "").strip()
        row = db.query(MenuRouteIcon).filter(MenuRouteIcon.route == route).first()
        if not value:
            if row:
                db.delete(row)
            continue
        if row:
            row.icon = value
        else:
            db.add(MenuRouteIcon(route=route, icon=value))
    db.commit()
    return {"success": True}


@router.get("/menu-acl", response_model=List[MenuItemOut])
def list_menu_acl(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """返回菜单注册表 + 每个菜单当前允许的部门 + 用户。"""
    from portal.models import MenuDeptAcl, MenuUserAcl
    drows = db.query(MenuDeptAcl).all()
    urows = db.query(MenuUserAcl).all()
    dept_by_menu: dict[str, list[int]] = {}
    for r in drows:
        dept_by_menu.setdefault(r.menu_key, []).append(r.department_id)
    user_by_menu: dict[str, list[int]] = {}
    for r in urows:
        user_by_menu.setdefault(r.menu_key, []).append(r.user_id)
    settings = get_effective_menu_settings(db)
    return [
        _menu_item_out(
            item,
            dept_by_menu.get(item.key, []),
            user_by_menu.get(item.key, []),
        )
        for item in sorted(settings.values(), key=lambda x: (x.sort, x.key))
    ]


@router.put("/menu-acl/{menu_key}", response_model=MenuItemOut)
def update_menu_acl(
    menu_key: str,
    payload: MenuAclUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),  
):
    from portal.models import MenuDeptAcl, MenuUserAcl
    settings = get_effective_menu_settings(db)
    current = settings.get(menu_key)
    if not current:
        raise HTTPException(400, f"未知菜单键: {menu_key}")
    if not current.acl_managed and ((payload.department_ids or []) or (payload.user_ids or [])):
        raise HTTPException(400, "此菜单固定对全员可见，不支持配置部门或员工权限")
    upsert_menu_setting(db, menu_key, payload.display_label, payload.sort, payload.icon)

    seen_dept = set()
    seen_user = set()
    if current.acl_managed:
        
        db.query(MenuDeptAcl).filter(MenuDeptAcl.menu_key == menu_key).delete()
        db.query(MenuUserAcl).filter(MenuUserAcl.menu_key == menu_key).delete()
        for did in payload.department_ids or []:
            if did in seen_dept:
                continue
            seen_dept.add(did)
            db.add(MenuDeptAcl(menu_key=menu_key, department_id=did))
        for uid in payload.user_ids or []:
            if uid in seen_user:
                continue
            seen_user.add(uid)
            db.add(MenuUserAcl(menu_key=menu_key, user_id=uid))
        db.commit()
        _menu_acl_cache.invalidate()  
    item = get_effective_menu_settings(db)[menu_key]
    return _menu_item_out(item, list(seen_dept), list(seen_user))




def _compute_viewers(item, db: Session) -> List[ViewerOut]:
    """给定工具，枚举所有 active 用户 + 算 user_can_see。

    返回每个 viewer + via 标签 + scope 摘要(店铺数 / 别名数 / 是否组长)。

    工具数据是 team-view，不依赖 store/alias scope，scope_empty 永远 false。
    """
    from auth.models import UserAlias, user_departments as _user_depts
    from stores.models import user_store_acl

    
    from sqlalchemy import func as _func
    store_counts = dict(
        db.query(user_store_acl.c.user_id, _func.count(user_store_acl.c.store_id))
        .group_by(user_store_acl.c.user_id).all()
    )
    alias_counts = dict(
        db.query(UserAlias.user_id, _func.count(UserAlias.alias))
        .group_by(UserAlias.user_id).all()
    )
    head_set: set[int] = set()
    for d in db.query(Department).filter(Department.head_user_ids.isnot(None)).all():
        try:
            for uid in (d.head_user_ids or []):
                head_set.add(int(uid))
        except TypeError:
            continue

    
    users = (
        db.query(User)
        .options(joinedload(User.role), joinedload(User.departments))
        .filter(User.is_active == True)  # noqa: E712
        .order_by(User.id)
        .all()
    )

    
    item_user_id_set = {u.id for u in (item.users or [])}
    item_dept_id_set = {d.id for d in (item.departments or [])}

    out: List[ViewerOut] = []
    for u in users:
        if not user_can_see(u, item.departments, item.users):
            continue
        if is_admin(u):
            via = "admin"
        elif u.id in item_user_id_set:
            via = "user_acl"
        else:
            via = "dept_acl"

        sc = int(store_counts.get(u.id, 0))
        ac = int(alias_counts.get(u.id, 0))
        is_head = u.id in head_set
        out.append(ViewerOut(
            user_id=u.id,
            full_name=u.full_name or "",
            username=u.username,
            role_code=u.role.code if u.role else None,
            via=via,
            store_count=sc,
            alias_count=ac,
            is_dept_head=is_head,
            scope_empty=False,
        ))
    return out


@router.get("/tools/{tool_id}/viewers", response_model=List[ViewerOut])
def list_tool_viewers(
    tool_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """反向查询:此工具当前能被谁看到 + 各人的数据 scope 摘要。"""
    tool = db.query(Tool).get(tool_id)
    if not tool:
        raise HTTPException(404, "工具不存在")
    return _compute_viewers(tool, db)





_menu_acl_cache = TTLCache(ttl=60.0, max_entries=4)


def _load_menu_acl_maps(db: Session) -> tuple[dict, dict]:
    from portal.models import MenuDeptAcl, MenuUserAcl
    dept_acl: dict[str, set[int]] = {}
    for r in db.query(MenuDeptAcl).all():
        dept_acl.setdefault(r.menu_key, set()).add(r.department_id)
    user_acl: dict[str, set[int]] = {}
    for r in db.query(MenuUserAcl).all():
        user_acl.setdefault(r.menu_key, set()).add(r.user_id)
    return dept_acl, user_acl


def get_user_visible_menu_keys(user: User, db: Session) -> set:
    """根据 menu_dept_acl + menu_user_acl 返回用户可见的菜单 key 集合。

    规则:
    - admin 永远全可见
    - 部门组长自动可见月度退货分析、周度Listing监控和每周销量增长，数据范围仍由店铺 ACL 限制
    - 普通员工:菜单 ACL 命中 (本人在 user ACL) 或 (本人部门在 dept ACL) 时可见
    - 除模块自动开放规则外，没有任何 ACL 记录的菜单 → 普通员工不可见

    性能:ACL maps 走 60s 进程缓存(见 _menu_acl_cache)，组长关系每次请求现查。
    """
    if is_admin(user):
        return set(MENU_KEYS)

    
    user_dept_ids = {d.id for d in (user.departments or [])}
    if not user_dept_ids and user.department_id:
        user_dept_ids = {user.department_id}  
    user_id = user.id

    dept_acl, user_acl = _menu_acl_cache.get_or_set("acl", lambda: _load_menu_acl_maps(db))

    from procurement_clearance.visibility import can_view_all
    visible = {"procurement_clearance"} if can_view_all(user) else set()
    
    visible.add("warehouse_fees")
    from auth.dept_head import get_head_dept_ids
    if get_head_dept_ids(user, db):
        visible.update({"monthly_returns", "listing_weekly", "listing_growth"})
    for k in MENU_KEYS:
        if user_id in user_acl.get(k, set()):
            visible.add(k); continue
        if user_dept_ids and (user_dept_ids & dept_acl.get(k, set())):
            visible.add(k); continue
    from purchase_negotiation.access import local_preview_menus
    return local_preview_menus(visible)









@router.get("/announcements", response_model=List[AnnouncementOut])
def list_announcements(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return db.query(Announcement).order_by(Announcement.id.desc()).all()


@router.post("/announcements", response_model=AnnouncementOut)
def create_announcement(payload: AnnouncementCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    ann = Announcement(**payload.model_dump())
    db.add(ann)
    db.commit()
    db.refresh(ann)
    return ann


@router.post("/announcements/upload-image")
async def upload_announcement_image(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
):
    from portal.announcement_images import upload_announcement_image as upload

    return await upload(file)


@router.put("/announcements/{ann_id}", response_model=AnnouncementOut)
def update_announcement(ann_id: int, payload: AnnouncementUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    ann = db.query(Announcement).get(ann_id)
    if not ann:
        raise HTTPException(404, "公告不存在")
    for k, v in payload.model_dump().items():
        setattr(ann, k, v)
    db.commit()
    db.refresh(ann)
    return ann


@router.delete("/announcements/{ann_id}")
def delete_announcement(ann_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    ann = db.query(Announcement).get(ann_id)
    if not ann:
        raise HTTPException(404, "公告不存在")
    db.delete(ann)
    db.commit()
    return {"success": True}


@router.get("/announcements/{ann_id}/reads", response_model=AnnouncementReadsOut)
def announcement_reads(ann_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """某条公告的已读/未读名单。

    基准「全体」= 在职用户(is_active=True,含管理员);
    read+unread 之和恒等于 total。已弃用账号的历史已读记录不计入。
    """
    ann = db.query(Announcement).get(ann_id)
    if not ann:
        raise HTTPException(404, "公告不存在")

    users = (
        db.query(User)
        .filter(User.is_active == True)  # noqa: E712
        .order_by(User.id.asc())
        .all()
    )
    read_map = {
        r.user_id: r.read_at
        for r in db.query(AnnouncementRead).filter(AnnouncementRead.announcement_id == ann_id).all()
    }

    read_list, unread_list = [], []
    for u in users:
        if u.id in read_map:
            read_list.append(AnnouncementReadUser(
                user_id=u.id, username=u.username, full_name=u.full_name, read_at=read_map[u.id]
            ))
        else:
            unread_list.append(AnnouncementReadUser(
                user_id=u.id, username=u.username, full_name=u.full_name, read_at=None
            ))
    read_list.sort(key=lambda x: x.read_at, reverse=True)  

    return AnnouncementReadsOut(
        announcement_id=ann_id,
        total=len(users),
        read_count=len(read_list),
        unread_count=len(unread_list),
        read=read_list,
        unread=unread_list,
    )


@router.get("/me/announcement", response_model=Optional[AnnouncementOut])
def my_latest_unread_announcement(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """返回当前用户「最新一条已发布且未读」的公告;没有则返回 null。

    可见判定:is_active=True 且(publish_at 为空 立即发布,或 publish_at<=now 已到点)。
    定时未到点的公告对用户不可见(惰性门控,不依赖 scheduler)。
    """
    latest = (
        db.query(Announcement)
        .filter(Announcement.is_active == True)  # noqa: E712
        .filter(or_(Announcement.publish_at.is_(None), Announcement.publish_at <= func.now()))
        .order_by(Announcement.id.desc())
        .first()
    )
    if not latest:
        return None
    seen = (
        db.query(AnnouncementRead)
        .filter(AnnouncementRead.user_id == user.id, AnnouncementRead.announcement_id == latest.id)
        .first()
    )
    return None if seen else latest


@router.post("/me/announcement/{ann_id}/read")
def mark_announcement_read(ann_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """把指定公告标记为当前用户已读(幂等)。"""
    exists = (
        db.query(AnnouncementRead)
        .filter(AnnouncementRead.user_id == user.id, AnnouncementRead.announcement_id == ann_id)
        .first()
    )
    if not exists:
        db.add(AnnouncementRead(user_id=user.id, announcement_id=ann_id))
        db.commit()
    return {"success": True}
