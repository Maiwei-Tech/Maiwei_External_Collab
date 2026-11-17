from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List, Optional


RISK_LABELS: Dict[str, str] = {
    "feishu": "May send Feishu messages",
    "amazon_ads_write": "May write Amazon Ads",
    "nas_write": "May write NAS or network share",
    "business_db_write": "May write legacy business DB",
    "file_generation": "Generates local files only",
    "read_only": "Read-only query or status",
    "process_control": "Controls or observes legacy processes",
}


PM2_RISK_BY_NAME: Dict[str, List[str]] = {
    "ProductOpportunityScheduler": ["business_db_write"],
    "A92BidBoostScheduler": ["amazon_ads_write", "business_db_write"],
    "AnomalyScheduler": ["feishu", "business_db_write"],
    "RecordBreakerScheduler": ["feishu", "business_db_write"],
    "RecordBreakerAllScheduler": ["feishu", "business_db_write"],
    "RecordBreakerBaselineScheduler": ["business_db_write"],
    "BusinessOverviewScheduler": ["feishu", "business_db_write"],
    "PuhuoDailyBriefScheduler": ["feishu", "read_only"],
    "FundAlertScheduler": ["feishu"],
    "AbaOpportunitiesScheduler": ["feishu", "business_db_write"],
    "InventoryTurnoverSnapshotScheduler": ["business_db_write"],
    "MonthlyTurnoverSnapshotScheduler": ["business_db_write"],
    "BiSidebarSnapshotScheduler": ["business_db_write"],
    "OrphanNodeCleanupScheduler": ["process_control"],
    "NasHealthCheckScheduler": ["nas_write", "feishu"],
    "FundDataFreshnessCheck": ["feishu", "read_only"],
    "EmagOrderSync": ["business_db_write"],
    "AiAdviceScheduler": ["feishu", "business_db_write"],
    "NewArrivalCreateMorning": ["file_generation", "feishu", "business_db_write"],
    "NewArrivalCreateNight": ["file_generation", "feishu", "business_db_write"],
    "NewArrivalCreateNoon": ["file_generation", "feishu", "business_db_write"],
    "NewArrivalBackfill": ["file_generation", "business_db_write"],
    "StockGuardDaily": ["amazon_ads_write", "feishu", "business_db_write"],
    "StockAlertDailyScheduler": ["feishu", "business_db_write"],
    "StockForcePauseDailyScheduler": ["amazon_ads_write", "feishu", "business_db_write"],
    "PuhuoListingGradeSnapshotScheduler": ["business_db_write"],
    "MarginStockPredictScheduler": ["feishu", "business_db_write"],
    "BidRiskGuardScheduler": ["business_db_write"],
    "MorningRetryScheduler": ["amazon_ads_write", "business_db_write"],
    "LingxingListingTagSyncScheduler": ["business_db_write"],
    "LingxingProductTagSyncScheduler": ["business_db_write"],
    "PuhuoGradeActionDmScheduler": ["business_db_write"],
    "AdLowStockPauseScheduler": ["amazon_ads_write", "business_db_write"],
    "NewArrivalBidAdjustScheduler": ["amazon_ads_write", "business_db_write"],
    "AdStockRevivalScheduler": ["amazon_ads_write", "business_db_write"],
    "NegativeAuto3dScheduler": ["amazon_ads_write", "business_db_write"],
    "NegativeJp3dScheduler": ["amazon_ads_write", "business_db_write"],
    "JingpuAnalyzer": ["file_generation", "business_db_write"],
    "BackfillApplyDailyScheduler": ["amazon_ads_write", "business_db_write"],
    "FundWeeklyReportScheduler": ["feishu", "file_generation"],
    "WeeklyAnalyzer": ["feishu", "file_generation", "business_db_write"],
    "AutoPromoteScheduler": ["amazon_ads_write", "business_db_write"],
    "DevTargetSyncScheduler": ["feishu", "business_db_write"],
    "PhLeadtimeSnapshotScheduler": ["business_db_write"],
    "A85CopilotScheduler": ["business_db_write"],
    "A85CopilotSummaryScheduler": ["feishu", "business_db_write"],
    "A85OptimizerScheduler": ["amazon_ads_write", "business_db_write"],
    "A85ApprovalScheduler": ["amazon_ads_write", "business_db_write"],
}


WINDOWS_RISK_BY_NAME: Dict[str, List[str]] = {
    "MWKJ2_DailyBackup": ["nas_write"],
    "MWKJ2_PM2_MorningCheck": ["process_control", "feishu"],
}

RETIRED_CUTOVER_DECISIONS: Dict[str, Dict[str, Any]] = {
    "每日美工图片同步": {
        "decision": "retire-task",
        "approvedBy": "user-chat",
        "approvedAt": "2026-06-09",
        "retireReason": (
            "用户确认“不要管他”: 旧项目只保留该 Windows Task 的状态监控清单, "
            "仓库内没有可迁移的执行实现; Route C cutover 不再包装或迁移该任务。"
        ),
        "evidenceSummary": (
            "Only routes.js WINTASK_REGISTRY records the task name/label/schedule; "
            "no Actions.Execute/Actions.Arguments or runner file was found in the legacy project."
        ),
    }
}


PM2_LEGACY_RUNNER_BY_NAME: Dict[str, str] = {
    "ProductOpportunityScheduler": "routes.js startProductOpportunityScheduler -> runProductOpportunityWatchBatch() + scripts/product_opportunity_daily.py",
    "FbaSyncScheduler": "routes.js startFbaSyncScheduler -> ensureFbaData()",
    "A92BidBoostScheduler": "routes.js startA92BidBoostScheduler -> scripts/a92_bid_boost_exposed_no_conversion.py",
    "MonitorScheduler": "routes.js startMonitoringScheduler -> updateNewProductMonitoring() + new_arrival_notify.js",
    "MonitorEveningScheduler": "routes.js startMonitoringEveningScheduler -> updateNewProductMonitoring()",
    "AnomalyScheduler": "routes.js startAnomalyScheduler -> scripts/anomaly_daily.py",
    "RecordBreakerScheduler": "routes.js startRecordBreakerScheduler -> scripts/record_breaker.py",
    "RecordBreakerAllScheduler": "routes.js startRecordBreakerAllScheduler -> scripts/record_breaker_all.py",
    "RecordBreakerBaselineScheduler": "routes.js startRecordBreakerBaselineScheduler -> scripts/record_status_weekly.py",
    "BusinessOverviewScheduler": "routes.js startBusinessOverviewScheduler -> scripts/business_overview_daily.py",
    "PuhuoDailyBriefScheduler": "routes.js startPuhuoDailyBriefScheduler -> scripts/puhuo_daily_brief.py",
    "FundAlertScheduler": "fund_alert.js startFundAlertScheduler -> checkAndAlert()",
    "AbaOpportunitiesScheduler": "routes.js startAbaOpportunitiesScheduler -> scripts/aba_opportunities_daily.py",
    "InventoryTurnoverSnapshotScheduler": "routes.js startInventoryTurnoverSnapshotScheduler -> runInventoryTurnoverSnapshotOnce()",
    "MonthlyTurnoverSnapshotScheduler": "routes.js startInventoryTurnoverSnapshotScheduler -> runMonthlyTurnoverBreakdownSnapshotOnce()",
    "BiSidebarSnapshotScheduler": "routes.js startBiSidebarSnapshotScheduler -> runBiSidebarSnapshotOnce()",
    "OrphanNodeCleanupScheduler": "routes.js startOrphanCleanupScheduler -> scripts/cleanup_orphan_nodes.py",
    "NasHealthCheckScheduler": "routes.js startNasHealthCheckScheduler -> scripts/nas_auth_ensure.js + scripts/nas_mirror_replay_pending.py",
    "FundDataFreshnessCheck": "routes.js startFundDataFreshnessScheduler -> runFundDataFreshnessCheckOnce()",
    "EmagOrderSync": "routes.js startEmagOrderSyncScheduler -> scripts/emag_order_sync.py",
    "AiAdviceScheduler": "routes.js startAiAdviceScheduler -> scripts/ai_advice_daily.py",
    "NewArrivalCreateMorning": "routes.js startNewArrivalCreateScheduler -> maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalCreateNight": "routes.js startNewArrivalCreateScheduler -> maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalCreateNoon": "routes.js startNewArrivalCreateScheduler -> maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalBackfill": "routes.js startNewArrivalCreateScheduler -> maiweiautoSP/run_daily_new_arrival_backfill.ps1",
    "StockGuardDaily": "routes.js startStockGuardDailyScheduler -> runStockGuardDailyOnce() + scripts/ops_proposal_store.js --import-stock-pause-log-date",
    "StockAlertDailyScheduler": "routes.js startStockAlertDailyScheduler -> scripts/stock_alert_daily.py",
    "StockForcePauseDailyScheduler": "routes.js startStockForcePauseDailyScheduler -> scripts/stock_force_pause_daily.py",
    "PuhuoListingGradeSnapshotScheduler": "routes.js startPuhuoListingGradeSnapshotScheduler -> scripts/puhuo_listing_grade_snapshot.py",
    "MarginStockPredictScheduler": "routes.js startMarginStockPredictScheduler -> scripts/margin_stock_predict_daily.py",
    "BidRiskGuardScheduler": "routes.js startBidRiskGuardScheduler -> scripts/bid_risk_guard_daily.py",
    "MorningRetryScheduler": "routes.js startMorningRetryScheduler -> scripts/morning_retry.py",
    "LingxingListingTagSyncScheduler": "routes.js startLingxingListingTagSyncScheduler -> scripts/lingxing_listing_tag_sync.py",
    "LingxingProductTagSyncScheduler": "routes.js startLingxingProductTagSyncScheduler -> scripts/lingxing_product_tag_sync.py",
    "PuhuoGradeActionDmScheduler": "routes.js startPuhuoGradeActionDmScheduler -> scripts/_dm_puhuo_grade_actions_20260615.py",
    "MonitorGapBackfillScheduler": "routes.js startMonitorGapBackfillScheduler -> scripts/_backfill_monitor_from_listing.py",
    "AdLowStockPauseScheduler": "routes.js startAdLowStockPauseScheduler -> scripts/ad_low_stock_pause.py",
    "NewArrivalBidAdjustScheduler": "routes.js startNewArrivalBidAdjustScheduler -> scripts/new_arrival_bid_adjust_daily.py",
    "AdStockRevivalScheduler": "routes.js startAdStockRevivalScheduler -> scripts/ad_stock_revival_check.py",
    "NegativeAuto3dScheduler": "routes.js startNegativeAuto3dScheduler -> scripts/negative_auto_3d.py",
    "NegativeJp3dScheduler": "routes.js startNegativeJp3dScheduler -> scripts/negative_jp_3d.py",
    "MonitorBackfillScheduler": "routes.js startMonitorBackfillScheduler -> fill monitor product_name/image_url",
    "JingpuAnalyzer": "routes.js startJingpuAnalyzerScheduler -> maiweiautoSP/run_weekly_analyzer.ps1",
    "BackfillApplyDailyScheduler": "routes.js startBackfillApplyDailyScheduler -> scripts/backfill_apply_monday.py",
    "FundWeeklyReportScheduler": "fund_alert.js startFundWeeklyReportScheduler -> weekly fund card",
    "WeeklyAnalyzer": "routes.js startWeeklyAnalyzerScheduler -> maiweiautoSP/run_weekly_analyzer.ps1",
    "AutoPromoteScheduler": "routes.js startAutoPromoteScheduler -> scripts/_promote_auto_to_exact.py",
    "DevTargetSyncScheduler": "routes.js startDevTargetSyncScheduler -> scripts/fetch_dev_target_weekly.py",
    "PhLeadtimeSnapshotScheduler": "routes.js startPhLeadtimeSnapshotScheduler -> scripts/fetch_dev_daily_series.py + scripts/ops_proposal_store.js --import-ph-leadtime-date",
    "A85CopilotScheduler": "routes.js startA85CopilotScheduler -> scripts/a85_copilot/daily_loop.py + scripts/a85_copilot/sentinel.py",
    "A85CopilotSummaryScheduler": "routes.js startA85CopilotSummaryScheduler -> scripts/a85_copilot/daily_summary.py",
    "A85OptimizerScheduler": "routes.js startA85OptimizerScheduler -> scripts/a85_copilot/sentinel.py + scripts/ads_api/update_bid.py",
    "A85ApprovalScheduler": "routes.js startA85ApprovalScheduler -> scripts/a85_copilot/auto_execute.py --go --build-dm-only",
}


WINDOWS_LEGACY_RUNNER_BY_NAME: Dict[str, str] = {
    "MWKJ2_DailyBackup": "Windows Task Scheduler -> scripts/daily_backup.ps1",
    "MWKJ2_PM2_MorningCheck": "Windows Task Scheduler -> scripts/morning_self_check.js",
    "每日美工图片同步": "Windows Task Scheduler -> legacy artwork image sync",
    "每天9点自动创建new新品表": "Windows Task Scheduler disabled rollback -> maiweiautoSP/run_daily_new_arrival_create.ps1",
    "每天23点自动创建new新品表（晚批）": "Windows Task Scheduler disabled rollback -> maiweiautoSP/run_daily_new_arrival_create.ps1",
    "每周一分析广告": "Windows Task Scheduler -> scripts/aba_analyze.py",
    "每周广告备份到G盘": 'Windows Task Scheduler -> robocopy "H:\\亚马逊\\每周广告" "G:\\亚马逊\\每周广告" /MIR',
}


ECOSYSTEM_APPS: List[Dict[str, Any]] = [
    {
        "name": "pm2.mwkj2",
        "label": "Legacy mwkj2 Express app and embedded schedulers",
        "source": "pm2-process",
        "legacy_runner": "ecosystem.config.js app mwkj2 -> app.js",
        "schedule": "always-on",
        "portal_stage": "legacy-active",
        "risks": ["feishu", "amazon_ads_write", "business_db_write", "nas_write"],
    },
    {
        "name": "pm2.mwkj2-event",
        "label": "Legacy Feishu inbox ingest",
        "source": "pm2-process",
        "legacy_runner": "scripts/feishu_inbox_ingest.js",
        "schedule": "always-on",
        "portal_stage": "legacy-active",
        "risks": ["feishu", "business_db_write"],
    },
    {
        "name": "pm2.mwkj2-confirm-worker",
        "label": "Legacy Feishu confirm worker",
        "source": "pm2-process",
        "legacy_runner": "scripts/feishu_confirm_worker.js",
        "schedule": "always-on",
        "portal_stage": "legacy-active",
        "risks": ["feishu", "amazon_ads_write", "business_db_write"],
    },
]


BASE_CUTOVER_STEPS = [
    "Identify the exact legacy PM2 process or Windows Task that currently performs real execution.",
    "Run the portal dry-run endpoint and verify the row appears in /api/mwkj2-tasks/executions and /api/tasks* monitor views.",
    "Compare portal dry-run output/metadata with legacy task output for the same shop/date/input.",
    "Disable the legacy real runner before enabling any portal real execution path.",
    "Enable only one portal task at a time, then watch task_executions, Feishu, Amazon Ads, and NAS side effects.",
]


RISK_CUTOVER_STEPS: Dict[str, List[str]] = {
    "feishu": [
        "Confirm the legacy sender is stopped or its env switch is false before enabling portal Feishu sends.",
        "Send first portal message to a test recipient or dry-run sink and capture the message payload.",
    ],
    "amazon_ads_write": [
        "Keep Amazon Ads calls dry-run until campaign/bid/pause payloads are reviewed per shop.",
        "After cutover, check Ads change history to confirm exactly one writer performed the operation.",
    ],
    "nas_write": [
        "Verify NAS mount/path permissions from the portal service account.",
        "Write first portal output to a test directory before production path cutover.",
    ],
    "business_db_write": [
        "Confirm write tables and idempotency keys before allowing portal writes.",
        "Check duplicate rows before and after the first real portal run.",
    ],
    "file_generation": [
        "Compare generated files with legacy output for headers, row ordering, and formatting.",
        "Keep generated files local/temp until users approve the new output.",
    ],
}

DECISION_RISKS = {"feishu", "amazon_ads_write", "nas_write"}


def _base_item(
    *,
    name: str,
    label: str,
    source: str,
    legacy_runner: str,
    portal_stage: str,
    risks: Iterable[str],
    schedule: Optional[str] = None,
    env_switch: Optional[str] = None,
    feature: Optional[str] = None,
) -> Dict[str, Any]:
    risk_list = sorted(set(risks or ["read_only"]))
    return {
        "name": name,
        "label": label,
        "source": source,
        "legacy_runner": legacy_runner,
        "portal_stage": portal_stage,
        "schedule": schedule,
        "env_switch": env_switch,
        "feature": feature,
        "risks": risk_list,
        "risk_labels": {risk: RISK_LABELS.get(risk, risk) for risk in risk_list},
        "portal_real_execution_enabled": False,
        "portal_dry_run_available": True,
    }


def _legacy_scheduler_items() -> List[Dict[str, Any]]:
    from mwkj2_api.scheduler_router import PM2_TASKS_REGISTRY, WINTASK_REGISTRY

    items: List[Dict[str, Any]] = []
    for task in PM2_TASKS_REGISTRY:
        name = task["name"]
        items.append(
            _base_item(
                name=name,
                label=task.get("label") or name,
                source="pm2-scheduler",
                legacy_runner=PM2_LEGACY_RUNNER_BY_NAME.get(
                    name,
                    "mwkj2 app.js/routes.js embedded scheduler",
                ),
                portal_stage="legacy-active",
                schedule=task.get("schedule"),
                env_switch=task.get("env"),
                risks=PM2_RISK_BY_NAME.get(name, ["business_db_write"]),
            )
        )
    for task in WINTASK_REGISTRY:
        name = task["name"]
        retirement_decision = RETIRED_CUTOVER_DECISIONS.get(name)
        item = _base_item(
            name=name,
            label=task.get("label") or name,
            source="windows-task",
            legacy_runner=WINDOWS_LEGACY_RUNNER_BY_NAME.get(name, "Windows Task Scheduler"),
            portal_stage="retired" if retirement_decision else "legacy-active",
            schedule=task.get("schedule"),
            risks=["read_only"] if retirement_decision else WINDOWS_RISK_BY_NAME.get(name, ["process_control"]),
        )
        if retirement_decision:
            item["retired_from_cutover"] = True
            item["retirement_decision"] = dict(retirement_decision)
        items.append(item)
    return items


def _ecosystem_items() -> List[Dict[str, Any]]:
    return [_base_item(**item) for item in ECOSYSTEM_APPS]


def list_registry(
    *,
    source: Optional[str] = None,
    risk: Optional[str] = None,
    stage: Optional[str] = None,
    q: Optional[str] = None,
) -> List[Dict[str, Any]]:
    items = _ecosystem_items() + _legacy_scheduler_items()
    if source:
        items = [item for item in items if item["source"] == source]
    if risk:
        items = [item for item in items if risk in item["risks"]]
    if stage:
        items = [item for item in items if item["portal_stage"] == stage]
    if q:
        needle = q.lower()
        items = [
            item for item in items
            if needle in item["name"].lower()
            or needle in str(item.get("label") or "").lower()
            or needle in str(item.get("feature") or "").lower()
        ]
    return sorted(items, key=lambda item: (item["source"], item["name"]))


def registry_summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_source = Counter(item["source"] for item in items)
    by_stage = Counter(item["portal_stage"] for item in items)
    by_risk: Counter[str] = Counter()
    for item in items:
        by_risk.update(item["risks"])
    return {
        "total": len(items),
        "by_source": dict(sorted(by_source.items())),
        "by_stage": dict(sorted(by_stage.items())),
        "by_risk": dict(sorted(by_risk.items())),
        "real_execution_enabled": 0,
    }


def _names(items: Iterable[Dict[str, Any]]) -> List[str]:
    return sorted(item["name"] for item in items)


def _risk_counts(items: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    counts: Counter[str] = Counter()
    for item in items:
        counts.update(item["risks"])
    return dict(sorted(counts.items()))


def cutover_readiness_report(items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    registry_items = list(items if items is not None else list_registry())
    dry_run_items = [item for item in registry_items if item.get("portal_dry_run_available")]
    safe_now_items = [
        item for item in registry_items
        if item.get("portal_stage") == "safe-file-generation"
        and set(item.get("risks") or []) <= {"file_generation"}
        and not item.get("portal_real_execution_enabled")
    ]
    decision_items = [
        item for item in registry_items
        if DECISION_RISKS & set(item.get("risks") or [])
    ]
    blocked_real_items = [
        item for item in registry_items
        if not item.get("portal_real_execution_enabled")
    ]
    summary = registry_summary(registry_items)
    summary.update(
        {
            "dry_run_available": len(dry_run_items),
            "safe_now": len(safe_now_items),
            "requires_decision": len(decision_items),
            "blocked_real_execution": len(blocked_real_items),
        }
    )
    return {
        "summary": summary,
        "safe_now": {
            "count": len(safe_now_items),
            "names": _names(safe_now_items),
            "items": safe_now_items,
            "next_action": "Use these file-generation paths in dry-run/file-compare mode; no legacy runner needs to be stopped because they do not perform real external writes.",
        },
        "requires_decision": {
            "count": len(decision_items),
            "names": _names(decision_items),
            "risk_counts": _risk_counts(decision_items),
            "items": decision_items,
            "decision_risks": sorted(DECISION_RISKS),
            "next_action": "Pick exactly one task, stop its legacy PM2/Windows runner first, then validate portal dry-run before any real execution is enabled.",
        },
        "blocked_real_execution": {
            "count": len(blocked_real_items),
            "names": _names(blocked_real_items),
            "risk_counts": _risk_counts(blocked_real_items),
            "items": blocked_real_items,
            "next_action": "All real execution remains disabled in portal until a single-task cutover is approved and verified.",
        },
    }


def find_registry_item(name: str) -> Optional[Dict[str, Any]]:
    normalized = str(name or "").strip().lower()
    if not normalized:
        return None
    for item in list_registry():
        if item["name"].lower() == normalized or str(item.get("feature") or "").lower() == normalized:
            return item
    return None


def cutover_checklist(name: str) -> Dict[str, Any]:
    item = find_registry_item(name)
    risks = item["risks"] if item else []
    steps = list(BASE_CUTOVER_STEPS)
    for risk in risks:
        steps.extend(RISK_CUTOVER_STEPS.get(risk, []))
    return {
        "task": item,
        "known": item is not None,
        "risks": risks,
        "steps": steps,
        "requires_user_decision": item is None or any(
            risk in risks for risk in ("feishu", "amazon_ads_write", "nas_write")
        ),
    }


def dry_run_cutover_context(task_name: str, feature: Optional[str] = None) -> Dict[str, Any]:
    checklist = cutover_checklist(task_name)
    if checklist["known"] or not feature:
        return checklist
    feature_checklist = cutover_checklist(feature)
    return feature_checklist if feature_checklist["known"] else checklist
