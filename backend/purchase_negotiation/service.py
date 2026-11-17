from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .schemas import ReportQuery
from .formatting import display_number
from .trends import monthly_trend

GROUPS = (
    {"key": "jingpu", "label": "精铺", "wid": 8905, "warehouse": "演示业务组08", "top": 100},
    {"key": "puhuo", "label": "铺货", "wid": 15287, "warehouse": "演示业务组07", "top": 50},
    {"key": "australia", "label": "澳洲铺货", "wid": 13964, "warehouse": "演示业务组09", "top": 50},
    {"key": "shein", "label": "希音", "wid": 8868, "warehouse": "Shein本地仓", "top": 50},
)


def period(query, today=None):
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    
    if query.start is None and query.end is None:
        end = today.replace(day=1) - timedelta(days=1)
    else:
        end = query.end or today
    month_index = end.year * 12 + end.month - 1 - 2
    start = query.start or date(month_index // 12, month_index % 12 + 1, 1)
    if start > end or (end - start).days > 366:
        raise HTTPException(422, "日期范围须为1至367天，开始日期不能晚于结束日期")
    if end > today:
        raise HTTPException(422, "结束日期不能晚于今天")
    return start, end


def decimal(value):
    if value is None or value == "":
        return None
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def iso(value):
    return value.isoformat(sep=" ") if isinstance(value, datetime) else str(value) if value else None


def aggregate(rows, query, start, end, watermark=None):
    groups = {g["wid"]: dict(g, items=[], records=[]) for g in GROUPS}
    buckets = defaultdict(list)
    issues = defaultdict(int)
    seen = set()
    for row in rows:
        key = (row["order_sn"], row["item_id"])
        if key in seen:
            continue
        seen.add(key)
        if str(row.get("status_text") or "").strip() == "已作废" or row.get("is_deleted"):
            continue
        if row.get("wid") not in groups:
            continue
        groups[row['wid']]['records'].append(record(row))
        sku = str(row.get("sku") or "").strip()
        quantity = decimal(row.get("quantity_real"))
        if not sku or quantity is None or quantity <= 0:
            issues["excluded_invalid_sku_or_quantity"] += 1
            continue
        if row.get("wid") not in groups:
            continue
        currency = str(row.get("purchase_currency") or "未知币种")
        buckets[(row["wid"], sku, currency)].append(row)
    for (wid, sku, currency), history in buckets.items():
        history.sort(key=lambda r: (r.get("order_time") or datetime.min, r.get("create_time") or datetime.min,
                                    str(r["order_sn"]), int(r["item_id"])), reverse=True)
        ordered = [r for r in history if r.get("order_time")]
        latest = ordered[0] if ordered else None
        name = (latest or history[0]).get("product_name") or ""
        supplier_names = sorted({r.get("supplier_name") or "未填写供应商" for r in history})
        supplier_ids = {(r.get("supplier_id"), r.get("supplier_name")) for r in history}
        batches = []
        total_quantity = Decimal(0)
        total_amount = Decimal(0)
        missing_amounts = 0
        zero_prices = 0
        tax_contexts = set()
        for r in history:
            qty = decimal(r["quantity_real"])
            price, amount = decimal(r.get("price")), decimal(r.get("amount"))
            total_quantity += qty
            if amount is None:
                missing_amounts += 1
            else:
                total_amount += amount
            zero_prices += int(price is None or price <= 0)
            tax_contexts.add((r.get("is_tax"), str(r.get("tax_rate"))))
            batches.append(record(r))
        reasons = [f"窗口内采购{display_number(total_quantity)}件，涉及{len({r['order_sn'] for r in history})}张采购单"]
        if len(supplier_ids) > 1:
            reasons.append("存在多供应商采购，可核对同规格报价")
        if len(ordered) > 1:
            reasons.append("有复购记录，可洽谈累计采购阶梯价")
        warnings = []
        if len(ordered) != len(history):
            warnings.append(f"{len(history)-len(ordered)}条尚无下单时间，已纳入采购量；最新单价只取已下单记录")
        if zero_prices:
            warnings.append(f"{zero_prices}条零价或缺价格，不能作为最低报价")
        if len(tax_contexts) > 1:
            warnings.append("含税标识或税率不一致，议价前核对价格口径")
        if missing_amounts:
            warnings.append(f"{missing_amounts}条缺少金额，总采购金额未知")
        item = {
            "sku": sku, "product_name": name, "currency": currency,
            "quantity": float(total_quantity), "amount": None if missing_amounts else float(total_amount),
            "known_amount": float(total_amount), "latest_price": float(decimal(latest.get("price"))) if latest and decimal(latest.get("price")) is not None else None,
            "latest_supplier": latest.get("supplier_name") if latest else None,
            "latest_order_time": iso(latest.get("order_time")) if latest else None,
            "order_count": len({r['order_sn'] for r in history}), "supplier_count": len(supplier_ids),
            "suppliers": supplier_names, "reasons": reasons, "warnings": warnings, "batches": batches,
        }
        item['monthly_trend'] = monthly_trend(batches, start, end, query.date_basis)
        item['high_price'] = currency == 'CNY' and item['latest_price'] is not None and item['latest_price'] > 15
        groups[wid]["items"].append(item)
    result = []
    for g in groups.values():
        if query.group != "all" and query.group != g["key"]:
            continue
        items = sorted(g["items"], key=lambda r: (-r["quantity"], r["sku"], r["currency"]))
        for rank, item in enumerate(items, 1):
            item["rank"] = rank
        g["sku_count"] = len(items)
        g["total_quantity"] = sum(r["quantity"] for r in items)
        g["top"] = query.top or g["top"]
        selected = items[:g["top"]] if query.scope == 'top' else items
        g["candidate_count"] = len(selected)
        needle = query.keyword.strip().casefold()
        g["items"] = [r for r in selected if not needle or needle in " ".join(
            [r['sku'], r['product_name'], *r['suppliers']]).casefold()]
        g["selected_quantity"] = sum(r["quantity"] for r in g["items"])
        selected_keys = {(r['sku'], r['currency']) for r in g['items']}
        g['records'] = [r for r in g['records'] if
                        (query.scope == 'all' and not needle)
                        or (r['sku'], r['currency']) in selected_keys
                        or (query.scope == 'all' and needle and
                            needle in ' '.join([r['sku'], r['product_name'], r['supplier']]).casefold())]
        g['record_count'] = len(g['records'])
        g['suppliers'] = supplier_rollup(g['records'])
        result.append(g)
    return {"start": str(start), "end": str(end), "date_basis": query.date_basis,
            "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            "source_watermark": iso(watermark), "groups": result, "issues": dict(issues),
            "keyword": query.keyword, "scope": query.scope,
            "notes": ["默认最近三个完整自然月，随月份滚动；默认按实际下单时间。自选日期保留，月度环比仅比较完整自然月。",
                      "排除已作废和已删除采购行；其余状态保留，尚未下单记录单独提示。",
                      "按精确SKU和币种分组，不跨币种合计金额；数量为采购单位，不能当不同SKU相同实物件数。",
                      "金额来自采购子项amount，不含表头运费及其他费用；最新单价、供应商取窗口内最近已下单采购行。",
                      "默认展示全部数据；Top仅为辅助筛选。界面分页不限制下载数量，下载包含筛选范围内全部采购明细。",
                      "采购明细保留缺SKU、零数量等原始记录；产品汇总仅统计SKU有效且采购量为正的记录，并提示排除数量。",
                      "候选理由来自采购事实，不是供应商报价承诺或已实现降本；同SKU仍需核实规格、单位及税费。"]}


def report(query, paginate=True, supplier_id=None, skus=None):
    from .source import read_lines
    start, end = period(query)
    wids = [g['wid'] for g in GROUPS if g['key'] == query.group] if query.group != 'all' else None
    rows, watermark = (read_lines(start, end, query.date_basis, False, skus, wids)
                       if skus is not None or wids is not None else read_lines(start, end, query.date_basis))
    if skus is not None:
        
        selected = set(skus)
        rows = [r for r in rows if str(r.get('sku') or '').strip() in selected]
    if supplier_id is not None:
        rows = [r for r in rows if r.get('supplier_id') == supplier_id]
    data = aggregate(rows, query, start, end, watermark)
    for g in data['groups']:
        g['matched_count'] = len(g['items'])
        g['supplier_count'] = len(g['suppliers'])
        if paginate:
            a, b = (query.page-1)*query.page_size, query.page*query.page_size
            g['items'] = g['items'][a:b] if query.view == 'products' else []
            g['records'] = g['records'][a:b] if query.view == 'records' else []
            g['suppliers'] = g['suppliers'][a:b] if query.view == 'suppliers' else []
    return data


def record(row):
    def num(key):
        value = decimal(row.get(key))
        return float(value) if value is not None else None
    return {
        'order_sn': row['order_sn'], 'item_id': row['item_id'],
        'sku': str(row.get('sku') or '').strip(), 'product_name': row.get('product_name') or '',
        'order_time': iso(row.get('order_time')), 'create_time': iso(row.get('create_time')),
        'quantity': num('quantity_real'), 'price': num('price'), 'amount': num('amount'),
        'supplier_id': row.get('supplier_id'), 'supplier': row.get('supplier_name') or '未填写供应商',
        'status': row.get('status_text') or '未知', 'currency': row.get('purchase_currency') or '未知币种',
        'is_tax': row.get('is_tax'), 'tax_rate': str(row['tax_rate']) if row.get('tax_rate') is not None else '',
    }


def supplier_rollup(records):
    totals = {}
    for r in records:
        key = (r['supplier_id'], r['supplier'], r['currency'])
        s = totals.setdefault(key, {'supplier_id': r['supplier_id'], 'name': r['supplier'], 'currency': r['currency'],
                                   'quantity': Decimal(0), 'amount': Decimal(0), 'missing_amount': False,
                                   'missing_quantity': False, 'skus': set(), 'orders': set(), 'records': 0})
        s['skus'].add(r['sku']) if r['sku'] else None
        s['orders'].add(r['order_sn']); s['records'] += 1
        if r['quantity'] is None: s['missing_quantity'] = True
        else: s['quantity'] += Decimal(str(r['quantity']))
        if r['amount'] is None: s['missing_amount'] = True
        else: s['amount'] += Decimal(str(r['amount']))
    return sorted([dict(s, sku_count=len(s['skus']), order_count=len(s['orders']),
                        skus=sorted(s['skus']), orders=sorted(s['orders']),
                        quantity=None if s['missing_quantity'] else float(s['quantity']),
                        amount=None if s['missing_amount'] else float(s['amount'])) for s in totals.values()],
                  key=lambda s: (-(s['quantity'] or 0), s['name'], s['currency']))
