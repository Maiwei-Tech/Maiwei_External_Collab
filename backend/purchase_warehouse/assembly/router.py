"""See the collaboration README for environment and data scope."""
from datetime import date, datetime, time, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from config import config
from database import get_db
from portal.menu_access import require_any_menu

from . import service
from .models import WarehouseAssemblyToken
from .schemas import (
    AssemblyEventResponse,
    AssemblyRecordOut,
    AssemblyStartRequest,
    BoardStateResponse,
    TokenIssueResponse,
)









ASSEMBLY_PAGE_PATH = "/purchase-warehouse-app/assembly.html"

_PREFIX = "/api/purchase-warehouse/assembly"


issue_router = APIRouter(
    prefix=_PREFIX,
    tags=["云仓组装"],
    
    
    
    dependencies=[Depends(require_any_menu("warehouse", "warehouse_qc",
                                           "warehouse_admin"))],
)


public_router = APIRouter(prefix=_PREFIX, tags=["云仓组装(免登录)"])


def _require_token(
    request: Request,
    board_no: str = Path(...),
    x_assembly_token: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> WarehouseAssemblyToken:
    """免登录端点的唯一门。TokenError 原样翻成 HTTPException,不再二次判断。

    读写不同口径:**GET(只读)放行已 used 的凭证,POST(写)不放行。**
    「整板完成即失效」失的是写的能力 —— 重扫同一张已完工的纸,现场该看到
    「已完工」的终态卡,而不是一屏红字。理由详见 service.verify_token 的 docstring。

    ⛔ 口径绑在 **HTTP 动词**上,所以本 router 下**不许**再出现带副作用的 GET 端点 ——
       它会自动拿到 allow_used=True,等于用一张已作废的纸就能驱动写操作。
       新增只读 GET 端点没问题(自动继承)。test_public_router_get_routes_are_frozen
       钉住了当前的 GET 集合,加 GET 端点会让它红,红了先回来读这段。
    """
    try:
        return service.verify_token(
            db, board_no, x_assembly_token, allow_used=(request.method == "GET")
        )
    except service.TokenError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@issue_router.post("/boards/{board_no}/token", response_model=TokenIssueResponse)
def issue_board_token(
    board_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """封板时签发组装凭证。**同板幂等** —— 重印组装单不会让先印的那张失效。

    只放行「待组装」(首印)与「组装中」(中途重印);其余状态 service 抛 AssemblyError
    → 400,让质检员看到「周转板「B-001」当前状态「装载中」尚未封板,不能打印组装单」
    这种能照着做的中文,而不是一个 500。文案原文在 service.issue_token,改那边即可。
    """
    try:
        tok = service.issue_token(db, board_no, user)
        owner = service.board_qc_owner(db, board_no)   
        db.commit()
    except service.AssemblyError as exc:
        
        
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        
        print(f"[pw-assembly] 签发组装凭证失败 board={board_no}: {exc}")
        raise HTTPException(status_code=500, detail="签发组装凭证失败,请重试")

    
    
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    return {
        "board_no": tok.board_no,
        "token": tok.token,
        "expires_at": tok.expires_at.isoformat(),
        "path": ASSEMBLY_PAGE_PATH,
        "base": base,
        "qc_owner_name": owner.get("name"),
        "qc_owner_user_id": owner.get("user_id"),
    }


@issue_router.get("/records", response_model=List[AssemblyRecordOut])
def list_assembly_records(
    board_no: Optional[str] = Query(None, max_length=64, description="板号 模糊匹配"),
    operator: Optional[str] = Query(None, max_length=64, description="负责人姓名 模糊匹配"),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """组装记录 —— **一行一块板**:谁做的、几点开工完工、耗时多久、该做哪些货多少件。

    门禁跟着 `issue_router` 走(`warehouse` 或 `warehouse_qc` 任一)——
    看记录的是仓库管理和质检员,与签发组装单的是同一批人。

    本层只做**日期的闭/开区间换算**:`date_to` 对用户是**含当天**的,转成开区间要 +1 天
    (同 receiving / inbound 的口径)—— 否则选「到 8-17」会漏掉当天的记录。
    """
    return service.list_assembly_records(
        db,
        board_no=board_no,
        operator=operator,
        date_from=datetime.combine(date_from, time.min) if date_from else None,
        date_to=(
            datetime.combine(date_to, time.min) + timedelta(days=1) if date_to else None
        ),
        offset=offset,
        limit=limit,
    )


@public_router.get("/boards/{board_no}/state", response_model=BoardStateResponse)
def get_board_state(
    board_no: str,
    db: Session = Depends(get_db),
    _tok: WarehouseAssemblyToken = Depends(_require_token),
):
    """See the collaboration README for environment and data scope."""
    return service.board_state(db, board_no, token=_tok)


@public_router.post("/boards/{board_no}/start", response_model=AssemblyEventResponse)
def start_assembly(
    board_no: str,
    req: AssemblyStartRequest,
    db: Session = Depends(get_db),
    _tok: WarehouseAssemblyToken = Depends(_require_token),
):
    """See the collaboration README for environment and data scope."""
    try:
        result = service.start_assembly(db, board_no, req.table_no, req.operator_name)
        db.commit()
    except service.AssemblyError as exc:
        
        
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        
        
        
        print(f"[pw-assembly] 开始组装失败 board={board_no}: {exc}")
        raise HTTPException(status_code=500, detail="开始组装失败,请重试;仍不行请找质检员")
    return result


@public_router.post("/boards/{board_no}/finish", response_model=AssemblyEventResponse)
def finish_assembly(
    board_no: str,
    db: Session = Depends(get_db),
    tok: WarehouseAssemblyToken = Depends(_require_token),
):
    """整板完成。写事件 + 回填 status + 凭证置 used,同一事务。"""
    try:
        result = service.finish_assembly(db, tok)
        db.commit()
    except Exception as exc:
        db.rollback()
        
        print(f"[pw-assembly] 整板完成失败 board={board_no}: {exc}")
        raise HTTPException(status_code=500, detail="整板完成失败,请重试;仍不行请找质检员")
    return result
