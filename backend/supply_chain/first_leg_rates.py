"""空运实际均价：近30天优先、上月兜底。仅只读物流表，不回写源表。"""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import logging
import threading
import time
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
RATE_FIELD = "头程单价（元/kg）"
COMMISSION_FIELD = "佣金比例%"
_cache = {"data": None, "at": 0, "failed_at": None, "day": None}
_lock = threading.Lock()
CACHE_SECONDS = 600
FAIL_SECONDS = 60
READ_SECONDS = 8
COUNTRY_ALIASES = {"uk": "英国", "gb": "英国", "fr": "法国", "france": "法国",
                   "au": "澳洲", "澳大利亚": "澳洲", "ca": "加拿大"}


def numeric(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def override(values, field):
    value = (values or {}).get(field)
    if value is None or isinstance(value, str) and not value.strip():
        return None
    
    if field == COMMISSION_FIELD and isinstance(value, str):
        value = value.strip().removesuffix("%")
    result = numeric(value)
    limit = Decimal("100") if field == COMMISSION_FIELD else Decimal("10000000")
    if result is None or not 0 <= result <= limit:
        raise ValueError(f"{field}须为0–{limit}的有限数值；未填请留空")
    return result


def country_name(value):
    value = str(value or "").strip()
    return COUNTRY_ALIASES.get(value.casefold(), value)


def build_rates(rows, today, available_months, year):
    """按实际物流费÷实际计费重加权；缺月份不把部分窗口冒充完整窗口。"""
    previous_end = today.replace(day=1) - timedelta(days=1)
    windows = [("近30天", today - timedelta(days=29), today),
               ("上个月", previous_end.replace(day=1), previous_end)]
    result = {}
    countries = {r.get("country") for r in rows if r.get("country")}
    for country in countries:
        for label, start, end in windows:
            months = {(start + timedelta(days=n)).month for n in range((end - start).days + 1)}
            if start.year != year or end.year != year or not months <= set(available_months):
                continue
            samples = []
            for row in rows:
                shipped = row.get("ship_date")
                fee, kg = numeric(row.get("fee")), numeric(row.get("kg"))
                if (row.get("country") == country and row.get("mode") == "空派"
                        and isinstance(shipped, date) and start <= shipped <= end
                        and fee is not None and kg is not None and fee > 0 and kg > 0):
                    samples.append((fee, kg))
            if samples:
                fee, kg = sum(f for f, _ in samples), sum(k for _, k in samples)
                unit = fee / kg
                if not 0 < unit <= 10000000:
                    continue
                result[country] = {"unit_price": float(round(unit, 6)), "source": label + "空运均价",
                                   "start": start.isoformat(), "end": end.isoformat(),
                                   "samples": len(samples), "total_fee": float(fee), "total_kg": float(kg)}
                break
    return result


def _load(today):
    from config import config
    from logistics_analysis import analysis
    from logistics_analysis.feishu_read import SheetReader
    cfg, creds = config.get("logistics_analysis") or {}, config.get("feishu") or {}
    token, year = cfg.get("shipments_sheet"), int(cfg.get("year") or today.year)
    if not token or not creds.get("app_id") or not creds.get("app_secret"):
        raise ValueError("空运均价数据源未配置")
    reader = SheetReader(creds["app_id"], creds["app_secret"], budget_seconds=READ_SECONDS)
    previous = today.replace(day=1) - timedelta(days=1)
    wanted = {d.month for d in (today, previous) if d.year == year}
    sheets = [s for s in reader.month_sheets(token) if s["month"] in wanted]
    values = reader.read_many(token, [f"{s['sheet_id']}!A1:Z{max(s['rows'], 1)}" for s in sheets])
    rows = []
    available = set()
    for sheet, content in zip(sheets, values):
        columns_at, columns = analysis._header_map(content, analysis.SHIP_HEADERS, analysis.SHIP_FALLBACK)
        if columns_at is not None and {"ship_date", "channel", "kg", "fee"} <= set(columns):
            available.add(sheet["month"])
            rows.extend(analysis.parse_shipment_sheet(content, year, sheet["title"]))
    return build_rates(rows, today, available, year)


def lookup(country):
    """成功缓存10分钟；失败退避1分钟，不使用过期价、不泄露凭据或表格地址。"""
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    name = country_name(country)
    unavailable = {"unit_price": None, "source": "未获取", "samples": 0,
                   "message": "近30天及上月无可用空运均价，请填写头程单价"}
    if name == "欧洲":
        return {**unavailable, "message": "请填写具体目标国家，或手填头程单价"}
    with _lock:
        now = time.monotonic()
        fresh = _cache["day"] == today and now - _cache["at"] < CACHE_SECONDS
        failed = _cache["failed_at"] is not None and now - _cache["failed_at"] < FAIL_SECONDS
        if not fresh and not failed:
            try:
                data = _load(today)
            except Exception as exc:
                logger.warning("sourcing.air_rate.unavailable error_type=%s", type(exc).__name__)
                _cache.update(data=None, day=None, failed_at=now)
            else:
                _cache.update(data=data, day=today, at=time.monotonic(), failed_at=None)
        if _cache["failed_at"] is not None:
            return {**unavailable, "message": "空运均价读取失败，请稍后重试或手填头程单价"}
        return dict((_cache["data"] or {}).get(name, unavailable))
