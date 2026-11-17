"""异常台业务逻辑 —— 2×2 决策、数量守恒、状态推导、关闭复核。

数量守恒是本模块最有价值的约束:异常总数 = Σ 明细数量,未分配满不许申请关闭。
它使「12 套补发,剩余待退款确认」这类半吊子状态无处藏身。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple, TypedDict, NotRequired

import logging
import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from config import config
from purchase_warehouse.navigation import exception_confirmation_url

from .models import WarehouseException, WarehouseExceptionResolution, WarehouseReturnHandler

logger = logging.getLogger(__name__)


def create_exception(db: Session, req, user) -> WarehouseException:
    exc = WarehouseException(
        source_type=req.source_type,
        source_ref=req.source_ref,
        sku=req.sku,
        product_name=req.product_name,
        order_sn=req.order_sn,
        item_id=req.item_id,
        quantity_exception=req.quantity_exception,
        exception_type=req.exception_type,
        exception_detail=req.exception_detail,
        photos_json=list(req.photos or []),
        reported_by=getattr(user, "id", None),
        owner_role=req.owner_role,
        owner_user_id=req.owner_user_id,
        owner_name=req.owner_name,
        status="待决策",
    )
    db.add(exc)
    db.flush()
    return exc


def find_open_exception(db: Session, order_sn: str, sku: str):
    """See the collaboration README for environment and data scope."""
    if not (order_sn or "").strip() or not (sku or "").strip():
        return None
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": "warehouse-exception:" + order_sn.strip() + ":" + sku.strip()})
    query = (
        db.query(WarehouseException)
        .filter(WarehouseException.order_sn == order_sn.strip(),
                WarehouseException.sku == sku.strip(),
                WarehouseException.status != "已关闭")
        .order_by(WarehouseException.id)
        .populate_existing()
        .with_for_update()
    )
    
    
    from purchase_warehouse.qc.assembly_exceptions import missing_report_table
    from purchase_warehouse.qc.models import WarehouseAssemblyExceptionReport as Report
    from sqlalchemy.exc import OperationalError, ProgrammingError

    try:
        with db.begin_nested():
            return query.filter(~WarehouseException.id.in_(db.query(Report.exception_id))).first()
    except (OperationalError, ProgrammingError) as exc:
        if not missing_report_table(exc):
            raise
        
        return query.first()














_KIND_FAMILY = {
    "破损不良": "质量不良",
    "尺寸不符": "质量不良",
    "颜色不符": "质量不良",
    "有污渍": "质量不良",
}


def kind_family(kind: str) -> str:
    """毛病类型归到它的族。未登记的类型就是它自己(不认识 = 自成一族)。"""
    k = (kind or "").strip()
    return _KIND_FAMILY.get(k, k)







_UNTYPED_APPEND_MARK = "补充"


class _ExceptionMerge(TypedDict):
    existing: bool
    is_new_kind: bool
    added_photos: List[str]
    filled_owner: bool
    owner_ignored: bool
    new_source_fact: NotRequired[bool]


def merge_or_create_exception(db: Session, req, user, *, new_source_fact=False) -> Tuple[WarehouseException, _ExceptionMerge]:
    """撞单合并 —— **两条旧上报通道(手机质检 / 电脑异常台)共用入口**。

    组装后逐次短缺由 qc.assembly_exceptions 单独记录真实事实和幂等来源，
    复用本模块 create_exception / 通知，不套用本函数的同类重试并单。

    同一 (采购单, SKU) 还有未关闭的单时不新建,并进那张;没有才建新的。
    返回异常单与合并结果。新追加的照片同样会触发通知。
    `existing` 让调用方分得出「新建了」还是「并进了老单」,
    中间两个决定该发哪条通知(见 `notify_after_merge`),
    `owner_ignored` 是给界面用的:本次填的负责人跟老单不是同一个人、被忽略了。

    🔴 **这些标志位是给「如实告诉用户到底发生了什么」用的。**
       同类型重试且没有新照片时，原负责人不会收到重复提醒，件数也不累加。
       调用方必须照这些标志位措辞,见 router.create_exception 的返回体契约。

    🔴 **不许在调用方那边再写一份。** 本仓库已有的教训写在 complete_return 的
       docstring 里:「不留第二份写路径(qc 先例:两处实现迟早漂)」。合并规则
       (同类型算重试不加数 / 新毛病才累加 / 照片去重 / 只补空缺负责人)一旦两处
       各写,漂的那天没有任何测试会红,只有现场的件数对不上。守卫见
       test_both_report_channels_go_through_one_merge_implementation。

    🔴 不建第二张单不是「少一张单」那么轻:`warehouse_qc_items.exception_id`
       是**单列**,第二张一建,第一张的回挂被静默覆盖(手机弱网重试就会触发)。
    """
    
    
    
    from purchase_warehouse.qc.service import _append_detail  # noqa: PLC2701

    dup = find_open_exception(db, req.order_sn or "", req.sku or "")
    if dup is None:
        exc = create_exception(db, req, user)
        return exc, {"existing": False, "is_new_kind": False, "added_photos": [],
                     "filled_owner": False, "owner_ignored": False}

    kind = (req.exception_type or "").strip()
    dup_kind = (dup.exception_type or "").strip()
    
    
    
    
    
    
    
    
    
    
    
    
    prev_kinds, _prev_truncated = exception_kinds(dup)
    fam = kind_family(kind)
    
    
    is_new_kind = bool(kind) and all(fam != kind_family(k) for k in prev_kinds)

    
    
    
    
    
    
    mark = kind or dup_kind or _UNTYPED_APPEND_MARK
    dup.exception_detail = _append_detail(
        dup.exception_detail,
        "[%s 追加] %s" % (mark, (req.exception_detail or "").strip()))

    
    have = list(dup.photos_json or [])
    added_photos = []
    for u in (req.photos or []):
        if u and u not in have:
            have.append(u)
            added_photos.append(u)
    dup.photos_json = have

    if is_new_kind or new_source_fact:
        dup.quantity_exception += int(req.quantity_exception or 0)
        if dup.handling_quantity is not None:
            dup.handling_quantity += int(req.quantity_exception or 0)
        if dup.status == "待关闭复核":
            dup.status = "处理中"

    
    
    
    
    filled_owner = False
    owner_ignored = False
    if not dup.owner_user_id and req.owner_user_id:
        dup.owner_user_id = req.owner_user_id
        dup.owner_role = req.owner_role or "ops"
        dup.owner_name = req.owner_name
        filled_owner = True
    elif req.owner_user_id and req.owner_user_id != dup.owner_user_id:
        owner_ignored = True

    db.flush()
    return dup, {"existing": True, "is_new_kind": is_new_kind,
                  "new_source_fact": bool(new_source_fact),
                  "added_photos": added_photos,
                 "filled_owner": filled_owner, "owner_ignored": owner_ignored}


def allocated_quantity(db: Session, exception_id: int) -> int:
    total = (
        db.query(func.coalesce(func.sum(WarehouseExceptionResolution.quantity), 0))
        .filter(WarehouseExceptionResolution.exception_id == exception_id)
        .scalar()
    )
    return int(total or 0)


def handling_quantity(exc) -> int:
    """处理范围可扩大；原不良/差异事实不被改写。"""
    value = getattr(exc, "handling_quantity", None)
    return int(exc.quantity_exception if value is None else value)


def sync_resolution_status(res: WarehouseExceptionResolution) -> None:
    """按 2×2 决策 + 两个 done 标记推导明细状态。

    不退不补(让步接收 / 报废)没有待办动作 → 即时了结。
    两项都决策了就两项都要完成 —— 它们说的是同一批货,不拆成两条明细。
    """
    needs_return = bool(res.return_decision)
    needs_resupply = bool(res.resupply_decision)

    if res.warehouse_handoff_required:
        from .handoffs import manual_done
        if res.goods_disposition == "留仓待定":
            res.status = "待执行"
            return
        if (res.warehouse_manual_json or {}).get("needs_scope_review"):
            res.status = "进行中"
            return
        return_ok = (not needs_return) or bool(res.return_done) or manual_done(res, "return")
        resupply_ok = (not needs_resupply) or bool(res.resupply_done) or manual_done(res, "resupply")
        warehouse_ok = needs_return or bool(res.warehouse_result_done)
        res.status = "已了结" if return_ok and resupply_ok and warehouse_ok else (
            "进行中" if res.return_done or res.resupply_done or res.warehouse_result_done
            or res.return_tracking_no or res.resupply_tracking_no or res.warehouse_manual_json else "待执行")
        return

    if not needs_return and not needs_resupply:
        res.status = "已了结"
        return

    return_ok = (not needs_return) or bool(res.return_done)
    resupply_ok = (not needs_resupply) or bool(res.resupply_done)
    if return_ok and resupply_ok:
        res.status = "已了结"
        return

    
    started = bool(res.return_tracking_no) or bool(res.resupply_tracking_no) \
        or bool(res.return_done) or bool(res.resupply_done)
    res.status = "进行中" if started else "待执行"


PICKUP_CUTOFF_HOUR = 12









_KIND_APPEND_RE = re.compile(r"^\[(.+?)\s*追加\]")


def exception_kinds(exc: WarehouseException) -> Tuple[List[str], bool]:
    """这张单到底有哪些毛病，以及**列全了没有**。

    返回 `(毛病列表, 是否被截断)`。列表首项是 `exception_type`（建单那次的），
    其后是 `exception_detail` 里 `[X 追加]` 标记里的 X，去重保序。

    🔴 **为什么要解析自由文本**：撞单追加时 `exception_type` 字段**不动**
    （见本模块 merge_or_create_exception 的撞单分支），新毛病只落在 detail 里。
    除了解析没有别的来源。写入端只有那一处，配了双向守卫单测。

    🔴 **为什么第二个返回值不能省**：`_append_detail` 只留最新
    `_MAX_DETAIL_APPENDS = 5` 条，更早的被 `_DETAIL_ELIDED` 顶掉；而且**每次撞单
    都追加一行**（不只是新毛病），所以连报 6 次同一种就能把早先那条挤没。
    返回元组是**故意的** —— 逼调用方正面处理「可能不全」，别装作列全了。
    """
    from purchase_warehouse.qc.service import _DETAIL_ELIDED  # noqa: PLC2701

    kinds: List[str] = []
    first = (getattr(exc, "exception_type", None) or "").strip()
    if first:
        kinds.append(first)

    truncated = False
    for raw in ((getattr(exc, "exception_detail", None) or "").split("\n")):
        line = raw.strip()
        if not line:
            continue
        if line == _DETAIL_ELIDED:
            truncated = True
            continue
        m = _KIND_APPEND_RE.match(line)
        if m:
            k = m.group(1).strip()
            
            
            if k and k != _UNTYPED_APPEND_MARK and k not in kinds:
                kinds.append(k)
    return kinds, truncated


def past_pickup_cutoff(now: Optional[datetime] = None) -> bool:
    """See the collaboration README for environment and data scope."""
    now = now or datetime.now()
    return now.hour >= PICKUP_CUTOFF_HOUR


def add_resolution(db: Session, exception_id: int, req, user) -> WarehouseExceptionResolution:
    if getattr(req, "request_id", None):
        from .workflow import create_resolution
        return create_resolution(db, exception_id, req, user)
    return _add_resolution(db, exception_id, req, user)


def _add_resolution(db: Session, exception_id: int, req, user) -> WarehouseExceptionResolution:
    """加一条处理明细。并发加行会超发,故在事务内锁住异常单再校验总数。"""
    q = db.query(WarehouseException).filter(WarehouseException.id == exception_id)
    
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        q = q.with_for_update()
    exc = q.populate_existing().one_or_none()
    if exc is None:
        raise ValueError("异常单不存在")

    qty = int(req.quantity or 0)
    if qty <= 0:
        raise ValueError("处理数量必须大于 0")

    allocated = allocated_quantity(db, exception_id)
    limit = handling_quantity(exc)
    if allocated + qty > limit:
        raise ValueError(
            f"超出异常总数或已确认处理范围:已分配 {allocated},本次 {qty},总数 {limit}"
        )
    from . import resolution_scope
    sources = resolution_scope.prepare(db, exc, qty, getattr(req, "source_allocations", []))

    return_method = pickup_code = ship_to = None
    pickup_date_val = None
    if req.return_decision:
        return_method = getattr(req, "return_method", None)
        if return_method not in ("自寄", "上门取件"):
            raise ValueError("退货必须选方式：自寄 或 上门取件")
        ship_to = (getattr(req, "return_ship_to", None) or "").strip() or None
        if return_method == "自寄" and not ship_to:
            raise ValueError("自寄必须填寄件信息（收件人 / 电话 / 地址）")
        pickup_code = (getattr(req, "pickup_code", None) or "").strip() or None
        if return_method == "上门取件" and pickup_code:
            if past_pickup_cutoff():
                raise ValueError(
                    "已过 12:00，今天不能再提交退货码；"
                    "方式先存下，明天上午回来补码"
                )
            pickup_date_val = date.today()

    res = WarehouseExceptionResolution(
        exception_id=exception_id,
        quantity=qty,
        return_decision=bool(req.return_decision),
        resupply_decision=bool(req.resupply_decision),
        goods_disposition=req.goods_disposition,
        warehouse_instruction=(getattr(req, "warehouse_instruction", None) or "").strip() or None,
        return_tracking_no=req.return_tracking_no,
        resupply_tracking_no=req.resupply_tracking_no,
        refund_amount=req.refund_amount,
        deduction_amount=req.deduction_amount,
        return_method=return_method, pickup_code=pickup_code,
        pickup_date=pickup_date_val, return_ship_to=ship_to,
        decided_by=getattr(user, "id", None),
        decided_at=datetime.now(),
    )
    db.add(res)

    if exc.status == "待决策":
        exc.status = "处理中"
    db.flush()
    resolution_scope.record(db, exc, res, sources, user)
    from . import handoffs
    res._warehouse_notification = handoffs.record_decision(db, exc, res, user)
    return res


def narrow_to_pending_return(q):
    """把异常单查询**收窄**成「还有退货动作没执行完」的那些。

    经处理明细 join:只要有一条 return_decision=True 且 return_done=False 的明细,
    这张异常单就算在内(不看异常单自己的 status)。一张异常单可能有多条这样的明细,
    join 会产生重复行,故 distinct。

    🔴 写成「收窄一个已有 query」而不是「自己起一个 query」,是为了让它能和状态 /
    负责人 / SKU / 采购单号那四个筛选**叠加**。旧写法是端点里 if 一进来就 return,
    那四个筛选被静默忽略 —— 而输入框还亮着、还绑着回车就查,人敲了 SKU 回车
    列表真的会刷新一下、只是没筛,看起来像生效了。
    """
    return (
        q.join(WarehouseExceptionResolution,
               WarehouseExceptionResolution.exception_id == WarehouseException.id)
        .filter(WarehouseExceptionResolution.return_decision.is_(True),
                WarehouseExceptionResolution.return_done.is_(False),
                WarehouseExceptionResolution.warehouse_manual_json["return"]["completed"].as_boolean().is_not(True))
        .distinct()
    )


def list_exceptions_pending_return(db: Session) -> List[WarehouseException]:
    """不带其它筛选的「待退货」列表(端点走 narrow_to_pending_return 组合版)。"""
    return (
        narrow_to_pending_return(db.query(WarehouseException))
        .order_by(WarehouseException.id.desc())
        .limit(500)
        .all()
    )


def list_resolutions(db: Session, exception_id: int) -> List[WarehouseExceptionResolution]:
    return (
        db.query(WarehouseExceptionResolution)
        .filter(WarehouseExceptionResolution.exception_id == exception_id)
        .populate_existing()
        .order_by(WarehouseExceptionResolution.id)
        .all()
    )


def request_close(db: Session, exception_id: int) -> WarehouseException:
    """申请关闭。前置:数量分配满 + 所有明细已了结。"""
    exc = db.query(WarehouseException).filter(WarehouseException.id == exception_id).populate_existing().with_for_update().one_or_none()
    if exc is None:
        raise ValueError("异常单不存在")

    allocated = allocated_quantity(db, exception_id)
    remaining = handling_quantity(exc) - allocated
    if remaining != 0:
        raise ValueError(f"数量未分配完,还剩 {remaining} 件没有处理结论")

    unsettled = [r for r in list_resolutions(db, exception_id) if r.status != "已了结"]
    if unsettled:
        raise ValueError(f"还有 {len(unsettled)} 条处理明细未了结")

    exc.status = "待关闭复核"
    db.flush()
    return exc


def _with_confirmation_link(content: str, exception_id: int) -> str:
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        return content + f"\n- [查看异常处理]({exception_confirmation_url(base, exception_id)})"
    return content + "\n- 请到「运营工作台 · 仓库确认」的「异常处理」页签查看。"


def notify_exception_owner(db: Session, exc: WarehouseException, operator_id=None,
                           *, added_photos: Optional[List[str]] = None):
    """给异常负责人建一条站内消息,返回该 Message(无负责人则返回 None,不建行)。

    **本函数不推飞书,只建行。** `push_feishu` 是个标志位,真正的推送由
    `messages/router.py` 的 `_push_feishu_async(msg_id)` 完成,而那条链路只被
    HTTP 端点用 BackgroundTasks 触发 —— **没有任何 job 扫这张表**。所以调用方
    (router)拿到返回的 Message 后,必须自己 add_task 去推,否则飞书那边收不到,
    而且静默无感(现有 _notify_qc_exception 就因此写死 push_feishu=False)。

    卡片只承担通知与跳转,决策本身在网页上做 —— 2×2 + 实物去向 + 数量拆分,
    飞书卡片承载不了。
    """
    if not exc.owner_user_id:
        return None

    from messages.models import Message

    lines = [
        f"- 采购单 {exc.order_sn or '-'}",
        f"- SKU {exc.sku or '-'}（{exc.product_name or '-'}）",
        f"- 异常类型：{exc.exception_type or '-'}",
        f"- 异常数量：{exc.quantity_exception}",
    ]
    if exc.exception_detail:
        lines.append(f"- 说明：{exc.exception_detail}")

    
    
    
    photos = [u for u in (exc.photos_json or []) if u] if added_photos is None else added_photos
    if photos:
        links = " ".join(f"[照片{i + 1}]({u})" for i, u in enumerate(photos))
        lines.append(f"- 照片：{links}")

    
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(
            f"- [👉 点此处理 · 异常 #{exc.id}]"
            f"({exception_confirmation_url(base, exc.id)})"
        )
    else:
        lines.append("- 请到「运营工作台 · 仓库确认」的「异常处理」页签填写退货 / 补货结论")

    title = (f"来货异常补充照片：{exc.sku or ''}" if added_photos is not None
             else f"来货异常待决策：{exc.sku or ''} {exc.exception_type or ''}")
    msg = Message(
        title=title.strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=[exc.owner_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()          
    return msg


def review_close(db: Session, exception_id: int, action: str,
                 reason: Optional[str]) -> WarehouseException:
    """复核(仅 admin 可调,门禁在 router)。approve→已关闭;reject→回退处理中 + 记原因。"""
    exc = db.query(WarehouseException).filter(WarehouseException.id == exception_id).populate_existing().with_for_update().one_or_none()
    if exc is None:
        raise ValueError("异常单不存在")
    if exc.status != "待关闭复核":
        raise ValueError("该异常不处于待关闭复核状态")

    if action == "approve":
        if allocated_quantity(db, exc.id) != handling_quantity(exc) or any(
                row.status != "已了结" for row in list_resolutions(db, exc.id)):
            raise ValueError("处理记录已变化，仍有未办事项，请刷新核对")
        exc.status = "已关闭"
        exc.close_reject_reason = None
    else:
        if not (reason or "").strip():
            raise ValueError("驳回必须填写原因")
        exc.status = "处理中"
        exc.close_reject_reason = reason.strip()
    db.flush()
    return exc


def notify_close_request(db: Session, exc: WarehouseException, operator):
    """申请关闭 → 通知全体在职 admin 去复核(仅 admin 能复核,见 review_close 门禁)。

    收件人**只查列**,不查整个 User 实体:`User.departments` 是 `lazy='selectin'`
    的急加载关系,查实体会自动追一条 join `user_departments` 的 SELECT —— 单测环境
    (以及本函数自己)都没有理由为了几个 id 拖出那张表。`is_admin` 的口径就是
    `role.code == "admin"`,这里用同一条件直接下 SQL,不经 Python 侧 is_admin()。

    一个组织可能暂时没有 admin(初始化空档)—— fail-soft 回 None,不建行,不算故障。
    """
    from auth.models import Role, User as PortalUser
    from messages.models import Message

    admin_ids = [
        r[0] for r in
        db.query(PortalUser.id)
        .join(Role, PortalUser.role_id == Role.id)
        .filter(Role.code == "admin", PortalUser.is_active.is_(True))
        .all()
    ]
    if not admin_ids:
        return None

    lines = [
        "- 异常负责人已提交结案复核，请管理员核验退货、补发等处理明细是否完成。",
        "- 此操作只结案异常；本次质检结束与否、补发质检是否合格分别记录。",
        f"- 采购单 {exc.order_sn or '-'}",
        f"- SKU {exc.sku or '-'}（{exc.product_name or '-'}）",
        f"- 异常类型：{exc.exception_type or '-'}",
        f"- 异常数量：{exc.quantity_exception}",
    ]
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        lines.append(
            f"- [👉 点此复核 · 异常 #{exc.id}]"
            f"({exception_confirmation_url(base, exc.id)})"
        )
    else:
        lines.append("- 请到「运营工作台 · 仓库确认」的「异常处理」页签复核。")

    msg = Message(
        title=f"异常结案待复核：{exc.sku or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=admin_ids,
        popup=False, push_feishu=True, is_active=True,
        sender_id=getattr(operator, "id", None),
    )
    db.add(msg)
    db.flush()
    return msg


def notify_review_result(db: Session, exc: WarehouseException, action: str,
                         reason: Optional[str]):
    """关闭复核结果 → 通知异常负责人(approve 已关闭 / reject 打回处理中并带原因)。

    与 notify_exception_owner 同一套约定:无负责人不建行(异常台自己建的历史单
    可能没填负责人)。
    """
    if not exc.owner_user_id:
        return None

    from messages.models import Message

    if action == "approve":
        content = f"异常 #{exc.id}（{exc.sku or '-'}）复核通过，已关闭。"
    else:
        content = (
            f"异常 #{exc.id}（{exc.sku or '-'}）复核被驳回，退回处理中。"
            f"原因：{(reason or '-').strip()}"
        )

    msg = Message(
        title=f"异常结案复核结果：{exc.sku or ''}".strip(),
        content=_with_confirmation_link(content, exc.id),
        recipient_type="user", recipient_ids=[exc.owner_user_id],
        popup=False, push_feishu=True, is_active=True,
    )
    db.add(msg)
    db.flush()
    return msg


def notify_new_kind_appended(db: Session, exc: WarehouseException, kind: str, qty: int,
                             operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not exc.owner_user_id:
        return None

    from messages.models import Message

    content = f"异常 #{exc.id}（{exc.sku or '-'}）新增{kind} {qty}件，累计{exc.quantity_exception}件。"

    msg = Message(
        title=f"异常追加新毛病：{exc.sku or ''}".strip(),
        content=_with_confirmation_link(content, exc.id),
        recipient_type="user", recipient_ids=[exc.owner_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()
    return msg


def notify_after_merge(db: Session, exc: WarehouseException, info: _ExceptionMerge,
                       *, exception_type=None, quantity: int = 0, operator_id=None):
    """See the collaboration README for environment and data scope."""
    if not info["existing"] or info["filled_owner"]:
        return notify_exception_owner(db, exc, operator_id=operator_id)
    if info["added_photos"]:
        return notify_exception_owner(db, exc, operator_id=operator_id,
                                      added_photos=info["added_photos"])
    if info["is_new_kind"] or info.get("new_source_fact"):
        return notify_new_kind_appended(db, exc, exception_type, quantity,
                                        operator_id=operator_id)
    return None








def list_return_handlers(db: Session):
    return (db.query(WarehouseReturnHandler)
            .order_by(WarehouseReturnHandler.id).all())


def add_return_handler(db: Session, user_id: int) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from auth.models import User as PortalUser

    row = (db.query(PortalUser.id, PortalUser.full_name, PortalUser.username)
           .filter(PortalUser.id == int(user_id), PortalUser.is_active.is_(True))
           .one_or_none())
    if row is None:
        raise ValueError("用户不存在或已停用")
    if (db.query(WarehouseReturnHandler.id)
            .filter(WarehouseReturnHandler.user_id == int(user_id)).first()):
        raise ValueError("这个人已在退货员名单里")

    h = WarehouseReturnHandler(user_id=row[0], name=row[1] or row[2])
    db.add(h)
    db.flush()

    try:
        from feishu.user_map import get_feishu_uid
        feishu_ok = bool(get_feishu_uid(row[2] or ""))
    except Exception:
        feishu_ok = None            

    return {"id": h.id, "user_id": h.user_id, "name": h.name, "feishu_ok": feishu_ok}


def remove_return_handler(db: Session, handler_id: int) -> None:
    h = db.get(WarehouseReturnHandler, handler_id)
    if h is None:
        raise ValueError("名单里没有这条")
    db.delete(h)
    db.flush()





def locate_goods(db: Session, exc: WarehouseException) -> Optional[str]:
    """反查这批货此刻在哪个暂存位 —— 退货卡上「在哪」那一行用。

    链路:source_ref → warehouse_qc_items.package_id → warehouse_packages.staging_location,
    跨模块查询。🔴 **必须包 SAVEPOINT**:PG 上一条语句报错会把整个事务打成 aborted,
    裸 try/except 接住了 Python 异常但事务已经死了,调用方接下来的写入(发卡片存
    return_card_json、写三件套)会被连坐拒绝。SAVEPOINT 出错只回滚到这一小段,
    外层照常能 commit。任何异常都 fail-soft 回 None —— 查不到货在哪不该拖累发卡。
    """
    if not exc.source_ref:
        return None
    try:
        with db.begin_nested():
            from purchase_warehouse.qc.models import WarehouseQcItem
            from purchase_warehouse.receiving.models import WarehousePackage

            item = db.get(WarehouseQcItem, exc.source_ref)
            if item is None or not item.package_id:
                return None
            pkg = db.get(WarehousePackage, item.package_id)
            return (pkg.staging_location or None) if pkg is not None else None
    except Exception:                                           # noqa: BLE001
        return None


def notify_return_done(db: Session, exc: WarehouseException,
                       res: WarehouseExceptionResolution,
                       operator_id=None):
    """退货交接完成 → 给异常负责人建一条站内消息,返回该 Message(无负责人回 None,不建行)。

    与 notify_exception_owner 同一套约定:本函数只建行,不推飞书;真正的推送由
    调用方(card_handlers.on_return_handoff)commit 后同步调 _push_feishu_async。
    """
    if not exc.owner_user_id:
        return None

    from messages.models import Message

    method = res.return_method or "-"
    who = res.return_handled_by_name or "-"
    msg = Message(
        title=f"退货已办：{exc.sku or ''}".strip(),
        content=_with_confirmation_link(f"退货已办：#{exc.id} · {method} · {who}", exc.id),
        recipient_type="user", recipient_ids=[exc.owner_user_id],
        popup=False, push_feishu=True, is_active=True,
        sender_id=operator_id,
    )
    db.add(msg)
    db.flush()
    return msg


def _res_brief(r: WarehouseExceptionResolution) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    return {
        "id": r.id, "quantity": r.quantity,
        "warehouse_instruction": r.warehouse_instruction,
        "return_decision": r.return_decision, "resupply_decision": r.resupply_decision,
        "goods_disposition": r.goods_disposition,
        "return_tracking_no": r.return_tracking_no,
        "resupply_tracking_no": r.resupply_tracking_no,
        "resupply_logistics_revision": getattr(r, "resupply_logistics_revision", None),
        "resupply_logistics_managed": (getattr(r, "resupply_logistics_revision", None) or 0) > 0,
        "refund_amount": float(r.refund_amount) if r.refund_amount is not None else None,
        "deduction_amount": float(r.deduction_amount) if r.deduction_amount is not None else None,
        "return_done": r.return_done, "resupply_done": r.resupply_done,
        "warehouse_manual_completion": {k: bool((r.warehouse_manual_json or {}).get(k, {}).get("completed"))
                                         for k in ("return", "resupply")},
        "warehouse_manual_details": r.warehouse_manual_json or {},
        "status": r.status,
        
        "return_method": r.return_method,
        "pickup_code": r.pickup_code,
        "pickup_date": r.pickup_date.isoformat() if r.pickup_date else None,
        "return_ship_to": r.return_ship_to,
        "return_receipt_json": r.return_receipt_json or [],
        "return_card_json": r.return_card_json,
        "return_handled_by": r.return_handled_by,
        "return_handled_by_name": r.return_handled_by_name,
        "return_handled_at": r.return_handled_at.isoformat() if r.return_handled_at else None,
    }


def return_task_view(db: Session, rid: int) -> Dict[str, Any]:
    """退货任务手机处理页的读接口 —— 卡片深链 / 手输 resolution id 都走这个。

    exception 摘要只给页面渲染需要的几个字段,不复用 router._exc_brief(那个还带
    allocated_quantity 等异常台自己的字段,处理页用不上,也不该多带一次查询)。
    """
    res = db.get(WarehouseExceptionResolution, rid)
    if res is None:
        raise ValueError("处理明细不存在")

    exc = db.get(WarehouseException, res.exception_id)
    exception_brief = None
    location = None
    if exc is not None:
        exception_brief = {
            "id": exc.id, "sku": exc.sku, "product_name": exc.product_name,
            "order_sn": exc.order_sn, "quantity_exception": exc.quantity_exception,
            "exception_type": exc.exception_type, "exception_detail": exc.exception_detail,
        }
        location = locate_goods(db, exc)

    from .handoffs import current_return_scope
    scope_quantity, decision_revision = current_return_scope(db, res)
    return {
        "resolution": dict(_res_brief(res), warehouse_scope_quantity=scope_quantity,
                           warehouse_decision_revision=decision_revision),
        "exception": exception_brief,
        "location": location,
    }


def complete_return(db: Session, rid: int, *, tracking_no: Optional[str] = None,
                    receipts: Optional[List[str]] = None, operator,
                    expected_decision_revision=None) -> Dict[str, Any]:
    """退货交接/自寄完成的统一写入口 —— 处理页「完成退货」「已交接」按钮、
    以及飞书卡片「已交接」回调(card_handlers.handle_return_handoff 收敛后)都调这个,
    不留第二份写路径(qc 先例:两处实现迟早漂)。

    🔴 operator 必须 ∈ 退货员名录 ∪ admin —— 设计 §五「admin 代办走处理页并留痕」的
       落点。两个 HTTP 端点只挂 warehouse_exception(7 个部门都有),不在这里拦的话
       任何一个部门的人都能对任意退货明细署自己的名办结。

    幂等:return_done 已为真时直接回 already,不动任何字段、不刷卡、不通知。
    """
    from . import handoffs
    try:
        exc, res, h = handoffs.lock_resolution(db, rid)
    except LookupError:
        raise ValueError("处理明细不存在或不是退货结论")
    if not res.return_decision:
        raise ValueError("处理明细不存在或不是退货结论")

    if res.return_done or handoffs.manual_done(res, "return"):
        return {"ok": True, "already": True, "message": None}

    if h and h.decision_revision > 1 and expected_decision_revision != h.decision_revision:
        raise ValueError("采购意见已变更，请打开原处理页核对最新范围后办理")
    if exc.status in ("已关闭", "待关闭复核"):
        raise ValueError("异常已进入结案流程，请先核对原记录")

    from auth.utils import is_admin

    if not is_admin(operator):
        allowed_ids = {h.user_id for h in list_return_handlers(db)}
        if getattr(operator, "id", None) not in allowed_ids:
            raise ValueError("只有退货员名录里的人或管理员能办理退货")

    if res.return_method == "自寄" and not (tracking_no or "").strip():
        raise ValueError("自寄必须填写运单号")

    name = getattr(operator, "full_name", None) or getattr(operator, "username", None)
    res.return_done = True
    if (tracking_no or "").strip():
        res.return_tracking_no = tracking_no.strip()
    if receipts is not None:
        res.return_receipt_json = list(receipts)
    res.return_handled_by = getattr(operator, "id", None)
    res.return_handled_by_name = name
    res.return_handled_at = datetime.now()
    sync_resolution_status(res)
    db.flush()

    msg = None
    exc = db.get(WarehouseException, res.exception_id)
    if exc is not None:
        
        try:
            with db.begin_nested():
                msg = notify_return_done(db, exc, res, operator_id=getattr(operator, "id", None))
        except Exception as e:                                  # noqa: BLE001
            logger.warning("return.complete.notify_failed rid=%s: %s", rid, e)

    return {"ok": True, "already": False, "message": msg}


def search_portal_users(db: Session, q: str):
    """选人搜索:只回 id+姓名、只查列、排除停用。
    ⚠️ 与 router.assignee_options 九成重合 —— 不合并的理由是**门禁不同**
    (那个挂 warehouse_exception,这个经 locations 挂 warehouse_admin);逻辑改动要两处同步。"""
    from auth.models import User as PortalUser

    kw = (q or "").strip()
    if not kw:
        return []
    like = "%%%s%%" % kw
    rows = (db.query(PortalUser.id, PortalUser.full_name, PortalUser.username)
            .filter(PortalUser.is_active.is_(True))
            .filter(PortalUser.full_name.ilike(like) | PortalUser.username.ilike(like))
            .order_by(PortalUser.id).limit(20).all())
    return [{"user_id": r[0], "name": r[1] or r[2]} for r in rows]
