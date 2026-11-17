"""把「一条 fba_invoice_run」从 QUEUED 跑到 DONE / FAILED。

router 只负责校验和排队,真正干活的在这里 —— 它跑在 BackgroundTasks 里,不能假设请求上下文还在。

★ 每一步都 `heartbeat`:超时回收按 `updated_at` 判,读 568MB 的海关表 + 抠图可能几分钟不写库,
  不刷心跳就会被自己的 reaper 当僵尸杀掉。
★ 所有写都带 `attempt` 围栏:被判僵尸后又活过来的任务写不进去,不会覆盖新一轮的结果。
★ 失败只落库,不抛出去 —— 后台任务抛异常没人接,运营那边只会看到记录永远停在「生成中」。
★ **贴评论是独立的一段**:`finish()` 之后发生的任何异常都只写 `error_message`、状态保持 DONE。
  以前贴评论时的库异常会落到最外层 `except Exception` → `runs.fail()` 把已经生成好的发票翻成 FAILED,
  运营点重试还会再贴一次重复评论。现在:发票在、文件在、状态 DONE,只是页面上多一条「没贴回审批」。
"""
from __future__ import annotations

import json
import hashlib
import logging
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy.engine import Engine

from fba_inbound.plan_parser import FbaTransportUnknown, TransportKind

from . import params, runs, storage
from .comment import post_invoice_comment
from .engine import InvoiceError, InvoiceRequest
from .online_runtime import generate_invoice
from .materials import MaterialsIncomplete
from .online_source import OnlineSourceError
from .destination import resolve_destination
from .vendors import REGISTRY

log = logging.getLogger(__name__)


def source_root():
    """R 盘上的模板与参数表目录。174 上是 `/mnt/nas-r/亚马逊发货文件/发票表模板`。"""
    import os
    from pathlib import Path

    configured = (os.environ.get("FBA_INVOICE_SOURCE_ROOT") or "").strip()
    if configured:
        return Path(configured)
    if os.name != "nt":
        return Path("/mnt/nas-r/亚马逊发货文件/发票表模板")
    return Path(r"R:\亚马逊发货文件\发票表模板")


def comment_disabled() -> bool:
    """开发机默认开着:本地测试不该往真实审批贴评论(`start-dev.ps1` 里设 1)。"""
    import os

    return (os.environ.get("FBA_INVOICE_COMMENT_DISABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def _fba_info(engine: Engine, fba_code: Optional[str]) -> Dict[str, Optional[str]]:
    """从 `amz_fba_info` 取收货仓代码与 refID —— 这张表是上游 FBA 建货件时写进去的。"""
    if not fba_code:
        return {"warehouse_code": None, "reference_id": None}
    from sqlalchemy import text

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT fulfillment_center, reference_id FROM amz_fba_info"
                " WHERE fba_code = :code ORDER BY id DESC LIMIT 1"
            ),
            {"code": fba_code},
        ).fetchone()
    return {"warehouse_code": row[0], "reference_id": row[1]} if row else {"warehouse_code": None, "reference_id": None}


COMMENT_FAILED_PREFIX = "发票已生成,但贴回飞书审批失败:"


def _fba_log(engine: Engine, invoice: Mapping[str, Any], message: str, kind: str = "info") -> None:
    """联动生成的发票,把进展也记到那票 FBA 货件的持久运行日志里(独立页做的没有 run_id,不记)。best-effort。"""
    run_id = invoice.get("run_id") if isinstance(invoice, Mapping) else None
    if not run_id:
        return
    try:
        from fba_inbound import events as fba_events  

        fba_events.record(engine, int(run_id), message, kind)
    except Exception as error:  # noqa: BLE001
        log.warning("发票进展没记进 FBA 运行日志 run_id=%s: %s", run_id, error)


def _post_comment_or_record_failure(engine: Engine, invoice_id: int, attempt: int, invoice, **kwargs) -> Optional[str]:
    """贴评论;失败就把原因写进 `error_message`(状态保持 DONE),**任何**异常都不往外抛。

    ★ 这里 `except Exception` 是有意的:飞书错、库错、网络错,对运营来说都是同一件事 ——
      「发票做好了但没贴上」。让它逃到 `run_invoice` 的外层去会被当成生成失败处理。
    """
    try:
        post_invoice_comment(engine, invoice, **kwargs)
        return None
    except Exception as error:  # noqa: BLE001
        log.warning("发票 %s 已生成,但贴到飞书审批失败:%s", invoice_id, error)
        try:
            runs.update(engine, invoice_id, attempt=attempt, error_message=f"{COMMENT_FAILED_PREFIX}{error}")
        except Exception:  # noqa: BLE001 —— 连这一笔都写不进去,只能靠日志了
            log.exception("发票 %s 记录「贴评论失败」时又失败", invoice_id)
        return str(error)


def fba_codes_for_approval(engine: Engine, serial_number: str, instance_code: Optional[str]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import text

    codes: List[str] = []

    def _add(value: object) -> None:
        code = str(value or "").strip()
        if code and code not in codes:
            codes.append(code)

    try:
        with engine.connect() as conn:
            if instance_code:
                for (code,) in conn.execute(
                    text("SELECT fba_code FROM amz_fba_info WHERE instance_code = :ic ORDER BY id DESC"),
                    {"ic": instance_code},
                ):
                    _add(code)
            if serial_number:
                for (raw,) in conn.execute(
                    text(
                        "SELECT shipment_confirmation_ids FROM fba_shipment_run"
                        " WHERE serial_number = :sn AND status = 'COMPLETED' ORDER BY id DESC"
                    ),
                    {"sn": serial_number},
                ):
                    ids = json.loads(raw) if isinstance(raw, (str, bytes)) else (raw or [])
                    for code in ids if isinstance(ids, list) else []:
                        _add(code)
    except Exception:  # noqa: BLE001 —— 只是个便利功能,查不到就让运营手填
        log.warning("按审批 %s 找 FBA 货件号失败", serial_number, exc_info=True)
    return codes


def _transport_from_run(engine: Engine, run_id: int) -> Optional[TransportKind]:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import text

    try:
        with engine.connect() as conn:
            raw = conn.execute(
                text("SELECT transport_kind FROM fba_shipment_run WHERE id = :id"), {"id": run_id}
            ).scalar()
        return TransportKind(raw) if raw else None
    except Exception:  # noqa: BLE001
        log.warning("取货件 %s 的运输方式失败(只是兜底,不影响发票本身)", run_id, exc_info=True)
        return None


def resume_comment(engine: Engine, invoice_id: int, attempt: int) -> None:
    """在线资料任务在文件完成后中断，只补原文件的审批评论，绝不重新生成。"""
    from sqlalchemy import text
    from .material_requests import complete, generated_source

    with engine.connect() as conn:
        row = conn.execute(text(f"SELECT * FROM {runs.TABLE} WHERE id=:id"),
                           {"id": invoice_id}).mappings().first()
    if not row or row["status"] != runs.DONE or row["attempt_count"] != attempt:
        return
    invoice = dict(row)
    evidence = generated_source(engine, invoice_id, attempt)
    if not evidence:
        return
    
    if not invoice.get("error_message") and invoice.get("serial_number") and not comment_disabled():
        try:
            path = storage.resolve_invoice(invoice["file_path"])
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != invoice["file_sha256"]:
                raise storage.InvoiceStorageError("已生成的发票文件指纹不符，停止回传审批")
            vendor = REGISTRY[invoice["vendor"]]
            _post_comment_or_record_failure(engine, invoice_id, attempt, invoice,
                                           vendor_display=vendor.display, filename=path.name, content=content,
                                           expected_attempt=attempt)
        except (OSError, storage.InvoiceStorageError) as error:
            runs.update(engine, invoice_id, attempt=attempt,
                        error_message=f"{COMMENT_FAILED_PREFIX}{error}")
    complete(engine, invoice, attempt, evidence)


def run_invoice(engine: Engine, invoice_id: int, attempt: int, *, require_online=False) -> None:
    """后台任务入口。任何失败都落库,不往外抛。"""
    from .material_requests import pending
    
    require_online = require_online or pending(engine, invoice_id) is not None
    if not runs.start(engine, invoice_id, attempt):
        log.info("发票任务 %s(第 %s 次)已经被别人接走或作废,跳过", invoice_id, attempt)
        return

    invoice: Mapping[str, Any] = {}
    try:
        with engine.connect() as conn:
            from sqlalchemy import text

            row = conn.execute(
                text(f"SELECT * FROM {runs.TABLE} WHERE id = :id"), {"id": invoice_id}
            ).mappings().first()
        if row is None:
            return
        invoice = dict(row)

        vendor = REGISTRY[invoice["vendor"]]
        runs.heartbeat(engine, invoice_id, "读取发货计划表", attempt=attempt)
        plan_path = storage.resolve_plan(invoice["plan_file"])
        plan_bytes = plan_path.read_bytes()

        runs.heartbeat(engine, invoice_id, "查收货仓地址", attempt=attempt)
        info = _fba_info(engine, invoice.get("fba_code"))
        destination = resolve_destination(engine, invoice["shop_name"], invoice.get("fba_code"),
                                          run_id=invoice.get("run_id"))
        info.update({k: v for k, v in destination.items() if v})
        transport = _transport_from_run(engine, int(invoice["run_id"])) if invoice.get("run_id") else None

        runs.heartbeat(engine, invoice_id, "读海关编码表并生成", attempt=attempt)
        stamp = invoice.get("created_at") or datetime.now()
        request = InvoiceRequest(
            plan_bytes=plan_bytes,
            plan_filename=plan_path.name,
            vendor_key=invoice["vendor"],
            fba_code=invoice.get("fba_code") or "",
            department=invoice["department"],
            country=invoice["country"],
            warehouse_code=info["warehouse_code"],
            reference_id=info["reference_id"],
            today=(stamp.date() if isinstance(stamp, datetime) else date.today()),
            transport_kind=transport,
            destination_address=destination.get("destination_address"),
        )
        generate_options = dict(
            source_root=source_root(),
            out_dir=storage.invoice_root() / "_tmp" / str(invoice_id) / f"attempt-{attempt}",
            image_cache=storage.image_cache_root(),
            stamp=stamp if isinstance(stamp, datetime) else None,
            
            on_progress=lambda step: runs.heartbeat(engine, invoice_id, step, attempt=attempt),
            **({"require_online": True} if require_online else {}),
        )
        try:
            result = generate_invoice(request, **generate_options)
        except FbaTransportUnknown:
            if not (invoice.get("serial_number") or "").strip():
                raise
            from fba_inbound.approval import fetch_approval
            from fba_inbound.invoice_vendor import resolve_approval_transport

            approval = fetch_approval(engine, invoice["serial_number"])
            if not approval.instance_code or approval.instance_code != invoice.get("instance_code"):
                raise InvoiceError("审批实例与发票记录不一致，无法确认运输方式")
            request = replace(request, transport_kind=resolve_approval_transport(approval))
            result = generate_invoice(request, **generate_options)

        runs.heartbeat(engine, invoice_id, "保存发票", attempt=attempt)
        content = result.path.read_bytes()
        rel_path, digest = storage.save_invoice(content, result.filename, invoice_id=invoice_id)
        evidence = getattr(result, "source", {})
        if evidence:
            from .material_requests import record_generated
            record_generated(engine, invoice_id, attempt, evidence)
        try:
            result.path.unlink()
        except OSError:
            pass

        if not runs.finish(
            engine, invoice_id, attempt,
            file_path=rel_path, file_sha256=digest, file_bytes=len(content),
            missing_images=result.stats.missing_images, missing_hs=result.stats.missing_hs,
        ):
            log.warning("发票 %s 写回结果时围栏拦下了(第 %s 次已作废)", invoice_id, attempt)
            return
        _fba_log(engine, invoice, f"服务商发票已生成({vendor.display}):{result.filename}", "done")
        
        
        
        if (invoice.get("serial_number") or "").strip() and not comment_disabled():
            comment_error = _post_comment_or_record_failure(
                engine, invoice_id, attempt,
                {**invoice, "file_sha256": digest, "missing_hs": result.stats.missing_hs,
                 "missing_images": result.stats.missing_images},
                vendor_display=vendor.display, filename=result.filename, content=content,
                **({"expected_attempt": attempt} if evidence else {}),
            )
            if comment_error:
                _fba_log(engine, invoice, f"发票已生成,但贴回审批失败:{comment_error}", "warn")
            else:
                _fba_log(engine, invoice, f"发票已贴回飞书审批 {invoice['serial_number']}", "done")

        if evidence:
            from .material_requests import complete
            try:
                complete(engine, {**invoice, "id": invoice_id}, attempt, evidence)
            except Exception as error:
                log.warning("资料通知状态更新失败 invoice=%s error_type=%s", invoice_id, type(error).__name__)

    except MaterialsIncomplete as error:
        from .material_requests import wait
        wait(engine, invoice_id, attempt, error)
        _fba_log(engine, invoice, f"服务商发票等待补齐产品资料:{error}", "warn")
    except (InvoiceError, params.ParamsError, storage.InvoiceStorageError, OnlineSourceError) as error:
        runs.fail(engine, invoice_id, attempt, str(error))
        _fba_log(engine, invoice, f"服务商发票生成失败:{error}", "error")
        if require_online:
            from .material_requests import source_failed
            from fba_automation.notifications import safe_message
            source_failed(engine, invoice_id, attempt, safe_message(str(error)))
    except Exception as error:  # noqa: BLE001 —— 后台任务,漏一个异常就永远停在「生成中」
        log.exception("发票 %s 生成失败", invoice_id)
        runs.fail(engine, invoice_id, attempt, f"生成发票时出错:{error}")
        _fba_log(engine, invoice, f"服务商发票生成失败:{error}", "error")
        if require_online:
            from .material_requests import source_failed
            source_failed(engine, invoice_id, attempt, "生成发票时出错，请在门户查看错误并联系管理员")
