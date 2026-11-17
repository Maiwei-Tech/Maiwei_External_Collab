"""FBA 补货入库 → 服务商发票的接线。

用户原话:「在 FBA 补货入库页面新增一个选项是否做发票默认选中,然后 FBA 补货入库运营完毕,
即发送至飞书评论后开始做发票,做完一样评论到对应的审批中。」

★ 只有一个入口 `enqueue_after_label_comment`,由箱标评论端点在评论**确认在审批上**之后调
  (刚发出去的、或早就发过的都算 —— 运营重点一次「发送」就是重试发票的入口)。
★ 这里**任何失败都只记日志**:箱标那条评论已经发出去了,发票排不上不能把它翻成失败,
  更不能让端点 500。缺什么(服务商 / 部门 / 计划表原件)运营都能在独立页补做。
  已有补资料请求时复用原恢复入口,恢复失败仍返回原发票,不改用 NAS 重排。
★ 触发一次:同一票已经排过 / 在跑 / 做完了都不再排;只有上一次失败了才重排。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Literal, Mapping, Optional, TypedDict

from sqlalchemy.engine import Engine

from fba_inbound.access import AccessScope

from . import params, runs
from .service import run_invoice
from .vendors import guess_vendor

log = logging.getLogger(__name__)

_NO_RETRIGGER = (runs.QUEUED, runs.RUNNING, runs.DONE, runs.WAITING_DATA)


class InvoiceLinkageFeedback(TypedDict, total=False):
    retryReason: Literal["PREVIOUS_SHIPMENT_INVOICE_BUSY"]
    previousFbaCode: Optional[str]


def _previous_invoice_busy(feedback, invoice):
    if feedback is not None:
        feedback.update(retryReason="PREVIOUS_SHIPMENT_INVOICE_BUSY", previousFbaCode=invoice.get("fba_code"))


def enqueue_after_label_comment(
    engine: Engine, run: Mapping[str, Any], approval: Any, background: Any,
    *, created_by_admin: Optional[str] = None, feedback: Optional[InvoiceLinkageFeedback] = None,
) -> Optional[Dict[str, Any]]:
    """箱标评论已在审批上 → 按建单时的勾选排一份发票。返回排进去的那一行,或 None(没排 / 排不了)。"""
    try:
        if not run.get("invoice_wanted"):
            return None
        run_id = int(run["id"])
        owner = str(run.get("owner_feishu_uid") or "")
        if not owner or not getattr(approval, "instance_code", None):
            log.warning("FBA 联动:run %s 没有归属人或审批没有实例号,不排发票", run_id)
            return None

        codes = run.get("shipment_confirmation_ids") or []
        existing = runs.latest_for_runs(engine, [run_id], AccessScope(uid=owner), include_previous_shipment=True).get(run_id)
        if existing:
            replaced = bool(codes and existing.get("fba_code") not in codes)
            try:
                from .material_requests import pending, resume
                request = pending(engine, int(existing["id"]))
                if request:
                    if replaced:
                        changed = resume(engine, request["id"], actor_uid=owner, portal_run_id=run_id)
                    else:
                        changed = resume(engine, request["id"], actor_uid=owner)
                    current = runs.latest_for_runs(engine, [run_id], AccessScope(uid=owner)).get(run_id)
                    if replaced and not current and not changed and request["status"] in {"QUEUED", "DISPATCHED"}:
                        _previous_invoice_busy(feedback, existing)
                    return current or (None if replaced else existing)
            except Exception as error:
                log.warning("FBA 联动:补资料恢复未排入 invoice=%s error_type=%s",
                            existing["id"], type(error).__name__)
                return None if replaced else existing
            if not replaced and existing.get("status") in _NO_RETRIGGER:
                return existing

        vendor = str(run.get("invoice_vendor") or "") or guess_vendor(str(run.get("plan_file") or ""))
        department = params.department_of_approval(approval)
        country = params.normalize_country(getattr(approval, "delivery_country", None)) or (
            params.country_from_shop(run.get("shop_name")) or ""
        )
        plan_file = str(run.get("plan_file") or "")
        missing = [
            name for name, ok in (
                ("服务商", bool(vendor)), ("发货部门", bool(department)),
                ("目的国", bool(country)), ("发货计划表原件", bool(plan_file)),
            ) if not ok
        ]
        if missing:
            log.warning("FBA 联动:run %s 缺 %s,不排发票(运营可在独立页补做)", run_id, "、".join(missing))
            return None

        row = runs.enqueue(
            engine,
            owner_feishu_uid=owner,
            owner_username=run.get("owner_username"),
            serial_number=str(approval.serial_number),
            instance_code=str(approval.instance_code),
            vendor=vendor,
            shop_name=str(run.get("shop_name") or ""),
            fba_code=str(codes[0]) if codes else None,
            plan_fingerprint=str(run.get("plan_fingerprint") or ""),
            plan_file=plan_file,
            department=department,
            country=country,
            triggered_by="fba_comment",
            run_id=run_id,
            created_by_admin=created_by_admin,
        )
        
        if codes and row.get("fba_code") not in codes:
            if row.get("status") in {runs.QUEUED, runs.RUNNING}:
                _previous_invoice_busy(feedback, row)
            return None
        if row.get("status") == runs.QUEUED:
            background.add_task(run_invoice, engine, int(row["id"]), int(row["attempt_count"]))
        return row
    except Exception:  # noqa: BLE001 —— 见模块 docstring:发票排不上不能影响箱标评论
        log.warning("FBA 联动:排发票失败(箱标评论不受影响)", exc_info=True)
        return None
