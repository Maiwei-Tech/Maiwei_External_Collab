"""Daily group report, executed only by the independent Portal scheduler."""
from datetime import datetime, timedelta
import os
from zoneinfo import ZoneInfo


def validate_report(report, today):
    yesterday = (today - timedelta(days=1)).isoformat()
    if (report.get("as_of") != yesterday
            or report.get("ranking_end") != yesterday
            or report.get("daily", {}).get("date") != yesterday):
        raise RuntimeError("铺货日报未发送：昨日利润数据尚未就绪")
    if not report.get("groups"):
        raise RuntimeError("铺货日报未发送：没有可核实的月利润排名")
    daily = report["daily"]
    if daily.get("known_units") is None and daily.get("known_revenue_usd") is None:
        raise RuntimeError("铺货日报未发送：昨日销售数据尚未就绪")


def run_daily_report():
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip().lower() != "scheduler":
        raise RuntimeError("铺货日报仅允许独立 scheduler 执行")

    import database
    from config import config
    from mwkj2_api.inventory_router import _get_engine
    from mwkj2_api.puhuo_cohort_report import collect_report
    from feishu.puhuo_cohort_delivery import send_report

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if database.SessionLocal is None:
        raise RuntimeError("铺货日报未发送：主库尚未初始化")
    
    with database.SessionLocal() as portal, _get_engine().connect() as business:
        report = collect_report(business, portal, today)
    validate_report(report, today)
    with database.SessionLocal() as portal:
        return send_report(portal, report, config)
