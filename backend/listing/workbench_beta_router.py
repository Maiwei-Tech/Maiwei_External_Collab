"""商品连续工作台 B：附加内测门禁，以及原版页面的隔离宿主。无业务写接口。"""
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from auth.dependencies import get_current_user
from database import get_db
from portal.menu_access import require_menu

BETA_PATH = "/listing-beta/index"
PAGES = {"create": "index.html", "copy": "copy-workbench.html",
         "products": "products.html", "online": "store-listings.html"}
router = APIRouter(prefix="/api/listing/workbench-beta", tags=["商品工作台B内测"])
listing_access = require_menu("listing")
cohort_access = require_menu("listing_beta")


def beta_access(user=Depends(listing_access), cohort=Depends(cohort_access)):
    return user


def page_access(
    authorization: Optional[str] = Header(None),
    authorized_token: Optional[str] = Cookie(None, alias="authorized-token"),
    db: Session = Depends(get_db),
):
    """An iframe navigation sends the portal cookie, not Axios' Bearer header."""
    from listing.router import _jwt_from_auth_inputs
    token = _jwt_from_auth_inputs(None, authorization, authorized_token)
    if not token:
        raise HTTPException(401, "未登录", headers={"WWW-Authenticate": "Bearer"})
    try:
        user = get_current_user(token=token, db=db)
    except (TypeError, ValueError):
        raise HTTPException(401, "无效的认证凭据", headers={"WWW-Authenticate": "Bearer"})
    listing_access(current_user=user, db=db)
    cohort_access(current_user=user, db=db)
    return user


@router.get("/access")
def access(user=Depends(beta_access), db: Session = Depends(get_db)):
    
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys
    visible = get_user_visible_menu_keys(user, db) if not is_admin(user) else None
    return {"allowed": True, "entry": BETA_PATH, "name": user.full_name,
            "operations": visible is None or bool({"amz_restock_workbench", "amz"} & set(visible)),
            "tracking": visible is None or "restock_tracking" in visible}


def legacy_html(page):
    """逐次读取 A 原文件，仅在 head 增加 B 宿主；不复制或改写 A 的业务脚本。"""
    html = (Path(__file__).with_name("public") / PAGES[page]).read_text(encoding="utf-8")
    return html.replace("<head>", '<head>\n<script src="/listing-app/workbench-beta-legacy.js?v=20261111"></script>', 1)


@router.get("/page/{page}", response_class=HTMLResponse)
def page(page: Literal["create", "copy", "products", "online"], user=Depends(page_access)):
    return HTMLResponse(legacy_html(page), headers={
        "Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'self'",
        "X-Frame-Options": "SAMEORIGIN",
    })
