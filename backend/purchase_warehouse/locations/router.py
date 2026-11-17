"""云仓位置管理的端点。模块职责与门禁理由见 `__init__.py`。

🔴 **独立 router,在 main.py 平级 include。** 不能挂到 purchase_warehouse.router
   底下 —— FastAPI 的依赖是**叠加**不是覆盖,挂上去会继承它的
   `require_menu("warehouse")`,只授「云仓管理」的主管当场 403。
   同款先例:qc/router.py 的 read_router。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu

from . import service
from .schemas import (
    BoardRequest,
    NameRequest,
    PackOptionActiveRequest,
    PackOptionCreateRequest,
    PackOptionRenameRequest,
    ReturnHandlerRequest,
    UrgentRecipientRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/purchase-warehouse/locations",
    tags=["云仓位置管理"],
    dependencies=[Depends(require_menu("warehouse_admin"))],
)


@router.get("/overview")
def overview(db: Session = Depends(get_db),
             _user: User = Depends(get_current_active_user)):
    """三种位置一屏。

    每一段各自带 `ok` —— **`rows` 空**和**没查成**是两件事,前端必须分开显示。
    混成一句「暂无数据」会让人以为仓库里真的没有货架,然后去新建一个已存在的。
    """
    return service.overview(db)



@router.post("/staging")
def create_staging(req: NameRequest, db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user)):
    try:
        got = service.create_staging(db, req.name)
        db.commit()
        logger.info("event=locations.staging.create name=%r by=%s",
                    req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/staging/{location_id}")
def rename_staging(location_id: int, req: NameRequest,
                   db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user)):
    """改名**只影响之后的新记录** —— 已登记包裹上的位置是名字快照,不动。"""
    try:
        got = service.rename_staging(db, location_id, req.name)
        db.commit()
        logger.info("event=locations.staging.rename id=%s to=%r by=%s",
                    location_id, req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/staging/{location_id}")
def delete_staging(location_id: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_active_user)):
    """删除只是把它从「以后能选的」名单里拿掉,历史记录照旧。

    ⚠️ 与货架**不同**:这里**不拦**「还有包裹在用」。名字是快照、没有外键,
       删了不会留下断链 —— 这是 045 的既定设计,不要在这一层加拦截把两边抹平。
       页面上照样显示在用数,让人自己判断。
    """
    try:
        got = service.delete_staging(db, location_id)
        db.commit()
        logger.info("event=locations.staging.delete id=%s name=%r by=%s",
                    location_id, got.get("name"), user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))



@router.post("/shelves")
def create_shelf(req: NameRequest, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    """建货架 —— **码是系统发的**(10 位随机纯数字),这里只填别名。"""
    try:
        got = service.create_shelf(db, req.name)
        db.commit()
        logger.info("event=locations.shelf.create name=%r code=%s by=%s",
                    req.name, got.get("code"), user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/shelves/{shelf_id}")
def rename_shelf(shelf_id: int, req: NameRequest, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    """只改别名,**条形码不动、入库记录一行不改、标签不用重印**。"""
    try:
        got = service.rename_shelf(db, shelf_id, req.name)
        db.commit()
        logger.info("event=locations.shelf.rename id=%s to=%r by=%s",
                    shelf_id, req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/shelves/{shelf_id}")
def delete_shelf(shelf_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    """货架上**还有入库记录就删不掉**(049 的既定设计,400 带件数)。"""
    try:
        got = service.delete_shelf(db, shelf_id)
        db.commit()
        logger.info("event=locations.shelf.delete id=%s by=%s",
                    shelf_id, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/shelves/labels.pdf")
def shelf_labels_pdf(
    ids: str = Query("", max_length=2048, description="货架 id,逗号分隔;空 = 全部"),
    w: float = Query(80.0, description="实际热敏纸宽(mm)"),
    h: float = Query(40.0, description="实际热敏纸高(mm)"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.inbound import labels_pdf
    from purchase_warehouse.inbound import service as inb

    rows = inb.list_shelves(db)
    picked = {int(x) for x in ids.replace("，", ",").split(",") if x.strip().isdigit()}
    if picked:
        
        rows = [r for r in rows if r["id"] in picked]
    blob = labels_pdf.build_pdf(rows, w=w, h=h)
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="shelf-labels.pdf"'},
    )



@router.get("/boards/{board_id}/detail")
def board_detail(board_id: int, db: Session = Depends(get_db),
                 _user: User = Depends(get_current_active_user)):
    """云仓主管只读查看板内明细；现场上板、下板、封板仍走质检权限。"""
    try:
        return service.board_detail(db, board_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/boards")
def create_board(req: BoardRequest, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    """新开一块周转板。

    ⚠️ **幂等**:板号已存在就原样返回(走 047 的 upsert_board),不报错、
       更不会改它的 status。

    空闲板支持改名和删除；历史记录保留当时的板号。
    """
    try:
        got = service.create_board(db, req.board_no)
        db.commit()
        logger.info("event=locations.board.create no=%r by=%s",
                    req.board_no, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/boards/{board_id}")
def rename_board(board_id: int, req: BoardRequest, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    try:
        got = service.rename_board(db, board_id, req.board_no)
        db.commit()
        logger.info("event=locations.board.rename id=%s from=%r to=%r by=%s",
                    board_id, got["previous_board_no"], got["board_no"],
                    user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="板号已存在，请刷新列表后使用其他板号")


@router.delete("/boards/{board_id}")
def delete_board(board_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    try:
        got = service.delete_board(db, board_id)
        db.commit()
        logger.info("event=locations.board.delete id=%s no=%r by=%s",
                    board_id, got["board_no"], user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/boards/labels.pdf")
def board_labels_pdf(
    ids: str = Query("", max_length=2048, description="板 id,逗号分隔;空 = 全部"),
    w: float = Query(80.0, description="实际热敏纸宽(mm)"),
    h: float = Query(40.0, description="实际热敏纸高(mm)"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.qc import board_labels_pdf as bl
    from purchase_warehouse.qc import service as qc

    rows = qc.list_all_boards(db)
    picked = {int(x) for x in ids.replace("，", ",").split(",") if x.strip().isdigit()}
    if picked:
        
        rows = [r for r in rows if r["id"] in picked]
    blob = bl.build_pdf(rows, w=w, h=h)
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="board-labels.pdf"'},
    )







@router.post("/lines")
def create_line(req: NameRequest, db: Session = Depends(get_db),
                user: User = Depends(get_current_active_user)):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.create_line(db, req.name)
        db.commit()
        logger.info("event=locations.line.create name=%r by=%s",
                    req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/lines/{line_id}")
def rename_line(line_id: int, req: NameRequest, db: Session = Depends(get_db),
                user: User = Depends(get_current_active_user)):
    """改名**只影响之后的新记录**。

    组装事件上的 `table_no` 是名字快照,老记录一个字都不动 —— 与暂存位改名、
    货架改别名同一口径。所以「改完名之后按新名统计、老数据算在旧名下」是
    **预期行为**,不是漏改。
    """
    try:
        got = service.rename_line(db, line_id, req.name)
        db.commit()
        logger.info("event=locations.line.rename id=%s to=%r by=%s",
                    line_id, req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/lines/{line_id}")
def delete_line(line_id: int, db: Session = Depends(get_db),
                user: User = Depends(get_current_active_user)):
    """See the collaboration README for environment and data scope."""
    try:
        got = service.delete_line(db, line_id)
        db.commit()
        logger.info("event=locations.line.delete id=%s name=%r by=%s",
                    line_id, got.get("name"), user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))











@router.get("/return-handlers")
def list_return_handlers(db: Session = Depends(get_db),
                         _user: User = Depends(get_current_active_user)):
    from purchase_warehouse.exception_center import service as exc_service

    rows = exc_service.list_return_handlers(db)
    return [{"id": h.id, "user_id": h.user_id, "name": h.name} for h in rows]


@router.get("/return-handlers/search")
def search_return_handlers(
    q: str = "",
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    from purchase_warehouse.exception_center import service as exc_service

    return exc_service.search_portal_users(db, q)


@router.post("/return-handlers")
def add_return_handler(req: ReturnHandlerRequest, db: Session = Depends(get_db),
                       user: User = Depends(get_current_active_user)):
    from purchase_warehouse.exception_center import service as exc_service

    try:
        got = exc_service.add_return_handler(db, req.user_id)
        db.commit()
        logger.info("event=locations.return_handler.add user_id=%s name=%r by=%s",
                    req.user_id, got.get("name"), user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/return-handlers/{handler_id}")
def remove_return_handler(handler_id: int, db: Session = Depends(get_db),
                          user: User = Depends(get_current_active_user)):
    from purchase_warehouse.exception_center import service as exc_service

    try:
        exc_service.remove_return_handler(db, handler_id)
        db.commit()
        logger.info("event=locations.return_handler.remove id=%s by=%s",
                    handler_id, user.full_name or user.username)
        return {"ok": True}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))











@router.get("/urgent-recipients")
def list_urgent_recipients(db: Session = Depends(get_db),
                           _user: User = Depends(get_current_active_user)):
    """名单全量,每行带 `feishu_ok`(True 已绑 / False 没绑,收不到飞书 / None 没查成)。"""
    from purchase_warehouse.qc import urgent_notify

    return urgent_notify.list_recipients(db)


@router.post("/urgent-recipients")
def add_urgent_recipient(req: UrgentRecipientRequest, db: Session = Depends(get_db),
                         user: User = Depends(get_current_active_user)):
    from purchase_warehouse.qc import urgent_notify

    try:
        got = urgent_notify.add_recipient(db, req.user_id)
        db.commit()
        logger.info("event=locations.urgent_recipients.add user_id=%s name=%r by=%s",
                    req.user_id, got.get("name"), user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/urgent-recipients/{rid}")
def remove_urgent_recipient(rid: int, db: Session = Depends(get_db),
                            user: User = Depends(get_current_active_user)):
    from purchase_warehouse.qc import urgent_notify

    try:
        got = urgent_notify.remove_recipient(db, rid)
        db.commit()
        logger.info("event=locations.urgent_recipients.remove id=%s name=%r by=%s",
                    rid, got.get("name"), user.full_name or user.username)
        return {"ok": True}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))















@router.get("/pack-options")
def list_pack_options(db: Session = Depends(get_db),
                      _user: User = Depends(get_current_active_user)):
    """三类一次列全,**含停用的**(前端靠 `active` 分开显示 + 给「启用」按钮)。"""
    from purchase_warehouse.qc import pack_options as pk

    return pk.list_options(db, include_inactive=True)


@router.post("/pack-options")
def create_pack_option(req: PackOptionCreateRequest,
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_active_user)):
    """新增一项。

    ⚠️ 同名项**停用过**的话不会新建,而是**启用回来并原样返回** ——
       否则会撞唯一约束,而且现场下拉里会看到两条一模一样的(service 层的既定行为)。
    """
    
    from purchase_warehouse.qc import pack_options as pk

    try:
        got = pk.create_option(db, req.kind, req.name, category=req.category)
        db.commit()
        logger.info("event=locations.pack_option.create kind=%s name=%r cat=%r by=%s",
                    req.kind, req.name, req.category,
                    user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/pack-options/{option_id}")
def rename_pack_option(option_id: int, req: PackOptionRenameRequest,
                       db: Session = Depends(get_db),
                       user: User = Depends(get_current_active_user)):
    """改名 / 改大类。**只影响以后** —— 历史单元上存的是名字快照,不动。

    与暂存位改名、货架改别名、拉线改名同一条规矩。
    """
    from purchase_warehouse.qc import pack_options as pk

    try:
        got = pk.rename_option(db, option_id, req.name, category=req.category)
        db.commit()
        logger.info("event=locations.pack_option.rename id=%s to=%r by=%s",
                    option_id, req.name, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/pack-options/{option_id}/active")
def set_pack_option_active(option_id: int, req: PackOptionActiveRequest,
                           db: Session = Depends(get_db),
                           user: User = Depends(get_current_active_user)):
    """停用 / 启用。停用的项现场选不到,**历史单子照常显示**。"""
    from purchase_warehouse.qc import pack_options as pk

    try:
        got = pk.set_active(db, option_id, req.active)
        db.commit()
        logger.info("event=locations.pack_option.set_active id=%s active=%s by=%s",
                    option_id, req.active, user.full_name or user.username)
        return got
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
