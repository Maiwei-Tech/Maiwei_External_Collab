import csv
import io
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user, require_admin
from badminton import brackets, courts, group_stage, pairing, service, timing
from badminton.models import Audit, Draw, StaffRegistration, Team
from badminton.schemas import Coordination, DrawPublication, GroupTieBreak, GuestTeam, MatchStart, PairingRequest, Registration, RegistrationState, ResultSubmission, StaffSignup, TournamentFinish
from database import get_db

router = APIRouter(prefix="/api/badminton", tags=["羽毛球报名"])


def ready(db: Session = Depends(get_db), _=Depends(get_current_active_user)):
    service.require_schema(db)
    return db


@contextmanager
def write(db):
    try:
        yield
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "报名记录已更新，请刷新核对，勿重复提交")
    except Exception:
        db.rollback()
        raise


@router.get("")
def overview(db=Depends(ready), user=Depends(get_current_active_user)):
    return service.overview(db, user)


@router.get("/plan")
def event_plan(mixed: int = Query(11, ge=2, le=32), women: int = Query(20, ge=2, le=32),
               courts: int = Query(6, ge=2, le=10), rest: int = Query(15, ge=15, le=30),
               profile: str = Query("regular", pattern="^(regular|compact)$"),
               user=Depends(get_current_active_user)):
    from badminton.planning import plan
    return plan(mixed, women, courts, rest, profile)


def _material_format(db):
    draws = db.query(Draw).filter_by(tournament_id=1).all()
    if any(not group_stage.is_three_group(draw.seeds) for draw in draws):
        raise HTTPException(409, "已发布的历史签表不适用当前46场资料，请按原签表执行")
    formats = {draw.category: draw.seeds["format"] for draw in draws}
    return formats.get("women", formats.get("mixed", group_stage.FORMAT))


@router.get("/event-plan")
def confirmed_event_plan(db=Depends(ready), user=Depends(get_current_active_user)):
    from badminton.event_schedule import event_plan
    return event_plan(format=_material_format(db))


@router.get("/print/{kind}")
def event_material(kind: str, db=Depends(ready), user=Depends(get_current_active_user)):
    from badminton import event_materials
    format = _material_format(db)
    generators = {
        "women-knockout": lambda: event_materials.poster("women", format),
        "mixed-knockout": lambda: event_materials.poster("mixed", format),
        "knockout-posters": lambda: event_materials.posters(format),
        "field-manual": lambda: event_materials.manual(format),
        "team-labels": lambda: event_materials.labels(format),
    }
    originals = {
        "results-board": "badminton-results-board-2400x1200-print.pdf",
        "results-panels": "badminton-results-board-two-panels-1200x1200.pdf",
        "print-notes": "badminton-results-board-print-notes.pdf",
    }
    version = "20261016" if format == group_stage.FORMAT else "20261008"
    for key, filename in originals.items():
        generators[key] = lambda filename=filename: (Path(__file__).parent / "assets" / f"event-{version}" / filename).read_bytes()
    if kind not in generators:
        raise HTTPException(404, "打印资料不存在")
    try:
        content = generators[kind]()
    except FileNotFoundError:
        raise HTTPException(503, "赛事打印字体或图片资源未完整部署，请联系管理员")
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="badminton-{kind}-{version}.pdf"',
        "Cache-Control": "private, no-store",
    })


@router.get("/plan/poster")
def event_poster(category: str = Query(..., pattern="^(mixed|women)$"),
                 count: int = Query(..., ge=2, le=32), rest: int = Query(15, ge=15, le=30),
                 user=Depends(get_current_active_user)):
    from badminton.planning_poster import poster
    try:
        content = poster(category, count, rest)
    except FileNotFoundError:
        raise HTTPException(503, "赛事打印资源未完整部署，请联系管理员")
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="badminton-{category}-{count}-plan.pdf"',
        "Cache-Control": "private, no-store",
    })


@router.post("/tournament")
def initialise(db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        service.initialise(db, user)
    return service.overview(db, user)


@router.patch("/tournament")
def set_state(body: RegistrationState, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        tournament = service.event(db, lock=True)
        if tournament.version != body.version:
            raise HTTPException(409, "赛事状态已更新，请刷新后操作")
        if body.registration_open:
            timing.require_registration_time()
        if body.registration_open and brackets.locked(db):
            raise HTTPException(409, "抽签已公布，不能重新开放报名或重抽签")
        tournament.registration_open = body.registration_open
        tournament.version += 1
        service.audit(db, user, "set_registration", registration_open=body.registration_open)
    return service.overview(db, user)


@router.post("/tournament/finish")
def finish_tournament(body: TournamentFinish, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        service.finish_tournament(db, user, body)
    return service.overview(db, user)


@router.post("/pairing")
def pair_remaining(body: PairingRequest, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        pairing.run(db, user, body.version)
    return service.overview(db, user)


@router.post("/roster/confirmed")
def confirm_roster(body: PairingRequest, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        service.confirm_roster(db, user, body)
    return service.overview(db, user)


@router.post("/draws")
def publish_draw(body: DrawPublication, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        group_stage.publish(db, user, body)
    return service.overview(db, user)


@router.post("/draws/{draw_id}/groups/{group}/tie-break")
def resolve_group_tie(draw_id: int, group: str, body: GroupTieBreak,
                      db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        group_stage.tie_break(db, user, draw_id, group, body)
    return service.overview(db, user)


@router.patch("/pairing/candidates/{user_id}")
def coordinate(user_id: int, body: Coordination, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        pairing.coordinate(db, user, user_id, body)
    return service.overview(db, user)


@router.put("/draws/{draw_id}/matches/{node}/result")
def match_result(draw_id: int, node: int, body: ResultSubmission, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        brackets.submit_result(db, user, draw_id, node, body)
    return service.overview(db, user)


@router.post("/draws/{draw_id}/matches/{node}/start")
def start_match(draw_id: int, node: int, body: MatchStart, db=Depends(ready), user=Depends(require_admin)):
    with write(db):
        courts.start(db, user, draw_id, node, body)
    return service.overview(db, user)


@router.post("/teams")
def register(body: Registration, db=Depends(ready), user=Depends(get_current_active_user)):
    with write(db):
        result = service.register(db, user, body)
    return result


@router.delete("/teams/{team_id}")
def cancel(team_id: int, db=Depends(ready), user=Depends(get_current_active_user)):
    with write(db):
        service.cancel(db, user, team_id)
    return {"cancelled": True}


@router.get("/audit")
def audit(db=Depends(ready), _=Depends(require_admin)):
    return [{"id": r.id, "actor_id": r.actor_id, "action": r.action, "detail": r.detail,
             "created_at": r.created_at.isoformat()} for r in db.query(Audit).filter_by(tournament_id=1).order_by(Audit.id.desc()).limit(200)]


@router.post("/staff")
def register_staff(body: StaffSignup, db=Depends(ready), user=Depends(get_current_active_user)):
    with write(db):
        result = service.register_staff(db, user, body)
    return result


@router.delete("/staff/{signup_id}")
def cancel_staff(signup_id: int, db=Depends(ready), user=Depends(get_current_active_user)):
    with write(db):
        service.cancel_staff(db, user, signup_id)
    return {"cancelled": True}


@router.post("/teams/guest")
def register_guest_team(body: GuestTeam, db=Depends(ready), user=Depends(require_admin)):
    from badminton import guests
    with write(db):
        guests.register(db, user, body)
    return service.overview(db, user)


@router.get("/export")
def export(db=Depends(ready), _=Depends(require_admin)):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["队伍编号", "项目 / 岗位", "队员一 / 工作人员", "队员二", "报名时间"])
    def cell(value):
        value = str(value)
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
    for t in db.query(Team).filter_by(tournament_id=1, cancelled_at=None).order_by(Team.category, Team.id):
        writer.writerow([t.id, service.CATEGORIES[t.category], *[cell(m["name"]) for m in t.members], t.created_at.isoformat(sep=" ", timespec="seconds")])
    for s in db.query(StaffRegistration).filter_by(tournament_id=1, cancelled_at=None).order_by(StaffRegistration.role, StaffRegistration.id):
        writer.writerow(["", service.STAFF_ROLES[s.role], cell(s.name), "", s.created_at.isoformat(sep=" ", timespec="seconds")])
    return Response(buffer.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote("迈为科技第一届羽毛球赛报名名单.csv")})
