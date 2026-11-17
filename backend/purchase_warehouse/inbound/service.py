"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from .supplier_source import fetch_suppliers_from_lingxing
from .models import (
    PROCESS_ORDER_STATUSES,
    WarehouseInboundRecord,
    WarehouseProcessOrder,
    WarehouseShelf,
)


class InboundError(ValueError):
    """**业务**错误 —— 消息是写给现场看的中文,router 可以原样回给调用方(400)。

    照 assembly/service.py 的 AssemblyError。为什么要单独立一个类:router 若写成
    `except ValueError` 就原样回消息,可 ValueError 是 Python 里最常见的异常之一
    (日期解析、`int()` 转换、第三方库参数校验都抛它)。哪天某个库在 try 块里抛一句
    英文 ValueError,那串技术信息就会显示在**现场入库员的手机屏**上。
    只 catch 这个子类,别处冒出来的裸 ValueError 落到兜底分支拿固定中文 + 进日志。

    继承 ValueError 而不是 Exception:调用方(含既有单测的 `pytest.raises(ValueError)`)
    不用改,语义上它本来就是「值不合法」。

    ⚠️ 编码错误不要用它 —— 那种该抛裸 ValueError 走 500 + 日志,不该把内部约束讲给
       现场听。
    """


class ProcessTodoReviewRequired(InboundError):
    """旧入库进度与历史合并待办关系不明，停止自动登记，保留原事实核对。"""


class InboundDuplicateSuspect(InboundError):
    """See the collaboration README for environment and data scope."""

    def __init__(self, payload: Dict[str, Any]):
        super().__init__(str(payload.get("msg") or "疑似重复扫"))
        self.payload = payload


def _who(user) -> tuple:
    return (
        getattr(user, "id", None),
        getattr(user, "full_name", None) or getattr(user, "username", None),
    )






def _shelf_row(row: WarehouseShelf) -> Dict[str, Any]:
    return {"id": row.id, "code": row.code, "name": row.name}




_SHELF_CODE_DIGITS = 10


def _gen_shelf_code(db: Session) -> str:
    """生成一个没被占用的货架条形码 —— **纯数字**,Code 128-C 能编、扫码枪最兼容。

    随机而不是自增:自增会让「A-01 的码是 3、A-02 是 4」这种规律被人看出来,
    进而有人开始手抄、手编码 —— 而这个码的全部意义就是「系统发的、别人别管」。

    碰撞了就重来。10 位有 100 亿个,真撞上说明该换更长的码,而不是无限重试。
    """
    import secrets

    lo = 10 ** (_SHELF_CODE_DIGITS - 1)
    hi = 10 ** _SHELF_CODE_DIGITS
    for _ in range(20):
        code = str(secrets.randbelow(hi - lo) + lo)
        if not db.query(WarehouseShelf).filter(WarehouseShelf.code == code).first():
            return code
    raise InboundError("生成货架条形码失败(连续 20 次都撞号),请重试")


def _clean_shelf_name(name: Optional[str]) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise InboundError("货架名称不能为空")
    if len(cleaned) > 64:
        raise InboundError("货架名称最长 64 个字符")
    return cleaned


def _shelf_in_use(db: Session, code: str) -> int:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import func

    from purchase_warehouse.outbound.models import WarehouseOutboundRecord

    ins = dict(
        db.query(
            WarehouseInboundRecord.unit_id,
            func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0),
        )
        .filter(WarehouseInboundRecord.shelf_code == code)
        .group_by(WarehouseInboundRecord.unit_id)
        .all()
    )
    if not ins:
        return 0

    try:
        outs = dict(
            db.query(
                WarehouseOutboundRecord.unit_id,
                func.coalesce(func.sum(WarehouseOutboundRecord.quantity), 0),
            )
            .filter(WarehouseOutboundRecord.shelf_code == code)
            .group_by(WarehouseOutboundRecord.unit_id)
            .all()
        )
    except Exception:  # noqa: BLE001
        
        
        
        db.rollback()
        outs = {}
    return sum(
        1 for uid, got in ins.items() if int(got or 0) - int(outs.get(uid, 0) or 0) > 0
    )


def resolve_shelf_code(db: Session, scanned: Optional[str]) -> str:
    """See the collaboration README for environment and data scope."""
    raw = (scanned or "").strip()
    if not raw:
        raise InboundError("请先扫货架条码或输入货架名称")

    row = db.query(WarehouseShelf).filter(WarehouseShelf.code == raw).first()
    if row is None:
        row = db.query(WarehouseShelf).filter(WarehouseShelf.name == raw).first()
    if row is None:
        raise InboundError(
            f"找不到货架「{raw}」—— 请核对条码或名称;新架子要先在后台「货架档案」里添加"
        )
    return row.code


def product_names_by_unit(db: Session, unit_ids) -> Dict[Any, str]:
    """See the collaboration README for environment and data scope."""
    ids = sorted({int(i) for i in (unit_ids or []) if i})
    if not ids:
        return {}
    try:
        with db.begin_nested():
            from purchase_warehouse.qc.models import WarehouseQcUnit

            rows = (
                db.query(WarehouseQcUnit.id, WarehouseQcUnit.target_product_name)
                .filter(WarehouseQcUnit.id.in_(ids))
                .all()
            )
            return {r[0]: r[1] for r in rows if r[1]}
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 反查品名跳过(只影响显示): {exc}")
        return {}


def shelf_names_by_code(db: Session, codes) -> Dict[str, str]:
    """{条形码: 别名} —— 列表页把记录里的条形码翻成人看得懂的名字。

    改别名之后历史记录自动显示新名字,靠的就是这一层反查(**不是**去 UPDATE 记录)。
    查不到的码不进这个字典,调用方回落显示条形码本身
    (货架被删了、或者是老数据 —— 都还看得见,只是没名字)。
    """
    wanted = sorted({str(c).strip() for c in (codes or []) if c and str(c).strip()})
    if not wanted:
        return {}
    rows = (
        db.query(WarehouseShelf)
        .filter(WarehouseShelf.code.in_(wanted))
        .all()
    )
    return {r.code: r.name for r in rows}


def list_shelves(db: Session, include_inactive: bool = False) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    return [
        _shelf_row(r)
        for r in db.query(WarehouseShelf).order_by(WarehouseShelf.id).all()
    ]


def create_shelf(db: Session, name: Optional[str]) -> Dict[str, Any]:
    """新增货架:人给**别名**,系统发**条形码**。

    重名先在这里挡一道给中文提示(别名唯一 —— 现场手输兜底时输的就是它,
    重了没法判是哪个架子),库上的唯一索引是最后一道闸。
    """
    cleaned = _clean_shelf_name(name)
    if db.query(WarehouseShelf).filter(WarehouseShelf.name == cleaned).first():
        raise InboundError(f"货架「{cleaned}」已存在")
    row = WarehouseShelf(code=_gen_shelf_code(db), name=cleaned)
    db.add(row)
    db.flush()
    return _shelf_row(row)


def rename_shelf(db: Session, shelf_id: int, name: Optional[str]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    row = db.get(WarehouseShelf, shelf_id)
    if row is None:
        raise InboundError("货架不存在")
    cleaned = _clean_shelf_name(name)
    dup = (
        db.query(WarehouseShelf)
        .filter(WarehouseShelf.name == cleaned, WarehouseShelf.id != shelf_id)
        .first()
    )
    if dup:
        raise InboundError(f"货架「{cleaned}」已存在")
    row.name = cleaned
    db.flush()
    return _shelf_row(row)


def delete_shelf(db: Session, shelf_id: int) -> Dict[str, Any]:
    """删除货架 —— 🔴 **架子上还有货就不许删**。

    删了之后入库记录会指向一个查无此架的条形码,而货还实实在在放在那儿。
    (替换掉最早那个「停用」:现场是扫码进来的,停用既拦不住扫码也不影响记录。)
    """
    row = db.get(WarehouseShelf, shelf_id)
    if row is None:
        raise InboundError("货架不存在")
    used = _shelf_in_use(db, row.code)
    if used:
        raise InboundError(
            f"货架「{row.name}」上还有 {used} 笔入库记录,不能删除 —— 先把货移走再删"
        )
    name = row.name
    db.delete(row)
    db.flush()
    return {"id": shelf_id, "code": row.code, "name": name, "deleted": True}

















_CODE_PREFIX = "IBK"



_KIND_COMBO = "combo"


def _pick_order_sn(order_sns) -> Dict[str, Any]:
    """一个质检单元可能跨**多张采购单**(`order_sns` 是列表),而领星快捷入库的
    `order_sn` 只认**单张** —— 这里保守取值,不替业务做主张:

      · 恰好 1 张 → 带上,走快捷入库(价格/类型/费用分摊由领星引用采购单)
      · 0 张      → 不带,领星按普通入库处理
      · 多张      → **不带**,并把完整清单放进 `multi_po`,由 push 落进
                    `lingxing_json` 让后台看得见这一单跨了哪几张 PO

    🔴 多 PO 到底该怎么报(拆成多张入库单?挑主 PO?走普通入库?)**尚未拍板** ——
       在定论之前宁可少带一个可选参数,也不猜一张 PO 报上去:猜错等于把整批货挂到
       别人的采购单上,对账时查不出来。
    """
    sns = [str(s).strip() for s in (order_sns or []) if s and str(s).strip()]
    if len(sns) == 1:
        return {"order_sn": sns[0], "multi_po": None}
    if len(sns) > 1:
        return {"order_sn": None, "multi_po": sns}
    return {"order_sn": None, "multi_po": None}


def fetch_qc_unit_snapshot(db: Session, unit_id, *, live_suppliers: bool = False) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    try:
        uid = int(unit_id or 0)
    except (TypeError, ValueError):
        return {}
    if uid <= 0:
        return {}

    try:
        with db.begin_nested():        
            from purchase_warehouse.qc.models import WarehouseQcItem, WarehouseQcUnit

            row = (
                db.query(WarehouseQcUnit)
                .filter(WarehouseQcUnit.id == uid)
                .one_or_none()
            )
            if row is None:
                return {}
            
            
            rows = (
                db.query(WarehouseQcItem)
                .filter(WarehouseQcItem.unit_id == uid)
                .all()
            )
            order_sns = sorted({r.order_sn for r in rows if r.order_sn})
            
            
            supplier_by_order = {
                (r.order_sn or "").strip(): int(r.supplier_id)
                for r in rows
                if (r.order_sn or "").strip() and getattr(r, "supplier_id", None) is not None
            }
            
            
            
            
            
            
            
            
            
            
            
            from purchase_warehouse.qc.resupply_work import inbound_children, ResupplyConflict
            try:
                projected_children = inbound_children(db, row, rows)
                resupply_review = None
            except ResupplyConflict as error:
                projected_children = list(row.combo_children_json or [])
                resupply_review = str(error)
            supplier_sns = set(order_sns)
            for child in projected_children:
                sns = {str(sn).strip() for sn in (child.get("order_sns") or []) if sn and str(sn).strip()}
                src = child.get("source") or ("purchased" if sns else "stock")
                if src == "purchased":
                    supplier_sns.update(sns)
            missing_sns = [sn for sn in sorted(supplier_sns)
                           if sn and sn not in supplier_by_order]
            supplier_lookup_failed = False
            if missing_sns:
                try:
                    from purchase_warehouse.qc import source as qc_source

                    supplier_by_order.update(
                        qc_source.fetch_suppliers_by_order_sns(missing_sns))
                except Exception as exc:            # noqa: BLE001
                    supplier_lookup_failed = True
                    print(f"[pw-inbound] 从 ERP 补供应商跳过(等下次重推): {exc}")
                
                remaining = [sn for sn in missing_sns if sn not in supplier_by_order]
                if remaining and live_suppliers:
                    try:
                        supplier_by_order.update(fetch_suppliers_from_lingxing(remaining))
                        supplier_lookup_failed = False
                    except Exception as exc:        # noqa: BLE001
                        supplier_lookup_failed = True
                        print(f"[pw-inbound] 领星实时补供应商未完成(等下次重推): {exc}")
            from purchase_warehouse.qc.quantity_operations import procurement_review
            return {
                "procurement_review": procurement_review(db, uid),
                "resupply_review": resupply_review,
                "unit_id": row.id,
                "kind": row.kind,
                "sku": row.target_sku,                     
                "product_name": row.target_product_name,
                "plan_sn": row.plan_sn,
                "ptp_sn": row.ptp_sn,                      
                "plan_source": row.plan_source,
                "status": row.status,
                "board_no": row.board_no,
                
                
                "wid": row.wid,
                "warehouse_name": row.warehouse_name,
                
                
                
                "supplier_by_order": supplier_by_order,
                "supplier_lookup_failed": supplier_lookup_failed,
                "order_sns": order_sns,                    
                
                "children": projected_children,
            }
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 读质检单元跳过(不影响入库): {exc}")
        return {}


def _child_idempotent_code(record_id, sku: str) -> str:
    """子件入库单的幂等码 —— 从「**主记录 id + 子件 SKU**」推出来,可复现。

    🔴 **不许带随机数、不许带时间戳。** 重推必须复用同一个码(领星靠它判重),
       这样即使 `combo_json` 丢了也能按同一个公式再算一遍;换一个码 = 领星判不出重
       = 同一批子件再入一次 = 库存凭空多一份。

    主记录 id 保证「同一 SKU 放两个货架 = 两次提交」拿到两组不同的码(领星那边两张单,
    用户已确认可接受);SKU 走摘要是因为它可能很长、可能非 ASCII,直接拼会撑爆
    `idempotent_code` 那一列的 64 位。
    """
    digest = hashlib.sha1(f"{int(record_id)}|{sku}".encode("utf-8")).hexdigest()[:16]
    return f"{_CODE_PREFIX}-{int(record_id)}-C-{digest}"



_QC_STATUS_DONE = "质检完成"

INBOUND_DATA_RETRY_MAX = 5


def _combo_children_plan(snap: Dict[str, Any], good_num: int) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    
    
    
    
    if not str(snap.get("ptp_sn") or "").strip():
        raise InboundError(
            "这是组合品单元,但没有加工计划号(PTP),无法入库 —— 建不出加工单的话,"
            "子件会进库存而主 SKU 的可用量永远不到账;请联系采购补建加工计划后重试"
        )

    children = list(snap.get("children") or [])
    if not children:
        raise InboundError(
            "这是组合品单元,但子件清单是空的,无法入库 —— 请联系采购补建加工计划(PTP)后重试"
        )

    suppliers = dict(snap.get("supplier_by_order") or {})
    plan: List[Dict[str, Any]] = []
    recipe: List[Dict[str, Any]] = []
    for child in children:
        child = child or {}
        sku = str(child.get("sku") or "").strip()
        if not sku:
            raise InboundError("子件清单里有一条没有 SKU,无法入库 —— 请联系采购核对加工计划(PTP)")
        try:
            rate = int(child.get("rate") or 1)
        except (TypeError, ValueError):
            raise InboundError(f"子件「{sku}」的配比不是整数,算不出入库数量 —— 请联系采购核对加工计划(PTP)")
        if rate <= 0:
            raise InboundError(f"子件「{sku}」的配比是 {rate},算不出入库数量 —— 请联系采购核对加工计划(PTP)")

        
        recipe.append({"sku": sku, "rate": rate})

        sns = [str(s).strip() for s in (child.get("order_sns") or []) if s and str(s).strip()]
        
        src = str(child.get("source") or "").strip() or ("purchased" if sns else "stock")

        if src == "stock":
            
            continue
        if src != "purchased":
            
            
            raise InboundError(
                f"子件「{sku}」的采购来源没查成(source={src}),暂时无法入库 —— "
                "这通常是取数临时失败,请稍后重试;一直这样请找质检侧确认"
            )
        if not sns:
            
            raise InboundError(
                f"子件「{sku}」标着采购件却没有采购单号,整单拒绝入库 —— 请先查清它的采购单号再重试"
            )

        plan.append({
            "sku": sku,
            "rate": rate,
            "good_num": int(good_num) * rate,
            
            "order_sn": sns[0],
            
            "supplier_id": suppliers.get(sns[0]),
            "idempotent_code": None,      
            "lingxing_order_sn": None,
            "ok": False,
            "msg": None,
            "attempts": 0,
        })
        if suppliers.get(sns[0]) is None and snap.get("supplier_lookup_failed"):
            plan[-1]["supplier_lookup_failed"] = True
    return {"children": plan, "recipe": recipe}


def _save_combo(db: Session, rec: WarehouseInboundRecord, children, process) -> None:
    """把展开进度写回 `combo_json`。**每一步都写** —— 重推只补没成的那几步,靠的就是它。

    ⚠️ JSON 列没挂 MutableDict,原地改 SQLAlchemy 看不见、不落库 —— 必须整块重新赋值。
    """
    base = rec.combo_json if isinstance(rec.combo_json, dict) else {}
    rec.combo_json = dict(
        base,
        children=[dict(c) for c in (children or [])],
        process=dict(process or {}),
    )
    db.flush()


def _record_row(rec: WarehouseInboundRecord, shelf_name: Optional[str] = None,
                product_name: Optional[str] = None) -> Dict[str, Any]:
    """一行入库记录的出参。

    `shelf_name` 是**反查出来的别名**,不落库 —— 改别名之后历史自动显示新名字,
    靠的就是这一层(不是去 UPDATE 记录)。单条出参(提交/重推)不查库,前端拿
    `shelf_code` 也能显示;列表页会批量查一次填进来。
    """
    return {
        "id": rec.id,
        "unit_id": rec.unit_id,
        "sku": rec.sku,
        
        "product_name": product_name,
        
        "kind": rec.kind or "single",
        "ptp_sn": rec.ptp_sn,
        "combo": rec.combo_json if isinstance(rec.combo_json, dict) else None,
        "order_sn": rec.order_sn,
        
        "wid": rec.wid,
        "supplier_id": rec.supplier_id,
        "good_num": int(rec.good_num or 0),
        "bad_num": int(rec.bad_num or 0),
        
        "shelf_code": rec.shelf_code,
        "shelf_name": shelf_name,
        
        "force_reason": getattr(rec, "force_reason", None),
        "idempotent_code": rec.idempotent_code,
        "lingxing_order_sn": rec.lingxing_order_sn,
        "lingxing": rec.lingxing_json if isinstance(rec.lingxing_json, dict) else None,
        "operator_name": rec.operator_name,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


def fetch_store_for_line(order_sn, sku) -> Optional[Dict[str, Any]]:
    """采购单行绑的店铺 → `{"sid", "fnsku"}`。薄包装,只为**可替换**:单测整文件把它换成假的,
    一次真实业务库查询都不发(见 test_warehouse_inbound.py 的 autouse fixture `store_lookup`)。
    行不存在 → None;源库不可达 → 抛(由 push 那边落成 skipped 等重推)。
    """
    from purchase_warehouse.qc import source as qc_source

    return qc_source.fetch_store_by_order_sku(order_sn, sku)


def _store_item_fields(store: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    try:
        sid = int((store or {}).get("sid") or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid <= 0:
        return {}
    out: Dict[str, Any] = {"seller_id": sid}
    fnsku = str((store or {}).get("fnsku") or "").strip()
    if fnsku:
        out["fnsku"] = fnsku
    return out


def push_record_to_lingxing(
    db: Session,
    rec: WarehouseInboundRecord,
    *,
    client=None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    
    db.flush()
    db.refresh(rec, attribute_names=["lingxing_json", "combo_json", "lingxing_ok",
                                     "lingxing_order_sn"], with_for_update=True)
    state = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
    children = (rec.combo_json or {}).get("children") or []
    if (state.get("retry_blocked") or state.get("offline_completed")
            or any(c.get("reconciliation_hold") for c in children)):
        return dict(state)

    if rec.kind == _KIND_COMBO and not rec.lingxing_ok:
        from purchase_warehouse.qc.resupply_work import execution_hold
        hold = execution_hold(db, rec.unit_id)
        if hold:
            rec.lingxing_json = dict(state, ok=False, skipped=True,
                retry_blocked="resupply_source_review", msg=hold)
            db.flush()
            return dict(rec.lingxing_json)

    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx

    prev = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
    attempts = int(prev.get("attempts") or 0)

    def _write(out: Dict[str, Any]) -> Dict[str, Any]:
        """落 lingxing_json。`multi_po` 是**这一行的属性**(这笔货跨了哪几张 PO),
        不是某一次调用的结果 —— 每次重写都带上,否则一次重推就把标记冲没了,
        后台再也看不出当初为什么没走快捷入库。
        """
        if prev.get("multi_po"):
            out = dict(out, multi_po=prev["multi_po"])
        checks = int(prev.get("retry_check_count") or 0)
        if out.get("waiting_data") and out.get("skipped"):
            checks += 1
            if checks >= INBOUND_DATA_RETRY_MAX:
                out["retry_blocked"] = "data_wait_exhausted"
                out["msg"] += "；数据检查已达上限，已停止自动补推，请管理员核对后处理"
        if checks:
            out["retry_check_count"] = checks
        
        current = (db.query(WarehouseInboundRecord.lingxing_json)
                   .filter(WarehouseInboundRecord.id == rec.id).with_for_update().one()[0])
        current = current if isinstance(current, dict) else {}
        
        if current.get("offline_completed"):
            rec.lingxing_json = current
            db.flush()
            return dict(current)
        for key in ("failure_notice_at", "failure_notice_legacy"):
            if current.get(key) or prev.get(key):
                out[key] = current.get(key) or prev[key]
        
        if (not out.get("failure_notice_at") and current.get("ok") is False
                and not current.get("skipped") and int(current.get("attempts") or 0) > 0):
            out["failure_notice_legacy"] = True
        notify = (out.get("ok") is False and (not out.get("skipped") or out.get("retry_blocked"))
                  and not out.get("failure_notice_at") and not out.get("failure_notice_legacy"))
        if notify:
            out["failure_notice_at"] = datetime.now().isoformat()
        rec.lingxing_json = out
        
        rec.lingxing_ok = bool(out.get("ok"))
        db.flush()
        from purchase_warehouse.urgency.progress_service import safe_capture
        safe_capture(db, "inbound_result", rec)
        if notify:
            
            db.commit()
            try:
                _notify_push_failed(db, rec, out.get("msg") or "")
            except Exception as exc:  # noqa: BLE001
                print(f"[pw-inbound] 失败通知异常(已记录单次认领): {exc}")
        return dict(out)

    def _skip(msg: str) -> Dict[str, Any]:
        return _write({"ok": False, "skipped": True, "msg": msg, "attempts": attempts})

    if prev.get("retry_blocked"):
        return dict(prev)

    if rec.lingxing_order_sn:
        
        
        return _write({
            "ok": True, "skipped": True, "attempts": attempts,
            "msg": f"已同步领星({rec.lingxing_order_sn}),不重发",
        })

    if not lx.is_configured():
        return _skip("未配置领星凭证,跳过")

    good = int(rec.good_num or 0)
    if good <= 0:
        return _skip("良品数为 0,无需报领星")
    if not (rec.sku or "").strip():
        return _skip("缺 SKU(质检记录取不到),补齐后可重试")
    if rec.wid is None:
        
        return _skip("缺目的仓 id(质检单元取不到),补齐后可重试")
    if rec.supplier_id is None and (rec.kind or "") != _KIND_COMBO:
        
        
        return _skip("缺供应商 id(质检单元取不到),补齐后可重试")

    if (rec.kind or "") == _KIND_COMBO:
        
        
        out, called = _push_combo(db, rec, lx)
        return _write(dict(out, attempts=attempts + (1 if called else 0)))

    
    
    
    
    store = None
    if (rec.order_sn or "").strip():
        try:
            store = fetch_store_for_line(rec.order_sn, rec.sku)
        except Exception as exc:  # noqa: BLE001
            return _skip(f"查采购单行的店铺失败(业务库不可达),等下次重推: {exc}")
        if store is None:
            return _skip(f"采购单 {rec.order_sn} 里没查到 SKU {rec.sku} 这一行,等同步后重推")

    attempts += 1
    try:
        res = lx.add_inbound_order(
            
            
            product_list=[{"sku": rec.sku, "good_num": good, **_store_item_fields(store)}],
            
            wid=rec.wid,
            
            supplier_id=rec.supplier_id,
            
            
            order_sn=(rec.order_sn or None),
            idempotent_code=rec.idempotent_code,
        )
        sn = (res or {}).get("order_sn")
        if sn:
            rec.lingxing_order_sn = str(sn)
            out = {"ok": True, "msg": f"已同步领星({sn})", "store": store}
        else:
            
            
            
            
            
            
            
            
            
            
            out = {"ok": True, "msg": "领星已受理,但未返回入库单号", "store": store}
    except Exception as exc:  # noqa: BLE001
        
        
        
        out = {"ok": False, "msg": f"领星同步失败: {exc}", "store": store}

    return _write(dict(out, attempts=attempts))


def _push_combo(
    db: Session,
    rec: WarehouseInboundRecord,
    lx,
) -> Tuple[Dict[str, Any], bool]:
    """组合品展开 —— **先子后主**:N 个子件各一张入库单,全成之后按 `ptp_sn` 建一张加工单。

    返回 `(结果 dict, 这一轮有没有真的调过领星)`。**从不上抛**(调用方是
    push_record_to_lingxing,那个函数的约定就是从不上抛)。

    ① 逐个子件报入库单:`good_num = 主 SKU 数量 × rate`、`order_sn` 取 `order_sns[0]`
       —— 这两个值在**提交时**就算好落进 combo_json 了,这里只照着执行
    ② 全部子件成功后 → 按 `ptp_sn` 建加工单,`quantity_num` = 主 SKU 数量,
       `single_product_list` 从子件构造(`sku` + `price_scale` 空串 + `sid=0`)
    ③ 加工单的「完成」是人工去 ERP 后台点的,系统只记「已创建」(领星没开放那个接口)
    ④ 货架绑的是**主 SKU**(架子上放的是组装好的成品),子件不绑货架 ——
       所以这里一个字都不碰 `shelf_code`

    跨领星做不到真原子,靠四条兜住:

      1. 计划(数量 / 采购单号 / 幂等码)在**动领星之前**就落库了,进程中途挂掉不会
         出现「领星有、我们没有」
      2. 每个子件各自一个**可复现**的幂等码(`_child_idempotent_code`),重推**复用**,
         领星自己判重,绝不重复入库
      3. 每一步的成败**逐个回写** combo_json,重推只补没成的那几步,已成功的跳过
      4. 任何一步没成 → 整单 `ok=False`、可重推;但现场照常返回 200(货已上架是事实,
         让人重扫会多入一笔)

    🔴 领星两个写接口的令牌桶**都是 1**,客户端已有全局串行闸 —— 子件多时会排队,
       **这是对的,不要为了快去并发**。
    """
    combo = rec.combo_json if isinstance(rec.combo_json, dict) else {}
    children = [dict(c) for c in (combo.get("children") or [])]
    
    
    
    
    
    recipe = [dict(c) for c in (combo.get("recipe") or combo.get("children") or [])]
    process = dict(combo.get("process") or {})

    if not recipe:
        
        
        
        
        return ({
            "ok": False, "skipped": True,
            "retry_blocked": "missing_data",
            "msg": (combo.get("error") or "组合品子件清单为空,无法展开")
                   + "；已停止自动补推，请联系采购核对加工计划(PTP)",
        }, False)

    if all(c.get("ok") is True for c in children) and process.get("ok") is True:
        
        
        return ({
            "ok": True, "skipped": True,
            "msg": f"组合品已展开完毕(子件 {len(children)} 张入库单 + 加工单待办),不重发",
        }, False)

    called = False
    blocked_children = []
    waiting_data = False
    good = int(rec.good_num or 0)

    
    for child in children:
        if child.get("ok") is True:
            
            
            
            
            
            continue
        if child.get("supplier_id") is None:
            
            
            
            child["ok"] = False
            child["msg"] = "缺供应商 id(质检记录取不到),补齐后可重试"
            if not child.get("supplier_lookup_failed"):
                blocked_children.append(child["sku"])
            else:
                waiting_data = True
            _save_combo(db, rec, children, process)
            continue
        
        
        
        store = None
        if (child.get("order_sn") or "").strip():
            try:
                store = fetch_store_for_line(child["order_sn"], child["sku"])
            except Exception as exc:  # noqa: BLE001
                child["ok"] = False
                child["msg"] = f"查采购单行的店铺失败(业务库不可达),等下次重推: {exc}"
                waiting_data = True
                _save_combo(db, rec, children, process)
                continue
            if store is None:
                child["ok"] = False
                child["msg"] = (f"采购单 {child['order_sn']} 里没查到 SKU {child['sku']} 这一行,"
                                "等同步后重推")
                waiting_data = True
                _save_combo(db, rec, children, process)
                continue
        child["store"] = store
        
        code = child.get("idempotent_code") or _child_idempotent_code(rec.id, child["sku"])
        child["idempotent_code"] = code
        child["attempts"] = int(child.get("attempts") or 0) + 1
        called = True
        try:
            res = lx.add_inbound_order(
                
                product_list=[{"sku": child["sku"], "good_num": int(child.get("good_num") or 0),
                               **_store_item_fields(store)}],
                
                
                wid=rec.wid,
                
                
                supplier_id=child.get("supplier_id"),
                
                order_sn=child.get("order_sn") or None,
                idempotent_code=code,
            )
            sn = (res or {}).get("order_sn")
            child["ok"] = True
            child["lingxing_order_sn"] = str(sn) if sn else None
            child["msg"] = f"已同步领星({sn})" if sn else "领星已受理,但未返回入库单号"
        except Exception as exc:  # noqa: BLE001
            child["ok"] = False
            child["msg"] = f"领星同步失败: {exc}"
        
        _save_combo(db, rec, children, process)

    failed = [c["sku"] for c in children if c.get("ok") is not True]
    if failed:
        
        out = {
            "ok": False,
            "msg": f"{len(children)} 个子件里有 {len(failed)} 个没报成({'、'.join(failed[:3])}),可重推",
        }
        if not called:
            out["skipped"] = True
        if waiting_data:
            out["waiting_data"] = True
        if blocked_children:
            out["retry_blocked"] = "missing_data"
            out["msg"] = (f"子件 {'、'.join(blocked_children)} 缺少采购或供应商信息，"
                          "已停止自动补推；请先核对领星是否已入库，再由管理员处理")
        return out, called

    
    if process.get("ok") is not True:
        try:
            
            
            
            got = create_process_order(db, rec.ptp_sn, rec.sku, good,
                                       inbound_record_id=rec.id)
            process = {
                "order_id": got.get("id"),
                "ptp_no": got.get("ptp_no"),
                "process_sn": got.get("lingxing_process_sn"),
                
                
                
                "ok": True,
                "manual": True,
                "msg": (got.get("lingxing") or {}).get("msg"),
            }
            
            
            if not got.get("skipped"):
                _notify_process_todo(db, rec, process["msg"] or "")
        except ProcessTodoReviewRequired as exc:
            process = {"ok": False, "msg": str(exc), "retry_blocked": "process_todo_review"}
        except Exception as exc:  # noqa: BLE001
            
            
            
            
            process = {"ok": False, "msg": str(exc)}

    _save_combo(db, rec, children, process)
    if process.get("ok") is True:
        
        
        return ({
            "ok": True,
            "msg": f"子件 {len(children)} 张入库单已报;{process.get('msg') or ''}".rstrip("；;"),
        }, called)
    out = {
        "ok": False,
        "msg": f"子件入库单已全部报成,但加工单待办没登记上({process.get('msg') or '原因未知'}),可重推",
    }
    if process.get("retry_blocked"):
        out["retry_blocked"] = process["retry_blocked"]
        out["msg"] = process["msg"]
    return out, called














_DUP_WINDOW = timedelta(minutes=10)


def _unit_records(db: Session, unit_id) -> List[WarehouseInboundRecord]:
    """这个质检单元(面单)已经有的入库记录,按提交先后。"""
    try:
        uid = int(unit_id or 0)
    except (TypeError, ValueError):
        return []
    if uid <= 0:
        return []
    return (
        db.query(WarehouseInboundRecord)
        .filter(WarehouseInboundRecord.unit_id == uid)
        .order_by(WarehouseInboundRecord.id.asc())
        .all()
    )


def _inbound_cap(db: Session, unit_id, snap: Dict[str, Any]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    out: Dict[str, Any] = {"cap": None, "basis": None}
    try:
        uid = int(unit_id or 0)
    except (TypeError, ValueError):
        return out
    if uid <= 0:
        return out

    ded = _exception_deduction(db, uid)
    if ded.get("unconfirmed"):
        return out
    children = list(snap.get("children") or [])
    actual = _expected_sets(db, uid, children, ded)
    if actual is not None:
        return {"cap": max(int(actual), 0), "basis": "actual"}
    if str(snap.get("kind") or "single") == _KIND_COMBO:
        return out

    try:
        with db.begin_nested():          
            from purchase_warehouse.qc.models import WarehouseQcItem
            from purchase_warehouse.qc.service import sets_expected

            rows = (
                db.query(WarehouseQcItem)
                .filter(WarehouseQcItem.unit_id == uid)
                .all()
            )
            expected = sets_expected(rows, children, kind=snap.get("kind"),
                                     plan_sn=snap.get("plan_sn"))
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 算采购应到跳过(防重闸第一道不生效): {exc}")
        return out
    if expected is None or int(expected) <= 0:
        return out
    gone = sum(int(v or 0) for v in (ded.get("gone") or {}).values())
    return {"cap": max(int(expected) - gone, 0), "basis": "expected"}


def _duplicate_guard(db: Session, unit_id, shelf_code, good, bad,
                     snap: Dict[str, Any]) -> None:
    """防重复扫的两道闸。命中抛 `InboundDuplicateSuspect`(router 回 409);
    `force=True` 的提交不走这里(调用方已经让人确认过、也拿到原因了)。

      ① **短时重复**:十分钟内同单元、同货架、同良品数、同不良数已经记过一笔。
         信号最强,先判;也兜住上限算不出的单元、以及第一笔只入了一部分又重扫同样数量的情况。
      ② **累计超上限**:已入合计 + 本次 > 上限(见 `_inbound_cap`)。
         10 + 5 对着 15 照常过;15 + 15 拦下来问。只填不良、良品为 0 的那种不判。

    没有任何已有记录时直接放行 —— 第一笔永远不是重复扫,也省得去算上限。

    payload(前端照着画):
      {code: "duplicate_suspect", reason: "repeat" | "over_cap", msg,
       this, already, cap, cap_basis: "actual" | "expected" | None,
       records: [{id, good_num, bad_num, shelf_code, shelf_name, operator_name, created_at}]}
    """
    rows = _unit_records(db, unit_id)
    if not rows:
        return
    good = int(good or 0)
    bad = int(bad or 0)
    names = shelf_names_by_code(db, [r.shelf_code for r in rows])

    def _brief(r: WarehouseInboundRecord) -> Dict[str, Any]:
        return {
            "id": r.id,
            "good_num": int(r.good_num or 0),
            "bad_num": int(r.bad_num or 0),
            "shelf_code": r.shelf_code,
            "shelf_name": names.get(r.shelf_code),
            "operator_name": r.operator_name,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }

    already = sum(int(r.good_num or 0) for r in rows)
    now = datetime.now()
    since = now - _DUP_WINDOW
    repeat = next(
        (r for r in rows
         if r.shelf_code == shelf_code
         and int(r.good_num or 0) == good
         and int(r.bad_num or 0) == bad
         and r.created_at is not None and r.created_at >= since),
        None,
    )
    cap = _inbound_cap(db, unit_id, snap)
    base = {
        "code": "duplicate_suspect",
        "this": good,
        "already": already,
        "cap": cap["cap"],
        "cap_basis": cap["basis"],
        "records": [_brief(r) for r in rows],
    }
    if repeat is not None:
        mins = max(int((now - repeat.created_at).total_seconds() // 60), 0)
        where = names.get(repeat.shelf_code) or repeat.shelf_code or ""
        who = f" · {repeat.operator_name}" if repeat.operator_name else ""
        raise InboundDuplicateSuspect(dict(
            base, reason="repeat",
            msg=(f"这张面单 {mins} 分钟前刚记过一笔一样的:{int(repeat.good_num or 0)} 件"
                 f" · 货架 {where}{who}。是重复扫吗?"),
        ))
    if cap["cap"] is not None and good > 0 and already + good > int(cap["cap"]):
        basis = "质检实收" if cap["basis"] == "actual" else "采购应到"
        raise InboundDuplicateSuspect(dict(
            base, reason="over_cap",
            msg=(f"这张面单已经入过 {already} 件,再入 {good} 件就超出{basis} {cap['cap']} 件。"
                 "是重复扫吗?"),
        ))


def submit_inbound(
    db: Session,
    unit_id,
    shelf_code,
    good_num,
    bad_num,
    user,
    *,
    client=None,
    push: bool = True,
    force: bool = False,
    force_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    try:
        uid = int(unit_id or 0)
        good = int(good_num or 0)
        bad = int(bad_num or 0)
    except (TypeError, ValueError):
        raise InboundError("数量必须是整数")
    if uid <= 0:
        
        raise InboundError("质检单元 id 不合法")
    if good < 0 or bad < 0:
        raise InboundError("数量不能为负数")
    if good + bad <= 0:
        raise InboundError("良品数与不良数不能都是 0")
    
    
    
    
    code = resolve_shelf_code(db, shelf_code)

    
    
    
    from purchase_warehouse.qc.resupply_work import lock_for_inbound
    lock_for_inbound(db, uid)
    snap = fetch_qc_unit_snapshot(db, uid, live_suppliers=push)
    if snap.get("resupply_review"):
        raise InboundError(snap["resupply_review"])
    if snap.get("procurement_review"):
        raise InboundError("原采购归属已更正或待核实，请先核对实际货品；原入库历史保留，本次未新增入库")
    po = _pick_order_sn(snap.get("order_sns"))
    operator_id, operator_name = _who(user)

    
    
    kind = str(snap.get("kind") or "single").strip() or "single"
    
    
    
    
    
    
    
    
    
    st = str(snap.get("status") or "").strip()
    if st and st != _QC_STATUS_DONE:
        raise InboundError(f"该单元当前是「{st}」,质检完成后才能入库")

    
    
    reason = (force_reason or "").strip()
    if force:
        if not reason:
            raise InboundError("确认再记一笔要选一个原因")
    else:
        _duplicate_guard(db, uid, code, good, bad, snap)

    from purchase_warehouse.qc.models import WarehouseQcUnit
    from purchase_warehouse.qc.resupply_work import assert_inbound_quantity, ResupplyConflict
    source_unit = db.get(WarehouseQcUnit, uid) if snap.get("unit_id") else None
    if source_unit is not None:
        try:
            assert_inbound_quantity(db, source_unit, good + bad)
        except ResupplyConflict as error:
            raise InboundError(str(error)) from error
    combo_plan = _combo_children_plan(snap, good) if kind == _KIND_COMBO else None

    
    
    
    
    
    
    
    token = secrets.token_urlsafe(8)
    rec = WarehouseInboundRecord(
        unit_id=uid,
        sku=snap.get("sku"),              
        order_sn=po["order_sn"],          
        wid=snap.get("wid"),              
        good_num=good,
        bad_num=bad,
        shelf_code=code,                  
        idempotent_code=f"{_CODE_PREFIX}-NEW-{token}",
        kind=kind,                        
        ptp_sn=snap.get("ptp_sn"),        
        
        
        
        board_no=snap.get("board_no"),
        
        
        supplier_id=(snap.get("supplier_by_order") or {}).get(po["order_sn"]),
        operator_id=operator_id,
        operator_name=operator_name,
        
        force_reason=(reason if force else None),
        
        
        
        
        created_at=datetime.now(),
    )
    if po["multi_po"]:
        
        rec.lingxing_json = {"multi_po": po["multi_po"]}
    db.add(rec)
    db.flush()
    rec.idempotent_code = f"{_CODE_PREFIX}-{rec.id}-{token}"
    if combo_plan is not None:
        
        
        for child in combo_plan["children"]:
            child["idempotent_code"] = _child_idempotent_code(rec.id, child["sku"])
        
        rec.combo_json = {
            "supplier_snapshot_v": 1,
            "process_scope_v": 1,
            "children": combo_plan["children"],
            "recipe": combo_plan["recipe"],
            "process": {},
        }
    db.flush()

    
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "inbound", rec)
    
    try:
        with db.begin_nested():
            from purchase_warehouse.urgency.service import reconcile_inbound

            reconcile_inbound(db, rec)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("po_urgency.inbound.reconcile_failed record=%s", rec.id)

    
    db.commit()

    
    _notify_qc_unit_inbound(db, uid)

    
    
    
    
    
    
    if push:
        push_record_to_lingxing(db, rec, client=client)
        db.commit()
    return _record_row(rec)


def _notify_qc_unit_inbound(db: Session, unit_id) -> None:
    """See the collaboration README for environment and data scope."""
    if not unit_id:
        return
    try:
        with db.begin_nested():
            from purchase_warehouse.qc import service as qc_service

            fn = getattr(qc_service, "on_unit_inbound", None)
            if fn is None:
                return                    
            fn(db, unit_id)
        db.commit()
    except Exception as exc:              # noqa: BLE001
        db.rollback()
        print(f"[pw-inbound] 通知质检腾空周转板失败(不影响入库): {exc}")


def retry_inbound_push(
    db: Session,
    record_id,
    *,
    client=None,
) -> Dict[str, Any]:
    """重推一条没报成的入库记录。**复用原 `idempotent_code`,绝不生成新的。**

    换一个码 = 领星判不出重,直接建出第二张入库单 = 重复入库。已经拿到
    `lingxing_order_sn` 的记录在 push 里就被挡住,一个请求都不会发出去。

    组合品同理,而且更细:**只补没成的那几步** —— 已经报成的子件跳过不重发,
    子件全成但加工单没建的只建加工单(见 `_push_combo`)。

    补推 job(计划 I9)也走这个函数,别再写一份重试逻辑。
    """
    rec = (db.query(WarehouseInboundRecord)
           .filter(WarehouseInboundRecord.id == int(record_id or 0))
           .populate_existing().with_for_update().one_or_none())
    if rec is None:
        raise InboundError("入库记录不存在")
    previous = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
    if previous.get("retry_blocked") == "resupply_source_review":
        from purchase_warehouse.qc.resupply_work import execution_hold
        if not execution_hold(db, rec.unit_id):
            
            previous = {key: value for key, value in previous.items() if key != "retry_blocked"}
            rec.lingxing_json = previous
            db.flush()
    if previous.get("retry_blocked") or previous.get("offline_completed"):
        return _record_row(rec)
    combo = rec.combo_json if isinstance(rec.combo_json, dict) else {}
    missing_children = [c for c in combo.get("children") or []
                        if c.get("ok") is not True and c.get("supplier_id") is None]

    
    
    if not (rec.sku or "").strip() or rec.wid is None or rec.supplier_id is None or missing_children:
        snap = fetch_qc_unit_snapshot(db, rec.unit_id, live_suppliers=True)
        
        
        
        if rec.wid is None:
            rec.wid = snap.get("wid")
        if not (rec.sku or "").strip() and snap.get("sku"):
            rec.sku = snap.get("sku")
            po = _pick_order_sn(snap.get("order_sns"))
            rec.order_sn = rec.order_sn or po["order_sn"]
            if po["multi_po"]:
                
                prev = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
                rec.lingxing_json = dict(prev, multi_po=po["multi_po"])
            
            
            
            if str(snap.get("kind") or "") == _KIND_COMBO:
                rec.kind = _KIND_COMBO
                rec.ptp_sn = rec.ptp_sn or snap.get("ptp_sn")
                try:
                    plan = _combo_children_plan(snap, int(rec.good_num or 0))
                except InboundError as exc:
                    
                    
                    rec.combo_json = {"children": [], "recipe": [], "process": {}, "error": str(exc)}
                else:
                    for child in plan["children"]:
                        child["idempotent_code"] = _child_idempotent_code(rec.id, child["sku"])
                    rec.combo_json = {
                        "supplier_snapshot_v": 1,
                        "children": plan["children"],
                        "recipe": plan["recipe"],
                        "process": {},
                    }

        
        
        if rec.supplier_id is None and (rec.order_sn or "").strip():
            rec.supplier_id = (snap.get("supplier_by_order") or {}).get(rec.order_sn)

        if missing_children:
            
            
            suppliers = snap.get("supplier_by_order") or {}
            children = [dict(c) for c in combo.get("children") or []]
            for child in children:
                if child.get("ok") is not True and child.get("supplier_id") is None:
                    child["supplier_id"] = suppliers.get(child.get("order_sn"))
                    if child["supplier_id"] is None and snap.get("supplier_lookup_failed"):
                        child["supplier_lookup_failed"] = True
                    else:
                        child.pop("supplier_lookup_failed", None)
            rec.combo_json = dict(combo, children=children)
            if combo.get("supplier_snapshot_v") != 1:
                rec.lingxing_json = dict(previous, ok=False, skipped=True,
                    retry_blocked="needs_reconciliation",
                    msg="旧组合品子件曾缺供应商，已停止补推；请先核对领星原入库单，避免重复入库")
                rec.lingxing_ok = False
                db.commit()
                return _record_row(rec)

    push_record_to_lingxing(db, rec, client=client)
    db.commit()
    return _record_row(rec)

















_GONE_DISPOSITIONS = ("退回供应商", "报废")
_PENDING_DISPOSITION = "留仓待定"


def _exception_deduction(db: Session, unit_id) -> Dict[str, Any]:
    """这个单元被异常台**扣掉**多少件,按点数行的 SKU 归集。

    链路:`unit.id` → `warehouse_qc_items.id` → `warehouse_exceptions.source_ref`
    → `warehouse_exception_resolutions`(交接单 §5.3)。

    ⚠️ 用 `resolutions.quantity`(**处理了多少**)不是 `exceptions.quantity_exception`
       (**报了多少**)—— 一张异常单可以拆成多条处理明细(部分退货 + 部分让步接收)。

    返回 `{"gone": {sku: 件数}, "pending": 件数}`。跨模块只读,同样包 SAVEPOINT。
    """
    out: Dict[str, Any] = {"gone": {}, "pending": 0}
    try:
        with db.begin_nested():
            from purchase_warehouse.exception_center.resolution_scope import deduction
            scoped = deduction(db, int(unit_id or 0))
            if scoped is not None:
                return scoped
            from purchase_warehouse.exception_center.models import (
                WarehouseException,
                WarehouseExceptionResolution,
            )
            from purchase_warehouse.qc.models import WarehouseQcItem

            rows = (
                db.query(WarehouseQcItem.sku, WarehouseExceptionResolution)
                .join(
                    WarehouseException,
                    (WarehouseException.source_type == "qc")
                    & (WarehouseException.source_ref == WarehouseQcItem.id),
                )
                .join(
                    WarehouseExceptionResolution,
                    WarehouseExceptionResolution.exception_id == WarehouseException.id,
                )
                .filter(WarehouseQcItem.unit_id == int(unit_id or 0))
                .all()
            )
            for sku, res in rows:
                qty = int(res.quantity or 0)
                if res.goods_disposition in _GONE_DISPOSITIONS:
                    key = (sku or "").strip()
                    out["gone"][key] = out["gone"].get(key, 0) + qty
                elif res.goods_disposition == _PENDING_DISPOSITION:
                    out["pending"] += qty
            return out
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 查异常处理明细跳过(核对页降级): {exc}")
        return out


def _expected_sets(db: Session, unit_id, children, deduction) -> Optional[int]:
    """**应收套数** = min(可用件数 ÷ 配比),木桶效应(交接单 §5.5)。

        可用件数_i = 实收件数_i − (退回供应商 + 报废) 的件数

    ⚠️ `unit_detail.sets_available` **没有减异常**(质检侧本轮不改代码,用户指示),
       所以这个减法必须入库自己做 —— 那个值只能当「未扣异常的上限」看。

    任一子件没点数 → None(算不出来,不猜)。
    """
    if deduction.get("unconfirmed"):
        return None
    try:
        with db.begin_nested():
            from purchase_warehouse.qc.models import WarehouseQcItem

            rows = (
                db.query(WarehouseQcItem)
                .filter(WarehouseQcItem.unit_id == int(unit_id or 0))
                .all()
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 查点数行跳过(核对页降级): {exc}")
        return None

    got: Dict[str, int] = {}
    for r in rows:
        if r.quantity_actual is None:
            continue
        sku = (r.sku or "").strip()
        if sku:
            got[sku] = got.get(sku, 0) + int(r.quantity_actual or 0)
    if not got:
        return None

    gone = deduction.get("gone") or {}
    avail = {k: max(v - int(gone.get(k, 0)), 0) for k, v in got.items()}

    kids = [c for c in (children or []) if c]
    if not kids:                      
        return sum(avail.values())

    sets = []
    for c in kids:
        sku = str(c.get("sku") or "").strip()
        try:
            rate = int(c.get("rate") or 1)
        except (TypeError, ValueError):
            rate = 1
        rate = rate if rate > 0 else 1
        if sku not in avail:
            return None               
        sets.append(avail[sku] // rate)
    return min(sets) if sets else None


def _plan_sets_by_ptp(ptp_sns) -> Dict[str, Dict[str, Any]]:
    """跨库拿**应做套数** —— `process_plan.group_quantity_process_plan`(交接单 §5.2)。

    ⚠️ `process_plan` 在**业务库**(mwkj),不在门户主库;拿不到只降级成 None,
       不能拖垮整页(与本模块其它跨模块读同一口径)。
    ⚠️ 那张表是仓库外的程序**每晚 22:00 TRUNCATE 全量重灌**的,当天下的加工计划
       当晚才可见(T+1);表停更时看起来仍「有数据」,所以把 `sync_time` 一起带出来显示。
    ⚠️ 用 `group_quantity_process_plan`,**不要**用 processing / processed /
       process_available —— 那三个反映的是领星那边人工点加工单之后的状态,不是仓库进度。
    """
    sns = sorted({str(x).strip() for x in (ptp_sns or []) if x and str(x).strip()})
    if not sns:
        return {}
    try:
        from sqlalchemy import bindparam, text

        from erp_purchase_orders.db import get_engine

        sql = text(
            "SELECT ptp_sn, group_quantity_process_plan AS sets, sync_time"
            " FROM process_plan WHERE ptp_sn IN :sns"
        ).bindparams(bindparam("sns", expanding=True))
        with get_engine().connect() as conn:
            rows = conn.execute(sql, {"sns": sns}).mappings().all()
        return {
            str(r["ptp_sn"]): {
                "sets": int(r["sets"]) if r["sets"] is not None else None,
                "sync_time": r["sync_time"].isoformat() if r["sync_time"] else None,
            }
            for r in rows
        }
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 跨库查应做套数跳过(核对页降级): {exc}")
        return {}


def reconcile_inbound(
    db: Session,
    *,
    date_from=None,
    date_to=None,
    only_diff: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """入库数量核对 —— **一行一个质检单元**,四个数放一起对。

    差额 = 应收套数 − 实入套数。不为 0 的原因按可能性排(交接单 §5.5):
      ① 还没入完(分货架多次提交,正常)  ② 有「留仓待定」的异常没结论
      ③ 补货还没到(那几件已扣,补齐了会再出几套)  ④ 入库手填数字错了

    ⚠️ 「应做套数」与「应收套数」的差是**另一件事** —— 采购没到齐或质检没做完,
       不该由入库来追。两个数都显示出来即可,追是质检的事。
    """
    from sqlalchemy import func

    q = db.query(
        WarehouseInboundRecord.unit_id.label("unit_id"),
        func.sum(WarehouseInboundRecord.good_num).label("good"),
        func.sum(WarehouseInboundRecord.bad_num).label("bad"),
        func.max(WarehouseInboundRecord.created_at).label("last_at"),
        func.count(WarehouseInboundRecord.id).label("times"),
    ).filter(WarehouseInboundRecord.unit_id.isnot(None))
    if date_from is not None:
        q = q.filter(WarehouseInboundRecord.created_at >= date_from)
    if date_to is not None:
        q = q.filter(WarehouseInboundRecord.created_at < date_to)
    q = (
        q.group_by(WarehouseInboundRecord.unit_id)
        .order_by(func.max(WarehouseInboundRecord.created_at).desc())
        .offset(max(int(offset or 0), 0))
        .limit(max(min(int(limit or 50), 200), 1))
    )
    agg = q.all()
    if not agg:
        return []

    snaps = {a.unit_id: fetch_qc_unit_snapshot(db, a.unit_id) for a in agg}
    plans = _plan_sets_by_ptp([s.get("ptp_sn") for s in snaps.values()])

    out = []
    for a in agg:
        snap = snaps.get(a.unit_id) or {}
        ded = _exception_deduction(db, a.unit_id)
        expected = _expected_sets(db, a.unit_id, snap.get("children"), ded)
        got = int(a.good or 0)
        plan = plans.get(str(snap.get("ptp_sn") or "")) or {}
        out.append({
            "unit_id": a.unit_id,
            "sku": snap.get("sku"),
            "kind": snap.get("kind"),
            "ptp_sn": snap.get("ptp_sn"),
            "board_no": snap.get("board_no"),
            
            "plan_sets": plan.get("sets"),
            "plan_sync_time": plan.get("sync_time"),
            
            "expected_sets": expected,
            
            "gone_qty": sum((ded.get("gone") or {}).values()),
            "pending_qty": ded.get("pending") or 0,
            
            "inbound_sets": got,
            "bad_num": int(a.bad or 0),
            "times": int(a.times or 0),
            "last_at": a.last_at.isoformat() if a.last_at else None,
            "diff": (expected - got) if expected is not None else None,
        })

    if only_diff:
        
        out = [r for r in out if r["diff"] is None or r["diff"] != 0]
    return out


def list_records(
    db: Session,
    sku: Optional[str] = None,
    unit_id: Optional[int] = None,
    keyword: Optional[str] = None,
    operator: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    lingxing_failed: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """入库记录列表,最新的在前。**没有绑定进度这回事了** —— 一步完成之后
    「入库数量」就是「放上那个架子的数量」,`shelf_code` 直接在行上。

    `sku` 是**精确**匹配(现场扫出来的整串);后台页人手输的半截 SKU / 采购单号走
    `keyword`(两列模糊或),别把 `sku` 改成模糊 —— 它已经是既有调用方的口径。
    """
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))

    q = db.query(WarehouseInboundRecord)
    if date_from is not None:
        q = q.filter(WarehouseInboundRecord.created_at >= date_from)
    if date_to is not None:
        
        q = q.filter(WarehouseInboundRecord.created_at < date_to)
    if sku:
        q = q.filter(WarehouseInboundRecord.sku == sku)
    if unit_id:
        
        q = q.filter(WarehouseInboundRecord.unit_id == int(unit_id))
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        q = q.filter(
            or_(
                WarehouseInboundRecord.sku.ilike(kw),
                WarehouseInboundRecord.order_sn.ilike(kw),
            )
        )
    if operator and operator.strip():
        
        q = q.filter(WarehouseInboundRecord.operator_name.ilike(f"%{operator.strip()}%"))
    if lingxing_failed:
        
        
        
        
        
        
        
        
        
        
        
        q = q.filter(
            WarehouseInboundRecord.good_num > 0,
            
            WarehouseInboundRecord.lingxing_json["offline_completed"]["at"].as_string().is_(None),
            or_(
                and_(
                    or_(
                        WarehouseInboundRecord.kind.is_(None),
                        WarehouseInboundRecord.kind != _KIND_COMBO,
                    ),
                    or_(
                        WarehouseInboundRecord.lingxing_order_sn.is_(None),
                        WarehouseInboundRecord.lingxing_order_sn == "",
                    ),
                ),
                and_(
                    WarehouseInboundRecord.kind == _KIND_COMBO,
                    or_(
                        WarehouseInboundRecord.lingxing_ok.is_(None),
                        WarehouseInboundRecord.lingxing_ok.is_(False),
                    ),
                ),
            ),
        )

    rows = q.order_by(WarehouseInboundRecord.id.desc()).offset(offset).limit(limit).all()
    
    names = shelf_names_by_code(db, [r.shelf_code for r in rows])
    products = product_names_by_unit(db, [r.unit_id for r in rows])
    return [
        _record_row(r, names.get(r.shelf_code), products.get(r.unit_id))
        for r in rows
    ]









def _process_order_row(row: WarehouseProcessOrder) -> Dict[str, Any]:
    return {
        "id": row.id,
        "inbound_record_id": row.inbound_record_id,
        "ptp_no": row.ptp_no,
        "lingxing_process_sn": row.lingxing_process_sn,
        "combo_sku": row.combo_sku,
        "quantity_num": int(row.quantity_num or 0),
        "status": row.status,
        "lingxing": row.lingxing_json if isinstance(row.lingxing_json, dict) else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_process_orders(
    db: Session,
    status: Optional[str] = None,
    ptp_no: Optional[str] = None,
    offset: int = 0,
    limit: int = 50,
    stale_first: bool = False,
) -> List[Dict[str, Any]]:
    """加工单列表,最新的在前。

    主要待办状态为「待创建」，每笔实际入库分别列出；「已创建」兼容历史。
    当前未接入领星结果核验，办理后由人工逐笔确认。

    `stale_first=True` 改成**最久没动的排最前**(按 `updated_at` 升序),给后台页的
    盯办视图用 —— 排序**必须在 SQL 里**做:分页之后在前端排只能排到当前这一页,
    卡最久的那张恰恰会被翻到后面看不见,而它正是要盯的。
    """
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))

    q = db.query(WarehouseProcessOrder)
    if status:
        q = q.filter(WarehouseProcessOrder.status == status)
    if ptp_no:
        q = q.filter(WarehouseProcessOrder.ptp_no == ptp_no)
    order = (
        WarehouseProcessOrder.updated_at.asc()
        if stale_first
        else WarehouseProcessOrder.id.desc()
    )
    rows = q.order_by(order).offset(offset).limit(limit).all()
    return [_process_order_row(r) for r in rows]
























_ST_PENDING, _ST_CREATED, _ST_DONE = PROCESS_ORDER_STATUSES




PROCESS_ORDER_STALE_HOURS = 24


def _process_todo_msg(ptp: str, qty: int) -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"待人工生成加工单:到领星打开加工计划 {ptp},点「生成加工单」,加工量填 {qty} 套"
    )


def _feishu_to_operator(db: Session, rec, text: str) -> bool:
    """See the collaboration README for environment and data scope."""
    if not rec.operator_id:
        return False
    try:
        from auth.models import User
        from feishu.service import send_text
        from feishu.user_map import get_feishu_uid

        
        
        username = (
            db.query(User.username).filter(User.id == int(rec.operator_id)).scalar()
        )
        fid = get_feishu_uid(username or "")
        if not fid:
            
            print(f"[pw-inbound] {rec.operator_name} 没有飞书 user_id,消息发不出去")
            return False
        res = send_text(fid, text, receive_id_type="user_id")
        if not res.get("ok"):
            print(f"[pw-inbound] 飞书发送失败 uid={fid}: {res.get('error')}")
        return bool(res.get("ok"))
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-inbound] 飞书发送异常(不影响入库): {exc}")
        return False


def _offline_completion_before_notice(db: Session, rec) -> bool:
    state = (db.query(WarehouseInboundRecord.lingxing_json)
             .filter(WarehouseInboundRecord.id == rec.id).with_for_update().one_or_none())
    return bool(state and isinstance(state[0], dict) and state[0].get("offline_completed"))


def _notify_process_todo(db: Session, rec, todo_msg: str) -> bool:
    """See the collaboration README for environment and data scope."""
    if _offline_completion_before_notice(db, rec):
        return False
    return _feishu_to_operator(db, rec, (
        "【入库上架】这一单还差最后一步\n\n"
        f"组合品 {rec.sku} 已入库 {rec.good_num} 套,子件入库单已经报进领星。\n"
        f"{todo_msg}。\n"
        "做完之后回门户「云仓入库 → 加工单」点「标记完成」。"
    ))


def _notify_push_failed(db: Session, rec, err_msg: str) -> bool:
    """See the collaboration README for environment and data scope."""
    if _offline_completion_before_notice(db, rec):
        return False
    from config import config

    cfg = (config.get("purchase_warehouse") or {}).get("inbound_retry") or {}
    try:
        mins, tries = int(cfg.get("interval_minutes") or 20), int(cfg.get("max_attempts") or 5)
    except (TypeError, ValueError):
        mins, tries = 20, 5
    state = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
    if state.get("retry_blocked"):
        retry_line = "⚠️ 这笔已暂停自动重试，请管理员先核对采购资料和领星原入库单，避免重复入库。\n"
    elif cfg.get("enabled", True):
        retry_line = (
            f"系统每 {mins} 分钟自动重试一次,最多 {tries} 次;"
            f"到点还不行就不再自动重试了。\n"
        )
    else:
        retry_line = "⚠️ 自动重试当前是关的,这一笔**只能手动重推**。\n"

    
    
    
    shelf = ""
    if rec.shelf_code:
        shelf = shelf_names_by_code(db, [rec.shelf_code]).get(
            rec.shelf_code, rec.shelf_code
        )
    where = f" · 货架 {shelf}" if shelf else ""
    return _feishu_to_operator(db, rec, (
        "【入库上架】这一笔没能同步到领星\n\n"
        f"{rec.sku or '(无 SKU)'} · 入库 {rec.good_num}{where}\n"
        f"原因:{err_msg or '未知'}\n\n"
        "货已经记在系统里了,不用重扫(重扫会多入一笔)。\n"
        f"{retry_line}"
        "要自己处理就到门户「云仓入库 → 入库记录」手动重推,或者找管理员。"
    ))


def create_process_order(
    db: Session,
    ptp_no,
    combo_sku,
    quantity_num,
    *,
    inbound_record_id,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    ptp = str(ptp_no or "").strip()
    if not ptp:
        raise InboundError("PTP 单号不能为空")
    combo = str(combo_sku or "").strip()
    if not combo:
        raise InboundError("组合品 SKU 不能为空")
    try:
        qty = int(quantity_num or 0)
    except (TypeError, ValueError):
        raise InboundError("加工数量必须是整数")
    if qty <= 0:
        raise InboundError("加工数量必须大于 0")

    
    record = (db.query(WarehouseInboundRecord)
              .filter(WarehouseInboundRecord.id == inbound_record_id)
              .with_for_update().one_or_none())
    if record is None:
        raise InboundError("入库记录不存在，不能登记加工待办")
    if (record.kind != _KIND_COMBO or record.ptp_sn != ptp or record.sku != combo
            or int(record.good_num or 0) != qty):
        raise InboundError("加工待办与本次入库的计划、SKU或数量不一致，请核对原记录")
    row = (
        db.query(WarehouseProcessOrder)
        .filter(WarehouseProcessOrder.inbound_record_id == record.id)
        .first()
    )
    if row is not None:
        return dict(_process_order_row(row), skipped=True)

    
    scope = record.combo_json if isinstance(record.combo_json, dict) else {}
    if scope.get("process_scope_v") != 1:
        legacy = (db.query(WarehouseProcessOrder.id)
                  .filter(WarehouseProcessOrder.ptp_no == ptp,
                          WarehouseProcessOrder.inbound_record_id.is_(None)).first())
        if legacy is not None:
            raise ProcessTodoReviewRequired(
                f"本笔入库与历史加工待办 #{legacy.id} 的关联未核实，已停止自动登记；"
                "请核对原待办，已在领星办完可从原入库记录登记人工处理"
            )

    
    row = WarehouseProcessOrder(
        inbound_record_id=record.id,
        ptp_no=ptp, combo_sku=combo, quantity_num=qty, status=_ST_PENDING,
        lingxing_json={"ok": True, "manual": True,
                       "msg": f"入库记录 #{record.id}；{_process_todo_msg(ptp, qty)}"},
    )
    db.add(row)
    db.flush()
    db.commit()
    return _process_order_row(row)


def mark_process_order_done(db: Session, process_order_id, user) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    row = (db.query(WarehouseProcessOrder)
           .filter(WarehouseProcessOrder.id == int(process_order_id or 0))
           .with_for_update().populate_existing().one_or_none())
    if row is None:
        raise InboundError("加工单不存在")
    if row.status == _ST_DONE:
        return _process_order_row(row)

    _, operator_name = _who(user)
    prev = row.lingxing_json if isinstance(row.lingxing_json, dict) else {}
    row.status = _ST_DONE
    
    row.lingxing_json = dict(
        prev,
        done_by=operator_name,
        done_at=datetime.now().isoformat(timespec="seconds"),
    )
    if row.inbound_record_id:
        from purchase_warehouse.urgency.progress_service import safe_capture
        safe_capture(db, "process_done", row)
    db.commit()
    return _process_order_row(row)


def list_stale_process_orders(
    db: Session,
    hours: float = PROCESS_ORDER_STALE_HOURS,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    limit = max(1, min(int(limit or 50), 200))
    cutoff = datetime.now() - timedelta(hours=float(hours))
    rows = (
        db.query(WarehouseProcessOrder)
        .filter(
            WarehouseProcessOrder.status.in_((_ST_PENDING, _ST_CREATED)),
            WarehouseProcessOrder.updated_at <= cutoff,
        )
        .order_by(WarehouseProcessOrder.updated_at.asc())
        .limit(limit)
        .all()
    )
    return [_process_order_row(r) for r in rows]
