from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import quote
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session, selectinload
from starlette.concurrency import run_in_threadpool

from auth.models import User
from auth.dependencies import get_current_user, require_admin
from auth.utils import is_admin
from database import get_db
from perf_cache import TTLCache
from portal.acl import user_can_see
from portal.menu_access import require_menu
from portal.models import Tool
from jukebox import service
from jukebox import erp_api
from jukebox.schemas import StatusResponse, TicketResponse


router = APIRouter(prefix="/api/jukebox", tags=["Jukebox"])
guest_router = APIRouter(tags=["Jukebox Guest"])
WEB_ROOT = Path(__file__).resolve().parent / "web"


class _AclRow(NamedTuple):
    """`user_can_see` 只读 `.id`。缓存 ORM 实体会连着早就关掉的 Session 一起烂掉。"""
    id: int










_tool_acl_cache = TTLCache(ttl=60.0, max_entries=2)


def _jukebox_tool_acl(db: Session) -> list[tuple[list[_AclRow], list[_AclRow]]]:
    tools = db.query(Tool).options(selectinload(Tool.departments), selectinload(Tool.users)).filter(
        Tool.route == "/jukebox/index", Tool.open_mode == "internal").all()
    return [([_AclRow(dept.id) for dept in tool.departments],
             [_AclRow(member.id) for member in tool.users]) for tool in tools]


def employee(
    user: User = Depends(require_menu("tools")), db: Session = Depends(get_db),
) -> tuple[int, str]:
    acl = _tool_acl_cache.get_or_set("jukebox", lambda: _jukebox_tool_acl(db))
    if not any(user_can_see(user, depts, members) for depts, members in acl):
        raise HTTPException(403, "无访问点歌台的权限，请联系管理员分配工具权限")
    return user.id, user.full_name or user.username


@router.post("/ticket", response_model=TicketResponse)
def ticket(response: Response, identity: tuple[int, str] = Depends(employee)):
    assertion = service.sign_ticket(*identity, service.settings())
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return TicketResponse(assertion=assertion)


@router.get("/status", response_model=StatusResponse, response_model_exclude_unset=True)
async def status(response: Response, _: tuple[int, str] = Depends(employee),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    admin = is_admin(user)
    db.close()
    if erp_api.enabled():
        await erp_api.health()
        response.headers["Cache-Control"] = "no-store"
        return StatusResponse(ready=True, mode="api", can_view_records=admin)
    cfg = service.settings()
    try:
        async with service.new_client() as client:
            await service.check_sso(client, cfg, {"origin": cfg.origin})
    except httpx.HTTPError:
        raise service.upstream_error() from None
    response.headers["Cache-Control"] = "no-store"
    return StatusResponse(ready=True)


@router.get("/sources")
async def sources(response: Response, _: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return erp_api.validated(erp_api.Sources, await erp_api.call("GET", "/sources"))


@router.get("/songs")
async def songs(response: Response, q: str = Query(min_length=1, max_length=200),
                source: Literal["qq", "netease"] = "qq", _: tuple[int, str] = Depends(employee),
                db: Session = Depends(get_db)):
    db.close()
    if not q.strip() or re.search(r"[\x00-\x1f\x7f]", q):
        raise HTTPException(422, "请输入有效的歌曲或歌手名称")
    response.headers["Cache-Control"] = "no-store"
    return erp_api.validated(erp_api.Songs, await erp_api.call("GET", "/songs", params={"source": source, "q": q.strip()}))


@router.get("/queue")
async def queue(response: Response, identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db),
                afterRevision: int | None = Query(default=None, ge=0, le=9007199254740991)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.queue(identity[0], after_revision=afterRevision)


@router.get("/lyrics")
async def lyrics(response: Response, songId: erp_api.SongId,
                 _: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.lyrics(songId)


@router.get("/my-list")
async def personal_list(response: Response, identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.personal_list(identity)


@router.put("/my-list/order")
async def personal_order(body: erp_api.OrderBody, response: Response,
                         identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.personal_list(identity, method="PUT", path="/personal-list/order", body=body.model_dump())


@router.delete("/my-list/items/{entry_id}")
async def personal_remove(entry_id: str, body: erp_api.RevisionBody, response: Response,
                          identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", entry_id):
        raise HTTPException(422, "无效的点歌条目编号")
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.personal_list(identity, method="DELETE", path="/personal-list/items/" + quote(entry_id, safe=""),
                                       body=body.model_dump())


@router.put("/my-list/enrollment")
async def enrollment(body: erp_api.EnrollmentBody, response: Response,
                     identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.personal_list(identity, method="PUT", path="/personal-list/enrollment", body=body.model_dump())


@router.get("/admin/fallback")
async def fallback_read(response: Response, identity: tuple[int, str] = Depends(employee),
                        _: User = Depends(require_admin), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.fallback_list(identity)


@router.put("/admin/fallback")
async def fallback_save(body: erp_api.FallbackBody, response: Response,
                        identity: tuple[int, str] = Depends(employee), _: User = Depends(require_admin),
                        db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.fallback_list(identity, body=body.model_dump())


@router.get("/admin/records")
async def records(response: Response, identity: tuple[int, str] = Depends(employee),
                  _: User = Depends(require_admin), db: Session = Depends(get_db)):
    db.close()
    response.headers["Cache-Control"] = "no-store"
    return await erp_api.queue(identity[0], admin=True)


@router.post("/requests", status_code=202)
async def request_song(body: erp_api.RequestBody, response: Response,
                       identity: tuple[int, str] = Depends(employee), db: Session = Depends(get_db)):
    erp_api.settings()
    order_id, receipt, payload = await run_in_threadpool(erp_api.prepare_request, db, identity, body)
    if receipt is None:
        try:
            receipt = erp_api.validated(erp_api.Receipt, await erp_api.call("POST", "/requests", body=payload, key=str(body.requestKey)))
        except erp_api.UpstreamError as exc:
            if (exc.status_code in {400, 403, 409, 422} and exc.code in erp_api.DEFINITE_REJECTIONS
                    and await run_in_threadpool(erp_api.record_rejection, db, order_id, exc.code)):
                exc.headers = {**(exc.headers or {}), "X-Jukebox-Reset-Key": "1"}
            raise
        if receipt["request"]["song"]["id"] != body.songId or receipt["request"]["requestedBy"]["id"] != f"erp:{identity[0]}":
            raise HTTPException(502, "点歌回执与原请求不匹配，请使用原编号核对结果")
        await run_in_threadpool(erp_api.save_receipt, db, order_id, receipt)
    response.headers["Cache-Control"] = "no-store"
    return receipt


@router.delete("/requests/{entry_id}")
async def cancel(entry_id: str, response: Response, identity: tuple[int, str] = Depends(employee),
                 db: Session = Depends(get_db)):
    db.close()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", entry_id):
        raise HTTPException(422, "无效的队列条目编号")
    current = await erp_api.queue(identity[0])
    if current["queueMode"] == "one-seat":
        raise HTTPException(409, erp_api.ERRORS["SEAT_ACTION_REQUIRED"])
    item = next((item for item in current["items"] if item["id"] == entry_id), None)
    if item is None:
        raise HTTPException(409 if current["current"] and current["current"]["id"] == entry_id else 404,
                            "歌曲已不在可撤回的待播队列，请刷新查看")
    if not item["canCancel"]:
        raise HTTPException(403, erp_api.ERRORS["ENTRY_FORBIDDEN"])
    result = await erp_api.call("DELETE", "/requests/" + quote(entry_id, safe=""), body={"employee": erp_api.employee(identity)})
    if result.get("removed") is not True or result.get("id") != entry_id:
        raise HTTPException(502, "撤回结果不明确，请刷新队列核对，不要重新点歌")
    response.headers["Cache-Control"] = "no-store"
    return {"removed": True, "id": entry_id}


@guest_router.api_route("/music/api/jukebox/{path:path}", methods=["GET", "POST", "DELETE", "PUT", "PATCH"])
async def guest_api(request: Request, path: str):
    try:
        return await service.proxy_guest(request, path)
    except HTTPException as error:
        return JSONResponse({"error": {"code": "JUKEBOX_GATEWAY_ERROR", "message": error.detail}},
                            status_code=error.status_code, headers={"Cache-Control": "no-store"})


@guest_router.get("/music", include_in_schema=False)
def music_redirect():
    return RedirectResponse("/music/", status_code=307)


@guest_router.api_route("/music/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def music_file(path: str):
    if path in {"", "join", "join/", "index.html"}:
        path = "index.html"
    elif path != "embed.js" and not path.startswith("assets/"):
        raise HTTPException(404, "页面不存在")
    root = WEB_ROOT.resolve()
    file = (root / path).resolve()
    if not file.is_relative_to(root) or not file.is_file() or file.suffix not in {".html", ".js", ".css", ".png"}:
        raise HTTPException(404, "页面不存在")
    return FileResponse(file, headers={
        "Cache-Control": "no-store" if file.suffix == ".html" or path == "embed.js" else "public, max-age=31536000, immutable",
        "Content-Security-Policy": "frame-ancestors 'self'", "X-Frame-Options": "SAMEORIGIN",
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
    })
