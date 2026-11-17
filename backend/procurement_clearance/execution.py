"""Post-submission purchase transfer exports. No ERP or approval write APIs."""
import hashlib
import io
import logging
import uuid
import zipfile
import threading
import time
from collections import defaultdict
from pathlib import Path
from decimal import Decimal, InvalidOperation
import openpyxl
from sqlalchemy import select
from procurement_clearance import records, disposal, workflow as w
from procurement_clearance.models import ClearanceConversion as Conversion
from procurement_clearance import storage


EXECUTION_APPROVER_ID = "f96g2bd1"
EXECUTION_APPROVER_NAME = "演示人员018"
WAREHOUSES = {"shein": ("Shein本地仓", "multi", "希音"), "temu": ("Temu本地仓", "multi", "多多"),
              "australia": ("演示业务组09", "australia", "澳洲"), "amazon": ("演示业务组08", "amazon", "亚马逊"),
              "distribution": ("演示业务组07", "distribution", "铺货")}
TEMPLATE = Path(__file__).parent / "templates" / "transfer_import.xlsx"
_READ_LOCKS = defaultdict(threading.Lock)


def milestone(status, tasks):
    if status not in {"PENDING", "APPROVED"}:
        return {"eligible": False, "reason": "审批未在有效审批状态，暂不能生成或下载调拨文件"}
    nodes = {t.get("node_id") for t in tasks if t.get("user_id") == EXECUTION_APPROVER_ID and t.get("status") == "APPROVED" and t.get("node_id")}
    for node in nodes:
        current = [t for t in tasks if t.get("node_id") == node]
        if current and all(t.get("status") == "APPROVED" for t in current):
            return {"eligible": True, "nodeId": node, "approverName": EXECUTION_APPROVER_NAME,
                    "reason": "演示人员018所在审批节点已通过，可准备弃置调拨文件"}
    return {"eligible": False, "reason": "等待演示人员018所在审批节点通过；整个申请尚不必全部结束"}


def allowed(uid, run_id):
    from procurement_clearance import approvals
    state = approvals.sync(uid, run_id, "disposal")
    if not state.get("executionGate", {}).get("eligible"):
        w.fail(state.get("executionGate", {}).get("reason", "审批节点尚未通过"))
    return state


def requested(uid, run_id):
    
    books = {}
    wanted = {}
    for key, (_, file_key, sheet_name) in WAREHOUSES.items():
        if file_key not in books:
            books[file_key] = openpyxl.load_workbook(io.BytesIO(disposal.attachment(uid, run_id, file_key)), read_only=True, data_only=True)
        sheet = books[file_key][sheet_name]
        values = iter(sheet.values)
        headers = next(values)
        column = headers.index("SKU")
        wanted[key] = sorted({str(row[column]).strip() for row in values if row[column] is not None and str(row[column]).strip()})
    for book in books.values(): book.close()
    if sum(map(len, wanted.values())) > 2000:
        w.fail("本批次超过2000个仓库SKU，请联系数字化部拆分实时查询", 422)
    return wanted


def api_read(path, body):
    from purchase_warehouse import lingxing_openapi as lx
    from stock_check.stock_limits import coordinated_request
    if not lx.is_configured():
        w.fail("领星实时查询尚未配置，不能用同步库存代替实时值", 503)
    try:
        app_id, _ = lx._creds()
        from stock_check.core.stock_lingxing import LingxingApiError, is_rate_limited, RATE_LIMIT_WAITS
        
        
        with _READ_LOCKS[(app_id, path)]:
            for attempt in range(len(RATE_LIMIT_WAITS) + 1):
                with coordinated_request(app_id, path, timeout=240) as permit:
                    result = lx._request(path, body)
                    limited = is_rate_limited(LingxingApiError(result.get("code"), result.get("msg") or result.get("message")))
                    if limited:
                        permit.defer(RATE_LIMIT_WAITS[min(attempt, len(RATE_LIMIT_WAITS)-1)])
                if not limited or attempt == len(RATE_LIMIT_WAITS):
                    break
                logging.getLogger(__name__).warning(
                    "event=clearance.lingxing.rate_wait path=%s attempt=%s wait=%s",
                    path, attempt + 1, RATE_LIMIT_WAITS[attempt])
                time.sleep(RATE_LIMIT_WAITS[attempt])
        if result.get("code") not in (0, "0", 200):
            logging.getLogger(__name__).warning("event=clearance.lingxing.read_failed path=%s code=%s", path, str(result.get("code"))[:20])
            if limited:
                w.fail("领星接口繁忙（请求过于频繁），自动排队重试后仍未恢复，请稍后重新获取；原有文件保留，未生成新文件", 503)
            w.fail("领星实时库存查询失败，请稍后刷新；未生成新文件", 503)
        return result
    except Exception as exc:
        from fastapi import HTTPException
        if isinstance(exc, HTTPException): raise
        w.fail("领星实时库存查询不可用，请稍后重试；未生成新文件", 503)


def live_quantities(wanted):
    
    result = api_read("/erp/sc/data/local_inventory/warehouse", {"type": 1, "offset": 0, "length": 1000})
    warehouses = result.get("data")
    if not isinstance(warehouses, list) or len(warehouses) >= 1000:
        w.fail("领星仓库列表未完整返回", 503)
    ids = defaultdict(set)
    for row in warehouses:
        name = str(row.get("name") or row.get("warehouse_name") or row.get("cangku_name") or "").strip()
        wid = str(row.get("wid") or "")
        if wid.isdigit() and int(wid) > 0: ids[name].add(wid)
    output = {}
    endpoint = "/erp/sc/routing/data/local_inventory/inventoryDetails"
    for key, skus in wanted.items():
        output[key] = {}
        if not skus: continue
        matches = ids[WAREHOUSES[key][0]]
        if len(matches) != 1:
            w.fail(WAREHOUSES[key][0] + "未唯一匹配领星仓库", 503)
        wid = next(iter(matches))
        for sku in skus:
            offset, total, quantity = 0, 0, Decimal(0)
            while True:
                result = api_read(endpoint, {"wid": wid, "sku": sku, "offset": offset, "length": 800})
                page = result.get("data")
                raw_total = result.get("total")
                if not isinstance(page, list) or isinstance(raw_total, bool) or not str(raw_total).isdigit():
                    w.fail("领星库存分页信息不完整，未生成文件", 503)
                total = max(total, int(raw_total))
                if len(page) != min(800, max(0, total-offset)) or total > 200000:
                    w.fail("领星库存分页未完整返回，未生成文件", 503)
                for row in page:
                    if row.get("sku") != sku or str(row.get("wid")) != wid: continue
                    try:
                        value = row.get("product_valid_num")
                        if value is None or isinstance(value, bool) or str(value).strip() == "": raise ValueError()
                        number = Decimal(str(value))
                        if not number.is_finite() or number < 0 or number != number.to_integral_value(): raise ValueError()
                        quantity += number
                    except (ValueError, InvalidOperation):
                        w.fail(f"{sku}实时可用量无效，未生成文件", 503)
                offset += 800
                if offset >= total: break
            output[key][sku] = int(quantity)
    return output


def workbook(quantities):
    wb = openpyxl.load_workbook(TEMPLATE)
    sheet = wb.active
    headers = [c.value for c in sheet[1]]
    if len(headers) != 14 or headers[0] != "*SKU" or headers[3] != "可用量调拨":
        w.fail("调拨导入模板发生变化，请联系数字化部", 503)
    for sku, quantity in sorted(quantities.items()):
        if not quantity: continue
        values = [None] * 14
        values[0], values[3] = sku, quantity
        sheet.append(values)
        sheet.cell(sheet.max_row, 1).data_type = "s"
    stream = io.BytesIO(); wb.save(stream); wb.close()
    return stream.getvalue()


def refresh(uid, run_id):
    state = allowed(uid, run_id)
    run = records.get(uid, run_id)
    generation = run["summary"]["disposal"]["id"]
    wanted = requested(uid, run_id)
    started = records.now().isoformat()
    quantities = live_quantities(wanted)
    
    latest = allowed(uid, run_id)
    if latest.get("instanceCode") != state.get("instanceCode"):
        w.fail("审批实例已变化，请重新刷新")
    version = str(uuid.uuid4())
    folder = storage.directory(uid, run_id) / "transfer" / version
    folder.mkdir(parents=True)
    files = []
    try:
        for key, (warehouse, _, _) in WAREHOUSES.items():
            values = quantities[key]
            content = workbook(values)
            (folder / (key + ".xlsx")).write_bytes(content)
            files.append({"key": key, "name": warehouse + "_弃置调拨导入.xlsx", "warehouse": warehouse,
                          "rows": sum(v > 0 for v in values.values()), "quantity": sum(values.values()),
                          "zeroRows": sum(v == 0 for v in values.values()), "sha256": hashlib.sha256(content).hexdigest()})
        with records.SessionLocal() as db:
            current = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one_or_none()
            approval = (current.summary.get("approvals", {}).get("disposal", {}) if current else {})
            if not current or current.summary.get("disposal", {}).get("id") != generation or approval.get("instanceCode") != state["instanceCode"] or not approval.get("executionGate", {}).get("eligible"):
                w.fail("批次或审批已变化，未保存新文件")
            if current.summary.get("transfer", {}).get("startedAt", "") > started:
                w.fail("已有更新的库存查询结果，请刷新页面查看")
            meta = {"id": version, "instanceCode": state["instanceCode"], "disposalId": generation, "files": files,
                    "startedAt": started, "queriedAt": records.now().isoformat(), "source": "lingxing_live"}
            previous = current.summary.get("transfer")
            history = list(current.summary.get("transferHistory", []))
            if previous: history.append(previous)
            current.summary = {**current.summary, "transfer": meta, "transferHistory": history}
            db.commit()
        return meta
    except Exception:
        import shutil
        shutil.rmtree(folder)
        raise


def attachment(uid, run_id, key):
    key = "distribution" if key == "dist" else key
    state = allowed(uid, run_id)
    run = records.get(uid, run_id)
    meta = run["summary"].get("transfer")
    if key not in {*WAREHOUSES, "all"} or not meta:
        w.fail("请先刷新可用量并生成五个调拨文件", 404)
    if meta["instanceCode"] != state["instanceCode"] or meta["disposalId"] != run["summary"].get("disposal", {}).get("id"):
        w.fail("文件对应的审批或明细已变化，请重新生成")
    folder = storage.directory(uid, run_id) / "transfer" / str(uuid.UUID(meta["id"]))
    content = {}
    for file in meta["files"]:
        if key != "all" and file["key"] != key: continue
        path = folder / (file["key"] + ".xlsx")
        if not path.is_file(): w.fail("调拨文件缺失，请重新刷新", 404)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != file["sha256"]: w.fail("调拨文件校验失败，请重新刷新")
        content[file["name"]] = data
    if key != "all": return next(iter(content.values()))
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in content.items(): archive.writestr(name, data)
    return stream.getvalue()
