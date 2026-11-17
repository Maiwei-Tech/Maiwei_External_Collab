from datetime import datetime, timedelta
from io import BytesIO
import logging
import time

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from warehouse_payroll import source
from warehouse_payroll.access import can_access
from warehouse_payroll.calculator import HOURLY_RATE, RULES, SHANGHAI, build_report
from warehouse_payroll.models import PayrollRun

logger = logging.getLogger(__name__)
ACTIVE_STATUSES = ("queued", "running")
STALE_AFTER = timedelta(minutes=30)


class RunStopped(RuntimeError):
    pass


def now():
    return datetime.now(SHANGHAI).replace(tzinfo=None)


def context():
    today = now().date()
    previous_monday = today - timedelta(days=today.weekday() + 7)
    return {"configured": source.configured(), "default_week_start": previous_monday.isoformat(),
            "hourly_rate": HOURLY_RATE, "rules": RULES}


def serialize(run, *, include_result=True):
    interrupted = run.status in ACTIVE_STATUSES and run.updated_at < now() - STALE_AFTER
    return {"id": run.id, "request_id": run.request_id, "week_start": run.week_start.isoformat(),
            "status": "failed" if interrupted else run.status, "creator_user_id": run.creator_user_id,
            "created_at": run.created_at.isoformat(),
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "updated_at": run.updated_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "progress": run.progress, "interrupted": interrupted,
            "error": "运行中断或长时间未更新，请重新生成" if interrupted else run.error,
            "result": run.result_json if include_result else None}


def get_report(db, run_id):
    run = db.get(PayrollRun, run_id)
    if run is None:
        raise HTTPException(404, "工资报表不存在")
    return serialize(run)


def list_reports(db, *, week_start=None, request_id=None):
    query = db.query(PayrollRun)
    if week_start is not None:
        query = query.filter(PayrollRun.week_start == week_start)
    if request_id is not None:
        query = query.filter(PayrollRun.request_id == str(request_id))
    total = query.count()
    return {"items": [serialize(run, include_result=False) for run in
                      query.order_by(PayrollRun.id.desc()).limit(30).all()], "total": total}


def create_report(db, payload, user):
    """Return (report, newly_created). A unique active-week slot protects races."""
    request_id = str(payload.request_id)
    existing = db.query(PayrollRun).filter_by(request_id=request_id).first()
    if existing:
        if existing.week_start != payload.week_start:
            raise HTTPException(409, "此请求编号已用于其他周次")
        return serialize(existing), False
    if payload.week_start + timedelta(days=6) >= now().date():
        raise HTTPException(422, "仅可核算已结束的完整周，避免未到期日期被记为无打卡")
    if not source.configured():
        raise HTTPException(503, {"code": "WAREHOUSE_PAYROLL_NOT_CONFIGURED",
                                  "message": "钉钉临时工工资查询凭据尚未配置"})
    timestamp = now()
    
    db.execute(update(PayrollRun).where(
        PayrollRun.active_week_start == payload.week_start,
        PayrollRun.status.in_(ACTIVE_STATUSES), PayrollRun.updated_at < timestamp - STALE_AFTER,
    ).values(status="failed", active_week_start=None, finished_at=timestamp, updated_at=timestamp,
             error="运行中断或长时间未更新，已允许重新生成")
      .execution_options(synchronize_session=False))
    active = db.query(PayrollRun).filter_by(active_week_start=payload.week_start).first()
    if active:
        result = serialize(active)
        db.commit()
        return result, False
    run = PayrollRun(request_id=request_id, week_start=payload.week_start,
                     active_week_start=payload.week_start, status="queued", creator_user_id=user.id,
                     created_at=timestamp, updated_at=timestamp,
                     progress={"completed": 0, "total": 0, "message": "等待查询"}, error="")
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(PayrollRun).filter_by(request_id=request_id).first()
        if existing:
            if existing.week_start != payload.week_start:
                raise HTTPException(409, "此请求编号已用于其他周次") from None
            return serialize(existing), False
        active = db.query(PayrollRun).filter_by(active_week_start=payload.week_start).first()
        if active:
            return serialize(active), False
        raise HTTPException(409, "报表请求发生冲突，请刷新后核实") from None
    return serialize(run), True


def _progress(sessions, run_id, completed, total, message):
    with sessions() as db:
        changed = db.execute(update(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.status == "running")
                             .values(progress={"completed": completed, "total": total, "message": message}, updated_at=now()))
        if changed.rowcount != 1:
            raise RunStopped()
        db.commit()


def _finish(sessions, run_id, *, result=None, error=""):
    with sessions() as db:
        status = "failed" if error else ("partial" if result["summary"]["pending_employees"] else "complete")
        db.execute(update(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.status == "running")
                   .values(status=status, result_json=result, error=error, active_week_start=None,
                           updated_at=now(), finished_at=now()))
        db.commit()


def process_report(run_id):
    """Only IDs cross into the background; all network calls run outside DB sessions."""
    import database
    from auth.models import User

    sessions = database.SessionLocal
    client = None
    try:
        with sessions() as db:
            run = db.get(PayrollRun, run_id)
            if run is None or run.status != "queued":
                return
            week_start = run.week_start
            user = db.get(User, run.creator_user_id)
            if not can_access(db, user):
                run.status, run.error = "failed", "发起账号已停用或不再具备工资查看权限"
                run.active_week_start = None
                run.updated_at = run.finished_at = now()
                db.commit()
                return
            claimed = db.execute(update(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.status == "queued")
                                 .values(status="running", started_at=now(), updated_at=now()))
            db.commit()
            if claimed.rowcount != 1:
                return
        client = source.DingTalkSource()
        user_ids = client.employee_ids()
        total, completed = len(user_ids) * 7, 0
        _progress(sessions, run_id, completed, total, "已获取人员名单，正在读取考勤")
        employees = []
        for user_id in user_ids:
            employee = {"userid": user_id, "name": user_id, "days": []}
            try:
                employee["name"] = client.employee_name(user_id)
            except source.SourceError:
                employee["name_error"] = "姓名查询失败，暂显示钉钉人员ID，请重新查询核实"
            for offset in range(7):
                work_date = week_start + timedelta(days=offset)
                try:
                    records = client.day_records(user_id, work_date)
                    day = {"date": work_date.isoformat(), "records": records, "status": "ok"}
                except source.SourceError as exc:
                    day = {"date": work_date.isoformat(), "records": [], "status": "error", "error": str(exc)}
                employee["days"].append(day)
                completed += 1
                _progress(sessions, run_id, completed, total, f"正在核算 {employee['name']} · {work_date:%m-%d}")
                time.sleep(0.3)  
            employees.append(employee)
        _finish(sessions, run_id, result=build_report(week_start, employees))
    except RunStopped:
        return
    except Exception as exc:
        logger.warning("warehouse_payroll.run_failed run=%s error_type=%s", run_id, type(exc).__name__)
        message = str(exc) if isinstance(exc, source.SourceError) else "工资查询未完成，请重新生成或联系管理员"
        try:
            _finish(sessions, run_id, error=message)
        except Exception as audit_exc:
            logger.warning("warehouse_payroll.failure_record_failed run=%s error_type=%s", run_id, type(audit_exc).__name__)
    finally:
        if client is not None:
            client.close()


def _write_text(sheet, row, column, value):
    cell = sheet.cell(row, column, value)
    if isinstance(value, str):
        cell.data_type = "s"  


def export_workbook(report):
    if report["status"] not in {"complete", "partial"} or not report["result"]:
        raise HTTPException(409, "报表尚未核算完成，暂不能导出")
    result = report["result"]
    workbook = Workbook()
    summary = workbook.active
    summary.title = "工资汇总"
    summary.append(["姓名", "工作时长(小时)", "核算工资", "核实状态", "已核实工时", "已核实工资", "待核日期"])
    for employee in result["employees"]:
        row = summary.max_row + 1
        state = "已核算" if employee["status"] == "complete" else "待核实"
        if employee.get("name_error"):
            state = "姓名待核实"
        elif all(day["status"] == "no_records" for day in employee["days"]):
            state = "无打卡记录（按原规则记0）"
        values = [employee["name"], employee["total_hours"], employee["total_wages"],
                  state,
                  employee["known_hours"], employee["known_wages"], "、".join(employee["pending_days"])]
        for column, value in enumerate(values, 1):
            _write_text(summary, row, column, value)
    totals = result["summary"]
    summary.append(["合计", totals["total_hours"], totals["total_wages"],
                    f"{totals['pending_employees']}人待核实" if totals["pending_employees"] else "已核算",
                    totals["known_hours"], totals["known_wages"],
                    f"{totals['pending_days']}个人日待核实" if totals["pending_days"] else ""])
    summary.append([f"核算周期：{result['week_start']} 至 {result['week_end']}（时薪 {HOURLY_RATE} 元）"])
    summary.merge_cells(start_row=summary.max_row, start_column=1, end_row=summary.max_row, end_column=7)
    details = workbook.create_sheet("每日明细")
    details.append(["姓名", "日期", "状态", "原始打卡", "去重打卡", "分段", "工时(小时)", "工资", "说明"])
    for employee in result["employees"]:
        for day in employee["days"]:
            segments = "；".join(f"{s['label']} {s['start']}–{s['end']} 计{s['minutes']}分钟" for s in day["segments"])
            values = [employee["name"], day["date"], "已核算" if day["status"] == "calculated" else day["message"],
                      " / ".join(day["punches"]), " / ".join(day["effective_punches"]), segments,
                      day["hours"], day["wages"], day["message"]]
            row = details.max_row + 1
            for column, value in enumerate(values, 1):
                _write_text(details, row, column, value)
    notes = workbook.create_sheet("计算口径")
    notes.append(["项目", "说明"])
    notes.append(["周期", f"{result['week_start']} 至 {result['week_end']}"])
    notes.append(["时薪", f"{HOURLY_RATE} 元/小时；加班沿用相同时薪"])
    notes.append(["取整", "每段工时独立向下取整至30分钟，原始打卡秒数不参与计费"])
    notes.append(["去重", "相邻打卡不超过30分钟链式合并，保留每组最后一次；首末卡与作息取交集"])
    notes.append(["无打卡", "按旧计费规则记0工时，不表示缺勤"])
    notes.append(["待核实", "单卡、跨日、解析异常、数据源错误不按0填充；汇总保留已核实值，最终工时和工资留空"])
    for rule in RULES:
        periods = "；".join(f"{p['label']} {p['start']}–{p['end'] or '实际下班'}" for p in rule["periods"])
        notes.append([rule["date_range"], periods])
    for sheet in workbook:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24476A")
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 22 if sheet != notes else 46
        for row in sheet:
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, (float, int)):
                    cell.number_format = "0.00"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
