"""仅管理员可配置、审阅差异和排队；HTTP 请求不执行网络取表或 NAS 同步。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from auth.dependencies import require_admin
from .merge import LABELS, SyncError
from .countries import normalize_country
from .store import validate_settings
from .worker import build_runtime


router = APIRouter(prefix="/material-sync", dependencies=[Depends(require_admin)])


def runtime():
    try: return build_runtime()
    except SyncError as error: raise HTTPException(409, str(error)) from None


class SettingsInput(BaseModel):
    version: int = Field(ge=0)
    data: dict


class PreviewInput(BaseModel):
    department: str
    fill_initial_blanks: bool = False


class ApplyInput(BaseModel):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def safe(call):
    try: return call()
    except SyncError as error: raise HTTPException(409, str(error)) from None


@router.get("/settings")
def settings(rt=Depends(runtime)):
    result = rt.store.settings()
    sources = rt.load_sources()
    result.update(writable=rt.writable, fields=LABELS,
                  available={name: list(dict.fromkeys(normalize_country(c) for c in entry["countries"]))
                             for name, entry in sources["data"]["departments"].items()})
    return result


@router.put("/settings")
def save_settings(body: SettingsInput, user=Depends(require_admin), rt=Depends(runtime)):
    def save():
        cleaned = validate_settings(body.data)
        sources = rt.load_sources()
        for group in cleaned["groups"]:
            for country in group["countries"]: rt._binding(sources, group["department"], country)
        return rt.store.save_settings(cleaned, body.version, user.username)
    return safe(save)


@router.post("/previews")
def preview(body: PreviewInput, user=Depends(require_admin), rt=Depends(runtime)):
    return {"id": safe(lambda: rt.store.enqueue(body.department, user.username,
                        fill_initial_blanks=body.fill_initial_blanks))}


@router.get("/runs")
def runs(rt=Depends(runtime)):
    return {"items": rt.store.list_runs()}


@router.get("/runs/{run_id}")
def run_detail(run_id: str, category: str = Query("changes", pattern="^(changes|holds|conflicts)$"),
               page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100), rt=Depends(runtime)):
    def detail():
        run = rt.store.run(run_id)
        rows, total = [], 0
        if run["summary"].get("digest"):
            rows, total = rt.artifacts.review(run_id, run["summary"]["digest"], category,
                                               (page - 1) * page_size, page_size)
        return {"run": run, "items": rows, "total": total}
    return safe(detail)


@router.post("/runs/{run_id}/apply")
def apply(run_id: str, body: ApplyInput, user=Depends(require_admin), rt=Depends(runtime)):
    safe(lambda: rt.queue_apply(run_id, body.digest, user.username))
    return {"id": run_id}


@router.post("/runs/{run_id}/bootstrap")
def bootstrap(run_id: str, body: ApplyInput, user=Depends(require_admin), rt=Depends(runtime)):
    return {"id": safe(lambda: rt.queue_bootstrap(run_id, body.digest, user.username))}


@router.get("/runs/{run_id}/backup")
def backup(run_id: str, rt=Depends(runtime)):
    safe(lambda: rt.store.run(run_id))
    path = safe(lambda: rt.artifacts.path(run_id, "backup.xlsx"))
    if not path.is_file(): raise HTTPException(404, "本次尚未回写本地原件，没有备份文件")
    return FileResponse(path, filename="同步前原表.xlsx", media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
