"""Read-only, single-product workbook from the completed registration record."""
from io import BytesIO
from decimal import Decimal, InvalidOperation
import json
import re

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.styles import Alignment, Font, PatternFill
from PIL import Image, UnidentifiedImageError

from supply_chain.models import Asset, RegistrationJob
from supply_chain.requirements import normalize_requirements


def _cell(sheet, row, column, value):
    cell = sheet.cell(row, column)
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell.data_type = "s"
    else:
        cell.value = value
    cell.font = Font(name="等线", size=11)
    cell.alignment = Alignment(vertical="top", wrap_text=True)
    return cell


def _sheet(book, title, note):
    sheet = book.create_sheet(title)
    _cell(sheet, 1, 1, title)
    sheet.merge_cells("A1:B1")
    sheet["A1"].font = Font(name="等线", size=16, bold=True)
    _cell(sheet, 2, 1, note)
    sheet.merge_cells("A2:B2")
    sheet.row_dimensions[1].height = 30
    sheet.row_dimensions[2].height = 42
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 96
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B4"
    sheet.print_options.horizontalCentered = True
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    return sheet


def _rows(sheet, values):
    for label, value, *number_format in values:
        row = sheet.max_row + 1
        _cell(sheet, row, 1, label)
        _cell(sheet, row, 2, value)
        if number_format:
            sheet.cell(row, 2).number_format = number_format[0]
        sheet.cell(row, 1).font = Font(name="等线", size=11, bold=True)
        sheet.cell(row, 1).fill = PatternFill("solid", fgColor="EEF2F6")
        text = str(value or "")
        lines = sum(max(1, (len(part) + 49) // 50) for part in text.split("\n"))
        sheet.row_dimensions[row].height = max(24, min(300, lines * 18))


def _number(value):
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return number
    except InvalidOperation:
        pass
    raise HTTPException(409, "最终录入数值资料无效，请联系管理员核对")


def _embedded_image(asset):
    try:
        with Image.open(BytesIO(asset.content)) as picture:
            picture.load()
            if picture.format in {"PNG", "JPEG"}:
                data = BytesIO(asset.content)
            else:
                
                data = BytesIO()
                picture.convert("RGBA").save(data, "PNG")
                data.seek(0)
        return ExcelImage(data)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(409, "商品图无法读取，请联系管理员核对后重新下载") from None


def workbook(db, task):
    job = db.query(RegistrationJob).filter_by(task_id=task.id).order_by(RegistrationJob.id.desc()).first()
    progress = (job.progress or {}) if job else {}
    if (task.workflow_version not in {2, 3} or task.status != "approved" or not job
            or job.status != "completed" or not progress.get("product_id")
            or (progress.get("checks", {}).get("product") or {}).get("status") != "passed"):
        raise HTTPException(409, "仅已完成领星录入并核验成功的商品可以下载录入资料")
    snapshot, payload = job.snapshot, progress.get("payload") or {}
    if (snapshot.get("sku") != task.sku or payload.get("sku") != task.sku
            or not isinstance(snapshot.get("candidate"), dict)
            or not isinstance(snapshot.get("requirements"), dict)):
        raise HTTPException(409, "最终录入资料不完整，请联系管理员核对")
    image_ids = snapshot.get("image_asset_ids") or []
    if (not isinstance(image_ids, list) or not 1 <= len(image_ids) <= 10
            or any(type(aid) is not int or aid <= 0 for aid in image_ids)
            or len(set(image_ids)) != len(image_ids)):
        raise HTTPException(409, "最终录入商品图记录不完整，请联系管理员核对")
    assets = {a.id: a for a in db.query(Asset).filter(
        Asset.task_id == task.id, Asset.kind == "product", Asset.id.in_(image_ids)).all()}
    if len(assets) != len(image_ids):
        raise HTTPException(409, "最终录入商品图缺失，请联系管理员核对后重新下载")

    book = Workbook()
    book.remove(book.active)
    sheet = _sheet(book, "录入资料", "当前商品本次成功录入的最终资料。空白表示当时未提供；商品图见“商品图片”。")
    candidate = snapshot["candidate"]
    mode = "direct" if snapshot.get("entry_mode") == "direct" else "sourcing"
    _rows(sheet, [
        ("产品SKU", payload["sku"]), ("产品名称", payload.get("product_name")),
        ("所属品类", payload.get("category")), ("领星产品ID", str(progress["product_id"])),
        ("录入完成时间", job.updated_at.strftime("%Y-%m-%d %H:%M:%S")),
        ("录入方式", "运营直接录入" if mode == "direct" else "采购寻源后录入"),
        ("开发人", payload.get("product_developer")), ("采购员", payload.get("cg_opt_username")),
        ("采购单价（含物流费，CNY）", _number(payload.get("cg_price")), "0.0000"),
        ("商品长（cm）", _number(payload.get("cg_product_length")), "0.00"),
        ("商品宽（cm）", _number(payload.get("cg_product_width")), "0.00"),
        ("商品高（cm）", _number(payload.get("cg_product_height")), "0.00"),
        ("商品净重（g）", _number(payload.get("cg_product_net_weight")), "0.000"),
        ("交期（天）", _number(payload.get("cg_delivery")), "0"),
        ("领星采购备注", payload.get("purchase_remark")),
    ])
    if payload.get("group_list"):
        _rows(sheet, [("组合明细", "\n".join(f"{item['sku']} × {item['quantity']}" for item in payload["group_list"]))])
    _rows(sheet, [("最终采购资料", "以下为本次录入冻结的采购候选资料；不含报价凭证或私有附件。")])
    fields = {
        "supplier_name": "供应商名称", "platform": "采购平台", "url": "采购链接",
        "sku_spec": "采购商品规格", "product_price": "商品单价（不含物流）",
        "purchase_freight": "每件采购物流费", "currency": "报价币种", "moq": "供应商起订量",
        "measure_source": "尺寸重量来源", "notes": "采购补充备注",
        "package_length_cm": "候选包装长（cm）", "package_width_cm": "候选包装宽（cm）",
        "package_height_cm": "候选包装高（cm）", "gross_weight_g": "候选包装毛重（g）",
    }
    _rows(sheet, [(label, candidate.get(key), "0.0000") if key in {"product_price", "purchase_freight"}
                  else (label, candidate.get(key)) for key, label in fields.items()])
    for index, part in enumerate(candidate.get("components") or []):
        _rows(sheet, [(f"采购子品{index + 1}", part["product_name"]),
                      ("供应商", part.get("supplier_name")), ("采购链接", part.get("url")),
                      ("采购规格", part.get("sku_spec")), ("每套用量", part["quantity"], "0"),
                      ("子品单价", _number(part.get("product_price")), "0.0000"),
                      ("供应商起订量", part.get("moq"), "0")])

    sheet = _sheet(book, "需求资料", "本次录入保存的最终需求，含运营修改内容。预算、目标及原表参考公式保留为资料，公式不执行；实际录入值见“录入资料”。")
    requirements = normalize_requirements(snapshot["requirements"], entry_mode=mode)
    labels = {"country": "目标国家", "sale_price": "建议售价", "shipping_mode": "运输方式", "selection_date": "选品时间"}
    _rows(sheet, [(labels.get(key, key), value) for key, value in requirements.items() if key != "first_quantity"])

    sheet = _sheet(book, "商品图片", "仅包含本次成功录入的商品图，按录入顺序排列，第一张为主图。")
    row = 4
    for index, aid in enumerate(image_ids):
        asset = assets[aid]
        picture = _embedded_image(asset)
        scale = min(1, 640 / picture.width, 420 / picture.height)
        picture.width, picture.height = picture.width * scale, picture.height * scale
        _cell(sheet, row, 1, "主图" if index == 0 else f"附图 {index}")
        _cell(sheet, row, 2, asset.filename)
        sheet.add_image(picture, f"B{row + 1}")
        sheet.row_dimensions[row + 1].height = picture.height * .75 + 12
        row += 3
    output = BytesIO()
    book.save(output)
    book.close()
    sku = re.sub(r"[^\w.-]", "_", task.sku)[:80]
    return output.getvalue(), f"{sku}-领星录入资料.xlsx"
