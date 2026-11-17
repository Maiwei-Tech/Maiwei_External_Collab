"""See the collaboration README for environment and data scope."""
import json
import os
import base64
import subprocess
from datetime import datetime
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin  # noqa: F401  # recipe 统一依赖面(本页系统级数据无 sid 收窄)
from auth.dependencies import get_current_active_user
from database import get_db
from mwkj2_tasks.service import (
    latest_by_task as _portal_latest_by_task,
    list_executions as _portal_list_executions,
    recent_failures as _portal_recent_failures,
    running_now as _portal_running_now,
    serialize_execution as _portal_serialize_execution,
    today_counts_by_task as _portal_today_counts_by_task,
    today_status_counts as _portal_today_status_counts,
)



from mwkj2_api.inventory_router import (  # noqa: F401
    _resolve_sid_filter,
    _sid_in_clause,
    _in_clause,
    _get_engine,
    connect_with_retry,
)
from portal.menu_access import require_capability

router = APIRouter(
    prefix="/api", tags=["mwkj2-scheduler"],
    
    
    
    
    dependencies=[Depends(require_capability(
        "amz.scheduler_api", "无访问「amz_scheduler」菜单的权限"
    ))],
)







PM2_TASKS_REGISTRY: List[Dict[str, Optional[str]]] = [
    {"name": "ProductOpportunityScheduler", "label": "铺货产品等级运营建议", "schedule": "每天 09:40；可选店铺巡检", "env": "PRODUCT_OPPORTUNITY_ENABLED", "log": "[ProductOpportunityScheduler]"},
    {"name": "FbaSyncScheduler",             "label": "FBA 数据同步",          "schedule": "每天 07:00",      "env": None,                              "log": "[FBA-Sync]"},
    {"name": "A92BidBoostScheduler",         "label": "DEMO-D374-UK 曝光无转化加价",  "schedule": "UK 07:00",        "env": "A92_BID_BOOST_ENABLED",           "log": "[A92BidBoost]"},
    {"name": "MonitorScheduler",             "label": "新品监控扫描",          "schedule": "每天 08:30",      "env": None,                              "log": "[MonitorScheduler]"},
    {"name": "MonitorEveningScheduler",      "label": "Monitor 兜底扫描",      "schedule": "每天 22:30",      "env": None,                              "log": "[MonitorEveningScheduler]"},
    {"name": "AnomalyScheduler",             "label": "异动产品日推（已关）",   "schedule": "每天 08:30",      "env": "ANOMALY_PUSH_ENABLED",            "log": "[Anomaly]"},
    {"name": "RecordBreakerScheduler",       "label": "铺货销量破纪录",        "schedule": "每天 08:30",      "env": "RECORD_BREAKER_ENABLED",          "log": "[RecordBreakerScheduler]"},
    {"name": "RecordBreakerAllScheduler",    "label": "全部销量破纪录",        "schedule": "每天 08:30",      "env": "RECORD_BREAKER_ALL_ENABLED",      "log": "[RecordBreakerAllScheduler]"},
    {"name": "RecordBreakerBaselineScheduler", "label": "铺货销量纪录情况",     "schedule": "周一 09:00",      "env": "RECORD_BREAKER_BASELINE_ENABLED", "log": "[RecordBreakerBaselineScheduler]"},
    {"name": "BusinessOverviewScheduler",    "label": "高级运营日报",          "schedule": "每天 08:30",      "env": "BUSINESS_OVERVIEW_ENABLED",       "log": "[BusinessOverview]"},
    {"name": "PuhuoDailyBriefScheduler",     "label": "每日铺货经营简报",      "schedule": "每天 08:40",      "env": "PUHUO_DAILY_BRIEF_ENABLED",       "log": "[PuhuoDailyBrief]"},
    {"name": "FundAlertScheduler",           "label": "资金额度预警",          "schedule": "每天 08:40",      "env": None,                              "log": "[FundAlert]"},
    {"name": "AbaOpportunitiesScheduler",    "label": "ABA 开品建议",          "schedule": "每天 08:40",      "env": "ABA_OPPORTUNITIES_ENABLED",       "log": "[AbaOpportunities]"},
    {"name": "InventoryTurnoverSnapshotScheduler", "label": "顶部库存周转快照", "schedule": "每天 07:20",      "env": "INVENTORY_TURNOVER_SNAPSHOT_ENABLED", "log": "[InventoryTurnoverSnapshot]"},
    {"name": "MonthlyTurnoverSnapshotScheduler", "label": "上月运营周转快照",   "schedule": "每天 07:20",      "env": "INVENTORY_TURNOVER_SNAPSHOT_ENABLED", "log": "[MonthlyTurnoverSnapshot]"},
    {"name": "BiSidebarSnapshotScheduler",   "label": "BI 左侧栏快照",         "schedule": "每天 08:50",      "env": "BI_SIDEBAR_SNAPSHOT_ENABLED",     "log": "[BiSidebarSnapshot]"},
    {"name": "OrphanNodeCleanupScheduler",   "label": "孤儿 node 进程清理",    "schedule": "每天 08:00",      "env": "ORPHAN_CLEANUP_ENABLED",          "log": "[OrphanNodeCleanupScheduler]"},
    {"name": "NasHealthCheckScheduler",      "label": "NAS 凭据健康检查",      "schedule": "每 60 分钟 + 启动", "env": "NAS_HEALTH_CHECK_ENABLED",       "log": "[NasHealthCheckScheduler]"},
    {"name": "FundDataFreshnessCheck",       "label": "资金回款数据时效监控",   "schedule": "每天 10:00",      "env": "FUND_FRESHNESS_ENABLED",          "log": "[FundDataFreshnessCheck]"},
    {"name": "EmagOrderSync",                "label": "eMAG 订单每日同步",     "schedule": "每天 07:42",      "env": "EMAG_ORDER_SYNC_ENABLED",         "log": "[EmagOrderSync]"},
    {"name": "AiAdviceScheduler",            "label": "AI 建议日推（已关）",    "schedule": "每天 09:05",      "env": "AI_ADVICE_ENABLED",               "log": "[AiAdviceScheduler]"},
    {"name": "NewArrivalCreateMorning",      "label": "新品 Bulk 早批",        "schedule": "每天 08:40",      "env": "NEW_ARRIVAL_CREATE_NODE_ENABLED", "log": "[NewArrivalCreateMorning]"},
    {"name": "NewArrivalCreateNight",        "label": "新品 Bulk 晚批",        "schedule": "每天 23:00",      "env": "NEW_ARRIVAL_CREATE_NODE_ENABLED", "log": "[NewArrivalCreateNight]"},
    {"name": "NewArrivalCreateNoon",         "label": "新品 Bulk 午批",        "schedule": "每天 12:10",      "env": "NEW_ARRIVAL_CREATE_NODE_ENABLED", "log": "[NewArrivalCreateNoon]"},
    {"name": "NewArrivalBackfill",           "label": "新品 Bulk 4天 backfill", "schedule": "每天 09:45",     "env": "NEW_ARRIVAL_CREATE_NODE_ENABLED", "log": "[NewArrivalBackfill]"},
    {"name": "StockGuardDaily",              "label": "铺货库存关停+提醒(合并)", "schedule": "每天 08:30",     "env": "STOCK_GUARD_DAILY_ENABLED",       "log": "[StockGuardDaily]"},
    {"name": "StockAlertDailyScheduler",     "label": "库存提醒(已并入StockGuard·停用)", "schedule": "每天 09:00", "env": "STOCK_ALERT_DAILY_ENABLED",       "log": "[StockAlertDailyScheduler]"},
    {"name": "StockForcePauseDailyScheduler", "label": "强制关停(已并入StockGuard·停用)", "schedule": "每天 09:00", "env": "STOCK_FORCE_PAUSE_DAILY_ENABLED", "log": "[StockForcePauseDailyScheduler]"},
    {"name": "PuhuoListingGradeSnapshotScheduler", "label": "铺货在售链接等级快照", "schedule": "每天 08:20", "env": "PUHUO_LISTING_GRADE_SNAPSHOT_ENABLED", "log": "[PuhuoListingGradeSnapshotScheduler]"},
    {"name": "MarginStockPredictScheduler",  "label": "库存+30d 负毛利预警",   "schedule": "每天 08:35",      "env": "MARGIN_STOCK_PREDICT_ENABLED",    "log": "[MarginStockPredictScheduler]"},
    {"name": "BidRiskGuardScheduler",        "label": "铺货广告竞价护栏",      "schedule": "每天 08:10",      "env": "BID_RISK_GUARD_ENABLED",          "log": "[BidRiskGuardScheduler]"},
    {"name": "MorningRetryScheduler",        "label": "上午补跑(否词；bid_risk默认关闭)", "schedule": "每天 11:00", "env": "MORNING_RETRY_ENABLED",           "log": "[MorningRetry]"},
    {"name": "LingxingListingTagSyncScheduler", "label": "领星Listing标签同步", "schedule": "每天 08:45",      "env": "LINGXING_LISTING_TAG_SYNC_ENABLED", "log": "[LingxingListingTagSyncScheduler]"},
    {"name": "LingxingProductTagSyncScheduler", "label": "领星产品标签同步",    "schedule": "每天 08:55",      "env": "LINGXING_PRODUCT_TAG_SYNC_ENABLED", "log": "[LingxingProductTagSyncScheduler]"},
    {"name": "PuhuoGradeActionDmScheduler",  "label": "铺货产品等级处理建议DM", "schedule": "每天 09:05",      "env": "PUHUO_GRADE_ACTION_DM_ENABLED",   "log": "[PuhuoGradeActionDmScheduler]"},
    {"name": "MonitorGapBackfillScheduler",  "label": "Monitor 漏 ASIN 补",    "schedule": "每天 09:10",      "env": "MONITOR_GAP_BACKFILL_ENABLED",    "log": "[MonitorGapBackfill]"},
    {"name": "AdLowStockPauseScheduler",     "label": "低库存关广告(deprecated)", "schedule": "每天 09:30",   "env": "AD_LOW_STOCK_PAUSE_ENABLED",      "log": "[AdLowStockPauseScheduler]"},
    {"name": "NewArrivalBidAdjustScheduler", "label": "新品AUTO建议竞价日调",  "schedule": "每天 09:30",      "env": "NEW_ARRIVAL_BID_ADJUST_ENABLED",  "log": "[NewArrivalBidAdjustScheduler]"},
    {"name": "AdStockRevivalScheduler",      "label": "库存恢复信号(deprecated)", "schedule": "每天 09:35",   "env": "AD_STOCK_REVIVAL_ENABLED",        "log": "[AdStockRevivalScheduler]"},
    {"name": "NegativeAuto3dScheduler",      "label": "铺货否词 3天/店",       "schedule": "每天 08:00",      "env": "NEG_AUTO_3D_ENABLED",             "log": "[NegativeAuto3dScheduler]"},
    {"name": "NegativeJp3dScheduler",        "label": "精铺否词异常：演示人员046",   "schedule": "周一 10:20",      "env": "JP_NEG_AUTO_3D_ENABLED",          "log": "[NegativeJp3dScheduler]"},
    {"name": "MonitorBackfillScheduler",     "label": "Monitor NULL 字段补",   "schedule": "每天 10:00",      "env": "MONITOR_BACKFILL_ENABLED",        "log": "[MonitorBackfill]"},
    {"name": "JingpuAnalyzer",               "label": "精铺分析(只分析不执行)", "schedule": "周二 09:00",      "env": "JINGPU_ANALYZER_NODE_ENABLED",    "log": "[JingpuAnalyzer]"},
    {"name": "BackfillApplyDailyScheduler",  "label": "回填→API(已并入铺货·停用)", "schedule": "周一 11:30",   "env": "BACKFILL_APPLY_DAILY_ENABLED",    "log": "[BackfillApplyDaily]"},
    {"name": "FundWeeklyReportScheduler",    "label": "资金周报（铺货群）",     "schedule": "周一 09:00",      "env": None,                              "log": "[FundWeekly]"},
    {"name": "WeeklyAnalyzer",               "label": "铺货分析+ADS API执行",  "schedule": "周一 09:00",      "env": "WEEKLY_ANALYZER_NODE_ENABLED",    "log": "[WeeklyAnalyzer]"},
    {"name": "AutoPromoteScheduler",         "label": "AUTO→Manual Exact 提词", "schedule": "周一 09:10",     "env": "AUTO_PROMOTE_ENABLED",            "log": "[AutoPromoteScheduler]"},
    {"name": "DevTargetSyncScheduler",       "label": "飞书Base开品目标同步",   "schedule": "周一 10:00",      "env": "DEV_TARGET_SYNC_ENABLED",         "log": "[DevTargetSync]"},
    {"name": "PhLeadtimeSnapshotScheduler",  "label": "PH开发到上架耗时快照",   "schedule": "每天 07:30 / 15:30", "env": "PH_LEADTIME_SNAPSHOT_ENABLED",  "log": "[PhLeadtimeSnapshot]"},
    {"name": "A85CopilotScheduler",          "label": "DEMO-EFAB-UK 共驾巡检(影子)", "schedule": "每小时整点",      "env": "A85_COPILOT_SCHEDULER_ENABLED",   "log": "[A85CopilotScheduler]"},
    {"name": "A85CopilotSummaryScheduler",   "label": "DEMO-EFAB-UK 共驾日报",       "schedule": "每天 09:00",      "env": "A85_COPILOT_SUMMARY_ENABLED",     "log": "[A85CopilotSummaryScheduler]"},
    {"name": "A85OptimizerScheduler",        "label": "DEMO-EFAB-UK 每日共创闭环(综合执行+扫描入池)", "schedule": "每天 09:40", "env": "A85_OPTIMIZER_ENABLED", "log": "[A85OptimizerScheduler]"},
    {"name": "A85ApprovalScheduler",         "label": "DEMO-EFAB-UK 审批执行器(及时建已批GO行)", "schedule": "每小时 :15", "env": "A85_APPROVAL_EXEC_ENABLED", "log": "[A85ApprovalScheduler]"},
]


WINTASK_REGISTRY: List[Dict[str, str]] = [
    {"name": "MWKJ2_DailyBackup",                  "label": "DB 数据库备份",        "schedule": "每天 02:00"},
    {"name": "MWKJ2_PM2_MorningCheck",             "label": "PM2 自检 + 邮件兜底",   "schedule": "每天 06:55"},
    {"name": "每日美工图片同步",                    "label": "美工图片同步",         "schedule": "每日"},
    {"name": "每天9点自动创建new新品表",            "label": "新品 Bulk 早批（已迁 PM2，Task 保留可逆）", "schedule": "每天 09:00"},
    {"name": "每天23点自动创建new新品表（晚批）",   "label": "新品 Bulk 晚批（已迁 PM2，Task 保留可逆）", "schedule": "每天 23:00"},
    {"name": "每周一分析广告",                      "label": "周一广告分析（ABA + 新品生命周期）", "schedule": "周一 09:01"},
    {"name": "每周广告备份到G盘",                   "label": "广告周备份",           "schedule": "每周"},
]





def _env_enabled(env_switch: Optional[str]) -> bool:
    """routes.js: !env || String(process.env[env]||'true').toLowerCase() !== 'false'。
    无开关 → 始终启用;有开关且显式 'false' → 禁用;其余(含未设置)→ 启用。"""
    if not env_switch:
        return True
    return str(os.environ.get(env_switch, "true")).lower() != "false"


def _parse_meta(v: Any) -> Any:
    """meta 是 json 列。SQLAlchemy 取回为 JSON 文本字符串;反序列化为对象,
    对齐 mysql2 默认把 json 列解析为对象的行为(原 routes.js res.json() 即如此)。
    解析失败则原样返回(前端 parseMeta 字符串/对象两吃)。"""
    if v is None or isinstance(v, (dict, list)):
        return v
    if isinstance(v, (bytes, bytearray)):
        try:
            v = v.decode("utf-8")
        except Exception:
            return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return v
    return v









def _row_start(row: Any):
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get("start_at")
    return row["start_at"]


def _is_portal_newer(portal_row: Dict[str, Any], old_row: Any) -> bool:
    old_start = _row_start(old_row)
    portal_start = portal_row.get("start_at")
    if old_start is None:
        return True
    if portal_start is None:
        return False
    return portal_start >= old_start


def _portal_last_run(row: Dict[str, Any]) -> Dict[str, Any]:
    err = row.get("error_msg")
    return {
        "start_at": row.get("start_at"),
        "end_at": row.get("end_at"),
        "duration_ms": row.get("duration_ms"),
        "status": row.get("status"),
        "exit_code": row.get("exit_code"),
        "error_msg": (str(err)[:300] if err else None),
    }


def _portal_run(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row.get("id"),
        "task_name": row.get("task_name"),
        "source": row.get("source"),
        "start_at": row.get("start_at"),
        "end_at": row.get("end_at"),
        "duration_ms": row.get("duration_ms"),
        "status": row.get("status"),
        "exit_code": row.get("exit_code"),
        "error_msg": row.get("error_msg"),
        "meta": row.get("meta"),
    }


@router.get("/tasks")
def tasks(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        
        rows = conn.execute(text("""
            SELECT t.* FROM task_executions t
            INNER JOIN (
                SELECT task_name, MAX(start_at) AS max_start
                FROM task_executions
                WHERE start_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
                GROUP BY task_name
            ) m ON t.task_name = m.task_name AND t.start_at = m.max_start
        """)).mappings().all()
        last_by_name: Dict[str, Any] = {}
        for r in rows:
            last_by_name[r["task_name"]] = r

        
        counts = conn.execute(text("""
            SELECT task_name, status, COUNT(*) AS n
            FROM task_executions
            WHERE start_at >= CURDATE()
            GROUP BY task_name, status
        """)).mappings().all()
        today_by_name: Dict[str, Dict[str, int]] = {}
        for c in counts:
            slot = today_by_name.setdefault(
                c["task_name"], {"running": 0, "success": 0, "failed": 0, "timeout": 0}
            )
            slot[c["status"]] = int(c["n"])

        portal_latest = {
            name: _portal_serialize_execution(row)
            for name, row in _portal_latest_by_task(db, days=30).items()
        }
        for name, row in portal_latest.items():
            if _is_portal_newer(row, last_by_name.get(name)):
                last_by_name[name] = row

        portal_counts = _portal_today_counts_by_task(db)
        for name, counts_by_status in portal_counts.items():
            slot = today_by_name.setdefault(
                name, {"running": 0, "success": 0, "failed": 0, "timeout": 0}
            )
            for status_key, n in counts_by_status.items():
                if status_key in slot:
                    slot[status_key] += int(n or 0)

        tasks_out = []
        for t in PM2_TASKS_REGISTRY:
            last = last_by_name.get(t["name"])
            today = today_by_name.get(
                t["name"], {"running": 0, "success": 0, "failed": 0, "timeout": 0}
            )
            env_enabled = _env_enabled(t["env"])
            last_run = None
            if last is not None:
                if isinstance(last, dict):
                    last_run = _portal_last_run(last)
                else:
                    err = last["error_msg"]
                    last_run = {
                        "start_at": last["start_at"],
                        "end_at": last["end_at"],
                        "duration_ms": last["duration_ms"],
                        "status": last["status"],
                        "exit_code": last["exit_code"],
                        "error_msg": (str(err)[:300] if err else None),
                    }
            tasks_out.append({
                "name": t["name"],
                "label": t["label"],
                "schedule": t["schedule"],
                "env_switch": t["env"],
                "env_enabled": env_enabled,
                "log_prefix": t["log"],
                "last_run": last_run,
                "today": today,
            })

        known_names = {t["name"] for t in PM2_TASKS_REGISTRY}
        for name in sorted(set(portal_latest) - known_names):
            row = portal_latest[name]
            tasks_out.append({
                "name": name,
                "label": name,
                "schedule": "manual dry-run",
                "env_switch": None,
                "env_enabled": True,
                "log_prefix": "[PortalDryRun]",
                "last_run": _portal_last_run(row),
                "today": today_by_name.get(
                    name, {"running": 0, "success": 0, "failed": 0, "timeout": 0}
                ),
            })

        return {"tasks": tasks_out, "generated_at": datetime.utcnow().isoformat() + "Z"}







@router.get("/tasks/{name}/runs")
def task_runs(
    name: str,
    limit: int = Query(30),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    parsed_limit = max(1, min(200, limit or 30))
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        rows = conn.execute(text("""
            SELECT id, task_name, source, start_at, end_at, duration_ms,
                   status, exit_code, error_msg, meta
            FROM task_executions
            WHERE task_name = :name
            ORDER BY start_at DESC
            LIMIT :lim
        """), {"name": name, "lim": parsed_limit}).mappings().all()
        runs = []
        for r in rows:
            runs.append({
                "id": r["id"],
                "task_name": r["task_name"],
                "source": r["source"],
                "start_at": r["start_at"],
                "end_at": r["end_at"],
                "duration_ms": r["duration_ms"],
                "status": r["status"],
                "exit_code": r["exit_code"],
                "error_msg": r["error_msg"],
                "meta": _parse_meta(r["meta"]),
            })
        for row in _portal_list_executions(db, task_name=name, limit=parsed_limit):
            runs.append(_portal_run(_portal_serialize_execution(row)))
        runs.sort(key=lambda item: item.get("start_at") or datetime.min, reverse=True)
        runs = runs[:parsed_limit]
        return {"task_name": name, "runs": runs}








@router.get("/tasks/status")
def tasks_status(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        s = conn.execute(text("""
            SELECT status, COUNT(*) AS n
            FROM task_executions
            WHERE start_at >= CURDATE()
            GROUP BY status
        """)).mappings().all()
        running = conn.execute(text("""
            SELECT task_name, start_at, TIMESTAMPDIFF(SECOND, start_at, NOW()) AS running_seconds
            FROM task_executions
            WHERE status = 'running'
              AND start_at >= DATE_SUB(NOW(), INTERVAL 6 HOUR)
            ORDER BY start_at DESC
        """)).mappings().all()
        recent_fails = conn.execute(text("""
            SELECT id, task_name, start_at, end_at, duration_ms, error_msg, exit_code
            FROM task_executions
            WHERE status = 'failed'
              AND start_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
            ORDER BY start_at DESC
            LIMIT 20
        """)).mappings().all()

        today = {"running": 0, "success": 0, "failed": 0, "timeout": 0}
        for r in s:
            today[r["status"]] = int(r["n"])
        for status_key, n in _portal_today_status_counts(db).items():
            if status_key in today:
                today[status_key] += int(n or 0)

        running_now = [
            {
                "task_name": r["task_name"],
                "start_at": r["start_at"],
                "running_seconds": r["running_seconds"],
            }
            for r in running
        ]
        now = datetime.now()
        for row in _portal_running_now(db):
            start_at = row.start_at
            running_now.append({
                "task_name": row.task_name,
                "start_at": start_at,
                "running_seconds": int((now - start_at).total_seconds()) if start_at else 0,
            })
        fails = [
            {
                "id": r["id"],
                "task_name": r["task_name"],
                "start_at": r["start_at"],
                "end_at": r["end_at"],
                "duration_ms": r["duration_ms"],
                "error_msg": r["error_msg"],
                "exit_code": r["exit_code"],
            }
            for r in recent_fails
        ]
        for row in _portal_recent_failures(db, limit=20):
            fails.append({
                "id": row.id,
                "task_name": row.task_name,
                "start_at": row.start_at,
                "end_at": row.end_at,
                "duration_ms": row.duration_ms,
                "error_msg": row.error_msg,
                "exit_code": row.exit_code,
            })
        fails.sort(key=lambda item: item.get("start_at") or datetime.min, reverse=True)
        fails = fails[:20]
        return {"today": today, "running_now": running_now, "recent_fails": fails}











@router.get("/tasks/wintasks")
def tasks_wintasks(
    current_user: User = Depends(get_current_active_user),
):
    label_map = {w["name"]: w for w in WINTASK_REGISTRY}
    names = [w["name"] for w in WINTASK_REGISTRY]

    
    names_literal = ",".join("'" + n.replace("'", "''") + "'" for n in names)
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;\n"
        "$ErrorActionPreference='SilentlyContinue';\n"
        f"$names = @({names_literal});\n"
        "$out = foreach ($n in $names) {\n"
        "  $t = Get-ScheduledTask -TaskName $n 2>$null;\n"
        "  if ($t) {\n"
        "    $i = $t | Get-ScheduledTaskInfo;\n"
        "    [pscustomobject]@{ name=$n; state=$t.State.ToString(); "
        "lastRunTime=$(if($i.LastRunTime){$i.LastRunTime.ToString('o')}else{$null}); "
        "lastResult=$i.LastTaskResult; "
        "nextRunTime=$(if($i.NextRunTime){$i.NextRunTime.ToString('o')}else{$null}); "
        "numMissed=$i.NumberOfMissedRuns };\n"
        "  } else {\n"
        "    [pscustomobject]@{ name=$n; state='NotFound'; lastRunTime=$null; "
        "lastResult=$null; nextRunTime=$null; numMissed=0 };\n"
        "  }\n"
        "};\n"
        "$out | ConvertTo-Json -Compress"
    )
    encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")

    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile", "-NonInteractive",
                "-OutputFormat", "Text",
                "-EncodedCommand", encoded,
            ],
            capture_output=True,
            timeout=60,
        )
    except Exception as e:
        
        return {"wintasks": [], "registry": WINTASK_REGISTRY, "error": str(e)[:500]}

    raw = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    err_str = (proc.stderr or b"").decode("utf-8", errors="replace")
    if not raw:
        return {
            "wintasks": [],
            "registry": WINTASK_REGISTRY,
            "error": (err_str[:500] or "empty output"),
        }

    try:
        parsed = json.loads(raw)
    except Exception as e:
        
        return {
            "wintasks": [],
            "registry": WINTASK_REGISTRY,
            "error": str(e)[:500],
            "raw_stdout": raw[:500],
            "raw_stderr": err_str[:500],
        }

    if not isinstance(parsed, list):
        parsed = [parsed]

    wintasks = []
    for p in parsed:
        if not isinstance(p, dict):
            continue
        meta = label_map.get(p.get("name"))
        wintasks.append({
            **p,
            "label": (meta["label"] if meta else p.get("name")),
            "schedule": (meta["schedule"] if meta else ""),
        })
    return {"wintasks": wintasks}
