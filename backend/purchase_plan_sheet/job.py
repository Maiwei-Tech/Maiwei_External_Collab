"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Sequence

from config import config

from .feishu_sheets import MAX_ROWS_PER_CALL, FeishuSheetsError, SheetsClient, column_letter
from .query import HEADER, build_rows, load_portal_plan_owners


COLUMN_FORMATTERS = ((HEADER.index("下单时间") + 1, "yyyy/MM/dd"), (HEADER.index("更新时间") + 1, "yyyy/MM/dd HH:mm:ss"))
DEFAULT_SINCE = date(2026, 1, 1)


def _cfg() -> Dict[str, Any]:
    node = config.get("purchase_plan_sheet")
    return node if isinstance(node, dict) else {}


def since_from_config(cfg: Dict[str, Any]) -> date:
    raw = cfg.get("since")
    if isinstance(raw, date):
        return raw
    try:
        return date.fromisoformat(str(raw or "").strip()) if raw else DEFAULT_SINCE
    except ValueError:
        return DEFAULT_SINCE


def write_sheet(
    client: SheetsClient, spreadsheet_token: str, sheet_id: str, rows: Sequence[Sequence[Any]]
) -> Dict[str, Any]:
    """第 2 行起整表覆盖。两道闸:表头和约定不一致不写(有人在表里插了列,写了就全错位);
    一行都没有也不写(宁可留旧表,也不把整张表清空,多半是库或查询出了问题)。"""
    header = client.read_row(spreadsheet_token, sheet_id, 1, len(HEADER) + 1)
    if [cell.strip() for cell in header[: len(HEADER)]] != HEADER:
        raise FeishuSheetsError(
            f"飞书表头与程序约定不一致,拒绝写入。约定 {HEADER},实际 {header[: len(HEADER)]}。改了列顺序要同步改代码里的 HEADER"
        )
    if header[len(HEADER)].strip():
        
        raise FeishuSheetsError(
            f"表头右侧多了一列「{header[len(HEADER)].strip()}」,拒绝写入:程序只管 A~J,右边的列会随每周行位错位。要在这张表旁边记东西,先找开发改成按采购单号+SKU 的增量更新"
        )
    if not rows:
        raise FeishuSheetsError("没有查到任何采购单明细,拒绝清空飞书表")
    need = len(rows) + 1  
    before = client.row_count(spreadsheet_token, sheet_id)
    if before < 1:
        raise FeishuSheetsError(f"读到的工作表行数是 {before},不对劲,不写(否则每轮都会无脑加行)")
    added = removed = 0
    if before < need:
        added = need - before
        client.add_rows(spreadsheet_token, sheet_id, added)
    client.write_rows(spreadsheet_token, sheet_id, 2, rows)
    for column, formatter in COLUMN_FORMATTERS:
        col = column_letter(column)
        for first in range(2, need + 1, MAX_ROWS_PER_CALL):
            last = min(first + MAX_ROWS_PER_CALL - 1, need)
            client.set_formatter(spreadsheet_token, sheet_id, f"{col}{first}:{col}{last}", formatter)
    if before > need:
        removed = before - need
        client.delete_rows(spreadsheet_token, sheet_id, need + 1, before)
    return {
        "processed": len(rows),
        "sheet_rows_before": before,
        "rows_added": added,
        "rows_removed": removed,
        "requests": client.requests_made,
    }


def run_sync_job() -> Dict[str, Any]:
    cfg = _cfg()
    spreadsheet_token = str(cfg.get("spreadsheet_token") or "").strip()
    sheet_id = str(cfg.get("sheet_id") or "").strip()
    if not spreadsheet_token or not sheet_id:
        raise RuntimeError("config.yaml 的 purchase_plan_sheet 缺 spreadsheet_token / sheet_id")
    creds = config.get("feishu_it") or {}
    client = SheetsClient(str(creds.get("app_id") or ""), str(creds.get("app_secret") or ""))

    import database as _db
    from erp_purchase_plans.db import get_engine

    started = datetime.now()
    since = since_from_config(cfg)
    portal_owners = load_portal_plan_owners(_db.SessionLocal)
    rows = build_rows(get_engine(), since=since, portal_owners=portal_owners, synced_at=started)
    stats = write_sheet(client, spreadsheet_token, sheet_id, [row.cells() for row in rows])
    stats.update(
        {
            "orders": len({row.order_sn for row in rows}),
            "operator_filled": sum(1 for row in rows if not row.owner.startswith(",")),
            "portal_plans": len(portal_owners),
            "since": since.isoformat(),
            "synced_at": started.strftime("%Y-%m-%d %H:%M:%S"),
            "seconds": round((datetime.now() - started).total_seconds(), 1),
        }
    )
    print(f"[purchase-plan-sheet] sync done: {stats}")
    return stats


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_PURCHASE_PLAN_SHEET_SYNC, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[purchase-plan-sheet] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_PURCHASE_PLAN_SHEET_SYNC),
            run_sync_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[purchase-plan-sheet] scheduler register failed (ignored): {exc}")
