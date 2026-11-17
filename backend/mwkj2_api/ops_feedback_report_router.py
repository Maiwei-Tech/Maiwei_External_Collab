"""运营每日反馈成效报告 —— /api/ops-feedback-report。

数据源:
  - ops_daily_feedback / ops_daily_feedback_attachment: 飞书日报反馈与附件解析文本
  - sale_all: 销量、销售额
  - margin: 订单利润

页面用途: 看运营反馈里提到的动作,在动作后是否带动自己店铺/产品的销量和利润改善。
业务库只读,全部参数化 SELECT；反馈文本解析在 Python 侧做,避免跨 collation join。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from auth.models import User
from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_amz_access
from mwkj2_api.inventory_router import (
    _get_engine,
    connect_with_retry,
    _resolve_sid_filter,
    _sid_in_clause,
    _in_clause,
    _to_float,
    _fmt_date,
)


router = APIRouter(
    prefix="/api",
    tags=["mwkj2-运营反馈成效"],
    dependencies=[Depends(require_amz_access)],
)


_ASIN_RE = re.compile(r"\bB0[A-Z0-9]{8}\b", re.I)
_LOCAL_SKU_RE = re.compile(r"\b(?:PH|TJ|PHS|PHM|PHN|PHQ|PHL|PHX|PHXY)[A-Z0-9]{5,}\b", re.I)
_SHOP_RE = re.compile(r"\b(?:A|BT)\d{1,3}(?:-[A-Z]{2,4}|-[\u4e00-\u9fffA-Za-z0-9]+)?\b", re.I)

_ACTION_TYPES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("广告", ("广告", "acos", "ACOS", "竞价", "调价", "否词", "否定", "启停", "点击", "曝光")),
    ("备货", ("补货", "备货", "断货", "库存", "入库", "可售", "在途", "缺货")),
    ("Listing", ("Listing", "listing", "标题", "五点", "主图", "图片", "关键词", "文案", "描述")),
    ("价格/清仓", ("清仓", "止损", "降价", "提价", "促销", "优惠券", "coupon", "Coupon")),
)

_ACTION_EXPECTED_IMPACT = {
    "广告": "预期减少无效花费、降低 ACOS/TACOS，或把预算转向有订单的词和广告组；重点看广告后利润、广告订单和 ACOS 是否改善。",
    "备货": "预期降低断货风险、恢复可售天数，让有销量的链接不断货；重点看 FBA 可售库存、可售天数和日均销量是否恢复。",
    "Listing": "预期提升转化和自然销量，改善有曝光无订单或点击转化低的问题；重点看日均销量、销售额和转化相关指标是否改善。",
    "价格/清仓": "预期加快动销或止损释放库存，占用下降优先，利润可能短期承压；重点看销量是否上升、库存是否下降、亏损是否可控。",
    "其他": "预期影响需要结合具体备注人工确认；先看动作后日均销量和日均利润是否有方向性变化。",
    "填写不完整": "未识别到运营填写的实质动作，需补充动作、原因、对象和预期效果后才能评估。",
}


def _clean_text(value: Any) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", str(value or "")).strip()


def _clean_multiline_text(value: Any) -> str:
    raw = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = (_clean_text(line) for line in raw.split("\n"))
    return "\n".join(line for line in lines if line)


def _uniq(values: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for value in values:
        text_value = _clean_text(value)
        if text_value and text_value not in out:
            out.append(text_value)
    return out


def _date_or_none(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text_value = str(value or "")[:10]
    try:
        return date.fromisoformat(text_value)
    except Exception:
        return None


def _extract_action_text(full_text: str) -> str:
    text_value = _clean_multiline_text(full_text)
    if not text_value:
        return ""
    starts = [
        "三、今日落地运营调整动作",
        "今日落地运营调整动作",
        "运营调整动作",
        "调整动作",
    ]
    start_idx = -1
    for marker in starts:
        start_idx = text_value.find(marker)
        if start_idx >= 0:
            break
    if start_idx < 0:
        return text_value[:1200]
    tail = text_value[start_idx:]
    end_idx = len(tail)
    for marker in ("四、", "4.", "四.", "明日", "风险"):
        found = tail.find(marker, 8)
        if found > 0:
            end_idx = min(end_idx, found)
    return tail[:end_idx].strip()[:6000]


def _extract_entities(text_value: str, all_shop_names: Sequence[str]) -> Dict[str, List[str]]:
    text_value = text_value or ""
    asins = _uniq(m.group(0).upper() for m in _ASIN_RE.finditer(text_value))
    skus = _uniq(m.group(0).upper() for m in _LOCAL_SKU_RE.finditer(text_value))

    found_shops = []
    for shop in all_shop_names:
        if shop and shop in text_value:
            found_shops.append(shop)
    regex_shops = [m.group(0).upper() for m in _SHOP_RE.finditer(text_value)]
    shops = _uniq([*found_shops, *regex_shops])
    return {"asins": asins, "skus": skus, "shops": shops}


_ACTION_TEMPLATE_LINES = (
    "三、今日落地运营调整动作",
    "今日落地运营调整动作",
    "填写说明：写清",
    "广告调整动作建议",
    "链接&价格调整动作",
    "售后&风险调整动作",
    "差评、QA、评论处理数量及优化动作",
    "退货、纠纷、绩效风险排查与处理",
)


def _is_substantive_action_line(line: str) -> bool:
    value = _clean_text(line).strip(" _-：:")
    if (
        len(value) < 4
        or "重点！可追溯" in value
        or any(value.startswith(prefix) for prefix in _ACTION_TEMPLATE_LINES)
    ):
        return False
    compact = re.sub(r"[_\s]", "", value)
    placeholders = (
        "新增否定关键词/否定ASIN个，规避无效曝光点击",
        "开启/关闭广告组个，调整预算$",
        "ASIN调价$，应对竞品调价/提升转化率",
        "标题/五点/A+页面/主图优化，优化方向：提升点击率、降低差评",
        "优惠券/折扣活动设置、调整或关闭：",
    )
    if any(fragment in compact for fragment in placeholders):
        return False
    if value.startswith("优惠券/折扣活动设置、调整或关闭"):
        answer = value.split("：", 1)[-1].strip(" _-") if "：" in value else ""
        return bool(answer)
    return True


def _split_action_lines(action_text: str) -> List[str]:
    text_value = _clean_multiline_text(action_text)
    if not text_value:
        return []
    text_value = re.sub(r"(?:^|\s)(?:三、今日落地运营调整动作|今日落地运营调整动作|运营调整动作|调整动作)[:：]?", " ", text_value)
    parts = re.split(r"(?:^|\n)\s*(?:\d+[\.、)]|[①②③④⑤⑥⑦⑧⑨⑩]|[-•●])\s*|(?:[；;]\s*)|(?:\n+)", text_value)
    lines: List[str] = []
    for part in parts:
        line = _clean_text(part)
        line = re.sub(r"^(?:动作|处理|调整|备注)[:：]\s*", "", line)
        if not _is_substantive_action_line(line):
            continue
        if line not in lines:
            lines.append(line[:180])
    return lines[:6]


def _action_types(action_text: str) -> List[str]:
    lines = _split_action_lines(action_text)
    if not lines:
        return ["填写不完整"]
    types: List[str] = []
    substantive_text = "\n".join(lines)
    for label, words in _ACTION_TYPES:
        if any(word in substantive_text for word in words):
            types.append(label)
    return types or ["其他"]


def _build_action_breakdown(action_text: str, action_types: Sequence[str]) -> List[Dict[str, str]]:
    lines = _split_action_lines(action_text)
    if not lines:
        return []
    breakdown: List[Dict[str, str]] = []
    for line in lines:
        matched = _action_types(line)
        if matched == ["其他"]:
            matched = list(action_types) or matched
        action_type = matched[0] if matched else "其他"
        breakdown.append({
            "type": action_type,
            "summary": line,
            "expected_impact": _ACTION_EXPECTED_IMPACT.get(action_type, _ACTION_EXPECTED_IMPACT["其他"]),
        })
    return breakdown


def _effect_insight(classification: Dict[str, Any], metrics: Dict[str, float], before_days: int, after_days: int) -> str:
    if classification.get("effect_level") == "none":
        return "暂未匹配到动作关联店铺 / ASIN / SKU 的经营数据，当前不能证明动作有效或无效。"
    if classification.get("effect_level") == "watch":
        return f"动作后仅有 {after_days} 天可观察数据，需要继续跟踪到窗口期满。"
    before_units = _to_float(metrics.get("before_units_daily"))
    after_units = _to_float(metrics.get("after_units_daily"))
    before_profit = _to_float(metrics.get("before_profit_daily"))
    after_profit = _to_float(metrics.get("after_profit_daily"))
    unit_delta = after_units - before_units
    profit_delta = after_profit - before_profit
    direction = {
        "good": "目前数据支持动作有效",
        "bad": "目前数据显示动作后变差",
        "flat": "目前数据没有明显变化",
    }.get(classification.get("effect_level"), "目前数据仍需复核")
    return (
        f"{direction}：日均销量 {before_units:.1f} → {after_units:.1f}"
        f"（{unit_delta:+.1f}/日），日均利润 ¥{before_profit:.0f} → ¥{after_profit:.0f}"
        f"（{profit_delta:+.0f}/日）。"
    )


def _shop_scope_for_feedback(
    operator_name: str,
    extracted_shops: Sequence[str],
    operator_shop_map: Dict[str, List[str]],
    all_shop_set: set[str],
) -> List[str]:
    shops = [shop for shop in extracted_shops if shop in all_shop_set]
    if shops:
        return _uniq(shops)
    return operator_shop_map.get(operator_name, [])[:]


def _status_label(status: str) -> str:
    mapping = {
        "APPROVED": "已通过",
        "PENDING": "审批中",
        "REJECTED": "已拒绝",
        "CANCELED": "已取消",
    }
    return mapping.get(status or "", status or "-")


def _sum_metric_sql(
    conn,
    *,
    shops: Sequence[str],
    asins: Sequence[str],
    skus: Sequence[str],
    before_start: date,
    before_end: date,
    after_start: date,
    after_end: date,
    sid_filter: Optional[List[str]],
) -> Dict[str, Any]:
    empty = {
        "before_units": 0.0,
        "after_units": 0.0,
        "before_sales_usd": 0.0,
        "after_sales_usd": 0.0,
        "before_profit_cny": 0.0,
        "after_profit_cny": 0.0,
        "before_sale_rows": 0,
        "after_sale_rows": 0,
        "before_margin_rows": 0,
        "after_margin_rows": 0,
    }
    if not shops and not asins and not skus:
        return empty
    if after_end < before_start:
        return empty

    sale_params: Dict[str, Any] = {
        "bs": before_start,
        "be": before_end,
        "aft_s": after_start,
        "aft_e": after_end,
    }
    sale_where = "sale_all.order_time >= :bs AND sale_all.order_time <= :aft_e"
    sale_where += _sid_in_clause(sid_filter, sale_params, "sale_all.sid", "sscope")
    if shops:
        sale_where += f" AND sale_all.shop_name IN ({_in_clause(list(shops), sale_params, 'sshop')})"
    product_parts: List[str] = []
    if asins:
        product_parts.append(f"sale_all.ASIN IN ({_in_clause(list(asins), sale_params, 'sasin')})")
    if skus:
        product_parts.append(f"sale_all.MSKU IN ({_in_clause(list(skus), sale_params, 'ssku')})")
    if product_parts:
        sale_where += " AND (" + " OR ".join(product_parts) + ")"

    sale_rows = conn.execute(text(f"""
        SELECT
          DATE(sale_all.order_time) AS metric_date,
          COUNT(*) AS row_count,
          SUM(COALESCE(sale_all.Sales, 0)) AS units,
          SUM(COALESCE(sale_all.Revenue, 0) * COALESCE(er.rate_to_usd, sale_all.rate_to_usd, 1)) AS sales_usd
        FROM sale_all
        LEFT JOIN monthly_exchange_rate er
          ON er.currency_code = sale_all.currency
         AND er.year = YEAR(sale_all.order_time)
         AND er.month = MONTH(sale_all.order_time)
        WHERE {sale_where}
        GROUP BY DATE(sale_all.order_time)
    """), sale_params).mappings().all()

    margin_params: Dict[str, Any] = {
        "bs": before_start,
        "be": before_end,
        "aft_s": after_start,
        "aft_e": after_end,
    }
    margin_where = "m.datetime >= :bs AND m.datetime <= :aft_e"
    margin_where += _sid_in_clause(sid_filter, margin_params, "m.sid", "mscope")
    if shops:
        margin_where += f" AND m.shop IN ({_in_clause(list(shops), margin_params, 'mshop')})"
    margin_parts: List[str] = []
    if asins:
        margin_parts.append(f"m.ASIN IN ({_in_clause(list(asins), margin_params, 'masin')})")
    if skus:
        sku_clause = _in_clause(list(skus), margin_params, "msku")
        margin_parts.append(f"(m.SKU IN ({sku_clause}) OR m.seller_sku IN ({sku_clause}))")
    if margin_parts:
        margin_where += " AND (" + " OR ".join(margin_parts) + ")"

    margin_rows = conn.execute(text(f"""
        SELECT
          DATE(m.datetime) AS metric_date,
          COUNT(*) AS row_count,
          SUM(COALESCE(m.Gross_profit, 0) * COALESCE(er.rate_to_cny, 1)) AS profit_cny
        FROM margin m
        LEFT JOIN monthly_exchange_rate er
          ON er.currency_code = m.Currency
         AND er.year = YEAR(m.datetime)
         AND er.month = MONTH(m.datetime)
        WHERE {margin_where}
        GROUP BY DATE(m.datetime)
    """), margin_params).mappings().all()

    sale_by_date = {
        _date_or_none(row.get("metric_date")): row for row in sale_rows if _date_or_none(row.get("metric_date"))
    }
    margin_by_date = {
        _date_or_none(row.get("metric_date")): row for row in margin_rows if _date_or_none(row.get("metric_date"))
    }

    before_dates = [before_start + timedelta(days=offset) for offset in range(max((before_end - before_start).days + 1, 0))]
    after_dates = [after_start + timedelta(days=offset) for offset in range(max((after_end - after_start).days + 1, 0))]

    def sale_total(days: Sequence[date], field: str) -> float:
        return sum(_to_float(sale_by_date.get(day, {}).get(field)) for day in days)

    def margin_total(days: Sequence[date], field: str) -> float:
        return sum(_to_float(margin_by_date.get(day, {}).get(field)) for day in days)

    before_units = sale_total(before_dates, "units")
    before_sales_usd = sale_total(before_dates, "sales_usd")
    before_profit_cny = margin_total(before_dates, "profit_cny")
    baseline_days = max(len(before_dates), 1)
    baseline_units = before_units / baseline_days
    baseline_sales_usd = before_sales_usd / baseline_days
    baseline_profit_cny = before_profit_cny / baseline_days

    daily = []
    for index, day in enumerate(after_dates, start=1):
        sale_row = sale_by_date.get(day, {})
        margin_row = margin_by_date.get(day, {})
        units = _to_float(sale_row.get("units"))
        sales_usd = _to_float(sale_row.get("sales_usd"))
        profit_cny = _to_float(margin_row.get("profit_cny"))
        daily.append({
            "date": _fmt_date(day),
            "day_index": index,
            "units": units,
            "sales_usd": sales_usd,
            "profit_cny": profit_cny,
            "units_delta": units - baseline_units,
            "sales_delta_usd": sales_usd - baseline_sales_usd,
            "profit_delta_cny": profit_cny - baseline_profit_cny,
            "sale_rows": int(sale_row.get("row_count") or 0),
            "margin_rows": int(margin_row.get("row_count") or 0),
        })

    return {
        "before_units": before_units,
        "after_units": sale_total(after_dates, "units"),
        "before_sales_usd": before_sales_usd,
        "after_sales_usd": sale_total(after_dates, "sales_usd"),
        "before_profit_cny": before_profit_cny,
        "after_profit_cny": margin_total(after_dates, "profit_cny"),
        "before_sale_rows": int(sale_total(before_dates, "row_count")),
        "after_sale_rows": int(sale_total(after_dates, "row_count")),
        "before_margin_rows": int(margin_total(before_dates, "row_count")),
        "after_margin_rows": int(margin_total(after_dates, "row_count")),
        "daily": daily,
    }


def _classify_effect(metrics: Dict[str, float], before_days: int, after_days: int, required_days: int) -> Dict[str, Any]:
    matched_rows = sum(int(metrics.get(k) or 0) for k in (
        "before_sale_rows", "after_sale_rows", "before_margin_rows", "after_margin_rows"
    ))
    if matched_rows <= 0:
        return {"effect": "数据不足", "effect_level": "none", "reason": "未匹配到店铺或产品经营数据"}
    bpd = metrics["before_profit_cny"] / max(before_days, 1)
    apd = metrics["after_profit_cny"] / max(after_days, 1)
    bud = metrics["before_units"] / max(before_days, 1)
    aud = metrics["after_units"] / max(after_days, 1)
    metrics["before_profit_daily"] = bpd
    metrics["after_profit_daily"] = apd
    metrics["before_units_daily"] = bud
    metrics["after_units_daily"] = aud
    metrics["before_sales_daily_usd"] = _to_float(metrics.get("before_sales_usd")) / max(before_days, 1)
    metrics["after_sales_daily_usd"] = _to_float(metrics.get("after_sales_usd")) / max(after_days, 1)
    if after_days <= 0:
        return {"effect": "观察中", "effect_level": "watch", "reason": "动作后暂无可用经营数据"}
    if after_days < required_days:
        return {"effect": "观察中", "effect_level": "watch", "reason": f"动作后仅观察 {after_days}/{required_days} 天"}
    profit_delta = apd - bpd
    unit_delta = aud - bud

    if apd >= bpd * 1.08 and profit_delta > 20:
        return {"effect": "变好", "effect_level": "good", "reason": "日均利润提升"}
    if aud >= bud * 1.12 and unit_delta > 0.5 and apd >= bpd * 0.85:
        return {"effect": "变好", "effect_level": "good", "reason": "日均销量提升且利润未明显恶化"}
    if apd <= bpd * 0.85 and profit_delta < -20:
        return {"effect": "变差", "effect_level": "bad", "reason": "日均利润下降"}
    if aud <= bud * 0.75 and unit_delta < -0.5 and apd < bpd:
        return {"effect": "变差", "effect_level": "bad", "reason": "日均销量和利润同步下降"}
    return {"effect": "无明显变化", "effect_level": "flat", "reason": "动作后变化未超过阈值"}


def _round_metric(metrics: Dict[str, Any]) -> Dict[str, Any]:
    rounded: Dict[str, Any] = {}
    for key, value in metrics.items():
        if key == "daily":
            rounded[key] = [
                {
                    field: round(_to_float(field_value), 2) if field not in {"date", "day_index", "sale_rows", "margin_rows"} else field_value
                    for field, field_value in row.items()
                }
                for row in value
            ]
        else:
            rounded[key] = round(_to_float(value), 2)
    return rounded


def _build_options(rows: Sequence[Dict[str, Any]], operator_shop_map: Dict[str, List[str]]) -> Dict[str, Any]:
    operators = _uniq(r.get("operator_name") for r in rows)
    teams = _uniq(r.get("team_name") for r in rows)
    shops = _uniq(shop for shop_list in operator_shop_map.values() for shop in shop_list)
    return {"operators": operators, "teams": teams, "shops": shops}


@router.get("/ops-feedback-report")
def ops_feedback_report(
    startDate: Optional[str] = Query(default=None),
    endDate: Optional[str] = Query(default=None),
    operator: str = Query(default="all"),
    team: str = Query(default="all"),
    shop: str = Query(default="all"),
    status: str = Query(default="active"),
    effect: str = Query(default="all"),
    keyword: str = Query(default=""),
    windowDays: int = Query(default=7, ge=7, le=7),
    limit: int = Query(default=300, ge=1, le=1000),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    engine = _get_engine()
    with connect_with_retry(engine) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "success": True,
                "summary": {},
                "items": [],
                "options": {"operators": [], "teams": [], "shops": []},
                "meta": {"message": "当前账号暂无可见店铺"},
            }

        latest_row = conn.execute(text("""
            SELECT
              MAX(feedback_date) AS max_feedback_date,
              MIN(feedback_date) AS min_feedback_date,
              (SELECT MAX(order_time) FROM sale_all) AS max_sale_date,
              (SELECT MAX(datetime) FROM margin) AS max_margin_date
            FROM ops_daily_feedback
        """)).mappings().first() or {}

        max_feedback_date = _date_or_none(latest_row.get("max_feedback_date")) or date.today()
        max_sale_date = _date_or_none(latest_row.get("max_sale_date")) or max_feedback_date
        max_margin_date = _date_or_none(latest_row.get("max_margin_date")) or max_feedback_date
        latest_metric_date = min(max_sale_date, max_margin_date)
        end_date = _date_or_none(endDate) or max_feedback_date
        start_date = _date_or_none(startDate) or (end_date - timedelta(days=30))

        shop_params: Dict[str, Any] = {}
        shop_where = "1=1"
        shop_where += _sid_in_clause(sid_filter, shop_params, "sid", "shopscope")
        shop_rows = conn.execute(text(f"""
            SELECT DISTINCT Shop_Name, Merchandising, Marketing_Team
            FROM amz_shop_list
            WHERE {shop_where}
              AND Shop_Name IS NOT NULL AND TRIM(Shop_Name) <> ''
              AND TRIM(COALESCE(Store_status, '')) NOT IN ('停用', '已停用', '关停', '授权异常')
        """), shop_params).mappings().all()
        all_shop_names = [str(r["Shop_Name"] or "").strip() for r in shop_rows]
        all_shop_set = set(all_shop_names)
        operator_shop_map: Dict[str, List[str]] = defaultdict(list)
        for row in shop_rows:
            op = _clean_text(row.get("Merchandising"))
            shop_name = _clean_text(row.get("Shop_Name"))
            if op and shop_name and shop_name not in operator_shop_map[op]:
                operator_shop_map[op].append(shop_name)

        fb_params: Dict[str, Any] = {"start": start_date, "end": end_date, "limit": limit}
        fb_where = ["f.feedback_date >= :start", "f.feedback_date <= :end"]
        if status == "active":
            fb_where.append("f.is_current = 1")
            fb_where.append("f.approval_status <> 'CANCELED'")
        elif status != "all":
            fb_params["status"] = status
            fb_where.append("f.approval_status = :status")
        if operator and operator != "all":
            fb_params["operator"] = operator
            fb_where.append("f.operator_name = :operator")
        if team and team != "all":
            fb_params["team"] = team
            fb_where.append("f.team_name = :team")
        if keyword:
            fb_params["kw"] = f"%{keyword.strip()}%"
            fb_where.append("(f.task_detail_text LIKE :kw OR f.notes LIKE :kw OR f.operator_name LIKE :kw OR f.team_name LIKE :kw)")

        feedback_rows = conn.execute(text(f"""
            SELECT
              f.id, f.serial_number, f.approval_status, f.is_current, f.applicant_name,
              f.feedback_date, f.team_name, f.operator_name, f.sales_7d, f.units_7d,
              f.profit_7d, f.notes, f.task_detail_text, f.submitted_at, f.completed_at,
              COUNT(a.id) AS attachment_count,
              GROUP_CONCAT(DISTINCT a.file_name ORDER BY a.attachment_order SEPARATOR '；') AS attachment_names
            FROM ops_daily_feedback f
            LEFT JOIN ops_daily_feedback_attachment a ON a.feedback_id = f.id
            WHERE {' AND '.join(fb_where)}
            GROUP BY f.id
            ORDER BY f.feedback_date DESC, f.submitted_at DESC, f.id DESC
            LIMIT :limit
        """), fb_params).mappings().all()

        raw_rows = [dict(r) for r in feedback_rows]
        visible_rows: List[Dict[str, Any]] = []
        items: List[Dict[str, Any]] = []

        for row in raw_rows:
            op_name = _clean_text(row.get("operator_name"))
            full_text = "\n".join([
                _clean_multiline_text(row.get("task_detail_text")),
                _clean_multiline_text(row.get("notes")),
            ])
            action_text = _extract_action_text(full_text)
            document_entities = _extract_entities(full_text, all_shop_names)
            action_entities = _extract_entities(action_text, all_shop_names)
            entities = {
                "shops": document_entities["shops"],
                "asins": action_entities["asins"],
                "skus": action_entities["skus"],
            }
            shops = _shop_scope_for_feedback(op_name, document_entities["shops"], operator_shop_map, all_shop_set)
            if shop and shop != "all":
                shops = [s for s in shops if s == shop]
            if sid_filter is not None:
                if not shops and not entities["asins"] and not entities["skus"]:
                    continue
            elif shop and shop != "all" and not shops:
                continue

            visible_rows.append(row)
            feedback_date = _date_or_none(row.get("feedback_date")) or max_feedback_date
            before_start = feedback_date - timedelta(days=windowDays)
            before_end = feedback_date - timedelta(days=1)
            after_start = feedback_date + timedelta(days=1)
            after_end = min(feedback_date + timedelta(days=windowDays), latest_metric_date)
            before_days = max((before_end - before_start).days + 1, 0)
            after_days = max((after_end - after_start).days + 1, 0)

            metrics = _sum_metric_sql(
                conn,
                shops=shops,
                asins=entities["asins"],
                skus=entities["skus"],
                before_start=before_start,
                before_end=before_end,
                after_start=after_start,
                after_end=after_end,
                sid_filter=sid_filter,
            )
            classification = _classify_effect(metrics, before_days, after_days, windowDays)
            action_types = _action_types(action_text)
            action_breakdown = _build_action_breakdown(action_text, action_types)
            effect_insight = _effect_insight(classification, metrics, before_days, after_days)
            metrics = _round_metric(metrics)
            if effect != "all" and classification["effect_level"] != effect:
                continue

            item = {
                "id": row.get("id"),
                "serial_number": row.get("serial_number"),
                "feedback_date": _fmt_date(feedback_date),
                "operator_name": op_name or "-",
                "team_name": row.get("team_name") or "-",
                "status": row.get("approval_status") or "",
                "status_label": _status_label(row.get("approval_status") or ""),
                "is_current": bool(row.get("is_current")),
                "shops": shops,
                "asins": entities["asins"][:12],
                "skus": entities["skus"][:12],
                "action_types": action_types,
                "action_text": action_text,
                "action_breakdown": action_breakdown,
                "action_complete": action_types != ["填写不完整"],
                "expected_impact": "；".join(_uniq(_ACTION_EXPECTED_IMPACT.get(t, _ACTION_EXPECTED_IMPACT["其他"]) for t in action_types)),
                "effect_insight": effect_insight,
                "form_metrics": {
                    "sales_7d": round(_to_float(row.get("sales_7d")), 2),
                    "units_7d": round(_to_float(row.get("units_7d")), 2),
                    "profit_7d": round(_to_float(row.get("profit_7d")), 2),
                },
                "attachment_count": int(row.get("attachment_count") or 0),
                "attachment_names": row.get("attachment_names") or "",
                "compare": {
                    "window_days": windowDays,
                    "before_start": _fmt_date(before_start),
                    "before_end": _fmt_date(before_end),
                    "after_start": _fmt_date(after_start) if after_days else "",
                    "after_end": _fmt_date(after_end) if after_days else "",
                    "before_days": before_days,
                    "after_days": after_days,
                    "tracking_day": min(after_days, windowDays),
                    "conclusion_date": _fmt_date(feedback_date + timedelta(days=windowDays)),
                    "matched": sum(int(metrics.get(k) or 0) for k in (
                        "before_sale_rows", "after_sale_rows", "before_margin_rows", "after_margin_rows"
                    )) > 0,
                    **metrics,
                },
                **classification,
            }
            items.append(item)

        effect_counter = Counter(i["effect_level"] for i in items)
        action_counter = Counter(t for i in items for t in i["action_types"] if t != "填写不完整")
        evaluable_levels = {"good", "bad", "flat"}
        evaluable_items = [item for item in items if item["effect_level"] in evaluable_levels]
        earliest_conclusion = min(
            (item["compare"]["conclusion_date"] for item in items if item["effect_level"] == "watch"),
            default="",
        )
        op_summary: Dict[str, Dict[str, Any]] = {}
        for item in items:
            op = item["operator_name"]
            c = item["compare"]
            row = op_summary.setdefault(op, {
                "operator_name": op,
                "count": 0,
                "good": 0,
                "bad": 0,
                "evaluable_count": 0,
                "profit_daily_delta": 0.0,
                "units_daily_delta": 0.0,
            })
            row["count"] += 1
            row["good"] += 1 if item["effect_level"] == "good" else 0
            row["bad"] += 1 if item["effect_level"] == "bad" else 0
            if item["effect_level"] in evaluable_levels:
                row["evaluable_count"] += 1
                row["profit_daily_delta"] += _to_float(c.get("after_profit_daily")) - _to_float(c.get("before_profit_daily"))
                row["units_daily_delta"] += _to_float(c.get("after_units_daily")) - _to_float(c.get("before_units_daily"))
        operator_summary = sorted(
            (
                {
                    **row,
                    "profit_daily_delta": round(row["profit_daily_delta"], 2),
                    "units_daily_delta": round(row["units_daily_delta"], 2),
                    "good_rate": round(row["good"] / row["evaluable_count"] * 100, 1) if row["evaluable_count"] else None,
                }
                for row in op_summary.values()
            ),
            key=lambda x: (x["profit_daily_delta"], x["good"], -x["bad"]),
            reverse=True,
        )

        summary = {
            "feedback_count": len(items),
            "raw_feedback_count": len(visible_rows),
            "good_count": effect_counter.get("good", 0),
            "bad_count": effect_counter.get("bad", 0),
            "flat_count": effect_counter.get("flat", 0),
            "watch_count": effect_counter.get("watch", 0),
            "none_count": effect_counter.get("none", 0),
            "incomplete_count": sum(1 for item in items if not item["action_complete"]),
            "evaluable_count": len(evaluable_items),
            "good_rate": round(effect_counter.get("good", 0) / len(evaluable_items) * 100, 1) if evaluable_items else None,
            "earliest_conclusion_date": earliest_conclusion,
            "action_types": [{"name": k, "value": v} for k, v in action_counter.most_common()],
            "operator_summary": operator_summary,
        }

        return {
            "success": True,
            "summary": summary,
            "items": items,
            "options": _build_options(visible_rows or raw_rows, operator_shop_map),
            "meta": {
                "startDate": _fmt_date(start_date),
                "endDate": _fmt_date(end_date),
                "latest_feedback_date": _fmt_date(max_feedback_date),
                "latest_sale_date": _fmt_date(max_sale_date),
                "latest_margin_date": _fmt_date(max_margin_date),
                "latest_metric_date": _fmt_date(latest_metric_date),
                "window_days": windowDays,
                "status": status,
            },
        }
