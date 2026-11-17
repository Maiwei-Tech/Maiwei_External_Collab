"""组装业务逻辑 —— 单板凭证 + 两个打卡事件。

本模块**只写自己的两张表**,外加按设计 §4.3 回填 warehouse_boards.status 的
两个值。除此之外一律只读、一律 fail-soft。

跨库、跨模块、PTP、领星、caigoudan —— 一个都不碰(设计 §2)。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .models import (
    WarehouseAssemblyEvent,
    WarehouseAssemblyLine,
    WarehouseAssemblyToken,
)

DEFAULT_TTL_HOURS = 72


class TokenError(Exception):
    """凭证校验失败。router 层原样翻成 HTTPException,不再二次判断。"""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class AssemblyError(ValueError):
    """**业务**错误 —— 消息是写给现场看的中文,router 可以原样回给调用方(400)。

    为什么要单独立一个类:router 原来 `except ValueError` 就把消息原样返回,
    可 ValueError 是 Python 里最常见的异常之一(日期解析、int() 转换、第三方库
    参数校验都抛它)。哪天某个库在 try 块里抛一个英文 ValueError,那句技术信息就会
    显示在**现场组装工的手机屏**上 —— 而 start 那个端点还是免登录的。
    只 catch 这个子类,别处冒出来的裸 ValueError 落到兜底分支拿固定中文 + 进日志。

    继承 ValueError 而不是 Exception:调用方(含既有单测的
    `pytest.raises(ValueError)`)不用改,语义上它本来就是"值不合法"。

    ⚠️ 编码错误不要用它 —— 比如 `_set_board_status` 的白名单越界,那是代码写错了,
       该抛裸 ValueError 走 500 + 日志,不该把内部约束讲给现场听。
    """


def _board_context(db: Session, board_no: str, *, lock: bool = False) -> Optional[dict]:
    """读取板状态及已有封板、解封时间；查不到时保留原有 fail-soft。

    包 SAVEPOINT 的理由同 _set_board_status(见 A3):PG 上任何语句出错都会把整个
    事务打成 aborted,裸 try/except 的"降级"反而必挂。
    """
    try:
        with db.begin_nested():        
            from purchase_warehouse.qc.models import WarehouseBoard

            query = (
                db.query(WarehouseBoard)
                .filter(WarehouseBoard.board_no == board_no)
            )
            if lock:
                query = query.with_for_update().populate_existing()
            board = query.one_or_none()
            return {"status": board.status, "closed_at": getattr(board, "closed_at", None),
                    "reopened_at": getattr(board, "reopened_at", None)} if board is not None else None
    except Exception as exc:
        print(f"[pw-assembly] 查周转板状态跳过(不影响签发): {exc}")
        return None


def _board_status(db: Session, board_no: str, *, lock: bool = False) -> Optional[str]:
    context = _board_context(db, board_no, lock=lock)
    return context["status"] if context is not None else None


def issue_token(
    db: Session,
    board_no: str,
    user,
    ttl_hours: int = DEFAULT_TTL_HOURS,
    board_status_reader=None,
) -> WarehouseAssemblyToken:
    """给一块板签发组装凭证。**同次封板幂等** —— 本轮已有未过期 active 就复用。

    幂等是必须的:组装单可能被重印(纸弄脏了、丢了)。每次签发新 token 会让先印
    的那张纸当场失效,现场拿着旧纸扫出来是 403,没人知道为什么。

    ⚠️ **签发前查一次板状态**,只放行「待组装」和「组装中」两个值:

       | 板状态 | 签发 | 为什么 |
       |---|---|---|
       | `装载中` | ❌ 拒 | 未封板。签了就能提前开工,而 047 的 `load_item_to_board`
                            要求板必须是「装载中」—— 组装一开工质检再也上不了板 |
       | `待组装` | ✅ 放 | 正常首印 |
       | `组装中` | ✅ 放 | **中途重印**(纸弄脏了、丢了)。板已在组装,重印不破坏任何东西 |
       | `组装完成` | ❌ 拒 | 已完工。放行的话现场重扫会再触发一次「开始组装」,
                            把 status 从「组装完成」**退回**「组装中」—— 与质检侧
                            close_board 的防倒退是同一类问题 |
       | 查不到(None) | ✅ 放 | 047 未落地 / 板不存在 → fail-soft,不是漏判 |

       ⚠️ **这条校验在 047 落地前恒放行**(reader 返回 None)。也就是说 A1–A7 阶段
          你写的任何"拒签"用例都必须显式传 `board_status_reader`,否则恒绿 ——
          真正生效要等 A8 联调。

       注意:这是**读一次做前置校验**,不是把 047 的状态机耦合进来 —— 048 仍然不读
       status 做任何**运行时分支**(见 §2.1 S2 的实现纪律),组装页状态照旧从自己的
       事件表推导。

    token 用 secrets.token_urlsafe(32)(≈256 bit 熵)。这不是过度设计 —— 本仓库
    **没有任何 HTTP 限流基础设施**,暴力猜测是零成本的,只能靠熵和过期时间兜底。
    """
    import secrets

    
    ISSUABLE_BOARD_STATUSES = ("待组装", "组装中")

    reader = board_status_reader or _board_status

    
    
    
    
    context = None
    if board_status_reader is None:      
        
        context = _board_context(db, board_no, lock=True)
        reconcile_board_status(db, board_no)

    st = reader(db, board_no) if board_status_reader else _board_status(db, board_no, lock=True)
    if st is not None and st not in ISSUABLE_BOARD_STATUSES:
        
        if st == "装载中":
            raise AssemblyError(f"周转板「{board_no}」当前状态「{st}」尚未封板,不能打印组装单")
        raise AssemblyError(f"周转板当前状态「{st}」已完工,不能再打印组装单")

    now = datetime.now()
    if context is not None and context["closed_at"] is not None:
        
        for old in db.query(WarehouseAssemblyToken).filter(
            WarehouseAssemblyToken.board_no == board_no,
            WarehouseAssemblyToken.status == "active",
            WarehouseAssemblyToken.created_at < context["closed_at"],
        ).all():
            old.status = "revoked"
        
        db.flush()
    existing = (
        db.query(WarehouseAssemblyToken)
        .filter(
            WarehouseAssemblyToken.board_no == board_no,
            WarehouseAssemblyToken.status == "active",
            WarehouseAssemblyToken.expires_at > now,
        )
        .order_by(WarehouseAssemblyToken.id.desc())
        .first()
    )
    if existing is not None:
        return existing

    tok = WarehouseAssemblyToken(
        board_no=board_no,
        token=secrets.token_urlsafe(32),
        status="active",
        expires_at=now + timedelta(hours=ttl_hours),
        created_by=getattr(user, "id", None),
        created_at=now,
    )
    db.add(tok)
    db.flush()
    return tok


def verify_token(
    db: Session, board_no: str, token: Optional[str], allow_used: bool = False
) -> WarehouseAssemblyToken:
    """校验凭证。**这是免登录 router 上唯一的门** —— 漏挂一个端点就是彻底裸奔。

    按 token 精确查行(唯一索引),命中即等于比对通过,所以不需要 exam/disc/mbti
    那种「先取行再 `!=` 比对」的写法(它们那样才有时序比较的问题,而且用的还是裸
    `!=` 不是 compare_digest)。查到行之后再校验三件事:板号一致、状态 active、未过期。

    错误码口径与 exam/router.py:71-75 一致:缺头 401,其余一律 403(不区分
    「token 不存在」和「token 属于别的板」—— 区分了等于给猜测者反馈)。

    `allow_used`:「整板完成即失效」指的是**不能再写**。已 used 的凭证读只读状态
    要放行 —— 否则现场重扫同一张纸(手滑刷新 / 换个人再扫一次)看到的是一屏红字,
    而那明明是「已完工」这个正常终局,组装页里那张绿色终态卡永远走不到。放行的
    只有 GET /state,响应里没有任何采购数据,且调用方本来就持有过这张纸。
    写端点(start / finish)一律不传这个参数,该拒还是拒。
    """
    if not token:
        raise TokenError(401, "缺少 X-Assembly-Token")

    
    context = _board_context(db, board_no, lock=not allow_used)
    query = (
        db.query(WarehouseAssemblyToken)
        .filter(WarehouseAssemblyToken.token == token)
        .populate_existing()
    )
    if not allow_used:
        query = query.with_for_update()
    tok = query.one_or_none()
    if tok is None or tok.board_no != board_no:
        raise TokenError(403, "凭证无效或不属于本周转板")
    if tok.status == "used" and not allow_used:
        
        
        
        raise TokenError(403, "这块板已经报过整板完成,不能再改了")
    
    if tok.status not in (("active", "used") if allow_used else ("active",)):
        raise TokenError(403, "凭证已作废")
    if tok.expires_at and tok.expires_at <= datetime.now():
        raise TokenError(403, "凭证已过期,请找质检员重新打印组装单")
    if tok.status == "active" and context is not None:
        changed_at = context["closed_at"] or context["reopened_at"]
        if context["status"] == "装载中" or (
            changed_at is not None and tok.created_at is not None and tok.created_at < changed_at
        ):
            raise TokenError(403, "本板已解封或进入下一轮，请使用重新封板后的组装单")
    return tok


def retire_empty_board(db: Session, board_no: str) -> None:
    """047 已锁住空板后调用；保留组装历史，作废尚未使用的旧纸单。"""
    latest = (
        db.query(WarehouseAssemblyEvent)
        .filter(WarehouseAssemblyEvent.board_no == board_no)
        .order_by(WarehouseAssemblyEvent.id.desc())
        .with_for_update().populate_existing()
        .first()
    )
    if latest is not None and latest.event == "start":
        raise AssemblyError("这块板仍有未完成的组装，请先完成组装流程")
    for tok in (
        db.query(WarehouseAssemblyToken)
        .filter(WarehouseAssemblyToken.board_no == board_no,
                WarehouseAssemblyToken.status == "active")
        .with_for_update().populate_existing()
        .all()
    ):
        tok.status = "revoked"













BOARD_STATUS_ASSEMBLING = "组装中"
BOARD_STATUS_ASSEMBLED = "组装完成"



BOARD_STATUS_PENDING = "待组装"



ASSEMBLY_WRITABLE_BOARD_STATUSES = (BOARD_STATUS_ASSEMBLING, BOARD_STATUS_ASSEMBLED)









_BOARD_STATUS_PRECONDITION = {
    BOARD_STATUS_ASSEMBLING: (BOARD_STATUS_PENDING,),
    BOARD_STATUS_ASSEMBLED: (BOARD_STATUS_ASSEMBLING,),
}




assert set(_BOARD_STATUS_PRECONDITION) == set(ASSEMBLY_WRITABLE_BOARD_STATUSES)


def _set_board_status(
    db: Session, board_no: str, status: str, extra_allowed: tuple = ()
) -> bool:
    """See the collaboration README for environment and data scope."""
    if status not in ASSEMBLY_WRITABLE_BOARD_STATUSES:
        raise ValueError(f"组装模块不允许把周转板状态写成「{status}」")

    
    
    allowed = tuple(_BOARD_STATUS_PRECONDITION[status]) + tuple(extra_allowed)

    try:
        with db.begin_nested():        
            from purchase_warehouse.qc.models import WarehouseBoard

            board = (
                db.query(WarehouseBoard)
                .filter(WarehouseBoard.board_no == board_no)
                .one_or_none()
            )
            if board is None:
                print(f"[pw-assembly] 周转板 {board_no} 不在 warehouse_boards,跳过状态回填")
                return False
            current = board.status
            if current == status:
                
                return True
            if current not in allowed:
                print(
                    f"[pw-assembly] 周转板 {board_no} 当前状态「{current}」,"
                    f"不满足写「{status}」的前置(需 {' / '.join(allowed)}),跳过状态回填"
                )
                return False
            board.status = status
            return True
    except Exception as exc:
        print(f"[pw-assembly] 回填周转板状态跳过(不影响组装): {exc}")
        return False


def board_qc_owner(db: Session, board_no: str) -> dict:
    """封板质检员 —— 只用来**印在组装单纸上**,供异常岗补录异常时填 owner(设计 §4.1)。

    组装侧不建异常单、不发通知,这里拿到的信息不进任何接口给免登录页。
    与 _set_board_status 同样是 047 的表,同样 fail-soft + SAVEPOINT(理由见那边的
    docstring):查不到就返回 {},纸上那一行留空,不影响打印。

    ⚠️ **优先读 047 已经存好的姓名快照 closed_by_name,不要再 join users。**
       047 的 close_board 写的是 closed_by / closed_by_name / closed_at 三列。
       多一次跨模块 SELECT = 多一处 PG 事务中止风险,而且没有任何收益。
       只有快照为空时才回落查 users(老数据 / 047 改过字段)。
    """
    try:
        with db.begin_nested():        
            from purchase_warehouse.qc.models import WarehouseBoard

            board = (
                db.query(WarehouseBoard)
                .filter(WarehouseBoard.board_no == board_no)
                .one_or_none()
            )
            if board is None or not getattr(board, "closed_by", None):
                return {}

            name = getattr(board, "closed_by_name", None)
            if name:
                return {"user_id": board.closed_by, "name": name}

            
            from auth.models import User as _User

            u = db.get(_User, board.closed_by)
            if u is None:
                return {"user_id": board.closed_by}
            return {
                "user_id": u.id,
                "name": getattr(u, "full_name", None) or getattr(u, "username", None),
            }
    except Exception as exc:
        print(f"[pw-assembly] 查封板质检员跳过(不影响打印): {exc}")
        return {}


def _units_from_inbound_snapshot(db: Session, board_no: str, before=None, *,
                                 after=None, until=None, history=False):
    """从入库板号快照找候选，按上板时间确认本轮，另返回关联不足标记。

    入库时间只用来识别已清空/后来改写上板时间的不明候选，不能独自决定轮次。
    查询异常交给 board_plan 的 SAVEPOINT 回滚，不在事务内吞掉 SQL 异常。
    """
    from sqlalchemy import and_, case, func
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    from purchase_warehouse.qc.models import WarehouseQcUnit

    in_round = []
    if before is not None:
        in_round.append(WarehouseInboundRecord.created_at >= before)
    if after is not None:
        in_round.append(WarehouseInboundRecord.created_at > after)
    if until is not None:
        in_round.append(WarehouseInboundRecord.created_at < until)
    round_first = (func.min(case((and_(*in_round), WarehouseInboundRecord.created_at)))
                   if in_round else func.min(WarehouseInboundRecord.created_at))
    rows = (db.query(WarehouseInboundRecord.unit_id,
                    func.max(WarehouseInboundRecord.created_at), round_first)
            .filter(WarehouseInboundRecord.board_no == board_no,
                    WarehouseInboundRecord.unit_id.isnot(None))
            .group_by(WarehouseInboundRecord.unit_id)
            .order_by(WarehouseInboundRecord.unit_id).all())
    units = {u.id: u for u in db.query(WarehouseQcUnit)
             .filter(WarehouseQcUnit.id.in_([r[0] for r in rows])).all()} if rows else {}
    if not history:
        return sorted(units.values(), key=lambda u: u.id), False
    found, incomplete = [], False
    for uid, last_inbound, round_inbound in rows:
        unit = units.get(uid)
        loaded = unit.board_loaded_at if unit else None
        if (loaded is not None and (after is None or loaded > after)
                and (before is None or loaded <= before) and last_inbound >= loaded):
            found.append(unit)
        elif round_inbound is not None and (loaded is None or round_inbound < loaded):
            
            incomplete = True
    return found, incomplete


def _plan_units(db: Session, board_no: str, *, before=None, after=None, until=None, history=False):
    """组装历史和补报入口共用同一成员证据，不从可复用板号猜旧轮。"""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    units = (db.query(WarehouseQcUnit).filter(WarehouseQcUnit.board_no == board_no)
             .order_by(WarehouseQcUnit.id).all())
    incomplete = False
    if history:
        incomplete = any(u.board_loaded_at is None for u in units)
        units = [u for u in units if u.board_loaded_at is not None
                 and (after is None or u.board_loaded_at > after)
                 and (before is None or u.board_loaded_at <= before)]
    elif before is not None:
        units = [u for u in units if u.board_loaded_at is None or u.board_loaded_at <= before]
    if history or not units:
        restored, uncertain = _units_from_inbound_snapshot(
            db, board_no, before, after=after, until=until, history=history)
        units = sorted({u.id: u for u in [*units, *restored]}.values(), key=lambda u: u.id)
        incomplete = incomplete or uncertain
    return units, incomplete


def exception_rounds_for_unit(db: Session, unit):
    """返回可证实含本单元的组装轮；被后来上板时间覆盖的旧证据只报不明。"""
    from purchase_warehouse.inbound.models import WarehouseInboundRecord

    snapshots = (db.query(WarehouseInboundRecord.board_no, WarehouseInboundRecord.created_at)
                 .filter(WarehouseInboundRecord.unit_id == unit.id,
                         WarehouseInboundRecord.board_no.isnot(None)).all())
    boards = {row[0] for row in snapshots if row[0]}
    if unit.board_no:
        boards.add(unit.board_no)
    if not boards:
        return [], False
    events = (db.query(WarehouseAssemblyEvent).filter(WarehouseAssemblyEvent.board_no.in_(boards))
              .order_by(WarehouseAssemblyEvent.id).all())
    found, uncertain = [], False
    for board_no in sorted(boards):
        rounds = _split_rounds([event for event in events if event.board_no == board_no])
        for index, segment in enumerate(rounds):
            starts = [event for event in segment if event.event == "start"]
            finishes = [event for event in segment if event.event == "finish"]
            after = rounds[index - 1][-1].happened_at if index else None
            before = finishes[-1].happened_at if finishes else None
            until = rounds[index + 1][0].happened_at if index + 1 < len(rounds) else None
            loaded = unit.board_loaded_at
            possible = (loaded is not None and (after is None or loaded > after)
                        and (before is None or loaded <= before))
            if not possible:
                
                if any(bn == board_no and at is not None
                       and (before is None or at >= before) and (after is None or at > after)
                       and (until is None or at < until) for bn, at in snapshots):
                    uncertain = True
                continue
            members, _ = _plan_units(db, board_no, before=before, after=after, until=until, history=True)
            if any(member.id == unit.id for member in members):
                found.append({"id": segment[0].id, "board_no": board_no,
                    "started_at": starts[0].happened_at.isoformat() if starts else None,
                    "finished_at": before.isoformat() if before else None,
                    "status": BOARD_STATUS_ASSEMBLED if finishes else BOARD_STATUS_ASSEMBLING
                    if starts else BOARD_STATUS_PENDING})
    return found, uncertain


def board_plan(db: Session, board_no: str, *, before=None, after=None,
               until=None, history=False) -> dict:
    """See the collaboration README for environment and data scope."""
    try:
        with db.begin_nested():
            from purchase_warehouse.qc.service import unit_detail

            
            
            
            
            
            
            
            units, incomplete = _plan_units(db, board_no, before=before, after=after,
                                            until=until, history=history)
            if not units:
                return ({"items": [], "total": None, "items_state": "unlinked",
                         "items_partial": incomplete} if history else {})

            
            po_urgency = {}
            po_urgency_error = False
            try:
                with db.begin_nested():
                    from purchase_warehouse.urgency.service import status as urgency_status

                    po_urgency = urgency_status(db, unit_ids=[u.id for u in units])["units"]
            except Exception:
                import logging

                po_urgency_error = True
                logging.getLogger(__name__).exception("po_urgency.assembly.read_failed")
            items = []
            for u in units:
                got = unit_detail(db, u)
                
                
                
                
                
                qty = got.get("sets_expected")
                if qty is None:
                    qty = got.get("sets_available")
                items.append({
                    "unit_id": u.id,
                    "po_urgent": bool(po_urgency.get(u.id)),
                    "po_urgency_error": po_urgency_error,
                    "sku": got.get("target_sku"),
                    "product_name": got.get("target_product_name"),
                    "kind": got.get("kind"),
                    "qty": qty,
                    
                    
                    
                    
                    
                    
                    "pack_grade": got.get("grade"),
                })
            known = [i["qty"] for i in items if i["qty"] is not None]
            plan = {
                
                
                
                "total": sum(known) if known else None,
                "items": items,
            }
            if history:
                plan.update(items_state="ready", items_partial=incomplete)
                if incomplete or len(known) != len(items):
                    plan["total"] = None
            return plan
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-assembly] 读本板应完成数量跳过(不影响打卡): {exc}")
        return ({"items": [], "total": None, "items_state": "error",
                 "items_partial": False} if history else {})


def list_assembly_records(
    db: Session,
    *,
    board_no: Optional[str] = None,
    operator: Optional[str] = None,
    date_from=None,
    date_to=None,
    offset: int = 0,
    limit: int = 20,
) -> list:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import func

    
    agg = db.query(
        WarehouseAssemblyEvent.board_no.label("board_no"),
        func.max(WarehouseAssemblyEvent.happened_at).label("last_at"),
    )
    if board_no:
        agg = agg.filter(WarehouseAssemblyEvent.board_no.like(f"%{board_no.strip()}%"))
    if operator:
        agg = agg.filter(WarehouseAssemblyEvent.operator_name.like(f"%{operator.strip()}%"))
    if date_from is not None:
        agg = agg.filter(WarehouseAssemblyEvent.happened_at >= date_from)
    if date_to is not None:
        agg = agg.filter(WarehouseAssemblyEvent.happened_at < date_to)
    agg = (
        agg.group_by(WarehouseAssemblyEvent.board_no)
        .order_by(func.max(WarehouseAssemblyEvent.happened_at).desc())
        .offset(max(int(offset or 0), 0))
        .limit(max(min(int(limit or 20), 200), 1))
    )
    boards = [r.board_no for r in agg.all()]
    if not boards:
        return []

    
    events = (
        db.query(WarehouseAssemblyEvent)
        .filter(WarehouseAssemblyEvent.board_no.in_(boards))
        .order_by(WarehouseAssemblyEvent.id)
        .all()
    )
    by_board: Dict[str, list] = {}
    for ev in events:
        by_board.setdefault(ev.board_no, []).append(ev)

    out = []
    for bn in boards:                     
        
        
        
        
        rounds = _split_rounds(by_board.get(bn) or [])
        for index in reversed(range(len(rounds))):
            rows = rounds[index]
            starts = [r for r in rows if r.event == "start"]
            finishes = [r for r in rows if r.event == "finish"]
            first_start = starts[0] if starts else None
            last_start = starts[-1] if starts else None
            last_finish = finishes[-1] if finishes else None

            
            
            duration = None
            if first_start is not None and last_finish is not None:
                duration = int(
                    (last_finish.happened_at - first_start.happened_at).total_seconds())
                if duration < 0:
                    duration = None       

            if last_finish is not None:
                status = BOARD_STATUS_ASSEMBLED
            elif starts:
                status = BOARD_STATUS_ASSEMBLING
            else:
                status = BOARD_STATUS_PENDING

            previous_finish = rounds[index - 1][-1].happened_at if index else None
            next_start = rounds[index + 1][0].happened_at if index + 1 < len(rounds) else None
            
            plan = board_plan(
                db, bn, before=last_finish.happened_at if last_finish else None,
                after=previous_finish, until=next_start, history=True)
            items = (plan or {}).get("items") or []
            out.append({
                "board_no": bn,
                "round_id": rows[0].id,
                "status": status,
                
                "table_no": last_start.table_no if last_start else None,
                "operator_name": last_start.operator_name if last_start else None,
                "started_at": first_start.happened_at.isoformat() if first_start else None,
                "finished_at": last_finish.happened_at.isoformat() if last_finish else None,
                "duration_seconds": duration,
                "items": items,
                "total": (plan or {}).get("total"),
                "items_state": plan["items_state"],
                "items_partial": plan["items_partial"],
                
                "items_lost": plan["items_state"] == "unlinked",
            })
    from purchase_warehouse.qc.assembly_exceptions import reports_for_units

    unit_ids = {item["unit_id"] for record in out for item in record["items"]}
    reports = reports_for_units(db, unit_ids)
    for record in out:
        for item in record["items"]:
            current = [report for report in reports.get(item["unit_id"], [])
                       if report["assembly_round_id"] == record["round_id"]]
            item["assembly_exception_reports"] = current
            item["exception_ids"] = [report["exception_id"] for report in current]
    return out


def _split_rounds(rows):
    """See the collaboration README for environment and data scope."""
    out, cur = [], []
    for ev in rows:                       
        cur.append(ev)
        if ev.event == "finish":
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)                   
    return out






def _round_events(db: Session, board_no: str, token=None):
    """用已有封板与凭证时间定位本轮；旧纸单按其后第一笔完工收口。"""
    rows = (db.query(WarehouseAssemblyEvent)
            .filter(WarehouseAssemblyEvent.board_no == board_no)
            .order_by(WarehouseAssemblyEvent.id).all())
    rounds = _split_rounds(rows)
    created_at = getattr(token, "created_at", None)
    if created_at is not None:
        for index, current in enumerate(rounds):
            if current[-1].event == "finish" and current[-1].happened_at >= created_at:
                return current, rounds[index - 1][-1].happened_at if index else None
        
        current = rounds[-1] if rounds and rounds[-1][-1].event != "finish" else []
        if getattr(token, "status", None) == "active":
            context = _board_context(db, board_no)
            boundary = context["closed_at"] if context is not None else None
            if boundary is not None:
                
                current = [row for row in current if row.happened_at >= boundary]
        return current, None
    context = _board_context(db, board_no)
    if context is not None and context["closed_at"] is not None:
        boundary = context["closed_at"]
        previous = next((r.happened_at for r in reversed(rows)
                         if r.event == "finish" and r.happened_at < boundary), None)
        rounds = _split_rounds([r for r in rows if r.happened_at >= boundary])
        return rounds[-1] if rounds else [], previous
    if context is not None and context["status"] == "装载中":
        return [], None
    return (rounds[-1], rounds[-2][-1].happened_at if len(rounds) > 1 else None) if rounds else ([], None)


def board_state(db: Session, board_no: str, *, token=None) -> dict:
    """See the collaboration README for environment and data scope."""
    rows, previous_finish = _round_events(db, board_no, token)
    starts = [r for r in rows if r.event == "start"]
    finishes = [r for r in rows if r.event == "finish"]

    if finishes:
        status = BOARD_STATUS_ASSEMBLED
    elif starts:
        status = BOARD_STATUS_ASSEMBLING
    else:
        status = BOARD_STATUS_PENDING

    last_start = starts[-1] if starts else None
    last_finish = finishes[-1] if finishes else None

    
    plan = (board_plan(db, board_no, before=last_finish.happened_at,
                       after=previous_finish, history=True) if last_finish is not None
            else board_plan(db, board_no))
    return {
        "board_no": board_no,
        "status": status,
        "started_at": last_start.happened_at.isoformat() if last_start else None,
        "finished_at": last_finish.happened_at.isoformat() if last_finish else None,
        "table_no": last_start.table_no if last_start else None,
        "operator_name": last_start.operator_name if last_start else None,
        "plan": plan or None,
        
        
        
        
        
        
        
        
        
        "lines": _safe_line_names(db),
    }


def _safe_line_names(db: Session) -> List[str]:
    """名录取不到就当空的。**包 SAVEPOINT** —— 理由同 `_assert_line_known`:
    PG 下一条语句报错会把整个事务打成 aborted,不包的话后面什么都做不了。"""
    try:
        with db.begin_nested():
            return line_names(db)
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-assembly] 拉线名录查不到,组装页回退手填: {exc}")
        return []


def reconcile_board_status(db: Session, board_no: str, board_writer=None) -> bool:
    """把 047 的板状态与 048 自己的事件表拉平。**回填失败之后唯一的补救入口。**

    为什么非有不可:回填是 fail-soft 的,而 finish 那次失败之后现场再也没有触发点 ——
    凭证已置 used(写端点全 403)、`board_state` 只看事件表(照样返回「组装完成」)、
    组装页据此只画终态卡(一个按钮都没有)。板就永久停在「待组装」/「组装中」,
    049 永远收不走,而且没有任何人会被告知。放宽前驱只补了 start 那一侧,
    finish 这一侧必须另有出路。

    补救点选在签发端点:它是**登录态、有人在场**,而且天然发生在「质检员发现这块板
    不对劲、想重印一张」的那一刻 —— 不需要新增任何页面或定时任务。

    本函数自身也 fail-soft(writer 全程不抛),对不上就返回 False,绝不阻断签发。
    """
    writer = board_writer or _set_board_status
    rows, _previous_finish = _round_events(db, board_no)
    if not rows:
        return False                    
    
    st = BOARD_STATUS_ASSEMBLED if rows[-1].event == "finish" else BOARD_STATUS_ASSEMBLING

    
    
    extra = (BOARD_STATUS_PENDING,) if st == BOARD_STATUS_ASSEMBLED else ()
    return bool(writer(db, board_no, st, extra_allowed=extra))


def _add_event(db: Session, board_no: str, event: str, table_no=None, operator_name=None):
    ev = WarehouseAssemblyEvent(
        board_no=board_no, event=event, table_no=table_no,
        operator_name=operator_name, happened_at=datetime.now(),
    )
    db.add(ev)
    db.flush()
    return ev


def _assert_line_known(db: Session, table_no) -> None:
    """See the collaboration README for environment and data scope."""
    s = (table_no or "").strip()
    try:
        with db.begin_nested():
            known = line_names(db)
    except Exception as exc:                            # noqa: BLE001
        print(f"[pw-assembly] 拉线名录查不到,本次开工不校验拉线: {exc}")
        return
    if not known or s in known:
        return
    raise AssemblyError(
        f"「{s}」不在组装拉线名录里 —— 请从下拉里选一条。"
        f"现在有:{'、'.join(known)}。名字不对找云仓管理加。")


def start_assembly(db: Session, board_no: str, table_no: str, operator_name: str,
                   board_writer=None) -> dict:
    """See the collaboration README for environment and data scope."""
    writer = board_writer or _set_board_status
    _assert_line_known(db, table_no)
    ev = _add_event(
        db, board_no, "start",
        (table_no or "").strip() or None,
        operator_name=(operator_name or "").strip() or None,
    )
    synced = writer(db, board_no, BOARD_STATUS_ASSEMBLING)
    return {
        "board_no": board_no,
        "event": "start",
        "status": BOARD_STATUS_ASSEMBLING,
        "happened_at": ev.happened_at.isoformat(),
        "board_synced": bool(synced),
    }


def finish_assembly(db: Session, tok: WarehouseAssemblyToken, board_writer=None) -> dict:
    """整板完成。写 finish 事件 + 回填 status + **同一事务里**把凭证置 used。

    三件事必须同一事务:凭证失效了但事件没落库(或反之)都会让现场对不上账。
    commit 由 router 层做(与 receiving 同口径),本函数只 add/flush。
    """
    writer = board_writer or _set_board_status
    now = datetime.now()

    
    
    
    rows, _previous_finish = _round_events(db, tok.board_no, tok)
    had_start = any(row.event == "start" for row in rows)
    extra = (BOARD_STATUS_PENDING,) if had_start else ()

    ev = _add_event(db, tok.board_no, "finish")
    synced = writer(db, tok.board_no, BOARD_STATUS_ASSEMBLED, extra_allowed=extra)
    tok.status = "used"
    tok.used_at = now
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "assembly_finished", tok, ev, rows)
    return {
        "board_no": tok.board_no,
        "event": "finish",
        "status": BOARD_STATUS_ASSEMBLED,
        "happened_at": ev.happened_at.isoformat(),
        "board_synced": bool(synced),
    }







LINE_NAME_MAX = 64


def _clean_line_name(name) -> str:
    s = (name or "").strip()
    if not s:
        raise AssemblyError("拉线名称不能为空")
    if len(s) > LINE_NAME_MAX:
        raise AssemblyError(f"拉线名称太长了(最多 {LINE_NAME_MAX} 个字)")
    return s


def list_lines(db: Session) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    rows = (db.query(WarehouseAssemblyLine)
              .order_by(WarehouseAssemblyLine.name).all())
    busy = _lines_in_use(db, [r.name for r in rows])
    return [{"id": r.id, "name": r.name, "in_use": busy.get(r.name, 0),
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in rows]


def line_names(db: Session) -> List[str]:
    """只要名字 —— 给现场那个下拉用,不带管理面才关心的 in_use。"""
    return [r[0] for r in (db.query(WarehouseAssemblyLine.name)
                             .order_by(WarehouseAssemblyLine.name).all())]


def _lines_in_use(db: Session, names: List[str]) -> Dict[str, int]:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import func

    if not names:
        return {}
    latest = (db.query(WarehouseAssemblyEvent.board_no,
                       func.max(WarehouseAssemblyEvent.id).label("mid"))
                .group_by(WarehouseAssemblyEvent.board_no).subquery())
    rows = (db.query(WarehouseAssemblyEvent.table_no, func.count())
              .join(latest, WarehouseAssemblyEvent.id == latest.c.mid)
              .filter(WarehouseAssemblyEvent.event == "start",
                      WarehouseAssemblyEvent.table_no.in_(names))
              .group_by(WarehouseAssemblyEvent.table_no).all())
    return {nm: int(n or 0) for nm, n in rows}


def create_line(db: Session, name: str) -> Dict[str, Any]:
    """新建一条拉线。**同名幂等** —— 已存在就原样返回,不报错。

    与周转板 `upsert_board` 同口径:管理面上「建一条已经有的」是手滑,
    不是错误;报个红只会让人以为自己搞坏了什么。
    """
    s = _clean_line_name(name)
    got = (db.query(WarehouseAssemblyLine)
             .filter(WarehouseAssemblyLine.name == s).one_or_none())
    if got is None:
        got = WarehouseAssemblyLine(name=s)
        db.add(got)
        db.flush()
    return {"id": got.id, "name": got.name, "in_use": 0}


def rename_line(db: Session, line_id: int, name: str) -> Dict[str, Any]:
    """改名。

    🔴 **历史记录一个字都不改。** 事件表上的 `table_no` 是名字快照 ——
       改了名之后,老记录仍然记着当时那条线叫什么,这正是快照该有的行为
       (与货架改名同口径:改别名不动入库记录、标签也不用重印)。
       所以「改完名之后按新名字统计,老数据算旧名下」是**预期行为**,不是 bug。
    """
    s = _clean_line_name(name)
    got = db.get(WarehouseAssemblyLine, line_id)
    if got is None:
        raise AssemblyError("这条拉线不存在(可能已经被删了)")
    dup = (db.query(WarehouseAssemblyLine)
             .filter(WarehouseAssemblyLine.name == s,
                     WarehouseAssemblyLine.id != line_id).one_or_none())
    if dup is not None:
        raise AssemblyError(f"已经有一条拉线叫「{s}」了")
    got.name = s
    db.flush()
    return {"id": got.id, "name": got.name}


def delete_line(db: Session, line_id: int) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    got = db.get(WarehouseAssemblyLine, line_id)
    if got is None:
        raise AssemblyError("这条拉线不存在(可能已经被删了)")
    busy = _lines_in_use(db, [got.name]).get(got.name, 0)
    if busy:
        raise AssemblyError(
            f"「{got.name}」上还有 {busy} 块板正在组装,删不了 —— "
            "等它们报完整板完成再删。")
    db.delete(got)
    db.flush()
    return {"id": line_id, "name": got.name}
