"""Compact opening-month report card; pure rendering, never sends on import."""
from html import escape
import re


_MONTH_COLORS = ("blue", "purple", "turquoise", "orange", "indigo", "violet")


def _text(value):
    value = escape(str(value), quote=False)
    return re.sub(r"([\\`*_\[\]])", r"\\\1", value).replace("\n", " ")


def _md(content):
    return {"tag": "markdown", "content": content}


def _money(value, currency="¥"):
    if value is None:
        return "待核实"
    
    return f"{currency}{value:,.2f}"


def _units(value):
    return "待核实" if value is None else f"{value:,.0f}件"


def _change(change):
    text = (change or {}).get("text", "待核实")
    
    text = re.sub(r"^\+", "↑", text)
    text = re.sub(r"^-", "↓", text)
    return _text(text).replace(" ¥", "¥")


def _period(start, end):
    if not start or not end:
        return "日期待核实"
    return f"{str(start)[5:].replace('-', '.')}–{str(end)[5:].replace('-', '.')}"


def _panel(title, elements, *, expanded=False, alert=False):
    panel = {
        "tag": "collapsible_panel", "expanded": expanded,
        "header": {"title": _md(title), "padding": "8px",
                   "icon": {"tag": "standard_icon", "token": "demoexternalidentifier0004",
                            "size": "16px 16px"},
                   "icon_position": "right", "icon_expanded_angle": -180},
        "border": {"color": "red" if alert else "grey", "corner_radius": "5px"},
        "padding": "8px", "vertical_spacing": "medium", "elements": elements,
    }
    if alert:
        panel["header"]["background_color"] = "red"
        panel["header"]["title"] = _md(f"<font color='white'>**{title}**</font>")
        panel["header"]["icon"]["color"] = "white"
    return panel


def _followup(row):
    """A data-supported direction to investigate, never an asserted cause."""
    profit = row.get("profit_recent")
    change = row.get("profit_change", {}).get("delta")
    units = row.get("sales_change", {}).get("delta")
    if None in (profit, change, units):
        return "先核实两期数据，再判断改进方向。"
    if profit < 0:
        return "近7日亏损：查亏损商品的售价、成本和费用。"
    if change < 0:
        if units >= 0:
            label = "量增利降" if units > 0 else "量平利降"
            return f"{label}：查单件利润、售价和费用。"
        return "量利双降：查缺货、流量和转化。"
    if units < 0:
        label = "利增量降" if change > 0 else "利平量降"
        return f"{label}：查下降商品的库存和转化。"
    if change > 0:
        return "利润在改善：复盘盈利商品的扩量机会。"
    return "利润持平：复盘同期开售差距，找出可提升商品。"


def _daily_line(row):
    daily = row.get("daily", {})
    return f"日 {_units(daily.get('units'))} / {_money(daily.get('revenue_usd'), '$')}"


def _person_detail(row):
    prefix = f"{row['rank']} · " if row.get("rank") else ""
    name = f"**{prefix}{_text(row['name'])}**"
    if row.get("bottom"):
        name = f"<font color='red'>▼ {name} · **末位**</font>"
    lines = [f"{name}　**月利 {_money(row.get('profit_month'))}**", _daily_line(row)]
    if row.get("rank"):
        lines.append(f"7日环比　利 {_change(row.get('profit_change'))}"
                     f" · 量 {_change(row.get('sales_change'))}")
    else:
        lines.append(_text(row.get("reason") or "暂不参排"))
    return "\n".join(lines)


def build_card(report, *, preview=True):
    """Daily results first, actionable cohort bottoms, expandable full roster."""
    groups = report["groups"]
    observers = report.get("observers", [])
    recent = _period(report["recent_start"], report["recent_end"])
    previous = _period(report["previous_start"], report["previous_end"])
    ranking_period = _period(report.get("ranking_start"), report.get("ranking_end"))
    daily = report.get("daily", {})
    revenue = daily.get("revenue_usd")
    units = daily.get("units")
    daily_date = str(daily.get("date") or report.get("as_of") or "日期待核实")
    revenue_label = "销售额" if revenue is not None else "已知销售额"
    units_label = "销量" if units is not None else "已知销量"
    revenue = revenue if revenue is not None else daily.get("known_revenue_usd")
    units = units if units is not None else daily.get("known_units")
    elements = [
        _md(f"**{_text(daily_date)} 日报**\n"
            f"{revenue_label} **{_money(revenue, '$')} USD**　{units_label} **{_units(units)}**"),
        _md(f"**排名：{ranking_period} 本月利润¥**\n"
            f"环比：{recent} 对比 {previous}"),
    ]
    unknown_revenue = daily.get("revenue_unknown_people", 0)
    unknown_units = daily.get("units_unknown_people", 0)
    if unknown_revenue or unknown_units:
        elements.insert(1, _md(f"日报待核实：销售额{unknown_revenue}人 / 销量{unknown_units}人"))
    alerts = []
    for group in groups:
        for row in group["rows"]:
            if row.get("bottom"):
                month = group["month"]
                month_label = (f"{int(month[5:])}月" if month[:4] == str(report.get("as_of"))[:4]
                               else month)
                alerts.append(_md(
                    f"<font color='red'>**▼ {_text(row['name'])} · {_text(month_label)}末位**</font>　"
                    f"**{_money(row.get('profit_month'))}**\n"
                    f"7日环比　利{_change(row.get('profit_change'))} / 量{_change(row.get('sales_change'))}\n"
                    f"{_followup(row)}"))
    if alerts:
        elements.append(_panel("🔴 同期开售末位 · 今日跟进", alerts, expanded=True, alert=True))
    details = [_md("同开售月按本月累计利润排名 · 日销售额USD")]
    for index, group in enumerate(groups):
        
        color = _MONTH_COLORS[index % len(_MONTH_COLORS)]
        details.append({"tag": "hr"})
        details.append(_md(f"<font color='{color}'>**{_text(group['month'])} 开售**</font>\n\n"
                           + "\n\n".join(_person_detail(row) for row in group["rows"])))
    if observers:
        details.append({"tag": "hr"})
        details.append(_md(f"**观察 / 待核实 · {len(observers)}人**\n\n"
                           + "\n\n".join(_person_detail(row) for row in observers)))
    total = sum(len(group["rows"]) for group in groups) + len(observers)
    if total:
        elements.append(_panel(f"**全员日报与同期开售排名 · {total}人**", details))
    if not groups:
        elements.append(_md("本期暂无可排名人员"))
    elements.append(_md("末位按本月利润判定；环比仅用于分析。"))
    return {
        "schema": "2.0",
        "config": {"width_mode": "fill"},
        "header": {"template": "blue", "title": {"tag": "plain_text", "content":
            f"铺货日报 · {str(report['as_of'])[5:].replace('-', '.') if report['as_of'] else '待同步'}"
            + (" · 预览" if preview else "")}},
        "body": {"direction": "vertical", "vertical_spacing": "small", "elements": elements},
    }


def card_text(card):
    """Exact text inventory for pre-send review and independent readback checks."""
    lines = [card["header"]["title"]["content"]]

    def visit(element):
        if element.get("tag") == "markdown":
            lines.append(element["content"])
        if "header" in element:
            visit(element["header"].get("title", {}))
        for column in element.get("columns", []):
            visit(column)
        for child in element.get("elements", []):
            visit(child)

    visit(card["body"])
    return "\n".join(lines)
