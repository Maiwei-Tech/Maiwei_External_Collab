"""只取运营计划字段；实发、箱号、日期、承运和审批不是检查的前提。"""
import math
import re
from collections import Counter
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from fba_inbound.plan_parser import FbaPlanValidationError, _read_rows
from fba_precheck.schemas import MAX_FILE_BYTES, MAX_ITEMS, PlanItem


def _text(value):
    return str(value).strip() if value is not None else ""


def parse_plan(content: bytes, filename: str) -> tuple[str, list[PlanItem], int]:
    if not content or len(content) > MAX_FILE_BYTES:
        raise FbaPlanValidationError("请选择非空且不超过 20 MB 的发货计划表")
    if Path(filename).suffix.lower() == ".xlsx":
        try:
            with ZipFile(BytesIO(content)) as archive:
                if sum(info.file_size for info in archive.infolist()) > 64 * 1024 * 1024:
                    raise FbaPlanValidationError("表格解压后过大，请精简图片和无关工作表后重传")
        except BadZipFile:
            raise FbaPlanValidationError("无法读取发货计划 Excel 文件") from None
    rows = _read_rows(content, filename, max_rows=3000, max_columns=256)
    shop = _text(rows[2][0]) if len(rows) > 2 and rows[2] else ""
    if not re.fullmatch(r"[A-Za-z]{1,4}\d+-[A-Z]{2}", shop):
        raise FbaPlanValidationError("请在 A3 填写发货店铺，格式如 DEMO-A3D7-UK")
    header_row = next((n for n, row in enumerate(rows)
                       if row and _text(row[0]).upper() == "SKU"), None)
    if header_row is None:
        raise FbaPlanValidationError("未找到以 SKU 开头的商品表头，请使用现有发货计划表")
    headers = [re.sub(r"\s+", "", _text(cell)).upper() for cell in rows[header_row]]
    for label in ("SKU", "MSKU", "计划发货数量"):
        if headers.count(label) != 1:
            raise FbaPlanValidationError(f"发货计划表必须有且仅有一列「{label}」")
    for label in ("FNSKU", "ASIN", "产品中文名"):
        if headers.count(label) > 1:
            raise FbaPlanValidationError(f"发货计划表的「{label}」列重复，请核对")

    def cell(row, label):
        index = headers.index(label) if label in headers else len(row)
        return row[index] if index < len(row) else None

    items, skipped = [], 0
    for row_number, row in enumerate(rows[header_row + 1:], header_row + 2):
        first = _text(row[0]) if row else ""
        if first.startswith(("备注", "货箱参数", "总计", "合计")):
            break
        values = {key: _text(cell(row, label)) for key, label in (
            ("sku", "SKU"), ("msku", "MSKU"), ("fnsku", "FNSKU"),
            ("asin", "ASIN"), ("name", "产品中文名"),
        )}
        if not any(values.values()) and cell(row, "计划发货数量") in (None, ""):
            continue
        if any(len(value) > (500 if key == "name" else 255) for key, value in values.items()):
            raise FbaPlanValidationError(f"第 {row_number} 行的商品名称或编码过长，请核对表头与内容")
        raw = cell(row, "计划发货数量")
        try:
            number = float(raw) if not isinstance(raw, bool) else float("nan")
        except (TypeError, ValueError, OverflowError):
            number = float("nan")
        if number == 0:
            skipped += 1
            continue
        quantity = int(number) if math.isfinite(number) and number.is_integer() and 1 <= number <= 500000 else None
        items.append(PlanItem(row_number=row_number, quantity=quantity, **values))
        if len(items) > MAX_ITEMS:
            raise FbaPlanValidationError(f"单次最多检查 {MAX_ITEMS} 行商品，请分表上传；本次未开始检查")
    if not items:
        raise FbaPlanValidationError("没有待检查商品；请填写大于 0 的计划发货数量")
    counts = Counter(item.msku for item in items if item.msku)
    for item in items:
        if counts[item.msku] > 1:
            item.input_issues.append("MSKU 在计划表中重复，请合并或核对这些行")
    return shop, items, skipped
