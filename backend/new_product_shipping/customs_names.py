"""Read existing online customs CN names for already authorized shipment rows."""
from collections import defaultdict
from pathlib import Path
import tempfile
import logging
import re

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import bindparam, text

from fba_invoice import online_settings, params
from fba_invoice.online_source import AthenaReader, OnlineSource, OnlineSourceError, SheetBinding
from listing.db import get_db_engine

log = logging.getLogger(__name__)
_TRANSIENT_REASONS = {
    "读取飞书资料失败，请稍后重试": "network",
    "连接雅典娜资料读取接口失败": "network",
    "资料表在读取过程中发生变更，请重新检查": "revision_changed",
    "飞书未完整返回请求的资料范围": "incomplete_response",
}


def _failure_log(event, stage, error):
    
    message = str(error) if isinstance(error, OnlineSourceError) else ""
    code = re.search(r"代码 (\d{1,10})", message)
    log.warning("event=shipping_names.%s stage=%s reason=%s error_type=%s upstream_code=%s",
                event, stage, _TRANSIENT_REASONS.get(message, "source_unavailable"),
                type(error).__name__, code.group(1) if code else "none")


def use_product_names(items):
    for row in items:
        row["product_group"] = row["product_name"]
        row["product_group_source"] = "产品名称（暂用）"
        row.pop("auto_grouped", None)
    return items


def load_name_items(conn, destinations, targets):
    """Resolve only exact, authorized Offers; do not repeat stock/PO queries."""
    query = text("""SELECT DISTINCT l.sid, l.asin, l.seller_sku, l.local_sku, p.sku, p.product_name
                    FROM listing l JOIN productlist p ON p.sku = l.local_sku
                    WHERE l.sid IN :sids AND l.local_sku IN :skus AND l.is_delete = '0'""").bindparams(
        bindparam("sids", expanding=True), bindparam("skus", expanding=True))
    found = {}
    for row in conn.execute(query, {"sids": sorted({t.sid for t in targets}),
                                    "skus": sorted({t.local_sku for t in targets})}).mappings():
        found.setdefault(tuple(str(row[key]).strip().casefold() for key in ("sid", "asin", "seller_sku", "local_sku")), row)
    items = []
    for target in targets:
        row = found.get(tuple(value.casefold() for value in (target.sid, target.asin, target.seller_sku, target.local_sku)))
        if row is not None:
            destination = destinations[target.sid]
            items.append(dict(sid=target.sid, asin=target.asin, msku=target.seller_sku, sku=row["sku"],
                              shop=destination["name"], operator=destination["operator"],
                              product_name=row["product_name"] or target.local_sku))
    return items


def attach(items, destinations):
    use_product_names(items)
    eligible = defaultdict(list)
    for row in items:
        destination = destinations.get(str(row["sid"]), {})
        department = params.normalize_department(destination.get("department"))
        country = params.country_from_shop(row["shop"])
        if department and country:
            eligible[(department, country)].append(row)
    if not eligible:
        return items
    try:
        
        
        configuration = online_settings.load(get_db_engine(), check_schema=False)
    except (SQLAlchemyError, OnlineSourceError) as error:
        _failure_log("failed", "settings", error)
        for row in items:
            row["product_group_source"] = "产品名称（在线品名读取失败，暂用）"
        return items
    groups = defaultdict(list)
    for (department, country), rows in eligible.items():
        binding = configuration["data"]["departments"].get(department, {}).get("countries", {}).get(country)
        if binding:
            groups[(department, country)] = [(row, binding) for row in rows]
    if not groups:
        return items
    retries_left = 1

    def read(operation, stage):
        nonlocal retries_left
        try:
            return operation()
        except OnlineSourceError as error:
            if not retries_left or str(error) not in _TRANSIENT_REASONS:
                raise
            retries_left -= 1
            _failure_log("retry", stage, error)
            return operation()

    reader = None
    try:
        reader = read(AthenaReader, "authentication")
        source = OnlineSource(reader, Path(tempfile.gettempdir()) / "portal-shipping-names")
        for (department, country), entries in groups.items():
            try:
                materials = read(lambda: source.customs(SheetBinding(**entries[0][1]),
                    [r["sku"] for r, _ in entries], include_images=False), "sheet")
                for row, _ in entries:
                    match = materials.customs.get(row["sku"].strip())
                    name = str(match.name_cn or "").strip() if match else ""
                    if name:
                        row["product_group"] = name
                        row["product_group_source"] = f"在线海关品名 · {department} · {country}"
            except OnlineSourceError as error:
                _failure_log("failed", "sheet", error)
                for row, _ in entries:
                    row["product_group_source"] = "产品名称（在线品名读取失败，暂用）"
    except OnlineSourceError as error:
        _failure_log("failed", "authentication", error)
        for entries in groups.values():
            for row, _ in entries:
                row["product_group_source"] = "产品名称（在线品名读取失败，暂用）"
    finally:
        if reader is not None:
            reader.close()
    return items
