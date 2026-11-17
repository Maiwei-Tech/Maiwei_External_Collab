from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload, selectinload
from pydantic import BaseModel
from typing import Callable, Optional, List
from datetime import datetime

from database import get_db
from auth.models import User
from auth.utils import verify_password, create_access_token, ACCESS_TOKEN_EXPIRE_MINUTES, decode_access_token, is_admin, token_expires_iso
from auth.dependencies import get_current_active_user
from auth.login_audit import record_successful_login
from warehouse_storage_fees import availability as storage_fees_availability

router = APIRouter(prefix="", tags=["PureAdmin前端对接"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")

_amz_menu_business_engine = None


def _get_amz_menu_business_engine():
    global _amz_menu_business_engine
    if _amz_menu_business_engine is None:
        from sqlalchemy import create_engine
        from db_url import build_board_db_url
        _amz_menu_business_engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _amz_menu_business_engine


def _can_view_amz_person(current_user: User, db: Session, visible_menus: Optional[set] = None) -> bool:
    """Return whether a non-admin user should see the AMZ owner BI page."""
    if is_admin(current_user):
        return True

    try:
        from auth.dept_head import get_head_dept_ids
        if get_head_dept_ids(current_user, db):
            return True
    except Exception:
        pass

    full_name = (current_user.full_name or "").strip()
    if not full_name:
        return False

    
    
    
    if visible_menus is not None and "amz_person" in visible_menus:
        try:
            from stores.acl import get_user_visible_store_ids
            if get_user_visible_store_ids(current_user, db):
                return True
        except Exception:
            pass

    try:
        engine = _get_amz_menu_business_engine()
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT 1
                    FROM amz_shop_list
                    WHERE TRIM(COALESCE(person_in_charge, '')) = :full_name
                      AND COALESCE(Store_status, '正常') = '正常'
                    LIMIT 1
                    """
                ),
                {"full_name": full_name},
            ).first()
        return bool(row)
    except Exception:
        return False


def legacy_amz_node_allowed(
    key: str,
    *,
    is_user_admin: bool,
    visible_menus: set[str],
    can_view_person: Callable[[], bool],
) -> bool:
    """Pure characterization of the current AMZ route visibility rules.

    can_view_person 传零参可调用而不是 bool:负责人条件要查部门负责人 + 跨库查
    amz_shop_list,原来靠 `and` 右侧短路,只有真拿到 amz 授权的人才付这个开销。
    这里保持同样的惰性,否则每个用户每次拉路由都会白跑一次跨库查询。
    """
    if key == "amz_bi":
        return is_user_admin
    if key == "company_insights":
        return is_user_admin or key in visible_menus
    if key in {"shipping", "weekly_forecast", "weekly_forecast_board"}:
        return key in visible_menus
    if key == "amz_person":
        return ("amz" in visible_menus or key in visible_menus) and can_view_person()
    return "amz" in visible_menus or key in visible_menus


def get_current_user_for_pure(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception
    
    user_id: str = payload.get("user_id")
    if user_id is None:
        raise credentials_exception
    
    user = db.query(User).options(joinedload(User.role)).filter(User.id == int(user_id)).first()
    if user is None:
        raise credentials_exception
    
    return user


class PureLoginRequest(BaseModel):
    username: str
    password: str


class PureUserInfo(BaseModel):
    avatar: str
    username: str
    nickname: str
    roles: List[str]
    
    


class PureTokenResponse(BaseModel):
    success: bool
    data: dict


@router.post("/api/login", response_model=PureTokenResponse)
def pure_login(request: PureLoginRequest, http_request: Request, db: Session = Depends(get_db)):
    """Pure Admin 前端登录接口"""
    user = db.query(User).options(joinedload(User.role)).filter(User.username == request.username).first()
    
    if not user or not verify_password(request.password, user.hashed_password):
        return {
            "success": False,
            "data": {},
            "msg": "用户名或密码错误"
        }
    
    access_token = create_access_token(
        data={"sub": str(user.id), "username": user.username, "user_id": user.id}
    )
    
    roles = []
    if user.role:
        roles.append(user.role.code)
    
    response = {
        "success": True,
        "data": {
            "avatar": "https://avatars.githubusercontent.com/u/44761321",
            "username": user.username,
            "nickname": user.full_name or user.username,
            "roles": roles,
            "accessToken": access_token,
            "refreshToken": access_token + "_refresh",
            
            
            "expires": token_expires_iso(access_token),
            "mustChangePassword": bool(getattr(user, "must_change_password", False)),
        }
    }
    record_successful_login(http_request, user_id=user.id, name=user.full_name or "")
    return response


@router.get("/api/userinfo")
def pure_get_userinfo(current_user: User = Depends(get_current_user_for_pure), db: Session = Depends(get_db)):
    """获取用户信息"""
    roles = []
    if current_user.role:
        roles.append(current_user.role.code)
    
    return {
        "success": True,
        "data": {
            "avatar": "https://avatars.githubusercontent.com/u/44761321",
            "username": current_user.username,
            "nickname": current_user.full_name or current_user.username,
            "roles": roles,
            "mustChangePassword": bool(getattr(current_user, "must_change_password", False)),
        }
    }


@router.post("/api/refresh-token")
def pure_refresh_token(
    token: str = Depends(oauth2_scheme),
    current_user: User = Depends(get_current_user_for_pure),
):
    """刷新token

    注意 sub 必须是 str(user.id),跟 /api/login 保持一致。
    `auth.dependencies.get_current_user` 会执行 `int(sub)`,
    如果 sub 是 username 字符串会抛 ValueError → 500。
    """
    
    
    _p = decode_access_token(token)
    if _p and _p.get("imp"):
        raise HTTPException(status_code=401, detail="视角模式不支持刷新,请退出视角或重新登录")
    access_token = create_access_token(
        data={
            "sub": str(current_user.id),
            "username": current_user.username,
            "user_id": current_user.id,
        }
    )
    
    return {
        "success": True,
        "data": {
            "accessToken": access_token,
            "refreshToken": access_token + "_refresh",
            "expires": token_expires_iso(access_token)
        }
    }


def _payroll_navigation_access(
    current_user: User = Depends(get_current_user_for_pure),
    db: Session = Depends(get_db),
    token: str = Depends(oauth2_scheme),
) -> bool:
    from warehouse_payroll.access import can_access

    payload = decode_access_token(token)
    if not payload or payload.get("imp") or payload.get("act"):
        return False
    return can_access(db, current_user)


@router.get("/get-async-routes")
def pure_get_async_routes(
    current_user: User = Depends(get_current_user_for_pure),
    db: Session = Depends(get_db),
    payroll_visible: bool = Depends(_payroll_navigation_access),
):
    """动态路由菜单 - 数据库驱动。

    返回结构:
      1. 仓库看板:独立菜单授权，渲染在云仓管理中
      2. 工具(/tools):pinned_to_menu=True 的 Tool + 「全部工具」兜底
      3. 管理入口(仅 admin):系统管理 / 门户配置
    """
    from portal.models import Tool
    from portal.acl import user_can_see
    from portal.router import get_user_visible_menu_keys
    from portal.menu_settings import get_effective_menu_settings, menu_icon, menu_label, menu_sort
    from portal.permission_runtime import new_resolver_enabled, resolve_visible_menu_keys

    is_user_admin = is_admin(current_user)
    routes = []
    
    
    
    granted_menus = get_user_visible_menu_keys(current_user, db)
    use_new_resolver = new_resolver_enabled()
    if use_new_resolver:
        visible_menus = resolve_visible_menu_keys(
            current_user,
            granted_menus,
            
            {"amz_person": lambda: _can_view_amz_person(current_user, db, granted_menus)},
        )
    else:
        visible_menus = granted_menus
    
    visible_menus = set(visible_menus) | {"warehouse_fees"}
    menu_settings = get_effective_menu_settings(db)

    
    routes.append({
        "path": "/profile",
        "meta": {"title": "个人", "showLink": False, "rank": 999},
        "children": [
            {
                "path": "/profile/change-password",
                "name": "ChangePassword",
                "component": "profile/change-password",
                "meta": {"title": "修改密码", "showLink": False},
            },
        ],
    })

    
    
    
    
    
    routes.append({
        "path": "/exception-info",
        "meta": {"title": "异常速览", "showLink": False, "rank": 998},
        "children": [
            {
                "path": "/exception-info/index",
                "name": "WarehouseExceptionInfo",
                "component": "",
                "meta": {"title": "异常速览", "showLink": False,
                         "frameSrc": "/purchase-warehouse-app/exception-info.html"},
            },
        ],
    })

    
    routes.append({
        "path": "/my-accounts",
        "redirect": "/my-accounts/index",
        "meta": {
            "title": "我的账号",
            "icon": "ep:key",
            "rank": 3,
        },
        "children": [
            {
                "path": "/my-accounts/index",
                "name": "MyAccounts",
                "component": "my-accounts/index",
                "meta": {"title": "我的账号", "icon": "ep:key"},
            },
        ],
    })

    
    
    
    
    
    
    
    if "online_exam" in visible_menus:
        routes.append({
            "path": "/online-exam",
            "redirect": "/online-exam/index",
            "meta": {
                "title": "在线考试",
                "icon": "ri/task-line",
                "rank": 45,
            },
            "children": [
                {
                    "path": "/online-exam/index",
                    "name": "OnlineExam",
                    "component": "online-exam/index",
                    "meta": {"title": "在线考试", "icon": "ri/task-line"},
                },
                {
                    "path": "/online-exam/review/:attemptId",
                    "name": "OnlineExamReview",
                    "component": "online-exam/review",
                    "meta": {"title": "考试复盘", "showLink": False, "activePath": "/online-exam/index"},
                },
            ],
        })

    
    
    
    routes.append({
        "path": "/suggestions",
        "redirect": "/suggestions/index",
        "meta": {
            "title": "匿名建议",
            "icon": "ri/feedback-line",
            
            "rank": 6.5,
        },
        "children": [
            {
                "path": "/suggestions/index",
                "name": "Suggestions",
                "component": "suggestions/index",
                "meta": {"title": "匿名建议", "icon": "ri/feedback-line"},
            },
        ],
    })

    
    
    
    def _amz_can(key):
        if use_new_resolver:
            return key in visible_menus
        return legacy_amz_node_allowed(
            key,
            is_user_admin=is_user_admin,
            visible_menus=granted_menus,
            can_view_person=lambda: _can_view_amz_person(current_user, db, granted_menus),
        )

    shipping_frame_src = "/shipping-app/index.html?v=20260630-oa-polish"
    weekly_forecast_frame_src = "/weekly-forecast-app/index.html?v=20260720-init"
    weekly_forecast_board_frame_src = "/weekly-forecast-app/board.html?v=20260720-init"

    
    
    
    
    
    
    
    
    
    
    
    
    
    shipping_route = {
        "path": "/amz/shipping", "name": "AmzShipping",
        "meta": {
            "title": "发货审批",
            "icon": "ep:van",
            "frameSrc": shipping_frame_src,
            "keepAlive": True,
        },
    }
    _purchase_defs = [
        ("weekly_forecast", {
            "path": "/amz/weekly-forecast", "name": "AmzWeeklyForecast",
            "meta": {
                "title": "周度预估",
                "icon": "ep:calendar",
                "frameSrc": weekly_forecast_frame_src,
                "keepAlive": True,
            },
        }),
        ("weekly_forecast_board", {
            "path": "/amz/weekly-forecast-board", "name": "AmzWeeklyForecastBoard",
            "meta": {
                "title": "周度预估汇总",
                "icon": "ep:data-analysis",
                "frameSrc": weekly_forecast_board_frame_src,
                "keepAlive": True,
            },
        }),
    ]

    _amz_defs = [
        ("amz_bi", {
            "path": "/amz/bi", "name": "AmzBi",
            "meta": {"title": "经营驾驶舱", "icon": "ep:odometer", "frameSrc": "/mwkj2-app/index.html?v=20261020-personal-progress"},
        }),
        ("amz_person", {
            "path": "/amz/person", "name": "AmzPerson",
            "meta": {"title": "负责人看板", "icon": "ep:user", "frameSrc": "/mwkj2-app/person.html?v=20261028-ad-tier-reason-v2"},
        }),
        ("amz_merchandising", {
            "path": "/amz/merchandising", "name": "AmzMerchandising",
            "meta": {"title": "店铺经营复盘", "icon": "ep:data-board", "frameSrc": "/mwkj2-app/merchandising.html?v=20261104-assessment-period"},
        }),
        
        ("amz_inventory", {
            "path": "/amz/inventory", "name": "AmzInventory",
            "meta": {"title": "铺货店铺总览", "icon": "ep:box", "frameSrc": "/mwkj2-app/inventory.html?v=20261019-fr-scorecard-data"},
        }),
        ("amz_product_ops_bi", {
            "path": "/amz/product-ops-bi", "name": "AmzProductOpsBi",
            "component": "product-ops-bi/index",
            "meta": {"title": "产品经营分析", "icon": "ep:trend-charts", "keepAlive": True},
        }),
        ("company_insights", {
            "path": "/amz/company-insights", "name": "CompanyInsights",
            "component": "company-insights/index",
            "meta": {"title": "公司经营全景", "icon": "ep:trend-charts", "keepAlive": True},
        }),
        ("amz_restock_workbench", {
            "path": "/amz/restock-workbench", "name": "AmzRestockWorkbench",
            
            
            "component": "ops-terminal/index",
            "meta": {
                "title": "产品经营",
                "icon": "ep:goods-filled",
                "keepAlive": True,
                
                "reuseByPath": True,
            },
        }),
        
        
        
        
        
        
        
        ("amz_clearance", {
            "path": "/amz/clearance", "name": "AmzClearance",
            "component": "clearance-bi/index",
            "meta": {"title": "清退平台数据", "icon": "ep:sold-out", "keepAlive": True},
        }),
    ]
    amz_children = [route for key, route in _amz_defs if _amz_can(key)]
    if amz_children:
        routes.append({
            "path": "/amz",
            "meta": {
                "title": "亚马逊运营",
                "icon": "ep:shopping-cart-full",
                "rank": 10,
            },
            "children": amz_children,
        })

    
    
    
    
    purchase_children = [route for key, route in _purchase_defs if _amz_can(key)]
    if purchase_children:
        routes.append({
            "path": "/purchase",
            "meta": {
                "title": "采购",
                "icon": "ep:shopping-trolley",
                "rank": 105,      
            },
            "children": purchase_children,
        })

    
    
    
    
    
    approval_children = []
    if "approval" in visible_menus:
        approval_children.extend([
            {
                "path": "/approval/index",
                "name": "ApprovalIndex",
                "component": "approval/index",
                "meta": {"title": "审批中心", "icon": "ep:stamp"},
            },
            {
                "path": "/approval/launch",
                "name": "ApprovalLaunch",
                "component": "approval/launch",
                "meta": {"title": "发起审批", "icon": "ep:plus"},
            },
            {
                "path": "/approval/detail/:id",
                "name": "ApprovalDetail",
                "component": "approval/detail",
                "meta": {"title": "审批详情", "showLink": False, "activePath": "/approval/index"},
            },
            {
                "path": "/approval/admin",
                "name": "ApprovalAdmin",
                "component": "approval/admin/index",
                "meta": {"title": "审批管理", "icon": "ep:setting"},
            },
            {
                "path": "/approval/admin/designer/:id",
                "name": "ApprovalDesigner",
                "component": "approval/admin/designer",
                "meta": {"title": "流程设计", "showLink": False, "activePath": "/approval/admin"},
            },
        ])
    if "approval" in visible_menus and is_user_admin:
        approval_children.append({
            "path": "/approval/intelligence", "name": "ApprovalIntelligence",
            "component": "approval/intelligence",
            "meta": {"title": "审批AI员工", "icon": "ep:stamp"},
        })
    if _amz_can("shipping"):
        approval_children.append(shipping_route)
    if approval_children:
        
        
        
        
        
        only_shipping = "approval" not in visible_menus
        routes.append({
            "path": "/approval-shipping" if only_shipping else "/approval",
            
            
            "redirect": approval_children[0]["path"],
            "meta": {
                "title": "审批中心",
                "icon": "ep:stamp",
                
                
                "rank": menu_sort(menu_settings, "shipping", 115) if only_shipping else 6,
            },
            "children": approval_children,
        })
        
        
        

    
    
    
    
    
    if "warehouse_exception" in visible_menus:
        routes.append({
            "path": "/warehouse-exception",
            "redirect": "/warehouse-exception/center",
            "meta": {"title": "云仓异常处理", "icon": "ph/warning", "rank": 99},
            "children": [
                {
                    "path": "/warehouse-exception/center",
                    "name": "PurchaseWarehouseExceptionCenter",
                    "component": "purchase-warehouse/exception-center",
                    "meta": {"title": "异常处理台"},
                },
                
                
                
                
                
                
                
                {
                    "path": "/warehouse-exception/return-task",
                    "name": "WarehouseReturnTask",
                    "component": "",
                    "meta": {"title": "退货任务", "showLink": False,
                             "frameSrc": "/purchase-warehouse-app/return-task.html"},
                },
            ],
        })
    else:
        
        
        
        
        
        
        
        routes.append({
            "path": "/exception-mine",
            "meta": {"title": "我的异常单", "showLink": False, "rank": 996},
            "children": [
                {
                    "path": "/warehouse-exception/center",
                    "name": "PurchaseWarehouseExceptionCenter",
                    "component": "purchase-warehouse/warehouse-legacy-redirect",
                    "meta": {"title": "我的异常单", "showLink": False,
                             "warehouseConfirmationTab": "exception",
                             "activePath": "/warehouse-confirmation/index"},
                },
                {
                    "path": "/warehouse-exception/return-task",
                    "name": "WarehouseReturnTask",
                    "component": "",
                    "meta": {"title": "退货任务", "showLink": False,
                             "frameSrc": "/purchase-warehouse-app/return-task.html"},
                },
            ],
        })

    
    
    
    if "warehouse_qc" in visible_menus:
        routes.append({
            "path": "/warehouse-qc",
            "redirect": "/warehouse-qc/workbench",
            "meta": {"title": "质检", "icon": "ph/seal-check", "rank": 101},
            "children": [
                {
                    "path": "/warehouse-qc/workbench",
                    "name": "WarehouseQcWorkbench",
                    
                    "meta": {"title": "质检工作台",
                             "frameSrc": "/purchase-warehouse-app/qc-workbench.html"},
                },
                
                
                
                
                {
                    "path": "/warehouse-qc/labels",
                    "name": "WarehouseQcLabels",
                    "component": "",
                    "meta": {"title": "质检打印", "icon": "ep/printer",
                             "frameSrc": "/purchase-warehouse-app/qc-labels.html"},
                },
                
                
                
                
                {
                    "path": "/warehouse-qc/board",
                    "name": "WarehouseQcBoard",
                    "component": "",
                    "meta": {"title": "收板", "icon": "ph/stack",
                             "frameSrc": "/purchase-warehouse-app/qc-board.html"},
                },
                
                
                
                {
                    "path": "/warehouse-qc/records",
                    "name": "WarehouseQcRecords",
                    "component": "purchase-warehouse/qc-records",
                    "meta": {"title": "质检记录", "icon": "ph/table"},
                },
            ],
        })
        
        

    
    
    
    if "warehouse_inbound" in visible_menus:
        routes.append({
            "path": "/warehouse-inbound",
            "redirect": "/warehouse-inbound/workbench",
            "meta": {"title": "入库", "icon": "ph/tray", "rank": 103},
            "children": [
                {
                    "path": "/warehouse-inbound/workbench",
                    "name": "WarehouseInboundWorkbench",
                    
                    "meta": {"title": "入库工作台",
                             "frameSrc": "/purchase-warehouse-app/inbound.html"},
                },
                {
                    
                    "path": "/warehouse-inbound/records",
                    "name": "WarehouseInboundRecords",
                    "component": "purchase-warehouse/inbound-records",
                    "meta": {"title": "入库记录"},
                },
                
                
                
                
                {
                    "path": "/warehouse-inbound/outbound",
                    "name": "WarehouseOutboundWorkbench",
                    
                    "meta": {"title": "出库工作台",
                             "frameSrc": "/purchase-warehouse-app/outbound.html"},
                },
                {
                    "path": "/warehouse-inbound/outbound-records",
                    "name": "WarehouseOutboundRecords",
                    "component": "purchase-warehouse/outbound-records",
                    "meta": {"title": "出库记录"},
                },
                {
                    
                    
                    
                    "path": "/warehouse-inbound/stock-locations",
                    "name": "WarehouseStockLocations",
                    "component": "purchase-warehouse/outbound-records",
                    "meta": {"title": "库位查询"},
                    "query": {"view": "locations"},
                },
            ],
        })

    
    
    
    
    
    
    
    
    
    
    if "warehouse_admin" in visible_menus:
        routes.append({
            "path": "/warehouse-admin",
            "redirect": "/warehouse-admin/locations",
            "meta": {"title": "云仓管理", "icon": "ph/gear", "rank": 104},
            "children": [
                {
                    
                    
                    
                    
                    "path": "/warehouse-admin/locations",
                    "name": "WarehouseAdminLocations",
                    "component": "purchase-warehouse/locations",
                    "meta": {"title": "云仓设置", "icon": "ph/grid-nine"},
                },
                {
                    
                    
                    "path": "/warehouse-admin/trace",
                    "name": "WarehouseAdminTrace",
                    "component": "purchase-warehouse/trace",
                    "meta": {"title": "全流程追溯", "icon": "ph/file-search"},
                },
                {
                    
                    
                    
                    "path": "/warehouse-admin/pack-grades",
                    "name": "WarehousePackGrades",
                    "component": "purchase-warehouse/pack-grades",
                    "meta": {"title": "打包难度", "icon": "ph/sliders-horizontal"},
                },
                {
                    "path": "/warehouse-admin/dashboard",
                    "name": "PurchaseWarehouseDashboard",
                    "component": "purchase-warehouse/dashboard",
                    "meta": {"title": "到货作业看板", "icon": "ph/presentation"},
                },
                {
                    
                    
                    
                    
                    "path": "/warehouse-admin/digital-twin",
                    "name": "WarehouseDigitalTwin",
                    "component": "purchase-warehouse/digital-twin",
                    "meta": {"title": "数字孪生看板", "icon": "ph/cube"},
                },
                {
                    
                    
                    
                    "path": "/warehouse-admin/assembly-records",
                    "name": "WarehouseAssemblyRecords",
                    "component": "purchase-warehouse/assembly-records",
                    "meta": {"title": "组装记录", "icon": "ph/table"},
                },
                {
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    
                    "path": "/product-lifecycle/index",
                    "name": "WarehouseLogisticsBI",
                    "meta": {"title": "物流渠道洞察", "icon": "ph/chart-line-up"},
                },
                {
                    
                    
                    
                    
                    "path": "/warehouse-admin/logistics-analysis",
                    "name": "WarehouseLogisticsAnalysis",
                    "component": "purchase-warehouse/logistics-analysis",
                    "meta": {"title": "物流数据分析", "icon": "ph/truck"},
                },
            ],
        })

    
    
    for key, path, name, component, title, icon in (
        ("warehouse_bi", "/warehouse-bi/index", "WarehouseBI", "warehouse-bi/index", "仓库 BI", "ri/home-4-line"),
        ("shipping_board", "/shipping-board/index", "ShippingBoard", "shipping-board/index", "发货看板", "ep:van"),
    ):
        if key not in visible_menus:
            continue
        warehouse_route = next((r for r in routes if r.get("path") == "/warehouse-admin"), None)
        if warehouse_route is None:
            warehouse_route = {
                "path": "/warehouse-admin", "redirect": path,
                "meta": {"title": "云仓管理", "icon": "ph/gear", "rank": 104}, "children": [],
            }
            routes.append(warehouse_route)
        warehouse_route["children"].append({
            "path": path, "name": name, "component": component,
            "meta": {"title": menu_label(menu_settings, key, title),
                     "icon": menu_icon(menu_settings, key, icon), "showParent": True},
        })

    if storage_fees_availability.ENABLED and ("warehouse_storage_fees" in visible_menus or "warehouse_storage_fees_manage" in granted_menus):
        warehouse_route = next((r for r in routes if r.get("path") == "/warehouse-admin"), None)
        if warehouse_route is None:
            warehouse_route = {
                "path": "/warehouse-admin", "redirect": "/warehouse-admin/storage-fees",
                "meta": {"title": "云仓管理", "icon": "ph/gear", "rank": 104}, "children": [],
            }
            routes.append(warehouse_route)
        warehouse_route["children"].append({
            "path": "/warehouse-admin/storage-fees", "name": "WarehouseStorageFees",
            "component": "purchase-warehouse/storage-fees",
            "meta": {"title": "超期留仓费用", "icon": "ph/table", "showParent": True},
        })

    
    if payroll_visible is True:
        warehouse_route = next((r for r in routes if r.get("path") == "/warehouse-admin"), None)
        if warehouse_route is None:
            warehouse_route = {
                "path": "/warehouse-admin",
                "redirect": "/warehouse-admin/temp-labor-wages",
                "meta": {"title": "云仓管理", "icon": "ph/gear", "rank": 104},
                "children": [],
            }
            routes.append(warehouse_route)
        warehouse_route["children"].append({
            "path": "/warehouse-admin/temp-labor-wages",
            "name": "WarehouseTempLaborWages",
            "component": "purchase-warehouse/temp-labor-wages",
            "meta": {"title": "临时工工资", "icon": "ph/table", "showParent": True},
        })

    
    if "warehouse" in visible_menus:
        routes.append({
            "path": "/purchase-warehouse",
            "meta": {
                
                
                "title": "收货",
                "icon": "ep:box",
                "rank": 100,
            },
            "children": [
                {
                    
                    
                    
                    "path": "/purchase-warehouse/qc",
                    "name": "PurchaseWarehouseQC",
                    "meta": {"title": "质检工作台(旧)", "icon": "ep:circle-check",
                             "showLink": False,
                             "frameSrc": "/purchase-warehouse-app/qc.html"},
                },
                {
                    "path": "/purchase-warehouse/receiving",
                    "name": "PurchaseWarehouseReceiving",
                    "meta": {"title": "收货登记", "icon": "ep:goods",
                             "frameSrc": "/purchase-warehouse-app/receiving.html"},
                },
                {
                    "path": "/purchase-warehouse/receiving-records",
                    "name": "PurchaseWarehouseReceivingRecords",
                    "component": "purchase-warehouse/receiving-records",
                    "meta": {"title": "收货记录", "icon": "ep:document"},
                },
                {
                    
                    "path": "/purchase-warehouse/receive",
                    "name": "PurchaseWarehouseReceive",
                    "meta": {"title": "收货登记(旧)", "icon": "ep:goods", "showLink": False,
                             "frameSrc": "/purchase-warehouse-app/receive.html"},
                },
            ],
        })

    
    
    
    
    
    
    if "listing" in visible_menus:
        routes.append({
            "path": "/listing-launcher",
            "meta": {
                "title": "运营工作台",
                "icon": "ep:goods",
                "rank": 7,
            },
            "children": [
                {
                    "path": "/tools/ext/listing-ops",
                    "name": "ListingOps",
                    "component": "redirect/external-redirect",
                    "meta": {
                        "title": "运营工作台",
                        "icon": "ep:goods",
                        "externalUrl": "/listing-app/products.html",
                        "hiddenTag": True,
                    },
                },
            ],
        })

    
    

    
    
    if "listing_artwork" in visible_menus:
        routes.append({
            "path": "/artwork-launcher",
            "meta": {
                "title": "美工工作台",
                "icon": "ep:picture",
                "rank": 8,
            },
            "children": [
                {
                    "path": "/tools/ext/listing-artwork",
                    "name": "ListingArtwork",
                    "component": "redirect/external-redirect",
                    "meta": {
                        "title": "美工工作台",
                        "icon": "ep:picture",
                        "externalUrl": "/listing-app/artwork.html",
                        "hiddenTag": True,
                    },
                },
            ],
        })

    
    
    if "shipping" in visible_menus:
        routes.append({
            "path": "/shipping",
            "redirect": "/amz/shipping",
            "meta": {"title": "发货审批", "icon": "ep:van", "showLink": False},
            "children": [
                {
                    "path": "/shipping/index",
                    "name": "ShippingLegacy",
                    "meta": {
                        "title": "发货审批",
                        "icon": "ep:van",
                        "frameSrc": shipping_frame_src,
                        "keepAlive": True,
                        "showLink": False,
                        "hiddenTag": False,
                        "activePath": "/amz/shipping",
                    },
                },
            ],
        })

    supply_children = []
    if "supplier_catalog" in visible_menus:
        supply_children.append({
            "path": "/supplier-catalog/index", "name": "SupplierCatalog",
            "component": "supplier-catalog/index",
            "meta": {"title": "供应商分类库", "icon": "ep:connection"},
        })
    if "purchase_negotiation" in visible_menus:
        supply_children.append({
            "path": "/purchase-negotiation/index", "name": "PurchaseNegotiation",
            "component": "purchase-negotiation/index",
            "meta": {"title": "采购议价", "icon": "ep:connection", "reuseByPath": True},
        })
        supply_children.append({
            "path": "/purchase-negotiation/all", "name": "PurchaseNegotiationAll",
            "component": "purchase-negotiation/all",
            "meta": {"title": "采购议价全部数据", "showLink": False,
                     "activePath": "/purchase-negotiation/index"},
        })
    if "supply_chain" in visible_menus:
        supply_children.append({
            "path": "/supply-chain/index", "name": "SupplyChainIndex",
            "component": "supply-chain/index",
            "meta": {"title": "供应链管理", "icon": "ep:connection"},
        })
    if "procurement_clearance" in visible_menus:
        supply_children.append({
            "path": "/procurement-clearance/index", "alias": "/procurement-clearance",
            "name": "ProcurementClearanceIndex", "component": "procurement-clearance/index",
            "meta": {"title": "采购清仓管理", "icon": "ep:connection", "reuseByPath": True},
        })
    if "clearance_warehouse" in visible_menus:
        warehouse_parent = next((r for r in routes if r["path"] == "/warehouse-admin"), None)
        if warehouse_parent is None:
            warehouse_parent = {"path": "/warehouse-admin", "redirect": "/clearance-warehouse/index",
                                "meta": {"title": "云仓管理", "icon": "ph/gear", "rank": 104}, "children": []}
            routes.append(warehouse_parent)
        warehouse_parent["children"].append({
            "path": "/clearance-warehouse/index", "alias": "/clearance-warehouse",
            "name": "ClearanceWarehouse", "component": "procurement-clearance/warehouse",
            "meta": {"title": "清仓留仓与费用", "icon": "ep:connection", "showParent": True},
        })
    if "warehouse_fees" in visible_menus:
        warehouse_parent = next((r for r in routes if r['path'] == '/warehouse-admin'), None)
        if warehouse_parent is None:
            warehouse_parent = {'path': '/warehouse-admin', 'redirect': '/warehouse-fees/warehouse',
                'meta': {'title': '云仓管理', 'icon': 'ph/gear', 'rank': 104}, 'children': []}
            routes.append(warehouse_parent)
        warehouse_parent['children'].append({
            'path': '/warehouse-fees/warehouse', 'name': 'WarehouseFeesWarehouse',
            'component': 'warehouse-fees/warehouse',
            'meta': {'title': '月度打包费用（仓库）', 'icon': 'ep:connection', 'showParent': True},
        })
        supply_children.append({
            "path": "/warehouse-fees/index", "alias": "/warehouse-fees",
            "name": "WarehouseFees", "component": "warehouse-fees/index",
            "meta": {"title": "月度仓库打包费用", "icon": "ep:connection"},
        })
    if supply_children:
        routes.append({
            "path": "/supply-chain", "redirect": supply_children[0]["path"],
            "meta": {"title": "供应链管理", "icon": "ep:connection", "rank": 9.5},
            "children": [dict(child, meta=dict(child["meta"], showParent=True)) for child in supply_children],
        })

    from digital_work.access import workspace_allowed
    if "digital_work" in visible_menus and workspace_allowed(current_user, db, visible_menus):
        routes.append({
            "path": "/digital-work",
            "redirect": "/digital-work/index",
            "meta": {"title": "数字化工作台", "icon": "ep:notebook", "rank": 4.2},
            "children": [{
                "path": "/digital-work/index", "name": "DigitalWorkIndex",
                "component": "digital-work/index",
                "meta": {"title": "数字化工作台", "icon": "ep:notebook"},
            }, {
                "path": "/digital-work/ai-scenarios", "name": "AiScenarioReviews",
                "component": "digital-work/ai-scenarios",
                "meta": {"title": "AI场景五步确认", "showLink": False},
            }],
        })

    
    if "todos" in visible_menus:
        routes.append({
            "path": "/todo",
            "redirect": "/todo/index",
            "meta": {
                "title": "我的待办",
                "icon": "ep:notebook",
                "rank": 4,
            },
            "children": [
                {
                    "path": "/todo/index",
                    "name": "TodoIndex",
                    "component": "todo/index",
                    "meta": {"title": "我的待办", "icon": "ep:notebook"},
                },
            ],
        })

    
    tools = (
        db.query(Tool)
        .options(selectinload(Tool.departments), selectinload(Tool.users))
        .order_by(Tool.sort, Tool.id)
        .all()
    )  
    visible_tools = [t for t in tools if user_can_see(current_user, t.departments, t.users)]
    pinned = [t for t in visible_tools if t.pinned_to_menu]

    tool_children = []
    for t in pinned:
        meta = {
            "title": t.name,
            "icon": t.icon or "ep:link",
        }
        if t.open_mode == "iframe":
            
            iframe_url = t.iframe_app.url if t.iframe_app else t.url
            if not iframe_url:
                continue
            meta["frameSrc"] = iframe_url
            meta["frameLoading"] = True
            tool_children.append({
                "path": f"/tools/ext/{t.id}",
                "name": f"Tool_{t.id}",
                "meta": meta,
            })
        elif t.open_mode == "internal":
            
            
            
            if not t.route:
                continue
            tool_children.append({
                "path": t.route,
                "name": f"Tool_{t.id}",
                "meta": meta,
            })
        else:  
            if not t.url:
                continue
            meta["externalUrl"] = t.url
            meta["hiddenTag"] = True
            tool_children.append({
                "path": f"/tools/ext/{t.id}",
                "name": f"Tool_{t.id}",
                "component": "redirect/external-redirect",
                "meta": meta,
            })

    
    tool_children.append({
        "path": "/portal/tools",
        "name": "PortalTools",
        "component": "portal/tools-list",
        "meta": {
            "title": "全部工具",
            "icon": "ep:menu",
        },
    })

    if "tools" in visible_menus:
        routes.append({
            "path": "/tools",
            "meta": {
                "title": "工具",
                "icon": "ep:link",
                "rank": 6,
            },
            "children": tool_children,
        })

    
    if "admin_center" in visible_menus:
        routes.append({
            "path": "/admin",
            "meta": {
                "title": "管理",
                "icon": "ep:setting",
                "rank": 99,
            },
            "children": [
                
                {
                    "path": "/system/user",
                    "name": "SystemUser",
                    "component": "system/user/index",
                    "meta": {"title": "员工"},
                },
                {
                    "path": "/system/department",
                    "name": "SystemDepartment",
                    "component": "system/department/index",
                    "meta": {"title": "部门"},
                },
                {
                    "path": "/portal/admin/stores",
                    "name": "PortalAdminStores",
                    "component": "portal/admin/stores",
                    "meta": {"title": "店铺"},
                },
                {
                    "path": "/portal/admin/menu-permissions",
                    "name": "PortalAdminMenuPermissions",
                    "component": "portal/admin/menu-permissions",
                    "meta": {"title": "菜单权限"},
                },
                {
                    "path": "/system/permission-overview",
                    "name": "SystemPermissionOverview",
                    "component": "system/permission-overview/index",
                    "meta": {"title": "员工权限总览"},
                },
                {
                    "path": "/system/scheduler",
                    "name": "SystemScheduler",
                    "component": "system/scheduler/index",
                    "meta": {"title": "定时任务", "icon": "ep:alarm-clock"},
                },
                
                *([{
                    "path": "/portal/admin/tools",
                    "name": "PortalAdminTools",
                    "component": "portal/admin/tools",
                    "meta": {"title": "工具", "icon": "ri/tools-line"},
                }] if is_user_admin else []),
                *([{
                    "path": "/admin/shipping-approval-settings",
                    "name": "AdminShippingApprovalSettings",
                    "component": "shipping-approval/settings",
                    "meta": {"title": "发货审批设置"},
                }] if is_user_admin else []),
                {
                    "path": "/admin/usage-analytics",
                    "name": "AdminUsageAnalytics",
                    "component": "portal/admin/usage-analytics",
                    "meta": {"title": "使用情况"},
                },
                {
                    
                    "path": "/admin/ops-ledger",
                    "name": "AdminOpsLedger",
                    "component": "portal/admin/ops-ledger",
                    "meta": {"title": "响应账本"},
                },
                {
                    "path": "/admin/online-logs",
                    "name": "AdminOnlineLogs",
                    "component": "portal/admin/online-logs",
                    "meta": {"title": "网站日志"},
                },
                {
                    
                    "path": "/op-log/index",
                    "name": "OperationLogs",
                    "component": "portal/admin/operation-logs",
                    "meta": {"title": "操作日志"},
                },
                {
                    
                    
                    
                    
                    "path": "/dev/sitemap",
                    "name": "DevSitemap",
                    "component": "dev-sitemap/index",
                    "meta": {"title": "网站地图"},
                },
                {
                    "path": "/portal/admin/iframe-apps",
                    "name": "PortalAdminIframeApps",
                    "component": "portal/admin/iframe-apps",
                    "meta": {"title": "嵌入应用"},
                },
                {
                    "path": "/portal/admin/announce-message",
                    "name": "PortalAdminAnnounceMessage",
                    "component": "portal/admin/announce-message",
                    "meta": {"title": "公告 / 消息"},
                },
            ],
        })

    

    
    if "account_admin" in visible_menus:
        routes.append({
            "path": "/admin/employee-accounts",
            "redirect": "/admin/employee-accounts/index",
            "meta": {
                "title": "账号分发",
                "icon": "ep:lock",
                "rank": 90,
            },
            "children": [
                {
                    "path": "/admin/employee-accounts/index",
                    "name": "AdminEmployeeAccounts",
                    "component": "admin/employee-accounts/index",
                    "meta": {"title": "账号分发", "icon": "ep:lock"},
                },
            ],
        })

    
    if "hr" in visible_menus:
        routes.append({
            "path": "/hr",
            "meta": {
                "title": "人事管理",
                "icon": "ep:user",
                "rank": 95,
            },
            "children": [
                {
                    "path": "/portal/admin/exam-questions",
                    "name": "PortalAdminExamQuestions",
                    "component": "portal/admin/exam-questions",
                    "meta": {"title": "考试题库"},
                },
                {
                    "path": "/portal/admin/exam-assignments",
                    "name": "PortalAdminExamAssignments",
                    "component": "portal/admin/exam-assignments",
                    "meta": {"title": "考试指派"},
                },
                {
                    "path": "/portal/admin/exam-attempts",
                    "name": "PortalAdminExamAttempts",
                    "component": "portal/admin/exam-attempts",
                    "meta": {"title": "考试答题记录"},
                },
                {
                    "path": "/portal/admin/disc-records",
                    "name": "PortalAdminDiscRecords",
                    "component": "portal/admin/disc-records",
                    "meta": {"title": "DISC 测评记录"},
                },
                {
                    "path": "/portal/admin/mbti-records",
                    "name": "PortalAdminMbtiRecords",
                    "component": "portal/admin/mbti-records",
                    "meta": {"title": "MBTI 测评记录"},
                },
                {
                    "path": "/portal/admin/company-calendar",
                    "name": "PortalAdminCompanyCalendar",
                    "component": "portal/admin/company-calendar",
                    "meta": {"title": "公司日历"},
                },
            ],
        })

    if "logistics_bi_view" in visible_menus or "logistics_quote_manage" in granted_menus:
        
        logistics_entry = {"path": "/product-lifecycle/index", "name": "WarehouseLogisticsBI",
                           "meta": {"title": "物流 BI", "icon": "ph/chart-line-up"}}
        for group in routes:
            if group.get("path") == "/warehouse-admin":
                group["children"] = [child for child in group.get("children", [])
                                     if child.get("path") != "/product-lifecycle/index"]
        routes.append({"path": "/logistics-bi", "redirect": "/product-lifecycle/index",
                       "meta": {"title": "物流 BI", "icon": "ph/chart-line-up", "rank": 107},
                       "children": [logistics_entry]})

    route_key_by_path = {
        "/my-accounts": "my_accounts",
        "/suggestions": "suggestions",
        "/todo": "todos",
        "/digital-work": "digital_work",
        "/supply-chain": "supply_chain",
        "/procurement-clearance": "procurement_clearance",
        "/purchase-negotiation": "purchase_negotiation",
        "/supplier-catalog": "supplier_catalog",
        "/clearance-warehouse": "clearance_warehouse",
        "/warehouse-fees": "warehouse_fees",
        "/online-exam": "online_exam",
        "/tools": "tools",
        "/approval": "approval",
        "/listing-launcher": "listing",
        "/listing-beta/index": "listing_beta",
        "/artwork-launcher": "listing_artwork",
        "/purchase-warehouse": "warehouse",
        "/warehouse-exception": "warehouse_exception",
        
        
        "/warehouse-qc": "warehouse_qc",
        
        "/warehouse-inbound": "warehouse_inbound",
        
        "/warehouse-admin": "warehouse_admin",
        "/logistics-bi": "logistics_bi_view",
        "/amz": "amz",
        "/shipping": "shipping",
        "/admin/employee-accounts": "account_admin",
        "/hr": "hr",
        "/admin": "admin_center",
    }
    
    
    
    child_key_by_name = {
        "ProcurementClearanceIndex": "procurement_clearance",
        "PurchaseNegotiation": "purchase_negotiation",
        "SupplierCatalog": "supplier_catalog",
        "PurchaseNegotiationAll": "purchase_negotiation",
        "SupplyChainIndex": "supply_chain",
        "ClearanceWarehouse": "clearance_warehouse",
        "WarehouseFees": "warehouse_fees",
        "WarehouseBI": "warehouse_bi",
        "ShippingBoard": "shipping_board",
        "WarehouseStorageFees": "warehouse_storage_fees",
        "AttendanceBi": "attendance_bi",
        "AmzBi": "amz_bi",
        "AmzPerson": "amz_person",
        "AmzMerchandising": "amz_merchandising",
        "AmzShipping": "shipping",
        "AmzWeeklyForecast": "weekly_forecast",
        "AmzWeeklyForecastBoard": "weekly_forecast_board",
        "AmzInventory": "amz_inventory",
        "AmzProductOpsBi": "amz_product_ops_bi",
        "CompanyInsights": "company_insights",
        "AmzRestockWorkbench": "amz_restock_workbench",
        "AmzClearance": "amz_clearance",
    }

    def apply_menu_setting(route: dict, key: str) -> None:
        meta = route.setdefault("meta", {})
        title = menu_label(menu_settings, key, meta.get("title", ""))
        
        
        
        if key == "amz" and not menu_settings.get(key).display_label:
            title = "BI看板"
        meta["title"] = title
        meta["rank"] = menu_sort(menu_settings, key, meta.get("rank", 9999))
        configured_icon = (menu_settings.get(key).icon if menu_settings.get(key) else "") or ""
        meta["icon"] = menu_icon(menu_settings, key, meta.get("icon", ""))
        children = route.get("children") or []
        visible_children = [c for c in children if c.get("meta", {}).get("showLink", True)]
        if len(visible_children) == 1:
            only_meta = visible_children[0].setdefault("meta", {})
            if visible_children[0].get("name") not in {"WarehouseTempLaborWages", "WarehouseBI", "ShippingBoard", "WarehouseFeesWarehouse"}:
                only_meta["title"] = title
            
            
            if configured_icon:
                only_meta["icon"] = configured_icon

    for route in routes:
        route_key = route_key_by_path.get(route.get("path"))
        if route_key:
            apply_menu_setting(route, route_key)
        if route.get("path") in ("/amz", "/purchase", "/approval", "/approval-shipping", "/attendance-bi", "/warehouse-admin", "/supply-chain"):
            for idx, child in enumerate(route.get("children") or []):
                child_meta = child.setdefault("meta", {})
                child_key = child_key_by_name.get(child.get("name"))
                if child_key:
                    child_meta["title"] = menu_label(menu_settings, child_key, child_meta.get("title", ""))
                    child_meta["_menuSort"] = menu_sort(menu_settings, child_key, 9999)
                    child_meta["icon"] = menu_icon(menu_settings, child_key, child_meta.get("icon", ""))
                else:
                    
                    
                    child_meta["_menuSort"] = idx
            route["children"] = sorted(
                route.get("children") or [],
                key=lambda child: (child.get("meta", {}).get("_menuSort", 9999), child.get("path", "")),
            )
            for child in route.get("children") or []:
                child.get("meta", {}).pop("_menuSort", None)

    
    
    
    
    
    
    _operations_member_names = [
        "AmzRestockWorkbench",
        "AmzMerchandising",
        "AmzAdsOverview",
    ]
    amz_route = next((route for route in routes if route.get("path") == "/amz"), None)
    moved_children = []
    if amz_route:
        amz_children_all = amz_route.get("children") or []
        moved_by_name = {
            child.get("name"): child
            for child in amz_children_all
            if child.get("name") in _operations_member_names
        }
        moved_children = [
            moved_by_name[name]
            for name in _operations_member_names
            if name in moved_by_name
        ]
        if moved_children:
            amz_route["children"] = [
                child
                for child in amz_children_all
                if child.get("name") not in moved_by_name
            ]
            
            if not amz_route["children"]:
                routes = [route for route in routes if route is not amz_route]

        
        
        
        
        remaining_bi_children = [
            child
            for child in (amz_route.get("children") or [])
            if child.get("meta", {}).get("showLink", True)
        ]
        if len(remaining_bi_children) == 1:
            remaining_bi_children[0].setdefault("meta", {})["showParent"] = True

    listing_route = next(
        (route for route in routes if route.get("path") == "/listing-launcher"),
        None,
    )
    operations_children = []
    if "store_lifecycle" in visible_menus:
        operations_children.append({
            "path": "/store-lifecycle/index", "name": "StoreLifecycle",
            "component": "store-lifecycle/index",
            "meta": {"title": menu_label(menu_settings, "store_lifecycle", "店铺全周期管理"),
                     "icon": "ri/file-list-3-line", "showParent": True},
        })
    for moved in moved_children:
        operations_children.append(moved)
    if "monthly_returns" in visible_menus:
        operations_children.append({
            "path": "/amz-returns/index", "name": "AmzReturns",
            "component": "amz-returns/index",
            "meta": {"title": menu_label(menu_settings, "monthly_returns", "月度退货分析"),
                     "icon": "ri/file-list-3-line", "showParent": True},
        })
    if "listing_weekly" in visible_menus:
        operations_children.append({
            "path": "/listing-weekly/index", "name": "ListingWeekly",
            "component": "listing-weekly/index",
            "meta": {"title": menu_label(menu_settings, "listing_weekly", "每周Listing异常监控"),
                     "icon": "ri/file-list-3-line", "showParent": True},
        })
    if "listing_growth" in visible_menus:
        operations_children.append({
            "path": "/listing-growth/index", "name": "ListingGrowth",
            "component": "listing-growth/index",
            "meta": {"title": menu_label(menu_settings, "listing_growth", "每周销量增长"),
                     "icon": "ri/file-list-3-line", "showParent": True},
        })
    if "ops_opening" in visible_menus:
        operations_children.append({
            "path": "/ops-opening/index", "name": "OpsOpening",
            "component": "ops-opening/index",
            "meta": {"title": menu_label(menu_settings, "ops_opening", "开品任务"),
                     "icon": "ep:calendar", "showParent": True},
        })
    
    if is_user_admin or "restock_tracking" in visible_menus:
        operations_children.append({
            "path": "/restock-tracking/index", "name": "RestockTracking",
            "component": "restock-tracking/index",
            "meta": {"title": menu_label(menu_settings, "restock_tracking", "备货跟踪"),
                     "icon": "ph/package", "showParent": True},
        })
    if "listing_beta" in visible_menus:
        operations_children.append({
            "path": "/listing-beta/index", "name": "ListingWorkbenchBeta",
            "component": "listing-beta/index",
            "meta": {"title": menu_label(menu_settings, "listing_beta", "商品准备与刊登 B 内测"),
                     "icon": "ri/file-list-3-line", "showParent": True, "reuseByPath": True},
        })
    if listing_route:
        listing_route.setdefault("meta", {})["title"] = "上新与 Listing"
        for child in listing_route.get("children") or []:
            if child.get("meta", {}).get("showLink", True):
                child.setdefault("meta", {})["title"] = "上新与 Listing"
        operations_children.append(listing_route)
        operations_children.append({
            "path": "/listing/sourcing", "name": "ListingSourcing",
            "component": "supply-chain/index",
            "meta": {"title": "开发需求与寻源", "icon": "ep:connection"},
        })
        operations_children.append({
            "path": "/listing/local-products", "name": "ListingLocalProducts",
            "component": "supply-chain/local-products",
            "meta": {"title": "本地录入产品", "icon": "ri/file-upload-line"},
        })
        routes = [route for route in routes if route is not listing_route]

    
    routes.extend([
        {
            "path": "/qc-review",
            "meta": {"title": "我的新品确认", "showLink": False, "rank": 997},
            "children": [{
                "path": "/warehouse-exception/qc-review", "name": "WarehouseQcReview",
                "component": "purchase-warehouse/warehouse-legacy-redirect",
                "meta": {"title": "我的新品确认", "showLink": False,
                         "warehouseConfirmationTab": "product",
                         "activePath": "/warehouse-confirmation/index"},
            }],
        },
        {
            "path": "/operations/mine", "name": "WarehouseConfirmationLegacyMine",
            "component": "purchase-warehouse/warehouse-legacy-redirect",
            "meta": {"title": "仓库确认", "showLink": False,
                     "warehouseConfirmationTab": "product",
                     "activePath": "/warehouse-confirmation/index"},
        },
    ])

    
    
    clearance_plans_route = {
        "path": "/clearance-plans/index", "name": "ClearancePlans",
        "component": "procurement-clearance/plans",
        "meta": {"title": "清仓运营方案", "icon": "ep:connection", "showParent": True, "reuseByPath": True},
    }
    if operations_children:
        operations_children.append(clearance_plans_route)
    else:
        routes.append({
            "path": "/clearance-plans", "redirect": "/clearance-plans/index",
            "meta": {"title": "清仓运营方案", "showLink": False, "rank": 999},
            "children": [dict(clearance_plans_route, meta=dict(clearance_plans_route["meta"], showLink=False))],
        })

    if 'warehouse_fees' in visible_menus:
        operations_children.append({
            'path': '/warehouse-fees/operations', 'name': 'WarehouseFeesOperations',
            'component': 'warehouse-fees/operations',
            'meta': {'title': '月度打包费用（运营）', 'icon': 'ep:connection', 'showParent': True},
        })

    
    warehouse_confirmation_route = {
        "path": "/warehouse-confirmation/index", "name": "WarehouseConfirmation",
        "component": "purchase-warehouse/warehouse-confirmation",
        "meta": {"title": "仓库确认", "icon": "ph/check-circle", "reuseByPath": True},
    }
    if operations_children:
        operations_children.append(warehouse_confirmation_route)
    else:
        routes.append({
            "path": "/warehouse-confirmation",
            "meta": {"title": "仓库确认", "showLink": False, "rank": 997},
            "children": [dict(warehouse_confirmation_route,
                              meta=dict(warehouse_confirmation_route["meta"], showLink=False))],
        })

    
    
    
    
    
    _operations_groups = [
        ("/operations/analysis", "经营分析", "ph/chart-line-up",
         ["/amz/restock-workbench", "/amz/merchandising", "/store-lifecycle/index", "/amz-returns/index", "/warehouse-fees/operations"]),
        ("/operations/launch", "上新开发", "ph/sparkle",
         ["/ops-opening/index", "/listing-launcher", "/listing-beta/index", "/listing/sourcing", "/listing/local-products"]),
        ("/operations/execution", "执行跟踪", "ph/flow-arrow",
         ["/restock-tracking/index", "/clearance-plans/index",
          "/listing-weekly/index", "/listing-growth/index"]),
    ]

    def _first_leaf_path(route: dict) -> str:
        visible = [
            child
            for child in route.get("children") or []
            if child.get("meta", {}).get("showLink", True)
        ]
        return _first_leaf_path(visible[0]) if visible else route.get("path")

    if operations_children:
        by_path = {child.get("path"): child for child in operations_children}
        grouped_paths = set()
        grouped_children = []
        for group_path, group_title, group_icon, member_paths in _operations_groups:
            members = [by_path[path] for path in member_paths if path in by_path]
            grouped_paths.update(member_paths)
            if len(members) == 1:
                grouped_children.append(members[0])
            elif members:
                grouped_children.append({
                    "path": group_path,
                    "redirect": _first_leaf_path(members[0]),
                    "meta": {"title": group_title, "icon": group_icon},
                    "children": members,
                })
        grouped_children.extend(
            child for child in operations_children if child.get("path") not in grouped_paths
        )
        operations_children = grouped_children

    if operations_children:
        routes.append({
            "path": "/operations",
            "name": "OperationsCenter",
            "redirect": _first_leaf_path({"children": operations_children}),
            "meta": {
                "title": "运营工作台",
                "icon": "ep:shopping-cart-full",
                
                
                "rank": float(menu_sort(menu_settings, "amz", 110)) - 0.1,
            },
            "children": operations_children,
        })

    
    attendance_route = {
        "path": "/attendance-bi/index",
        "name": "AttendanceBi",
        "component": "attendance-bi/index",
        "meta": {
            "title": menu_label(menu_settings, "attendance_bi", "员工考勤"),
            "icon": menu_icon(menu_settings, "attendance_bi", "ep:calendar"),
            "showParent": True,
        },
    }
    attendance_parent = next((route for route in routes if route.get("path") == "/hr"), None)
    if attendance_parent is not None:
        attendance_parent["children"].insert(0, attendance_route)
    else:
        attendance_parent = {
            "path": "/hr",
            "meta": {
                "title": "人事管理",
                "icon": "ep:user",
                "rank": 95,
            },
        }
        apply_menu_setting(attendance_parent, "hr")
        attendance_parent["children"] = [attendance_route]
        routes.append(attendance_parent)

    
    
    
    from portal.models import MenuRouteIcon
    route_icons = {
        row.route: row.icon
        for row in db.query(MenuRouteIcon).all()
        if row.icon
    }
    if route_icons:
        def _apply_route_icons(nodes):
            for node in nodes:
                override = route_icons.get(node.get("path"))
                if override:
                    node.setdefault("meta", {})["icon"] = override
                if node.get("children"):
                    _apply_route_icons(node["children"])

        _apply_route_icons(routes)

    routes.sort(key=lambda route: (route.get("meta", {}).get("rank", 9999), route.get("path", "")))
    return {"success": True, "data": routes}
