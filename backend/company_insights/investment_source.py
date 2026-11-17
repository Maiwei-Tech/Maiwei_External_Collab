"""Explicit, bounded reads of existing mirrors. Never calls external services."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from sqlalchemy import text, bindparam

MAX_ROWS = 5000
CATEGORIES = {"purchase": "采购", "freight": "头程", "advertising": "广告", "store": "店铺费用", "unknown": "待分类"}


def month_range(month):
    if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", month):
        raise ValueError("月份格式须为 YYYY-MM")
    start = date.fromisoformat(month + "-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, end


def number(value):
    try:
        n = Decimal(str(value).replace(",", "").strip())
        return n if n.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def clean(value):
    """Keep the business purpose, never bank accounts, email addresses or payee instructions."""
    lines = [line for line in str(value or "").splitlines()
             if not re.search(r"收款|银行|账户|账号|支付宝|微信|开户|身份证|https?://|@", line, re.I)]
    return re.sub(r"(?<![A-Za-z0-9])\d{8,}(?![A-Za-z0-9])", "[已隐藏]", " ".join(lines))[:240]


def form_info(raw):
    try:
        form = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {"purpose": "", "date": None}
    texts, dates = [], []
    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            label, content = value.get("name"), value.get("value")
            if label in {"付款事由", "业务用途", "充值原因"} and isinstance(content, str):
                texts.append(clean(content))
            if label in {"付款日期", "预计充值日期"} and isinstance(content, str):
                try:
                    if "T" in content:
                        parsed = datetime.fromisoformat(content.replace("Z", "+00:00"))
                        if parsed.tzinfo is None:
                            raise ValueError("日期时区未记录")
                        dates.append(parsed.astimezone(ZoneInfo("Asia/Shanghai")).date())
                    else:
                        dates.append(date.fromisoformat(content))
                except ValueError:
                    pass
            
            if value.get("type") == "fieldList" or not value.get("type"):
                for key in ("value", "children", "fieldList", "fields"):
                    if isinstance(value.get(key), (list, dict)):
                        walk(value[key])
    walk(form)
    return {"purpose": " / ".join(dict.fromkeys(filter(None, texts)))[:240],
            "date": dates[0] if len(set(dates)) == 1 else None}


def category_hint(purpose):
    hits = [key for key, words in {
        "purchase": ("采购", "货款", "进货"), "freight": ("头程", "空派", "海派", "运费"),
        "advertising": ("广告",), "store": ("注册", "月租", "商标", "软件", "英代", "欧代", "服务费")
    }.items() if any(word in purpose for word in words)]
    return hits[0] if len(hits) == 1 else "unknown"


def shop_ids(labels, shops):
    names = defaultdict(set)
    for shop in shops:
        names[shop["name"].strip().upper()].add(shop["sid"])
    return sorted({next(iter(names[label.strip().upper()])) for label in labels
                   if isinstance(label, str) and len(names[label.strip().upper()]) == 1})


def candidate(key, kind, day, amount, currency, category, hints, sku="", *, valid=True,
              automatic=False, funding=False, basis="来源业务日期", source=None, paid=False):
    amount = number(amount)
    if amount is not None:
        if abs(amount) >= Decimal("100000000000000"):
            raise ValueError("来源金额超出18位、4位小数的账本范围，未覆盖现有记录")
        amount = amount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    currency = str(currency or "").strip().upper() or None
    valid = valid and amount is not None
    automatic = automatic and bool(currency)
    return {"source_key": key, "source_kind": kind, "source": source or {},
            "occurred_on": day, "date_basis": basis, "amount": amount,
            "currency": currency, "category": category,
            "shop_hints": hints, "sku_hint": str(sku or "").strip(), "source_valid": int(valid),
            "state": "excluded" if not valid else "funding" if funding else "confirmed" if automatic else "pending",
            "payment_state": "paid" if paid else "unverified"}


def payment_candidates(rows, shops):
    result = []
    for row in rows:
        info = form_info(row.get("form"))
        day = info["date"] or row["application_day"]
        if isinstance(day, datetime):
            day = day.date()
        if not isinstance(day, date):
            continue
        purpose = clean(row.get("purpose")) or info["purpose"]
        ownership_problem = row.get("exclusion_reason") in {
            "MISSING_SHOP", "MISSING_GROUP", "MISSING_SHOP_AND_GROUP"}
        valid = (row["status"] == "APPROVED" and row.get("reverted") is False
                 and (row["included"] or ownership_problem) and number(row["amount"]) is not None)
        topup = row["ownership_source"] == "TOPUP"
        result.append(candidate(f"payment:{row['instance_code']}:{row['row_number']}", "payment", day,
            row["amount"], row["currency"], "unknown" if topup else category_hint(purpose),
            shop_ids([row.get("shop_name") or ""], shops), valid=valid, funding=topup,
            basis="申请表填写日期·未核实付款" if info["date"] else "审批发起日·费用日期待核",
            source={"reference": row.get("serial_number") or row["instance_code"],
                    "status": row["status"], "description": purpose,
                    "shopLabel": row.get("shop_name") or "", "parserIssue": row.get("exclusion_reason"),
                    "originalCurrency": row.get("currency"), "fundingOnly": topup}))
    return result


def read_payments(db, month, shops, *, include_unassigned=False):
    first, last = month_range(month)
    
    statement = text("""SELECT l.instance_code,l.row_number,l.shop_name,l.amount,l.currency,
        l.purpose,l.included,l.exclusion_reason,l.ownership_source,i.status,i.reverted,i.serial_number,
        CAST(to_timestamp(i.source_start_ms/1000.0) AT TIME ZONE 'Asia/Shanghai' AS date) AS application_day,
        i.raw_data->>'form' AS form FROM feishu_payment_lines l
        JOIN feishu_payment_instances i ON i.instance_code=l.instance_code
        WHERE i.source_start_ms>=:first AND i.source_start_ms<:last""" +
        ("" if include_unassigned else " AND UPPER(TRIM(l.shop_name)) IN :names") + " LIMIT 5001")
    if not include_unassigned:
        statement = statement.bindparams(bindparam("names", expanding=True))
    rows = list(db.execute(statement,
        {"first": int(datetime.combine(first, datetime.min.time(), ZoneInfo("Asia/Shanghai")).timestamp()*1000),
         "last": int(datetime.combine(last, datetime.min.time(), ZoneInfo("Asia/Shanghai")).timestamp()*1000),
         "names": [s["name"].strip().upper() for s in shops]}).mappings())
    if len(rows) > MAX_ROWS:
        raise ValueError("付款明细超过单月5000条，未覆盖现有快照")
    return payment_candidates(rows, shops)


def bounded(conn, sql, params, expanding=()):
    statement = text(sql)
    for key in expanding:
        statement = statement.bindparams(bindparam(key, expanding=True))
    rows = [dict(row) for row in conn.execute(statement, params).mappings()]
    if len(rows) > MAX_ROWS:
        raise ValueError("单月来源超过5000行，请按国家或小组缩小范围；未覆盖现有快照")
    return rows


def read_purchases(conn, month, shops, *, include_unassigned=False):
    first, last = month_range(month)
    ids = {s["sid"] for s in shops}
    
    rows = bounded(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ o.order_sn,o.create_time,o.order_time,
        o.purchase_currency,o.status_text,o.pay_status,o.pay_status_text,i.item_id,i.sku,i.sid,i.amount,
        i.product_name FROM erp_purchase_orders o JOIN erp_purchase_order_items i ON i.order_sn=o.order_sn
        WHERE o.create_time>=:first AND o.create_time<:last AND i.is_deleted=0
        AND (i.sid IN :sids""" + (" OR i.sid IS NULL OR i.sid=''" if include_unassigned else "") + """ )
        AND COALESCE(i.source_is_delete,0)=0 LIMIT 5001""", {"first": first, "last": last,
                                                            "sids": sorted(ids)}, ("sids",))
    result = []
    for row in rows:
        sid = str(row["sid"] or "")
        if sid and sid not in ids:
            continue
        valid = row["order_time"] is not None and not re.search(r"作废|取消|撤销|拒绝", row["status_text"] or "")
        paid = valid and row["pay_status"] == 3 and row["pay_status_text"] == "已付清"
        result.append(candidate(f"purchase:{row['order_sn']}:{row['item_id']}", "purchase",
            (row["order_time"] or row["create_time"]).date(), row["amount"], row["purchase_currency"],
            "purchase", [sid] if sid else [], row["sku"], valid=valid, automatic=paid, paid=paid,
            basis="采购下单日" if row["order_time"] else "采购草稿创建日·未下单",
            source={"reference": row["order_sn"], "status": row["status_text"],
                    "paymentStatus": row["pay_status_text"], "description": clean(row["product_name"]),
                    "note": "商品货款；未包含采购单的运费及其他费用"}))
    return result


def read_ads(conn, month, shops):
    if not shops:
        return []
    first, last = month_range(month)
    rows = bounded(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid,SKU AS sku,Currency AS currency,
        seller_sku,ASIN AS asin,SUM(spend) AS spend,COUNT(*) AS records,
        SUM(CASE WHEN spend IS NULL THEN 1 ELSE 0 END) AS missing,MAX(datetime) AS latest
        FROM margin WHERE sid IN :sids AND datetime>=:first AND datetime<:last AND is_parent=0
        GROUP BY sid,SKU,Currency,seller_sku,ASIN HAVING SUM(spend)<>0 OR SUM(spend IS NULL)>0
        LIMIT 5001""", {"sids": [int(s["sid"]) for s in shops if s["sid"].isdigit()],
                          "first": first, "last": last}, ("sids",))
    result = []
    for row in rows:
        identity = json.dumps([str(row["sid"]), row["sku"], row["currency"], row["seller_sku"], row["asin"]])
        key = hashlib.sha256(identity.encode()).hexdigest()
        amount = -number(row["spend"]) if row["spend"] is not None else None
        result.append(candidate(f"ads:{month}:{key}", "advertising", first, amount, row["currency"],
            "advertising", [str(row["sid"])], row["sku"], automatic=not row["missing"],
            valid=not row["missing"], basis="广告消耗所属月·不是充值或付款",
            source={"reference": f"{month} / {row['seller_sku'] or row['asin']}",
                    "description": "领星毛利表广告消耗（原符号取反，冲回抵减）",
                    "latest": str(row["latest"]), "records": row["records"], "missing": int(row["missing"])}))
    return result


def read_freight(conn, month, shops, *, include_unassigned=False):
    first, last = month_range(month)
    rows = bounded(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,shop,shipment_no,actual_freight,
        created_at,ship_date FROM logistics_plan WHERE created_at>=:first AND created_at<:last
        AND actual_freight IS NOT NULL AND TRIM(actual_freight)<>''""" +
        ("" if include_unassigned else " AND UPPER(TRIM(shop)) IN :names") + " LIMIT 5001",
        {"first": first, "last": last, "names": [s["name"].strip().upper() for s in shops]},
        () if include_unassigned else ("names",))
    result = []
    for row in rows:
        amount = number(row["actual_freight"])
        if amount == 0:
            continue  
        result.append(candidate(f"freight:{row['id']}", "freight", row["created_at"].date(),
            amount, None, "freight", shop_ids([row["shop"] or ""], shops),
            basis="物流记录创建日·费用日期及币种待核",
            source={"reference": row["shipment_no"] or f"物流记录{row['id']}",
                    "shopLabel": row["shop"] or "", "description": "物流计划所填实际运费；需核实账单币种和分摊" if amount is not None else "物流计划运费非有效数字，需核对原始记录或凭真实账单补录"}))
    return result
