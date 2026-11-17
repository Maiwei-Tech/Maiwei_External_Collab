"""Pure conversion rules. All database access is injected by the caller."""
from __future__ import annotations

import io
import math
import re
import zipfile
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

WAREHOUSES = {
    "Shein本地仓": ("multi", "希音"), "Temu本地仓": ("multi", "多多"),
    "演示业务组09": ("australia", "澳洲"),
    "演示业务组08": ("amazon", "亚马逊"), "演示业务组07": ("distribution", "铺货"),
}
LABELS = {"multi": "多平台", "australia": "澳洲", "amazon": "亚马逊", "distribution": "铺货"}
AGES = ["0-30天库龄", "31-60天库龄", "61-90天库龄", "91-119天库龄",
        "121-150天库龄", "151-180天库龄", "181天以上库龄"]
HEADERS = ["SKU", "品名", "组别", "可用量", "可用锁定量", "在仓库存", "待到货量",
           "期望待到货量", "在途库存", "总库存", "单价", "在仓金额", "在途金额", "总金额",
           *AGES, "120天以上库存", "120天以上库存金额总", "运营方案"]
CHILD_HEADERS = HEADERS[:5] + ["待到货量", "期望待到货量", "在仓库存"] + HEADERS[8:]
HEADERS.insert(3, "创建人（负责人）")
CHILD_HEADERS.insert(3, "创建人（负责人）")
REQUIRED = ["SKU", "品名", "仓库", "可用量", "可用锁定量", "待到货量", "期望待到货量", *AGES]
MAX_ROWS = 150_000
MONEY_FIELDS = {"单价", "在仓金额", "在途金额", "总金额", "120天以上库存金额总"}


def is_disposal_plan(value):
    text = str(value or '').strip()
    if text.startswith(('异常｜原因：', '发走｜月份：')):
        return False
    
    return not text.startswith('其他方案：') and '弃置' in text


def money(value):
    if value is None: return None
    try:
        return number(value, "金额").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ConversionError("金额超出支持范围") from None


def round_row_money(row, *, json_values=False):
    price = money(row.get("单价"))
    row["单价"] = price
    for target, quantity in [("在仓金额", "在仓库存"), ("在途金额", "在途库存"),
                             ("总金额", "总库存"), ("120天以上库存金额总", "120天以上库存")]:
        row[target] = money(number(row[quantity], quantity) * price) if price is not None else None
    if json_values:
        for key in MONEY_FIELDS:
            if row.get(key) is not None: row[key] = float(row[key])
    return row


class ConversionError(ValueError):
    pass


def sku_value(value, number_format="General"):
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ConversionError("SKU不能是布尔值")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value != int(value):
            raise ConversionError("SKU数字必须是整数，请按文本格式上传")
        result = str(int(value))
        if re.fullmatch(r"0+", number_format):
            result = result.zfill(len(number_format))
        return result
    return str(value).strip()


def number(value, location):
    if value is None or str(value).strip() == "":
        raise ConversionError(f"{location}为空，请补齐数字（零库存请填写0）")
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation:
        raise ConversionError(f"{location}不是有效数字") from None
    if not result.is_finite() or result < 0:
        raise ConversionError(f"{location}必须为非负数字")
    return result


def workbook(content, *, max_unpacked_mb=160):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            if sum(x.file_size for x in z.infolist()) > max_unpacked_mb * 1024 * 1024:
                raise ConversionError("Excel解压后过大，请拆分文件")
        return openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=False)
    except (zipfile.BadZipFile, OSError, KeyError, ValueError) as exc:
        if isinstance(exc, ConversionError):
            raise
        raise ConversionError("无法读取Excel，请上传有效的.xlsx文件") from None


def normalized(value):
    return str(value or "").strip().lstrip("*＊").casefold()


def read_inventory(content, *, aged_only=False):
    wb = workbook(content)
    output, skipped, count = [], Counter(), 0
    try:
        for sheet in wb:
            sheet.reset_dimensions()  
            iterator = sheet.iter_rows()
            first = next(iterator, ())
            if not first or not any(c.value is not None for c in first):
                continue
            names = [str(c.value or "").strip() for c in first]
            names = ["SKU" if normalized(n) == "sku" else n for n in names]
            if len([n for n in names if n]) != len(set(n for n in names if n)):
                raise ConversionError(f"{sheet.title}有重复列名")
            missing = [name for name in REQUIRED if name not in names]
            if missing:
                raise ConversionError(f"{sheet.title}缺少列：{'、'.join(missing)}")
            for line, cells in enumerate(iterator, 2):
                if not any(c.value is not None for c in cells):
                    continue
                count += 1
                if count > MAX_ROWS:
                    raise ConversionError("库存文件最多支持150000行")
                values = {name: cell.value for name, cell in zip(names, cells)}
                wh = str(values.get("仓库") or "").strip()
                if wh not in WAREHOUSES:
                    raise ConversionError(f"{sheet.title}第{line}行仓库不支持：{wh or '空白'}")
                sku_cell = cells[names.index("SKU")]
                sku = sku_value(sku_cell.value, sku_cell.number_format)
                if not sku:
                    raise ConversionError(f"{sheet.title}第{line}行SKU为空")
                row = {k: number(values.get(k), f"{sheet.title}第{line}行{k}")
                       for k in ["可用量", "可用锁定量", "待到货量", "期望待到货量", *AGES]}
                row["在仓库存"] = row["可用量"] + row["可用锁定量"]
                row["在途库存"] = row["待到货量"] + row["期望待到货量"]
                row["总库存"] = row["在仓库存"] + row["在途库存"]
                row["120天以上库存"] = sum(row[k] for k in AGES[-3:])
                if row["总库存"] <= 0 or aged_only and row["120天以上库存"] <= 0:
                    skipped[wh] += 1
                    continue
                row.update(SKU=sku, 品名=str(values.get("品名") or "").strip(),
                           组别=str(values.get("组别") or "").strip(), 仓库=wh,
                           sourceSheet=sheet.title, sourceRow=line)
                output.append(row)
                if "领星店铺ID" in values:
                    row.update(sellerId=str(values.get("领星店铺ID") or "0"),
                               fnsku=str(values.get("FNSKU") or ""),
                               averageAge=float(number(values.get("平均库龄"), "平均库龄")))
    finally:
        wb.close()
    if not count:
        raise ConversionError("库存文件没有数据行")
    return output, dict(skipped), count


def read_prices(content):
    wb = workbook(content, max_unpacked_mb=512)
    result = {}
    aliases = {f"{v}单价": k for k, v in LABELS.items()}
    aliases.update({v: k for k, v in LABELS.items()})
    aliases.update({k: k for k in [*LABELS, *(g + '_child' for g in LABELS)]})
    try:
        nonempty = []
        for s in wb:
            s.reset_dimensions()
            rows = s.iter_rows()
            header = next(rows, ())
            if not any(c.value is not None for c in header):
                continue
            if len(header) < 2 or normalized(header[0].value) != "sku":
                raise ConversionError(f"均价表{s.title}第一列标题必须为SKU（支持*SKU）")
            if str(header[1].value or "").strip() not in {"均价", "单价"}:
                raise ConversionError(f"均价表{s.title}第二列标题必须为均价或单价")
            prices = {}
            for line, cells in enumerate(rows, 2):
                if line > MAX_ROWS + 1:
                    raise ConversionError("均价表最多支持150000行/工作表")
                if not any(c.value is not None for c in cells):
                    continue
                sku = sku_value(cells[0].value, cells[0].number_format)
                if not sku:
                    raise ConversionError(f"均价表{s.title}第{line}行SKU为空")
                price = money(number(cells[1].value if len(cells) > 1 else None, f"均价表{s.title}第{line}行单价"))
                key = sku.casefold()
                if key in prices and prices[key] != price:
                    raise ConversionError(f"均价表{s.title}的SKU {sku}存在不同单价")
                prices[key] = money(price)
            nonempty.append((s.title, prices))
        if len(nonempty) == 1 and nonempty[0][0] not in aliases:
            return {"shared": nonempty[0][1]}
        for title, prices in nonempty:
            if title not in aliases:
                raise ConversionError(f"多工作表均价文件存在未知名称：{title}")
            key = aliases[title]
            if key in result:
                raise ConversionError("均价表的平台名称重复")
            result[key] = prices
    finally:
        wb.close()
    if not result:
        raise ConversionError("均价表没有可读取的工作表")
    return result


def price_for(prices, group, sku, child=False):
    key = group + '_child' if child and group + '_child' in prices else group
    return prices.get(key, prices.get('shared', {})).get(str(sku).casefold())


def sheet_names(group):
    return ["希音库存分析", "希音子体", "多多库存分析", "多多子体"] if group == "multi" else ["库存分析", "子体"]



def select_plan(info, warehouse):
    """Prefer an exact warehouse match; otherwise the latest valid plan for this exact SKU."""
    plans = info.get('plans', {})
    if warehouse in plans:
        return plans[warehouse], warehouse, 'same_warehouse'
    candidates = []
    for origin, plan in plans.items():
        
        
        if str(plan.get('status', '-2')) not in {'2', '-2'}:
            continue
        try:
            at = datetime.fromisoformat(str(plan.get('create_time') or ''))
        except ValueError:
            continue
        if at.tzinfo is not None:
            continue
        candidates.append((at, str(plan.get('plan_sn') or ''), origin, plan))
    if not candidates:
        return {}, '', ''
    _, _, origin, plan = max(candidates, key=lambda value: value[:3])
    return plan, origin, 'cross_warehouse'


def convert(rows, prices, identities, overrides=None):
    groups = {k: {name: [] for name in sheet_names(k)} for k in LABELS}
    issues = []
    overrides = overrides or {}
    overrides = {k.casefold(): v for k, v in overrides.items()}
    for source in rows:
        row = dict(source)
        sku = row["SKU"]
        group, platform = WAREHOUSES[row["仓库"]]
        info = identities.get(sku.casefold(), {})
        plan, plan_warehouse, plan_match = select_plan(info, row["仓库"])
        row["planWarehouse"] = plan_warehouse
        row["planMatch"] = plan_match
        row["组别"] = row["组别"] or overrides.get(sku.casefold()) or plan.get("team", "")
        row["planSn"] = plan.get("plan_sn", "")
        row["planCreator"] = plan.get("creator_real_name") or ""
        row["planCreatedAt"] = str(plan.get("create_time") or "")
        row["planSource"] = plan.get("plan_source") or info.get("planLookup", {}).get("source", "")
        row["planQueriedAt"] = plan.get("queried_at") or info.get("planLookup", {}).get("queriedAt", "")
        row["planLookupError"] = info.get("planLookup", {}).get("error", "")
        row["planLookup"] = info.get("planLookup", {})
        row["groupPeople"] = plan.get("group_people", [])
        row["groupBasis"] = plan.get("group_basis", "")
        from procurement_clearance.assignment_rules import apply_row
        apply_row(group, row)
        routing = info.get('ownerRouting', {}).get(row['仓库'], {})
        row.update(routing)
        if routing.get('resolvedGroup'): row['组别'] = routing['resolvedGroup']
        row["planRemark"] = "；".join(dict.fromkeys(str(plan.get(k) or "").strip() for k in ["plan_remark", "remark"] if str(plan.get(k) or "").strip()))
        price = price_for(prices, group, sku, bool(info.get('parents')))
        row["单价"] = money(price)
        row["120天以上库存"] = sum(row[k] for k in AGES[-3:])
        for target, quantity in [("在仓金额", "在仓库存"), ("在途金额", "在途库存"),
                                 ("总金额", "总库存"), ("120天以上库存金额总", "120天以上库存")]:
            row[target] = None if price is None else money(row[quantity] * row["单价"])
        row["运营方案"] = ""
        row["isChild"] = bool(info.get("parents"))
        row["parents"] = info.get("parents", [])
        row["issues"] = []
        if routing.get("ownerRoutingError"):
            row["issues"].append("负责人待确认：" + routing["ownerRoutingError"])
        if price is None:
            row["issues"].append("缺少均价，单价及金额留空")
        if not row["组别"]:
            reason = "未找到同SKU有效采购计划" if not plan else (
                "最新采购计划创建人为空" if not row["planCreator"] else
                ("超级管理员计划备注未识别到人员" if not row["groupPeople"] else "超级管理员计划备注人员无法唯一归组") if row["planCreator"].strip() == "超级管理员" else
                "采购计划创建人组别无法唯一匹配" + ("：" + "、".join(plan["teams"]) if plan.get("teams") else ""))
            row["issues"].append("组别待确认：" + reason)
        if row["issues"]:
            issues.append({"sku": sku, "warehouse": row["仓库"], "sourceRow": row["sourceRow"], "messages": row["issues"]})
        suffix = "子体" if row["isChild"] else "库存分析"
        name = platform + suffix if group == "multi" else suffix
        
        groups[group][name].append(row)
    return groups, issues


def display_creator(row):
    """Display remark owners for administrator plans; retain source creator metadata."""
    if row.get('ownerRoutingVersion'):
        return '、'.join(row.get('resolvedOwners', []))
    creator = str(row.get("planCreator", row.get("创建人（负责人）")) or "").strip()
    if creator == "超级管理员":
        from procurement_clearance.source import remark_people
        return "、".join(remark_people(row.get("planRemark")))
    return creator


def export_workbook(sheets):
    from .plan_options import file_text
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        s = wb.create_sheet(name)
        headers = CHILD_HEADERS if name.endswith("子体") else HEADERS
        s.append(headers)
        for row in rows:
            values = []
            for key in headers:
                val = display_creator(row) if key == "创建人（负责人）" else row.get(key)
                if key == "运营方案":
                    val = file_text(val)
                if key in MONEY_FIELDS and val is not None:
                    val = float(money(val))
                if isinstance(val, Decimal):
                    val = float(val)
                values.append(val)
            s.append(values)
            for c in s[s.max_row]:
                if isinstance(c.value, str):
                    c.data_type = "s"  
                if headers[c.column - 1] == "单价":
                    c.number_format = "0.00"
                elif headers[c.column - 1] in MONEY_FIELDS:
                    c.number_format = "#,##0.00"
        for cell in s[1]:
            cell.font = Font(name="宋体", size=12, bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.fill = PatternFill("solid", fgColor="FFFF00" if cell.column >= 22 else "F2F4F7")
        s.row_dimensions[1].height = 36
        for col in range(1, len(headers) + 1):
            s.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 18
        s.column_dimensions["A"].width = 24
        s.column_dimensions["B"].width = 48
        s.column_dimensions[openpyxl.utils.get_column_letter(headers.index("运营方案") + 1)].width = 36
        s.freeze_panes = "D2"
        s.auto_filter.ref = s.dimensions
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


def creator_after_group(content):
    """Reorder cached downloads without changing saved approval/source snapshots."""
    from copy import copy
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        if 'xl/workbook.xml' not in source.namelist():
            out = io.BytesIO()
            with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
                for name in source.namelist():
                    data = source.read(name)
                    target.writestr(name, creator_after_group(data) if name.endswith('.xlsx') else data)
            return out.getvalue()
    wb = openpyxl.load_workbook(io.BytesIO(content)); changed = False
    for sheet in wb:
        headers = [c.value for c in sheet[1]]
        if '创建人（负责人）' not in headers or '组别' not in headers: continue
        old, group = headers.index('创建人（负责人）'), headers.index('组别')
        if old == group + 1: continue
        order = list(range(len(headers))); order.remove(old)
        order.insert(order.index(group) + 1, old)
        for row in sheet.iter_rows(max_col=len(headers)):
            saved = [(c.value, copy(c._style), c.data_type) for c in row]
            for col, source_col in enumerate(order):
                value, style, kind = saved[source_col]
                row[col].value = value; row[col]._style = style; row[col].data_type = kind
        changed = True
    if not changed:
        wb.close(); return content
    out = io.BytesIO(); wb.save(out); wb.close(); return out.getvalue()
