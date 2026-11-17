"""Dual workbook data and offline comparison against historical Amazon reports."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
STOCK_FIELD = "afn-onhand-buyable-quantity"
UK = "Amazon.co.uk"
EU_CHANNELS = {"Amazon.fr", "Amazon.de", "Amazon.it", "Amazon.es", "Amazon.nl",
               "Amazon.com.be", "Amazon.pl", "Amazon.se", "Amazon.ie"}
EU_MARKETS = {"FR", "DE", "IT", "ES", "NL", "BE", "PL", "SE", "IE"}
ASIN = re.compile(r"[A-Z0-9]{10}")


@dataclass
class DualData:
    sales: dict[str, int]
    amounts: dict[str, Decimal]
    markets: dict[tuple[str, str, str], tuple[int, Decimal]]
    inventory: dict[str, int]
    ambiguous_inventory: set[str]
    orders: list[dict[str, str]] | None


def report_rows(body, required):
    body = body.lstrip("\ufeff")
    first = body.split("\n", 1)[0]
    reader = csv.DictReader(io.StringIO(body), delimiter="\t" if "\t" in first else ",")
    fields = [name.strip() for name in (reader.fieldnames or [])]
    if len(set(fields)) != len(fields) or not set(required).issubset(fields):
        raise ValueError("Amazon 报表缺少必要字段")
    reader.fieldnames = fields
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("Amazon 报表行不完整")
        yield row


def collect_data(orders, stock, *, uk):
    sales = Counter()
    amounts = defaultdict(Decimal)
    markets = defaultdict(lambda: (0, Decimal(0)))
    identities = {}
    filtered = []
    for row in report_rows(orders, {"asin", "order-status", "sales-channel", "quantity", "currency", "item-price"}):
        channel = row["sales-channel"]
        if row["order-status"] == "Cancelled" or channel not in ({UK} if uk else EU_CHANNELS):
            continue
        asin, currency = row["asin"], row["currency"]
        try:
            qty, amount = int(row["quantity"]), Decimal(row["item-price"] or "0")
        except (ValueError, InvalidOperation):
            raise ValueError("Amazon 订单的数量或金额无效") from None
        if not ASIN.fullmatch(asin) or not re.fullmatch(r"[A-Z]{3}", currency) or qty < 0 or not amount.is_finite():
            raise ValueError("Amazon 订单的商品、币种或数量无效")
        item_id = row.get("order-item-id", "")
        if item_id:
            key = (row.get("amazon-order-id", ""), item_id)
            if key in identities:
                if identities[key] != row:
                    raise ValueError("Amazon 订单行重复且内容冲突")
                continue
            identities[key] = row
        filtered.append(row)
        sales[asin] += qty
        amounts[asin] += amount
        key = (channel, currency, asin)
        count, revenue = markets[key]
        markets[key] = count + qty, revenue + amount
    stocks = defaultdict(set)
    for row in report_rows(stock, {"asin", STOCK_FIELD}):
        asin, value = row["asin"], row[STOCK_FIELD].strip()
        if ASIN.fullmatch(asin) and value.isdecimal():
            stocks[asin].add(int(value))
    return DualData(dict(sales), dict(amounts), dict(markets),
                    {asin: next(iter(values)) for asin, values in stocks.items() if len(values) == 1},
                    {asin for asin, values in stocks.items() if len(values) > 1}, filtered)
