"""Read the five fixed warehouses. Never infer missing age bands or write ERP."""
import hashlib
import io
import json
import logging
import re

import openpyxl

from procurement_clearance import execution, records, service

log = logging.getLogger(__name__)


def quantity(value, label):
    if value is None or isinstance(value, bool):
        raise service.ConversionError(f"{label}缺失，未生成库存快照")
    number = service.number(value, label)
    if number != number.to_integral_value():
        raise service.ConversionError(f"{label}不是整数")
    return int(number)


def normalize(row, warehouse):
    sku = str(row.get("sku") or "").strip()
    if not sku:
        raise service.ConversionError("领星库存明细缺少SKU")
    ages = row.get("stock_age_list")
    if not isinstance(ages, list):
        raise service.ConversionError(f"{sku}缺少库龄信息")
    bands = {}
    for band in ages:
        name = str(band.get("name") or "").strip()
        if name not in service.AGES or name in bands:
            raise service.ConversionError(f"{sku}库龄分段与模板不一致，请核对领星库龄设置")
        bands[name] = quantity(band.get("qty"), sku + name)
    if set(bands) != set(service.AGES):
        raise service.ConversionError(f"{sku}库龄分段不完整")
    locked = row.get("good_lock_num")
    if locked is None:
        locked = quantity(row.get("product_lock_num"), sku + "锁定量") - quantity(row.get("bad_lock_num"), sku + "次品锁定量")
    return {"SKU": sku, "品名": "", "仓库": warehouse,
            "可用量": quantity(row.get("product_valid_num"), sku + "可用量"),
            "可用锁定量": quantity(locked, sku + "可用锁定量"),
            "待到货量": quantity(row.get("quantity_receive"), sku + "待到货量"),
            "期望待到货量": quantity(row.get("expect_pending_num"), sku + "期望待到货量"),
            **bands, "领星店铺ID": str(row.get("seller_id") or "0"), "FNSKU": str(row.get("fnsku") or ""),
            "平均库龄": quantity(row.get("average_age"), sku + "平均库龄")}


def warehouse_ids():
    data = execution.api_read("/erp/sc/data/local_inventory/warehouse", {"type": 1, "offset": 0, "length": 1000}).get("data")
    if not isinstance(data, list) or len(data) >= 1000:
        raise service.ConversionError("领星仓库列表不完整")
    result = {}
    for name in service.WAREHOUSES:
        matches = {str(r.get("wid") or r.get("id")) for r in data
                   if str(r.get("name") or r.get("warehouse_name") or r.get("cangku_name") or "").strip() == name}
        if len(matches) != 1 or not next(iter(matches)).isdigit():
            raise service.ConversionError(name + "未唯一匹配领星仓库")
        result[name] = next(iter(matches))
    return result


def inventory_rows(wid, sku=None):
    offset, expected = 0, None
    while True:
        body = {"wid": str(wid), "offset": offset, "length": 800}
        if sku is not None:
            body["sku"] = sku
        result = execution.api_read("/erp/sc/routing/data/local_inventory/inventoryDetails", body)
        page, total = result.get("data"), result.get("total")
        if isinstance(total, bool) or not str(total).isdigit() or not isinstance(page, list):
            raise service.ConversionError("领星库存分页不完整")
        total = int(total)
        if total > service.MAX_ROWS:
            raise service.ConversionError("库存数量超过查询上限，请联系管理员")
        if expected is not None and total != expected:
            raise service.ConversionError("库存数量在取数期间发生变化，请重新获取")
        expected = total
        if len(page) != min(800, max(0, total - offset)):
            raise service.ConversionError("领星库存分页缺失，请重试")
        for row in page:
            if str(row.get("wid")) != str(wid):
                raise service.ConversionError("领星返回了非指定仓库的库存")
            if sku is None or row.get("sku") == sku:
                yield row
        offset += len(page)
        if offset >= total:
            return


def warehouse_snapshot(wid):
    
    
    for attempt in range(3):
        try:
            return list(inventory_rows(wid))
        except service.ConversionError as exc:
            if "库存数量在取数期间发生变化" not in str(exc) or attempt == 2:
                raise
            log.warning("event=clearance.inventory.pagination_restart warehouse_id=%s attempt=%s", wid, attempt+1)


def fetch_snapshot(month):
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise service.ConversionError("处理月份格式应为YYYY-MM")
    started = records.now().isoformat()
    ids, rows, raw, counts = warehouse_ids(), [], [], {}
    for name, wid in ids.items():
        counts[name] = 0
        for item in warehouse_snapshot(wid):
            rows.append(normalize(item, name))
            raw.append(item)
            counts[name] += 1
            if len(rows) > service.MAX_ROWS:
                raise service.ConversionError("五仓库存超过150000行，请联系管理员")
        log.info("event=clearance.inventory.warehouse_complete warehouse=%s rows=%s", name, counts[name])
    if not rows:
        raise service.ConversionError("五个仓库未返回库存明细，未生成空快照")
    
    wanted = sorted({r["SKU"] for r in rows if r["可用量"] + r["可用锁定量"] + r["待到货量"] + r["期望待到货量"] > 0})
    names = {}
    for start in range(0, len(wanted), 100):
        page = execution.api_read("/erp/sc/routing/data/local_inventory/batchGetProductInfo", {"skus": wanted[start:start + 100]}).get("data")
        if not isinstance(page, list):
            raise service.ConversionError("领星商品资料返回异常")
        for product in page:
            sku, name = product.get("sku"), str(product.get("product_name") or "").strip()
            if sku in wanted and name:
                if sku in names and names[sku] != name:
                    raise service.ConversionError(f"{sku}商品名称存在冲突")
                names[sku] = name
    missing = set(wanted) - names.keys()
    if missing:
        raise service.ConversionError(f"{len(missing)}个库存SKU缺少商品名称，请核对领星产品资料")
    headers = [*service.REQUIRED, "领星店铺ID", "FNSKU", "平均库龄"]
    book = openpyxl.Workbook(write_only=True)
    sheet = book.create_sheet("领星五仓库存快照")
    sheet.append(headers)
    for row in rows:
        row["品名"] = names.get(row["SKU"], "")
        cells = []
        for key in headers:
            cell = openpyxl.cell.WriteOnlyCell(sheet, row[key])
            if isinstance(cell.value, str): cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    raw_bytes = json.dumps(raw, ensure_ascii=False).encode("utf-8")
    return stream.getvalue(), raw_bytes, {"source": "lingxing_live", "processingMonth": month,
        "startedAt": started, "queriedAt": records.now().isoformat(), "warehouseRows": counts,
        "rawSha256": hashlib.sha256(raw_bytes).hexdigest(), "rows": len(rows)}
