from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Dict, List, Optional

from config import config


JOB_ID_TODO_DAILY_DIGEST = "todo_daily_digest"
JOB_ID_PUHUO_COHORT_DAILY = "puhuo_cohort_daily_report"
JOB_ID_PRODUCT_OPS_AI_SCAN = "product_ops_ai_scan"
JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN = "product_ops_artwork_request_scan"
JOB_ID_PRODUCT_OPS_AI_BED_UPLOAD = "product_ops_ai_bed_upload"
JOB_ID_LISTING_ARTWORK_AUTOQUEUE = "listing_artwork_autoqueue"
JOB_ID_LISTING_ARTWORK_DEADLINE = "listing_artwork_deadline"
JOB_ID_LISTING_MASTER_BACKFILL = "listing_master_backfill"
JOB_ID_LISTING_ARTWORK_AUTOFILL = "listing_artwork_autofill"
JOB_ID_LISTING_ARTWORK_UPLOAD_RETRY = "listing_artwork_upload_retry"
JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR = "listing_artwork_image_mirror"
JOB_ID_AI_SOURCING_WEEKLY = "ai_sourcing_weekly"
JOB_ID_AI_DAILY_RADAR = "ai_daily_radar"
JOB_ID_LISTING_SPIKE_RADAR = "listing_spike_radar"
JOB_ID_LISTING_IMAGE_OPT_RADAR = "listing_image_opt_radar"
JOB_ID_LISTING_SCHEMA_REFRESH = "listing_schema_refresh"
JOB_ID_LISTING_SUBMISSION_RECHECK = "listing_submission_recheck"
JOB_ID_LISTING_GOLDEN_SAMPLER = "listing_golden_sampler"
JOB_ID_LISTING_IMAGE_IP_SCAN = "listing_image_ip_scan"
JOB_ID_STORE_ACL_SYNC = "store_acl_sync_from_business"
JOB_ID_LINGXING_MASTER_SYNC = "lingxing_master_sync"
JOB_ID_LISTING_ORPHAN_RECONCILE = "listing_orphan_reconcile"
JOB_ID_MWKJ2_ANNUAL_YOY_REFRESH = "mwkj2_annual_yoy_monthly_refresh"
JOB_ID_MWKJ2_PH_LISTING_LEADTIME_SNAPSHOT = "mwkj2_ph_listing_leadtime_snapshot"
JOB_ID_MWKJ2_PH_DIAGNOSTIC_PRECOMPUTE = "mwkj2_ph_diagnostic_precompute"
JOB_ID_PUHUO_WEEKLY_PROFIT_SNAPSHOT = "puhuo_weekly_profit_snapshot"
JOB_ID_MWKJ2_DENSITY_SNAPSHOT = "mwkj2_density_daily_snapshot"
JOB_ID_RESTOCK_ALERT_PUSH = "restock_alert_push"
JOB_ID_LIFECYCLE_REBUILD = "product_lifecycle_rebuild"
JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL = "erp_purchase_plans_incremental_sync"
JOB_ID_ERP_PURCHASE_PLANS_BACKFILL = "erp_purchase_plans_recent_backfill"
JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL = "erp_purchase_orders_incremental_sync"
JOB_ID_ERP_PURCHASE_ORDERS_BACKFILL = "erp_purchase_orders_recent_backfill"
JOB_ID_ERP_PRODUCT_INFO_SYNC = "erp_product_info_sync"
JOB_ID_PURCHASE_PLAN_SHEET_SYNC = "purchase_plan_sheet_sync"
JOB_ID_PW_LINGXING_RETRY = "pw_qc_lingxing_retry"
JOB_ID_PW_PENDING_MATCH_RETRY = "pw_pending_match_retry"
JOB_ID_PW_INBOUND_RETRY = "pw_inbound_lingxing_retry"
JOB_ID_PW_URGENCY_PROGRESS = "pw_urgency_progress"
JOB_ID_WEEKLY_FORECAST_RECALC = "weekly_forecast_actual_recalc"
JOB_ID_OPS_WEEKLY_FOCUS = "ops_weekly_focus"
JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL = "ops_opening_weekly_shortfall"
JOB_ID_OPS_PREANALYSIS = "ops_product_preanalysis"
JOB_ID_LISTING_COPY_GEN = "listing_copy_gen"
JOB_ID_LISTING_BULK_QUEUE = "listing_bulk_queue"
JOB_ID_SUPPLY_CHAIN_REGISTRATION = "supply_chain_registration"
JOB_ID_SUPPLY_CHAIN_ARCHIVE = "supply_chain_archive"
JOB_ID_SUPPLY_CHAIN_ARCHIVE_DAILY = "supply_chain_archive_daily"
JOB_ID_CLEARANCE_APPROVAL_SYNC = "procurement_clearance_approval_sync"
JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT = "clearance_bi_weekly_snapshot"


JOB_ID_AMZ_DAILY_SHEET_MORNING = "amz_daily_sheet_morning"
JOB_ID_AMZ_DAILY_SHEET_EVENING = "amz_daily_sheet_evening"
JOB_ID_AMZ_LISTING_WEEKLY_SCAN = "amz_listing_weekly_scan"
JOB_ID_AMZ_LISTING_WEEKLY_NOTIFY = "amz_listing_weekly_notify"
JOB_ID_AMZ_LISTING_WEEKLY_TEST = "amz_listing_weekly_test_dispatch"
JOB_ID_AMZ_LISTING_GROWTH_SCAN = "amz_listing_growth_scan"
JOB_ID_AMZ_LISTING_GROWTH_NOTIFY = "amz_listing_growth_notify"
JOB_ID_ATTENDANCE_BI_DAILY_SYNC = "attendance_bi_daily_sync"
JOB_ID_ATTENDANCE_BI_MORNING_SYNC = "attendance_bi_morning_sync"
JOB_ID_DATA_FRESHNESS_DAILY = "data_freshness_daily_check"
JOB_ID_DB_LONG_QUERY_WATCHDOG = "db_long_query_watchdog"
JOB_ID_OPS_LEDGER_DAILY = "ops_ledger_daily_collect"
JOB_ID_PUHUO_SUPPLY_TRACK = "puhuo_supply_track"
JOB_ID_PUHUO_SUPPLY_REMINDERS = "puhuo_supply_reminders"
JOB_ID_RESTOCK_CHAIN_DAILY = "restock_chain_daily"
JOB_ID_STOCK_EXCEPTION_SYNC = "stock_check_exception_sheet_sync"
JOB_ID_SUPPLIER_CATALOG_REFRESH = "supplier_catalog_auto_refresh"
JOB_ID_PURCHASE_NEGOTIATION_REFRESH = "purchase_negotiation_auto_refresh"


@dataclass(frozen=True)
class ManagedJobDefinition:
    job_id: str
    name: str
    module: str
    
    
    
    author: str
    description: str
    default_enabled: bool
    trigger_type: str
    interval_minutes: Optional[int] = None
    cron_day: Optional[str] = None
    cron_day_of_week: Optional[str] = None
    cron_hour: Optional[int] = None
    cron_minute: Optional[int] = None
    run_on_startup: bool = False
    max_instances: int = 1
    coalesce: bool = True
    misfire_grace_time: Optional[int] = None
    risk_level: str = "medium"
    
    
    manual_trigger: bool = False


def _section(*keys: str) -> dict:
    node = config
    for key in keys:
        if not isinstance(node, dict):
            return {}
        node = node.get(key) or {}
    return node if isinstance(node, dict) else {}


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def get_job_definitions() -> List[ManagedJobDefinition]:
    artwork_autoqueue = _section("listing", "artwork_autoqueue")
    master_backfill = _section("listing", "master_backfill")
    ai_sourcing = _section("listing", "ai_sourcing_weekly")
    ai_daily_radar = _section("listing", "ai_daily_radar")
    schema_refresh = _section("listing", "schema_refresh")
    submission_recheck = _section("listing", "submission_recheck")
    artwork_autofill = _section("listing", "artwork_autofill")
    artwork_cache_root = os.environ.get("LISTING_ARTWORK_FAILURE_CACHE_ROOT")
    if artwork_cache_root is None:
        artwork_cache_root = _section("listing", "artwork").get("failure_cache_root")
    golden_sampler = _section("listing", "golden_sampler")
    image_ip_scan_cfg = _section("listing", "image_ip_guard")
    spike_radar = _section("listing", "spike_radar")
    image_opt_radar = _section("listing", "image_opt_radar")
    store_acl = _section("stores", "acl_sync")
    restock_alert = _section("restock_alert")
    erp_purchase_incremental = _section("erp_purchase_plans", "incremental")
    erp_purchase_backfill = _section("erp_purchase_plans", "backfill")
    erp_order_incremental = _section("erp_purchase_orders", "incremental")
    erp_order_backfill = _section("erp_purchase_orders", "backfill")
    erp_product_info = _section("erp_product_info")
    purchase_plan_sheet = _section("purchase_plan_sheet")
    clearance_bi = _section("clearance_bi")
    amz_daily_sheet = _section("amz_daily_sheet")
    pw_lx_retry = _section("purchase_warehouse", "lingxing_retry")
    pw_inbound_retry = _section("purchase_warehouse", "inbound_retry")
    wf_recalc = _section("weekly_forecast", "recalc")
    copy_gen = _section("listing", "copy_gen")
    business_orders = _section("amz_business_orders")
    stock_check = _section("stock_check")
    stock_exception_sheet = _section("stock_check", "exception_sheet")

    return [
        ManagedJobDefinition(
            job_id=JOB_ID_ERP_PRODUCT_INFO_SYNC,
            name="领星组合配方同步",
            module="erp_product_info",
            author="marvinp-42",
            description="每天北京时间凌晨03:00批量读取组合产品完整详情，写业务库配方缓存；库存数量仍实时查询。支持管理页手动执行，同步失败保留已有配方，不在任务中建表。",
            default_enabled=bool(erp_product_info.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(erp_product_info.get("hour"), 3),
            cron_minute=_int(erp_product_info.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
            risk_level="db_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_STOCK_EXCEPTION_SYNC,
            name="批量库存-异常双表镜像",
            module="stock_check",
            author="marvinp-42",
            description="雅典娜每五分钟只读新品异常与亚马逊异常表，逐来源完整校验后独立原子替换镜像，一表失败不影响另一表。库存查询仅读镜像，失败保留该表上次成功数据。只在独立Scheduler运行，不写飞书或修改库存。",
            default_enabled=bool(stock_check.get("enabled", False)) and bool(stock_exception_sheet.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=max(1, _int(stock_exception_sheet.get("interval_minutes"), 5)),
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="db_write",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id="amz_business_orders_daily", name="企业买家订单·每日同步计划",
            module="amz_business_orders", author="403a",
            description="每日为所有正常授权店铺安排同步；首次30天，后续按更新时间增量。数据写业务MySQL，仅Scheduler执行。",
            default_enabled=bool(business_orders.get("enabled", True)), trigger_type="cron",
            cron_hour=_int(business_orders.get("hour"), 6), cron_minute=_int(business_orders.get("minute"), 30),
            misfire_grace_time=86400, manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id="amz_business_orders_dispatch", name="企业买家订单·分页执行",
            module="amz_business_orders", author="403a",
            description="每分钟调度，批次内配额到期即执行；新窗口最多7天，卖家/区域共享限流，逐页事务及断点续跑，失败不推进水位。",
            default_enabled=bool(business_orders.get("enabled", True)), trigger_type="interval",
            interval_minutes=1, manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id="amz_returns_monthly_enqueue", name="月度退货分析·建单",
            module="amz_returns", author="403a",
            description="每月 3 日为已配置店铺创建上月分析任务；店铺月份唯一，重复触发不重复计费。",
            default_enabled=False, trigger_type="cron", cron_day="3", cron_hour=9,
            cron_minute=0, misfire_grace_time=86400, manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id="amz_returns_dispatch", name="月度退货分析·断点执行",
            module="amz_returns", author="403a",
            description="每分钟执行一个持久化阶段，逐条校验与重试；可能调用付费模型及按发送总闸通知运营。仅 Scheduler 执行。",
            default_enabled=False, trigger_type="interval", interval_minutes=1,
            risk_level="high", manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PUHUO_COHORT_DAILY,
            name="铺货同期开售群日报",
            module="feishu",
            author="demo_technical875",
            description="北京时间每天08:45由运营总监向亚马逊铺货项目部发送昨日报；同开售月按月利润排名，保留日销售额/销量和两周环比。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=8,
            cron_minute=45,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ATTENDANCE_BI_MORNING_SYNC,
            name="飞书员工考勤晨间同步",
            module="attendance_bi",
            author="demo_technical875",
            description="北京时间每天09:30使用 IT-机器人读取当天考勤，早卡计入到岗；不在Web进程或启动时执行。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=9,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="medium",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ATTENDANCE_BI_DAILY_SYNC,
            name="飞书员工考勤每日同步",
            module="attendance_bi",
            author="demo_technical875",
            description="北京时间每天22:00由独立 scheduler 使用 IT-机器人回拉含当天最近七天考勤；管理员可立即补拉同一范围，不在启动时执行。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=22,
            cron_minute=0,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="medium",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_SUPPLY_CHAIN_ARCHIVE_DAILY,
            name="铺货归档每日日期目录",
            module="supply_chain",
            author="demo_technical875",
            description="北京时间每天00:00创建原H/R共享盘YYYYMMDD目录；启动时补建当天，保留已有文件，I图库不加日期。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=0,
            cron_minute=0,
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=86400,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_SUPPLY_CHAIN_ARCHIVE,
            name="铺货原表与SKU图片归档",
            module="supply_chain",
            author="demo_technical875",
            description="独立归档已确认原表和SKU图片到原H/R/I共享盘，保留校验、备份及失败重试；归档结果不阻塞领星录入。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            max_instances=1,
            run_on_startup=False,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_SUPPLY_CHAIN_REGISTRATION,
            name="寻源审核后领星自动录入",
            module="supply_chain",
            author="demo_technical875",
            description="原运营审核后从数据库快照和商品图执行风险检查、图片上传、供应商及产品录入、读回及失败补偿；不依赖NAS归档。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            max_instances=1,
            run_on_startup=False,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_BULK_QUEUE,
            name="Listing 批量建品持久队列",
            module="listing",
            author="demo_technical875",
            description="仅调度进程消费运营已确认批次；逐行执行、租约恢复与提交结果回查。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            max_instances=1,
            run_on_startup=False,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_TODO_DAILY_DIGEST,
            name="Todo 每日飞书推送",
            module="todo",
            author="marvinp-42",  
            description="工作日 08:30 推送今日待办和逾期事项。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="mon-fri",
            cron_hour=8,
            cron_minute=30,
            misfire_grace_time=600,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PRODUCT_OPS_AI_SCAN,
            name="【旧任务】Product Ops AI 扫描（不要启用）",
            module="product_ops",
            author="marvinp-42",
            description="旧混合任务:包含新 SKU 基线、旧 waiting_input 重评、卡死 generating 回收和图床镜像。仅保留兜底,日常不要启用。",
            default_enabled=False,
            trigger_type="interval",
            interval_minutes=5,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="ai_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN,
            name="Product Ops 作图需求 AI 套图",
            module="product_ops",
            author="marvinp-42",
            description="新任务:只扫描 cutoff 后运营发布的「要作图」需求,命中 SKU 入列;可选自动调用 AI 出图。",
            default_enabled=False,
            trigger_type="interval",
            interval_minutes=5,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="ai_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PRODUCT_OPS_AI_BED_UPLOAD,
            name="Product Ops AI 套图图床上传",
            module="product_ops",
            author="marvinp-42",
            description="独立后处理 worker:批量上传已生成的 Product Ops AI 套图到图床,不占用 AI 作图 worker。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="external_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ARTWORK_AUTOQUEUE,
            name="Listing 新品美工入队",
            module="listing",
            author="demo_technical875",
            description="扫描领星上传事件，为缺失美工任务的 SKU 建立待确认或待分配记录。",
            default_enabled=bool(artwork_autoqueue.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(artwork_autoqueue.get("interval_minutes"), 10),
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ARTWORK_DEADLINE,
            name="铺货作图确认到期移交",
            module="listing",
            author="demo_technical875",
            description="管理员启用后，每五分钟处理新到期的未确认铺货；历史逾期仅经管理员逐项确认后处理。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=5,
            run_on_startup=False,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_MASTER_BACKFILL,
            name="Listing 主数据缺行补全",
            module="listing",
            author="demo_technical875",
            description=(
                "把领星 productList 有、listing_product_master 没有的 SKU 插进 master"
                "（只插不更），并刷新改过品名的旧缓存。缺行的 SKU 在运营工作台搜不到。"),
            default_enabled=bool(master_backfill.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(master_backfill.get("interval_minutes"), 10),
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AI_SOURCING_WEEKLY,
            name="AI选品每周ABA同款扫描",
            module="listing",
            author="demo_technical875",
            description="每周读取 UK ABA 上周前100关键词，抓 Amazon 前20商品并回填1688同款供应商候选。",
            default_enabled=bool(ai_sourcing.get("enabled", True)),
            trigger_type="cron",
            cron_day_of_week="mon",
            cron_hour=7,
            cron_minute=0,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AI_DAILY_RADAR,
            name="AI选品今日推荐(每日不重样)",
            module="listing",
            author="demo_technical875",
            description="每日从选品池 + 组合生成器滚动出单品/组合「今日推荐」,近30天不重复,排除已认领/已弃用。只读现有池子做轮换,不调外部 API;新品流入依赖每周 ABA 扫描 + 按需深采。",
            default_enabled=bool(ai_daily_radar.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(ai_daily_radar.get("hour"), 6),
            cron_minute=_int(ai_daily_radar.get("minute"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_SPIKE_RADAR,
            name="AI选品爆款突刺雷达(自有销量)",
            module="listing",
            author="demo_technical875",
            description="每日扫自有在售 listing 找销量突刺(昨日≥3件且≥3×30日均量),MiniMax 归纳驱动因子(热浪/节日/事件)并推演相邻品类+提前1-2个月该布局的下一波;结果进 AI 选品「爆款信号」卡。零外部额度(SQL+MiniMax);扩挖入池花 RapidAPI 额度,只由运营手动触发。",
            default_enabled=bool(spike_radar.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(spike_radar.get("hour"), 7),
            cron_minute=_int(spike_radar.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="ai_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_IMAGE_OPT_RADAR,
            name="二次优化雷达(广告有流量却零成交)",
            module="listing",
            author="demo_technical875",
            description=(
                "每日扫新品上架早期表现:UK 上架 7 天 / AU 上架 15 天仍 0 单,"
                "**且同窗口广告正常在跑**(有曝光)的产品打标签,结果显示在运营工作台产品列表上。"
                "「广告正常」是关键前提 —— 没投广告的不出单是流量问题,修图没用(实测能挡掉 72% 噪音)。"
                "再按点击率分两档:曝光够但 CTR<0.3% = 主图该重做;CTR 正常却 0 成交 = 详情页/价格问题。"
                "只写自己的 flag 表,不碰 listing、不碰广告、不自动派单。"
            ),
            default_enabled=bool(image_opt_radar.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(image_opt_radar.get("hour"), 8),
            cron_minute=_int(image_opt_radar.get("minute"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_SCHEMA_REFRESH,
            name="Listing schema 保鲜(AU/UK/DE)",
            module="listing",
            author="demo_technical875",
            description="每日 force_refresh AU/UK/DE 常用 PT 的 SP-API schema,后台预热缓存 + 当天感知 Amazon 改枚举(如 count→Count),让运营建 listing 时拿到的字段口径永远新鲜。只读 definitions(GET),不写 listing。",
            default_enabled=bool(schema_refresh.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(schema_refresh.get("hour"), 5),
            cron_minute=_int(schema_refresh.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_SUBMISSION_RECHECK,
            name="Listing 提交后回查",
            module="listing",
            author="demo_technical875",
            description=(
                "每小时分批跟进真实提交过的 Listing，每轮最多 150 条；提交满 2 小时开始，"
                "近 7 天未可售商品每小时回查，其余历史提交每日回查，积压按最久未查顺序处理。"
                "自动保存 ASIN、回查状态及去重过程节点，时间为实际观察时间；不会补造历史可售日期。"
                "缺失告警保留 50 小时宽限，相同问题不重复通知。仅调用 Amazon GET，"
                "查询失败保留已确认详情；不改原提交口径，不在启动或任务中执行 DDL。"
            ),
            default_enabled=bool(submission_recheck.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(submission_recheck.get("interval_minutes"), 60),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ARTWORK_AUTOFILL,
            name="美工出图后自动补图",
            module="listing",
            author="demo_technical875",
            description=(
                "扫「已建成但缺主图(回查判定 awaiting_image)且美工已出图」的 listing,"
                "按美工上传顺序补图:第 1 张主图、其余依次副图,走增量 PATCH 不碰其它属性。"
                "治的是「先建无图链接、之后补图转正」的最后一公里 —— 原来要人手动点"
                "「重跑待补图行」,而且那条路是整行重跑一次完整 PUT。"
                "★ 有没有主图只认 Catalog Items 的 images[].variant 有没有 MAIN;"
                "getListingsItem 的 attributes 对缺图 listing 会一直返回 0 张图,用它判会反复重推。"
                "★ 双闸默认全关:enabled 决定注不注册,submit 决定真推还是只 dry-run。"
                "每条推之前先跑 VALIDATION_PREVIEW,不 VALID 不推。"
            ),
            default_enabled=bool(artwork_autofill.get("enabled", False)),
            trigger_type="interval",
            interval_minutes=_int(artwork_autofill.get("interval_minutes"), 120),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ARTWORK_UPLOAD_RETRY,
            name="历史美工缓存交付恢复",
            module="listing",
            author="demo_technical875",
            description="仅独立调度进程恢复历史缓存的本地交付；每轮最多5批，失败按5至60分钟退避，资料冲突转人工核对。",
            default_enabled=bool(str(artwork_cache_root or "").strip()),
            trigger_type="interval",
            interval_minutes=5,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR,
            name="美工本地图片后台镜像",
            module="listing",
            author="demo_technical875",
            description="已本地交付图片每分钟最多5张单次上传Superbed；失败5至60分钟退避，不改交付、绩效或业务URL。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_IMAGE_IP_SCAN,
            name="产品图侵权扫描",
            module="listing",
            author="demo_technical875",
            description=(
                "用视觉模型扫美工图里的第三方知识产权:别家品牌 logo、动漫/影视角色、"
                "真实名人肖像、奢侈品标志性花纹、带别家店铺水印的盗图。"
                "治的是文案商标红标**看不见的那一半** —— 培训材料《侵权——导致店铺停用案例》里"
                "大半的处罚文案一个字都不沾(某雷鬼明星的脸被做进主图背景、"
                "3M/Barbie/Marshall/Harley-Davidson/Titleist/Pirelli 的标印在产品上),"
                "最重的一档是店铺直接停用。"
                "★ 结果落表,产品看板只读表 —— 视觉模型一次几秒,绝不能挂在请求路径上"
                "(2026-07-23 全站卡死事故的根因)。"
                "★ 按图片指纹去重:美工没换图就不重扫。"
                "★ 用 Gemini 不用 MiniMax:实测 MiniMax-M2.7-Highspeed 看不见图,"
                "对结构化提问一律回空命中,等于一个永远说「干净」的检查。"
            ),
            default_enabled=bool((image_ip_scan_cfg.get("scan") or {}).get("enabled", False)),
            trigger_type="cron",
            cron_hour=_int((image_ip_scan_cfg.get("scan") or {}).get("hour"), 4),
            cron_minute=_int((image_ip_scan_cfg.get("scan") or {}).get("minute"), 20),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_GOLDEN_SAMPLER,
            name="黄金模板采集(AU/UK/DE)",
            module="listing",
            author="demo_technical875",
            description="每周从我们自己 AU/UK/DE 线上正确 listing 反采真实 attributes,聚合成每个 (PT×站点) 的黄金模板(FBA 码/价格子键/枚举值/必填),前端建 listing 时优先套用。每 PT 采满即停,已铺满几乎零新增调用;只读 SP-API GET,不写 listing。",
            default_enabled=bool(golden_sampler.get("enabled", True)),
            trigger_type="cron",
            cron_day_of_week=str(golden_sampler.get("day_of_week") or "sun"),
            cron_hour=_int(golden_sampler.get("hour"), 3),
            cron_minute=_int(golden_sampler.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_STORE_ACL_SYNC,
            name="店铺 ACL 同步",
            module="stores",
            author="marvinp-42",
            description="每日从业务库店铺负责人关系同步 user_store_acl。",
            default_enabled=bool(store_acl.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(store_acl.get("hour"), 6),
            cron_minute=_int(store_acl.get("minute"), 0),
            misfire_grace_time=1800,
            risk_level="acl_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_DATA_FRESHNESS_DAILY,
            name="数据新鲜度每日巡检",
            module="data_freshness",
            author="xhc405-maker",
            description="北京时间每天08:30只读检查考核链路关键表(sale_all/sp_report_daily/ad_bid_tier_snapshot_v2等)最新数据时间；停更或查询失败按 config.data_freshness.alert_receive_id 发飞书告警,未配置收件人只写日志。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=8,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_read",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_DB_LONG_QUERY_WATCHDOG,
            name="业务库长查询看门狗",
            module="db_watchdog",
            author="xhc405-maker",
            description="每5分钟只读查业务库 processlist,单条语句跑超过 config.db_watchdog.long_query_seconds(默认300秒)就按 alert_receive_id 发飞书告警;同来源同类语句1小时内只报一次;只告警不KILL,未配置收件人只写日志。仅生产 scheduler 进程注册。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=5,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="external_read",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_OPS_LEDGER_DAILY,
            name="响应账本每日采集",
            module="ops_ledger",
            author="xhc405-maker",
            description="北京时间每天09:15把铺货预警需介入名单与备货缺货信号采集成响应工单(ops_ledger_tickets),并按谈话留痕/payload_json侦测响应状态;只写本表,不发任何消息。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=9,
            cron_minute=15,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_read",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PUHUO_SUPPLY_TRACK,
            name="备货执行跟踪-每日任务",
            module="restock_board",
            author="403a",
            description="北京时间8:45–18:00每15分钟看一次：当天铺货备货建议快照到了、今天还没跑成功，就把建议、补货预警和断货品变成补货任务，并从ERP采购、飞书发货审批、FBA库存认进度（只读业务库，只写restock_track_*表，不发任何消息）；12:00仍无快照记一条「建议未生成」，到了补跑。阶段1默认关闭，验收后再开；手动触发会立刻重跑一遍，结果一致。",
            default_enabled=False,
            trigger_type="interval",
            interval_minutes=15,
            max_instances=1,
            coalesce=True,
            
            misfire_grace_time=600,
            run_on_startup=False,
            risk_level="db_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_RESTOCK_CHAIN_DAILY,
            name="补货链路-每日计算",
            module="restock_chain",
            author="xhc405-maker",
            description="北京时间每天12:30：读最新铺货建议快照、物流台账与FBA收货流水（近30天门到可售P80，不足放宽90天再回落参数）、采购单收货时间（采购周期建议）和去年销量（节日判定，判过不重查），算出每个产品的推荐渠道与最晚下单/发货日。只读业务库，只写restock_chain_*表和备货任务的chain_*三列，不改任何期限、不发消息。验收后再开。",
            default_enabled=False,
            trigger_type="cron",
            cron_hour=12,
            cron_minute=30,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            run_on_startup=False,
            risk_level="db_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PUHUO_SUPPLY_REMINDERS,
            name="备货跟踪-工作日自动提醒",
            module="restock_board",
            author="403a",
            description="工作日10:00–18:00每15分钟检查，须在备货跟踪的提醒设置预览后开启；仅当天任务更新成功后发送，限试点店铺和收件人授权范围。使用演示人员049的智能助手，每人每天汇总一次；明确失败最多三次，结果不确定不自动重发。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=15,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
            run_on_startup=False,
            risk_level="external_write",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_MWKJ2_ANNUAL_YOY_REFRESH,
            name="mwkj2 年度同比月度缓存",
            module="mwkj2",
            author="xhc405-maker",
            description="每月 1 号和 6 号刷新年度同比缓存表；页面仅读取缓存，不在访问时直连领星。",
            default_enabled=True,
            trigger_type="cron",
            cron_day="1,6",
            cron_hour=7,
            cron_minute=20,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_read",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_MWKJ2_DENSITY_SNAPSHOT,
            name="铺货销售密度每日快照",
            module="mwkj2", author="demo_technical875",
            description="每天08:30按店铺保存截至昨日7天销量及采集时有效有货链接数，仅积累真实历史，不回填。",
            default_enabled=True, trigger_type="cron", cron_hour=8, cron_minute=30,
            run_on_startup=False, max_instances=1, coalesce=True,
            misfire_grace_time=3600, risk_level="db_write", manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PUHUO_WEEKLY_PROFIT_SNAPSHOT,
            name="负责人周利润每日快照",
            module="mwkj2",
            author="demo_technical875",
            description="每天08:15批量读取数据库margin最近六周利润，按本地月汇率保存快照；缺日不计零，不调用领星，仅负责人周趋势区块消费。",
            default_enabled=True, trigger_type="cron", cron_hour=8, cron_minute=15,
            run_on_startup=False, max_instances=1, coalesce=True,
            misfire_grace_time=3600, risk_level="db_write", manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_MWKJ2_PH_DIAGNOSTIC_PRECOMPUTE,
            name="mwkj2 产品诊断每日预计算",
            module="mwkj2",
            author="xhc405-maker",
            description=(
                "每天08:30 重算最近 7 天有人打开过的产品诊断范围(近 30 天口径)+ 全公司范围,"
                "写门户库 ph_diag_result_cache;页面当天全天复用,冷算约 15 秒/范围。只读业务库。"
            ),
            default_enabled=True,
            trigger_type="cron",
            cron_hour=8,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="db_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_MWKJ2_PH_LISTING_LEADTIME_SNAPSHOT,
            name="mwkj2 PH listing leadtime daily snapshot",
            module="mwkj2",
            author="xhc405-maker",
            description=(
                "Daily company-level PH 90-day opening/listing leadtime snapshot. "
                "Reads board MySQL and writes one portal DB snapshot row per day."
            ),
            default_enabled=True,
            trigger_type="cron",
            cron_hour=7,
            cron_minute=40,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LINGXING_MASTER_SYNC,
            name="领星产品数据回灌",
            module="listing",
            author="demo_technical875",
            description="每 12 小时以 SKU 为主键,把领星 productList 的权威字段(价格/供应商/品名/品牌类目/尺寸重量/在售状态/开发人/主图/组合标记)增量回灌到 listing_product_master,让产品列表跟随领星保鲜。只碰领星权威字段,作图/文案/刊登流程等门户状态机字段不动。",
            default_enabled=bool(_section("listing", "lingxing_master_sync").get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(_section("listing", "lingxing_master_sync").get("interval_minutes"), 720),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL,
            name="ERP 采购计划增量同步",
            module="erp_purchase_plans",
            author="marvinp-42",
            description=(
                "每 30 分钟按 update_time 拉取领星采购计划，窗口回退 60 秒，"
                "幂等 upsert 进看板库 erp_purchase_plans。"
            ),
            default_enabled=bool(erp_purchase_incremental.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(erp_purchase_incremental.get("interval_minutes"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="external_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ERP_PURCHASE_PLANS_BACKFILL,
            name="ERP 采购计划近期回扫",
            module="erp_purchase_plans",
            author="marvinp-42",
            description=(
                "每天 22:20 回扫近 30 天采购计划，**两个时间维度各跑一轮**："
                "creator_time 补齐「领星改了数据却没动 update_time」的记录；"
                "update_time 补齐「我们自己断网期间被改的老计划单」——"
                "后者 creator_time 早已超出窗口，按创建时间够不着。upsert 幂等，两轮重叠不重复插。"
                "2026-08-12 从 02:20 挪到 22:20：领星接口 00-05 时失败率是白天的 4 倍"
                "(实测增量任务 00-05 时 12.5-14.3% / 11-23 时 3.0-4.8%)。"
            ),
            default_enabled=bool(erp_purchase_backfill.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(erp_purchase_backfill.get("hour"), 22),
            cron_minute=_int(erp_purchase_backfill.get("minute"), 20),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL,
            name="ERP 采购单增量同步",
            module="erp_purchase_orders",
            author="marvinp-42",
            description=(
                "每 30 分钟按 update_time 拉取领星采购单，窗口回退 60 秒，"
                "幂等 upsert 进看板库 erp_purchase_orders / _items / _logistics 三表，"
                "并把本轮未返回的子项和物流标记 is_deleted=1。"
            ),
            default_enabled=bool(erp_order_incremental.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(erp_order_incremental.get("interval_minutes"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            risk_level="external_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_ERP_PURCHASE_ORDERS_BACKFILL,
            name="ERP 采购单近期回扫",
            module="erp_purchase_orders",
            author="marvinp-42",
            description=(
                "每天 22:40 回扫近 30 天采购单，**两个时间维度各跑一轮**："
                "create_time 补齐「领星改了数据却没动 update_time」的记录；"
                "update_time 补齐「我们自己断网(如领星 IP 白名单失效)期间被改的老单子」——"
                "后者 create_time 早已超出窗口，按创建时间够不着。upsert 幂等，两轮重叠不重复插。"
                "错开采购计划回扫(22:20)，"
                "避开两个 30 天回扫同时往同一个 MySQL 灌数据(领星限流是按接口算的，跨接口并发不冲突)。"
                "不放凌晨的理由同采购计划回扫。"
            ),
            default_enabled=bool(erp_order_backfill.get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(erp_order_backfill.get("hour"), 22),
            cron_minute=_int(erp_order_backfill.get("minute"), 40),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_ORPHAN_RECONCILE,
            name="领星孤儿产品对账清理",
            module="listing",
            author="demo_technical875",
            description="每日对账:把「曾从领星同步过、但 SKU 已从 productList 消失、且未开工未做文案」的孤儿产品(运营在领星删了重传后残留的重复行)归档后,从 master+fs_data+作图/文案/图/事件 共6表删除,免运营手动清。双安全闸:productList 行数低于 floor(默认1万)或单次候选超 max_per_run(默认50)一律中止不动。全部归档进 listing_orphan_archive,可一键恢复(restore)。",
            default_enabled=bool(_section("listing", "orphan_reconcile").get("enabled", True)),
            trigger_type="cron",
            cron_hour=_int(_section("listing", "orphan_reconcile").get("hour"), 4),
            cron_minute=_int(_section("listing", "orphan_reconcile").get("minute"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_RESTOCK_ALERT_PUSH,
            name="备货预警飞书推送(演示人员036)",
            module="mwkj2",
            author="demo_technical875",
            description="每日扫指定运营(默认演示人员036)名下 SKU 的三类预警:C/D 等级待处理、新品14/45天未出单、老品动作14天未升级;命中即发飞书卡,一个SKU每类只推一次,7天未处理再推+加急(应用内+短信)。真发由 config.restock_alert.send_enabled 单独开关(默认关=只演练不发)。",
            default_enabled=bool(restock_alert.get("enabled", False)),
            trigger_type="cron",
            cron_hour=_int(restock_alert.get("hour"), 9),
            cron_minute=_int(restock_alert.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PURCHASE_PLAN_SHEET_SYNC,
            name="采购计划对应表 → 飞书表格",
            module="purchase_plan_sheet",
            author="403a",
            description=(
                "每周五 20:00 把 2026 年起的领星采购单明细(一单一 SKU 一行)整表覆盖到飞书表格"
                "「采购计划对应表」工作表,更新时间列写本次同步时刻;负责人=运营,采购,门户建的计划"
                "(领星记成超级管理员)按门户建单人还原。只读 mwkj / 门户库,失败留上一版下一轮自愈。"
            ),
            default_enabled=bool(purchase_plan_sheet.get("enabled", True)),
            trigger_type="cron",
            cron_day_of_week=str(purchase_plan_sheet.get("day_of_week") or "fri"),
            cron_hour=_int(purchase_plan_sheet.get("hour"), 20),
            cron_minute=_int(purchase_plan_sheet.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_CLEARANCE_APPROVAL_SYNC,
            name="采购清仓飞书审批状态同步",
            module="procurement_clearance",
            author="演示人员044",
            description="每分钟只读更新已提交审批的节点详情，每轮最多50份；演示人员018节点通过后显示采购弃置待办。不发起审批、不上传附件、不创建调拨单。",
            default_enabled=bool((config.get("procurement_clearance") or {}).get("approval_poll_enabled", True)),
            trigger_type="interval", interval_minutes=1,
            run_on_startup=False, max_instances=1, coalesce=True,
            misfire_grace_time=60, risk_level="external", manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT,
            name="清退平台 BI 周记录采集",
            module="clearance_bi",
            author="403a",
            description=(
                "每周一 08:00 读 NAS「TEMU和SHEIN/每日销量」目录里的销量 / 平台库存文件,加业务库 cangku 的"
                " Shein本地仓 / Temu本地仓 / EMAG仓,把 eMAG / Temu / SHEIN 三个平台上一周(周一~周日)的"
                "周销量、平台仓、本地仓各存一行到门户库 clearance_platform_weekly。同一周重跑覆盖不追加;"
                "只读 NAS 与业务库,不删文件。"
            ),
            default_enabled=bool(clearance_bi.get("enabled", True)),
            trigger_type="cron",
            cron_day_of_week=str(clearance_bi.get("day_of_week") or "mon"),
            cron_hour=_int(clearance_bi.get("hour"), 8),
            cron_minute=_int(clearance_bi.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="db_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_DAILY_SHEET_MORNING,
            name="每日单量库存表 · 早班",
            module="amz_daily_sheet",
            author="403a",
            description=(
                "只跑清单里**没有**最早可跑时间的店铺(CA 不在这一趟)。"
                "逐店铺:查昨天的单量 / FBA / 档位,定位运营 NAS 目录下的单量明细表,"
                "插一列日期并回填。每张表写完都跑逐格自校验,不过就不落盘。"
                "🔴 回写运营原文件受 amz_daily_sheet.nas_write_enabled 总闸控制,默认关 —— "
                "关着时只产出到 output_dir,不碰运营的表。"
            ),
            default_enabled=False,
            trigger_type="cron",
            cron_hour=_int(amz_daily_sheet.get("morning_hour"), 9),
            cron_minute=_int(amz_daily_sheet.get("morning_minute"), 15),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_DAILY_SHEET_EVENING,
            name="每日单量库存表 · 晚班(CA 站点)",
            module="amz_daily_sheet",
            author="403a",
            description=(
                "只跑清单里配了最早可跑时间的 CA 店铺(当前是 DEMO-C128-CA / DEMO-4ABA-CA:"
                "加拿大站点当天订单要 16:30 之后才齐)。不补跑早班失败或没有记录的非 CA 店铺。"
                "当天已写成功的跳过;开闸后表里已经有这一天的也跳过,不会写出两列同一天。"
            ),
            default_enabled=False,
            trigger_type="cron",
            cron_hour=_int(amz_daily_sheet.get("evening_hour"), 17),
            cron_minute=_int(amz_daily_sheet.get("evening_minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external_write",
            manual_trigger=True,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PW_LINGXING_RETRY,
            name="采购仓库质检-领星回写补推",
            module="purchase_warehouse",
            author="403a",
            description=(
                "每 N 分钟扫描质检单元(warehouse_qc_units)里回写领星失败的记录,到点自动重推尺寸/毛重+质检图"
                "(2026-09-24 起;此前扫的是已退役的旧质检流程表)。每一轮失败最多自动重试 5 次,"
                "间隔 15 分钟→30 分钟→1 小时→3 小时→6 小时,用尽后只留红、不通知。"
                "只重试上线后的新失败,之前的旧失败仍由质检手动「重推领星」;"
                "同 SKU 已有较新数据的单记为跳过、不占次数。只在 scheduler 进程运行;领星未配凭证则整轮跳过。"
            ),
            default_enabled=bool(pw_lx_retry.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(pw_lx_retry.get("interval_minutes"), 15),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PW_PENDING_MATCH_RETRY,
            name="云仓收货-待匹配包裹重试",
            module="purchase_warehouse",
            author="403a",
            description="每 N 分钟重查 match_status=pending 的包裹(收货当时 caigoudan 源库不可达)。查到→matched;确认查无此单→unmatched 并移入待认领区;仍不可达→保持 pending。只读源库,不写外部系统。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=10,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
            risk_level="low",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PW_INBOUND_RETRY,
            name="云仓入库-领星入库单补推",
            module="purchase_warehouse",
            author="403a",
            description=(
                "每 N 分钟扫入库记录里报领星没成的行(lingxing_order_sn 为空且 lingxing_json.ok 不为真),"
                "**复用原幂等码**重发领星入库单 —— 换新码等于让领星判不出重、再建一张 = 重复入库。"
                "超过最大次数(默认5)记 gave_up 不再重试,交手动。"
                "★ **整轮跳过只剩一种**:领星未配凭证 —— 一条不碰、一个请求不发、不消耗重试次数。"
                "🔴 目的仓(wid)/ 供应商(supplier_id)2026-08-17 起**逐行**存在入库记录自己的快照列上,"
                "**不要在 config 里配默认值**(不同记录本来就可能是不同的仓、不同的供应商,"
                "配一个默认值 = 所有货都往同一个报)。某一行取不到只跳过那一行,不连累同一轮里其它行。"
            ),
            default_enabled=bool(pw_inbound_retry.get("enabled", True)),
            trigger_type="interval",
            interval_minutes=_int(pw_inbound_retry.get("interval_minutes"), 20),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PW_URGENCY_PROGRESS,
            name="云仓加急-分批进度提醒",
            module="purchase_warehouse",
            author="云仓",
            description="只投递已提交的加急进度给原设置人，每轮最多20条；未知结果不自动重发，不补扫历史业务。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=60,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_WEEKLY_FORECAST_RECALC,
            name="周度预估-实际值回算(每周一算上一周)",
            module="weekly_forecast",
            author="demo_technical875",
            description=(
                "每周一把**上一周**(周一~周日)的实际采购回算进 weekly_forecast_cell:"
                "取该周采购单 → 去掉已作废 → 按 order_sn 分组 → 按各单元的归属口径(人/团队/仓库/店铺 × 仓库)透视。"
                "只写 actual_*,绝不碰运营填的 forecast_*;按 (周,平台,组) upsert,重复跑结果一致。"
                "★ 合计行/镜像行(演示业务组03/演示业务组03、演示业务组05/演示人员017)照常回算但不进公司总额;"
                "归因不唯一的行(A83、79店铺)不自动算,留人工填。"
                "每次都做对账:覆盖额+未归属必须等于该周真实总额(闭合残差应为 0),"
                "并把重复计数额、未归属明细、单元间重叠一并写进运行日志 —— 差多少一律报出来,不给财务一个悄悄错的数。"
            ),
            default_enabled=bool(wf_recalc.get("enabled", False)),
            trigger_type="cron",
            cron_day_of_week=str(wf_recalc.get("day_of_week") or "mon"),
            cron_hour=_int(wf_recalc.get("hour"), 8),
            cron_minute=_int(wf_recalc.get("minute"), 30),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_LISTING_GROWTH_SCAN,
            name="每周销量翻倍监控-扫描",
            module="amz_daily_sheet",
            author="403a",
            description="周五16:35读取每日单量表启用店铺清单；按本站点ASIN比较最近两个完整7天，前期至少5件且最近一周达到2倍。不截取前20，不扩展业务库店铺。仅对命中产品补官方大小类排名，16:55结束新取数；独立Scheduler执行。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="fri",
            cron_hour=16,
            cron_minute=35,
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1200,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_LISTING_GROWTH_NOTIFY,
            name="每周销量翻倍监控-运营提醒",
            module="amz_daily_sheet",
            author="403a",
            description="周五17:00由雅典娜向店铺实际运营推送销量翻倍产品、官方大小类排名及获取时间。发送前重查启用清单和运营映射，独立账本防重；未知发送不重发，17:25停止新请求，无命中不发送。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="fri",
            cron_hour=17,
            cron_minute=0,
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1500,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_LISTING_WEEKLY_SCAN,
            name="每周Listing异常监控-扫描",
            module="amz_daily_sheet",
            author="403a",
            description="每周二08:15扫描运营单量表内两周销量前20名的并集，上一自然周（周一至周日）对比再上一周。读取完整7天Amazon访客/转化报表及同站点Sorftime市场词；限并发、限速、缓存和安全重试，08:40结束取数。缺失数据不补零。仅独立Scheduler执行，启动只在周二早间窗口恢复，不回写运营原表。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="tue",
            cron_hour=8,
            cron_minute=15,
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1500,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_LISTING_WEEKLY_TEST,
            name="每周Listing异常监控-单店试跑",
            module="amz_daily_sheet",
            author="403a",
            description="仅执行管理员明确提交的单店试跑；每分钟推进一次，使用生产配置取数。完整卡片预览后显式确认发送给指定收件人，雅典娜发送并回读。业务执行记录位于扫描任务日志，不改变周二全量任务或店铺运营归属。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=1,
            run_on_startup=False,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_AMZ_LISTING_WEEKLY_NOTIFY,
            name="每周Listing异常监控-运营提醒",
            module="amz_daily_sheet",
            author="403a",
            description="每周二08:45按店铺实际负责运营汇总上一周异常；整店数据未齐等待后台重试，齐后每人只发一张原生翻页卡片，按用户指定由雅典娜应用发送飞书卡片，目标09:15前完成。独立于扫描执行；最多3次安全重试，09:10停止新请求。发送前重新核实运营映射和机器人身份，按周/运营防重，未知发送只对账不重发。无异常且数据完整时不打扰。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="tue",
            cron_hour=8,
            cron_minute=45,
            run_on_startup=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1500,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id="amz_listing_weekly_retry",
            name="每周Listing异常监控-缺数重试",
            module="amz_daily_sheet",
            author="403a",
            description="每30分钟推进已开始的周报，09:15至19:00内执行；周二数据未齐先等待，完整后每运营只发一次。跨周保持原比较日期；已冻结卡片不重建，已发消息不重发。遵守扫描及通知开关。",
            default_enabled=True,
            trigger_type="interval",
            interval_minutes=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            risk_level="external",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL,
            name="开品任务-上周差额提醒",
            module="ops_opening",
            author="demo_technical875",
            description="每周一09:30按运营团队向组长发送上周未完成开品差额（周目标减源记录），由演示人员049的智能助手发送。独立生产调度，按周/团队/组长持久化防重；源数据未知不按零计算，发送结果未知不自动重发。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="mon",
            cron_hour=9,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="external",
            manual_trigger=False,
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_OPS_WEEKLY_FOCUS,
            name="产品经营-每周重点名单",
            module="restock_board",
            author="xhc405-maker",
            description="每周一08:45按本人授权范围生成周名单，每运营最多新增10个（推广5个、整改5个），当周不补位。生成后以演示人员049的智能助手向仍有待判断的运营发送本周及往周待处理概要，要求本周日内完成判断；原14天复盘周期不变。同人同周只发送一次，异常留痕。不执行采购、发货或广告动作。",
            default_enabled=True,
            trigger_type="cron",
            cron_day_of_week="mon",
            cron_hour=8,
            cron_minute=45,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=86400,
            risk_level="db_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_OPS_PREANALYSIS,
            name="产品经营-待判断预分析",
            module="restock_board",
            author="xhc405-maker",
            description="每天10:30核验有效周名单中仍待判断的产品，串行获取评论、翻译并生成AI诊断。评论复用7天、每offer每天最多尝试一次、单批最多300条；不填写运营判断，不执行采购发货或广告。",
            default_enabled=True,
            trigger_type="cron",
            cron_hour=10,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="ai_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LISTING_COPY_GEN,
            name="Listing 文案生成(每天凌晨3点)",
            module="listing",
            author="demo_technical875",
            description=(
                "每天 03:00 扫 fs_data.copy_status='未生成' 的新品,按运营专家 prompt"
                "(listing_copy_persona 表)+ 竞品抓取(RapidAPI)生成 Amazon 文案:"
                "标题/Item Highlights/五点/描述/后台搜索词;过合规检查 + 商标黑名单双闸 + 字符数控制,"
                "写回 fs_data(copy_status→已生成)并落 listing_copy_versions/master/events。"
                "模型走 APINebula gpt-5.6-sol(思考强度 medium)。接替原影刀 RPA 脚本。"
                "★需 scheduler 进程配 APINEBULA_API_KEY 环境变量,缺则本次跳过;"
                "★启用前必须先停掉影刀那份定时生成,避免两边重复处理同一队列。"
            ),
            default_enabled=bool(copy_gen.get("enabled", False)),
            trigger_type="cron",
            cron_hour=_int(copy_gen.get("hour"), 3),
            cron_minute=_int(copy_gen.get("minute"), 0),
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="ai_write",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_LIFECYCLE_REBUILD,
            name="产品生命全周期重算",
            module="product_lifecycle",
            author="demo_technical875",
            description=(
                "采集十个生命周期锚点并物化成 plc_timeline。"
                "★ 必须夜里跑:要扫 product_daily_sales、sp_report_daily 等大表(fba_in 按天增量),"
                "白天跑会拖慢别的模块。只读业务表 + 只写 plc_* 自有表。"
            ),
            default_enabled=False,
            trigger_type="cron",
            cron_hour=3,
            cron_minute=30,
            run_on_startup=False,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
            risk_level="medium",
        ),
    ] + _purchase_supplier_jobs()


def _purchase_supplier_jobs() -> List[ManagedJobDefinition]:
    return [
        ManagedJobDefinition(
            job_id=JOB_ID_SUPPLIER_CATALOG_REFRESH, name="供应商分类库自动更新",
            module="supplier_catalog", author="adffifv",
            description="每天北京时间04:30起更新完整分类及管理关联，为05:30采购议价提供当日参考；04:30至07:00每15分钟检查到期/中断恢复，失败1小时后重试，白天不补跑重任务。旧快照持续可读，不发消息、不改领星。",
            default_enabled=True, trigger_type="interval", interval_minutes=15,
            run_on_startup=False, max_instances=1, coalesce=True,
            misfire_grace_time=900, risk_level="medium",
        ),
        ManagedJobDefinition(
            job_id=JOB_ID_PURCHASE_NEGOTIATION_REFRESH, name="采购议价每日凌晨数据更新",
            module="purchase_negotiation", author="adffifv",
            description="每天北京时间05:30起更新四仓采购数据与基础参考，复用清仓每日完整计划负责人依据；05:30至07:00每15分钟检查到期/恢复，失败1小时后重试，白天不补跑重任务。采购单/计划沿用半小时共享同步，档案报价图片读同步产品库；保留人工待办和议价记录，不批量调用AI，失败保留旧版。",
            default_enabled=True, trigger_type="interval", interval_minutes=15,
            run_on_startup=False, max_instances=1, coalesce=True,
            misfire_grace_time=900, risk_level="medium",
        ),
    ]


def get_job_definition(job_id: str) -> ManagedJobDefinition:
    for definition in get_job_definitions():
        if definition.job_id == job_id:
            return definition
    raise KeyError(job_id)


def get_job_definition_map() -> Dict[str, ManagedJobDefinition]:
    return {definition.job_id: definition for definition in get_job_definitions()}

