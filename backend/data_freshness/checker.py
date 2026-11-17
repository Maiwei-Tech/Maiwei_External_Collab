"""考核链路关键表的停更监测：SELECT MAX(时间列) 与预期更新节奏比对。

只读业务库,不写任何表。表名/列名可能来自 config,一律过标识符白名单,
不合法的检查项直接丢弃 —— 宁可少查一张表,不把 config 拼进 SQL。
"""
import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import text

IDENTIFIER = re.compile(r"^[A-Za-z0-9_]+$")



DEFAULT_CHECKS = [
    {"name": "销量流水", "table": "sale_all", "time_column": "order_time", "max_age_hours": 48},
    {"name": "SP广告日报", "table": "sp_report_daily", "time_column": "report_date", "max_age_hours": 96},
    {"name": "广告竞价风险快照", "table": "ad_bid_tier_snapshot_v2", "time_column": "snapshot_date", "max_age_hours": 72},
]


@dataclass(frozen=True)
class FreshnessCheck:
    name: str
    table: str
    time_column: str
    max_age_hours: float


def _now():
    return datetime.now()


def load_checks(raw):
    """config 的 data_freshness.checks 列表;None/空 用默认项。非法标识符丢弃。"""
    entries = raw if raw else DEFAULT_CHECKS
    checks = []
    for entry in entries:
        table, column = str(entry.get("table", "")), str(entry.get("time_column", ""))
        if not (IDENTIFIER.match(table) and IDENTIFIER.match(column)):
            continue
        try:
            max_age = float(entry.get("max_age_hours"))
        except (TypeError, ValueError):
            continue
        checks.append(FreshnessCheck(str(entry.get("name") or table), table, column, max_age))
    return checks


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, str):
        for parser in (datetime.fromisoformat, lambda v: datetime.combine(date.fromisoformat(v), datetime.min.time())):
            try:
                return parser(value)
            except ValueError:
                continue
    return None


def run_checks(engine, checks):
    """逐项独立查询;一张表挂掉不影响其余项的结论。"""
    now = _now()
    results = []
    for check in checks:
        item = {"name": check.name, "table": check.table, "time_column": check.time_column,
                "max_age_hours": check.max_age_hours, "latest": None, "age_hours": None,
                "status": "error", "error": None}
        try:
            with engine.connect() as conn:
                value = conn.execute(
                    text(f"SELECT MAX({check.time_column}) FROM {check.table}")  # noqa: S608 标识符已白名单校验
                ).scalar()
        except Exception as e:  # noqa: BLE001 单项失败要留在结果里
            item["error"] = str(e)[:200]
            results.append(item)
            continue
        latest = _as_datetime(value)
        if latest is None:
            item["status"] = "stale"  
            item["error"] = None if value is None else f"无法解析时间值: {value!r}"
        else:
            age = round((now - latest).total_seconds() / 3600, 1)
            item.update(latest=str(value), age_hours=age,
                        status="ok" if age <= check.max_age_hours else "stale")
        results.append(item)
    return results
