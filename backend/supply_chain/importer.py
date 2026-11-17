"""Bounded, offline XLSX import of sourcing and multi-market product templates.

Raw header-labelled values are retained alongside normalized requirement keys.
No formulas are evaluated, external relationships followed, or files extracted.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from io import BytesIO
import posixpath
import re
from urllib.parse import unquote, urlsplit
import warnings
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from openpyxl.utils.cell import column_index_from_string, coordinate_from_string
from openpyxl.utils.exceptions import CellCoordinatesException
from PIL import Image
from supply_chain.requirements import quantity_value, validate_requirements
from supply_chain.selection_date import normalize as normalize_selection_date
from supply_chain.sku import sku_key
from supply_chain.workbook_fields import canonical_header, IMAGE_COLUMNS, REFERENCE_COLUMNS

MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_PART_BYTES = 32 * 1024 * 1024
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 4096
MAX_ROWS = 500
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000

HEADERS = (
    "产品sku", "产品图片", "产品名称", "采购需求", "预计首批采购量",
    "尺寸范围", "重量范围", "产品成本范围（含物流费）", "利润控制", "采购要求",
)
_REQUIREMENTS = {
    "purchase_requirements": "采购需求", "dimension_limit": "尺寸范围",
    "weight_limit": "重量范围", "cost_range": "产品成本范围（含物流费）",
    "profit_requirement": "利润控制", "purchase_priority": "采购要求",
}
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_RID = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DRAW = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_ART = "http://schemas.openxmlformats.org/drawingml/2006/main"
_DISPIMG = re.compile(r'^=(?:_xlfn\.)?DISPIMG\(\s*"([^"\r\n]+)"\s*,\s*1\s*\)$', re.I)
_MIMES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}
_NON_IMPORT_SHEETS = {"填写说明", "非导入示例"}


def _safe_path(name: str) -> bool:
    return bool(name) and not (
        name.startswith("/") or "\\" in name or ":" in name or "\x00" in name
        or ".." in name.split("/")
    )


def _preflight(archive: ZipFile) -> dict[str, bytes]:
    entries = archive.infolist()
    if len(entries) > MAX_ARCHIVE_ENTRIES or len({entry.filename for entry in entries}) != len(entries):
        raise ValueError("Workbook has too many or duplicate archive entries")
    if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("Workbook decompression limit exceeded")
    xml_parts = {}
    total = 0
    for entry in entries:
        if not _safe_path(entry.orig_filename) or (entry.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("Workbook contains an unsafe archive path")
        if entry.flag_bits & 1 or entry.file_size > MAX_PART_BYTES:
            raise ValueError("Encrypted or oversized workbook part")
        is_xml = entry.filename.lower().endswith((".xml", ".rels"))
        if is_xml and entry.file_size > MAX_XML_BYTES:
            raise ValueError("Workbook XML limit exceeded")
        chunks = []
        size = 0
        with archive.open(entry) as stream:
            while chunk := stream.read(64 * 1024):
                size += len(chunk)
                total += len(chunk)
                if size > MAX_PART_BYTES or total > MAX_UNCOMPRESSED_BYTES:
                    raise ValueError("Workbook decompression limit exceeded")
                if is_xml:
                    chunks.append(chunk)
        if is_xml:
            data = b"".join(chunks)
            
            declarations = data.replace(b"\x00", b"").upper()
            if b"<!DOCTYPE" in declarations or b"<!ENTITY" in declarations:
                raise ValueError("Workbook XML declarations are not permitted")
            xml_parts[entry.filename] = data
    return xml_parts


def _xml(parts: dict, name: str):
    try:
        return ET.fromstring(parts[name])
    except (KeyError, ET.ParseError) as exc:
        raise ValueError("Workbook contains missing or invalid XML") from exc


def _relationships(parts: dict, owner: str) -> dict[str, str | None]:
    name = posixpath.join(posixpath.dirname(owner), "_rels", posixpath.basename(owner) + ".rels")
    if name not in parts:
        return {}
    result = {}
    for relation in _xml(parts, name).findall(f"{{{_REL}}}Relationship"):
        target = unquote(relation.get("Target", ""))
        resolved = None
        if relation.get("TargetMode", "").lower() != "external" and target:
            try:
                parsed = urlsplit(target)
            except ValueError:
                parsed = None
            if parsed is not None and not (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment):
                path = target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(owner), target)
                path = posixpath.normpath(path)
                if _safe_path(path):
                    resolved = path
        key = relation.get("Id", "")
        if key in result:
            raise ValueError("Workbook has ambiguous relationships")
        result[key] = resolved
    return result


def _text(element) -> str:
    if element is None:
        return ""
    
    return "".join(node.text or "" for node in element.findall(f"{{{_SHEET}}}t") + element.findall(f"{{{_SHEET}}}r/{{{_SHEET}}}t"))


def _cell_value(cell, shared: list[str]):
    formula = cell.find(f"{{{_SHEET}}}f")
    if formula is not None:
        return "=" + (formula.text or "")
    kind = cell.get("t")
    if kind == "inlineStr":
        return _text(cell.find(f"{{{_SHEET}}}is"))
    value = cell.findtext(f"{{{_SHEET}}}v")
    if value is None:
        return None
    if kind == "s":
        index = int(value)
        if index < 0 or index >= len(shared):
            raise ValueError("Invalid workbook shared string")
        return shared[index]
    if kind == "b":
        return value == "1"
    if kind in ("str", "e", "d"):
        return value
    number = Decimal(value)
    if not number.is_finite() or abs(number.adjusted()) > 308:
        return value
    return int(number) if number == number.to_integral_value() else float(number)


def _rows(sheet, shared: list[str], *, entry_mode="sourcing", date1904=False, flexible=False) -> tuple[list[dict], dict[int, str]]:
    result = []
    header_seen = False
    last_number = 0
    headers = {}
    purchase_quantity_column = None
    product_template = False
    for row in sheet.findall(f"{{{_SHEET}}}sheetData/{{{_SHEET}}}row"):
        number = int(row.get("r", "0"))
        if number <= last_number or number > 1_048_576:
            raise ValueError("Invalid workbook row numbering")
        last_number = number
        cells = {}
        seen = set()
        for cell in row.findall(f"{{{_SHEET}}}c"):
            letters, cell_row = coordinate_from_string(cell.get("r", ""))
            column = column_index_from_string(letters)
            if cell_row != number or column in seen:
                raise ValueError("Invalid workbook cell coordinates")
            seen.add(column)
            value = _cell_value(cell, shared)
            if column > 128 and value is not None:
                raise ValueError("Workbook exceeds 128 columns")
            cells[column] = value
        if not any(value is not None and str(value).strip() for value in cells.values()):
            continue
        if not header_seen:
            if entry_mode == "direct":
                purchase_quantity_column = next((col for col, value in cells.items()
                    if re.sub(r"\s+", "", str(value or "")) == "采购量"), None)
            headers = {col: canonical_header(value) for col, value in cells.items() if value is not None and str(value).strip()}
            if flexible:
                from supply_chain.jingpu_import import ALIASES
                headers = {col: ALIASES.get(value, value) for col, value in headers.items()}
            if len(set(headers.values())) != len(headers):
                raise ValueError("表头存在重复或同义列，请合并后重新上传")
            product_template = flexible or "所属品类" in headers.values()
            required = {"产品sku", "产品名称"} if flexible else {"产品sku", "产品图片", "产品名称"} if product_template else set(HEADERS)
            if not required.issubset(headers.values()):
                raise ValueError("请提供SKU和品名列，支持产品SKU/产品名称及sku/product_name，列顺序不限" if flexible else "Workbook headers do not match the sourcing template")
            header_seen = True
            continue
        raw = {label: cells.get(col) for col, label in headers.items()}
        
        if product_template and not any(raw.get(k) not in (None, "") for k in ("产品sku", "产品名称")):
            if all(value in (None, "") or key in REFERENCE_COLUMNS or key in {"目标国家", "售价币种", "产品类型"} for key, value in raw.items()):
                continue
        if not any(value is not None and str(value).strip() for key, value in raw.items() if key not in IMAGE_COLUMNS):
            continue
        if len(result) >= MAX_ROWS:
            raise ValueError("Workbook exceeds 500 meaningful rows")
        requirements = dict(raw)
        if flexible:
            
            from supply_chain.workbook_fields import ALL_HEADERS
            known = set(ALL_HEADERS) | {'产品sku','产品图片','子SKU图片','产品名称','开发人','供应商名称','供应商链接1','采购注意事项','产品类型','组合明细','selection_date','产品净重(g)'}
            requirements = {k:v for k,v in raw.items() if k in known}
            requirements.pop('预计首批采购量', None)
            if requirements.get('产品净重(g)') not in (None, ''):
                try:
                    requirements['实重(kg)'] = float(Decimal(str(requirements.pop('产品净重(g)'))) / 1000)
                except (ValueError, ArithmeticError):
                    requirements['实重(kg)'] = raw['产品净重(g)']
        
        
        
        if purchase_quantity_column is not None and requirements.get("供应商起订量") in (None, ""):
            requirements["供应商起订量"] = cells.get(purchase_quantity_column)
        for key, label in _REQUIREMENTS.items():
            requirements.setdefault(key, "" if raw.get(label) is None else str(raw[label]))
        quantity = raw.get("预计首批采购量")
        requirements["first_quantity"] = quantity_value(quantity)
        errors = []
        selection_date_error = None
        if "selection_date" in raw:
            try:
                requirements["selection_date"] = normalize_selection_date(
                    raw["selection_date"], excel=True, date1904=date1904)
            except ValueError as exc:
                requirements["selection_date"] = None
                selection_date_error = str(exc)
                errors.append(selection_date_error)
        if not flexible and quantity is not None and str(quantity).strip() and requirements["first_quantity"] is None:
            errors.append("预计首批采购量须为明确的正整数，可填写10个、10件或10套，不能填写区间")
        sku = str(raw["产品sku"]).strip() if raw.get("产品sku") is not None else ""
        product_name = "" if raw.get("产品名称") is None else str(raw["产品名称"]).strip()
        if not sku:
            errors.append("产品SKU为空，请在原表补齐后重新上传；不能跳过SKU校验")
        
        if len(sku) > 100:
            errors.append("Product SKU exceeds 100 characters")
        if len(product_name) > 300:
            errors.append("Product name exceeds 300 characters")
        try:
            validate_requirements(product_name, requirements)
        except ValueError as exc:
            if str(exc) not in errors:
                errors.append(str(exc))
        notes = []
        
        
        
        formula_columns = []
        for label, value in raw.items():
            if flexible and label not in requirements:
                continue
            if label not in IMAGE_COLUMNS | {"selection_date"} and isinstance(value, str) and value.startswith("="):
                if product_template and label in REFERENCE_COLUMNS:
                    formula_columns.append(label)
                else:
                    errors.append(f"Formula in {label} is not evaluated")
        if formula_columns:
            notes.append("参考计算列（%s）是表格公式，ERP 不执行；利润以 ERP 按当前寻源规则试算的结果为准"
                         % "、".join(formula_columns))
        if raw.get("跳过合规审核(需组长确认)"):
            notes.append("表格中的跳过审核标记不生效，仍需在 ERP 核验风险")
        result.append({
            "row_number": number, "sku": sku,
            "product_name": product_name,
            "requirements": requirements, "errors": errors, "image": None, "image_mime": None,
            "warnings": notes,
            "workflow_version": 2 if product_template else 1,
        })
        if "selection_date" in raw:
            result[-1]["_selection_date_raw"] = raw["selection_date"]
            if selection_date_error:
                result[-1]["_selection_date_error"] = selection_date_error
    if not header_seen:
        raise ValueError("Workbook has no sourcing template header")
    return result, {col - 1: label for col, label in headers.items() if label in IMAGE_COLUMNS}


def _picture_target(pic, relations: dict):
    blip = pic.find(f".//{{{_ART}}}blip")
    return relations.get(blip.get(f"{{{_RID}}}embed")) if blip is not None else None


def _collapsed_picture_anchor(anchor, pic) -> bool:
    """Ignore WPS remnants only when both the shape and its anchor have no area."""
    if anchor.tag != f"{{{_DRAW}}}twoCellAnchor":
        return False
    extent = pic.find(f"{{{_DRAW}}}spPr/{{{_ART}}}xfrm/{{{_ART}}}ext")
    start, end = anchor.find(f"{{{_DRAW}}}from"), anchor.find(f"{{{_DRAW}}}to")
    if extent is None or start is None or end is None:
        return False
    for axis, dimension in (("col", "cx"), ("row", "cy")):
        try:
            if int(extent.get(dimension)) != 0:
                continue
            start_cell = int(start.findtext(f"{{{_DRAW}}}{axis}"))
            end_cell = int(end.findtext(f"{{{_DRAW}}}{axis}"))
            start_offset = int(start.findtext(f"{{{_DRAW}}}{axis}Off"))
            end_offset = int(end.findtext(f"{{{_DRAW}}}{axis}Off"))
        except (TypeError, ValueError):
            continue  
        if start_cell == end_cell and end_offset <= start_offset:
            return True
    return False


def _image_references(parts: dict, sheet, sheet_path: str, row_numbers: set, columns=(1,)):
    anchored = defaultdict(list)
    relations = _relationships(parts, sheet_path)
    for drawing in sheet.findall(f"{{{_SHEET}}}drawing"):
        path = relations.get(drawing.get(f"{{{_RID}}}id"))
        if not path:
            continue
        targets = _relationships(parts, path)
        for anchor in _xml(parts, path):
            if anchor.tag not in (f"{{{_DRAW}}}oneCellAnchor", f"{{{_DRAW}}}twoCellAnchor"):
                continue
            origin = anchor.find(f"{{{_DRAW}}}from")
            if origin is None:
                continue
            column = int(origin.findtext(f"{{{_DRAW}}}col", "-1"))
            number = int(origin.findtext(f"{{{_DRAW}}}row", "-1")) + 1
            if column in columns and number in row_numbers:
                for pic in anchor.findall(f"{{{_DRAW}}}pic"):
                    if not _collapsed_picture_anchor(anchor, pic):
                        anchored[(number, column)].append(_picture_target(pic, targets))
    cell_images = defaultdict(list)
    path = "xl/cellimages.xml"
    if path in parts:
        targets = _relationships(parts, path)
        for pic in _xml(parts, path).findall(f".//{{{_DRAW}}}pic"):
            properties = pic.find(f".//{{{_DRAW}}}cNvPr")
            if properties is not None:
                cell_images[properties.get("name")].append(_picture_target(pic, targets))
    return anchored, cell_images


_CHILD_SKU = re.compile(r"^(?P<parent>.+)-(?P<index>[0-9]{1,3})$")


def infer_combos(rows):
    """See the collaboration README for environment and data scope."""
    by_sku = {sku_key(row["sku"]): row for row in rows if row.get("sku")}
    children = {}
    for row in rows:
        match = _CHILD_SKU.fullmatch(row.get("sku") or "")
        if match and sku_key(match["parent"]) in by_sku:
            children.setdefault(sku_key(match["parent"]), []).append(row)
    for parent_sku, group in children.items():
        parent = by_sku[parent_sku]
        for child in group:                      
            if not str(child["requirements"].get("产品类型") or "").strip():
                child["requirements"]["产品类型"] = "普通"
        stated = parent["requirements"]
        if str(stated.get("产品类型") or "").strip() or str(stated.get("组合明细") or "").strip():
            continue                             
        if _CHILD_SKU.fullmatch(parent_sku) and sku_key(_CHILD_SKU.fullmatch(parent_sku)["parent"]) in by_sku:
            continue                             
        stated["产品类型"] = "组合"
        
        
        stated["组合明细"] = ";".join("%s*1" % sku for sku in dict.fromkeys(child["sku"] for child in group))
        parent["warnings"].append(
            "按SKU命名识别为组合品，子品：%s。如不是组合请在ERP中修改"
            % "、".join(child["sku"] for child in group))


def _direct_combo_cost_references(rows):
    """Only a resolved, same-import combination can derive cost from its children."""
    from supply_chain.registration_gateway import RegistrationError, groups

    counts = Counter(sku_key(row["sku"]) for row in rows)
    unique_rows = {sku_key(row["sku"]): row for row in rows if counts[sku_key(row["sku"])] == 1}
    cost_error = "Formula in 产品成本（¥） is not evaluated"
    for row in rows:
        if counts[sku_key(row["sku"])] != 1 or cost_error not in row["errors"]:
            continue
        try:
            children = groups(row)
            if not children or any(sku_key(child["sku"]) not in unique_rows or groups(unique_rows[sku_key(child["sku"])])
                                   for child in children):
                continue
        except RegistrationError:
            continue
        row["errors"].remove(cost_error)
        row["warnings"].append("组合父品成本公式仅保留参考，ERP 不执行；录入成本按同批已核对的子品单价和组合数量合计")


def _validated_image(archive: ZipFile, path: str | None):
    if not path:
        raise ValueError("Product image has no safe embedded reference")
    try:
        if archive.getinfo(path).file_size > MAX_IMAGE_BYTES:
            raise ValueError("Product image exceeds 5 MB")
        data = archive.read(path)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                mime = _MIMES.get(image.format)
                if not mime or image.width * image.height > MAX_IMAGE_PIXELS or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Unsupported or oversized product image")
                image.verify()
            with Image.open(BytesIO(data)) as image:
                image.load()
        return data, mime
    except Exception:
        raise ValueError("Product image is missing, invalid, unsupported or exceeds image limits") from None


def _worksheet_entries(parts):
    sheets = _xml(parts, "xl/workbook.xml").findall(f"{{{_SHEET}}}sheets/{{{_SHEET}}}sheet")
    if not sheets:
        raise ValueError("Workbook has no worksheets")
    if len(sheets) > 32:
        raise ValueError("Workbook exceeds 32 worksheets")
    return sheets


def _active_worksheet_index(parts, sheets):
    view = _xml(parts, "xl/workbook.xml").find(f"{{{_SHEET}}}bookViews/{{{_SHEET}}}workbookView")
    
    raw = view.get("activeTab", "0") if view is not None else "0"
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        raise ValueError("工作簿当前激活页无效，请在 Excel 中切换到产品页并保存后重新上传")
    index = int(raw)
    if (index >= len(sheets) or sheets[index].get("name", "") in _NON_IMPORT_SHEETS
            or sheets[index].get("state", "visible") != "visible"):
        raise ValueError("当前激活页不是可录入的产品页，请在 Excel 中切换到产品页并保存后重新上传")
    return index


def workbook_sheets(content: bytes) -> list[dict]:
    """Inspect worksheet names and the saved active sheet without creating a batch."""
    if not isinstance(content, bytes) or not content or len(content) > MAX_INPUT_BYTES:
        raise ValueError("Workbook must be a nonempty XLSX file no larger than 20 MB")
    try:
        with ZipFile(BytesIO(content)) as archive:
            parts = _preflight(archive)
            sheets = _worksheet_entries(parts)
            active_index = _active_worksheet_index(parts, sheets)
            return [{"index": index, "name": entry.get("name", ""), "active": index == active_index}
                    for index, entry in enumerate(sheets)
                    if entry.get("name", "") not in _NON_IMPORT_SHEETS]
    except ValueError:
        raise
    except (BadZipFile, ZlibError, ET.ParseError, LookupError, TypeError,
            ArithmeticError, OSError, RuntimeError, NotImplementedError):
        raise ValueError("Invalid or unsupported XLSX workbook") from None


def parse_workbook(content: bytes, *, entry_mode="sourcing", sheet_index: int | None = None, direct_mode="standard") -> list[dict]:
    """Return preview rows; row issues are strings, invalid/unsafe files raise ValueError.

    first_quantity is int|None. All other normalized constraints are original
    strings, without interpreting dimensions, prices or AND/OR profit criteria.
    """
    if not isinstance(content, bytes) or not content or len(content) > MAX_INPUT_BYTES:
        raise ValueError("Workbook must be a nonempty XLSX file no larger than 20 MB")
    try:
        with ZipFile(BytesIO(content)) as archive:
            parts = _preflight(archive)
            sheets = _worksheet_entries(parts)
            if entry_mode == "direct" and sheet_index is None:
                sheet_index = _active_worksheet_index(parts, sheets)
            if sheet_index is not None and (
                type(sheet_index) is not int or not 0 <= sheet_index < len(sheets)
                or sheets[sheet_index].get("name", "") in _NON_IMPORT_SHEETS
            ):
                raise ValueError("请选择工作簿中可录入的工作表")
            paths = _relationships(parts, "xl/workbook.xml")
            shared = [_text(item) for item in _xml(parts, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in parts else []
            properties = _xml(parts, "xl/workbook.xml").find(f"{{{_SHEET}}}workbookPr")
            date1904 = properties is not None and properties.get("date1904", "0").lower() in {"1", "true"}
            rows = []
            for index, entry in enumerate(sheets):
                if sheet_index is not None and index != sheet_index:
                    continue
                title = entry.get("name", "")
                if title in _NON_IMPORT_SHEETS:
                    continue
                path = paths.get(entry.get(f"{{{_RID}}}id"))
                sheet = _xml(parts, path)
                if not sheet.findall(f"{{{_SHEET}}}sheetData/{{{_SHEET}}}row/{{{_SHEET}}}c"):
                    continue
                current, columns = _rows(sheet, shared, entry_mode=entry_mode, date1904=date1904,
                                         flexible=entry_mode == 'direct' and direct_mode == 'jingpu')
                anchored, cell_images = _image_references(parts, sheet, path, {row["row_number"] for row in current}, columns)
                for row in current:
                    excel_row = row["row_number"]
                    row.update(sheet_name=title, excel_row_number=excel_row, row_number=index * 1_048_576 + excel_row)
                    req = row["requirements"]
                    req["country"] = req.get("目标国家") or ({"英国": "英国", "澳洲": "澳大利亚", "加拿大": "加拿大"}.get(title, ""))
                    if title == "欧洲" and not req["country"]:
                        row["warnings"].append("欧洲表未填写具体目标国家，须在领星录入前补齐")
                    if req.get("建议售价") not in (None, ""):
                        req["sale_price"] = req["建议售价"]
                    row["images"] = []
                    for column, label in sorted(columns.items(), key=lambda item: item[1] != "产品图片"):
                        reference = req.get(label)
                        targets = list(anchored[(excel_row, column)])
                        if reference is not None and str(reference).strip():
                            match = _DISPIMG.fullmatch(str(reference).strip())
                            targets.extend(cell_images.get(match[1], [None]) if match else [None])
                        if not targets:
                            continue
                        if len(targets) != 1:
                            row["errors"].append("同一图片单元格含多张图片，请删除残留悬浮图或只保留一张后重新上传")
                            continue
                        try:
                            data, mime = _validated_image(archive, targets[0])
                            row["images"].append({"content": data, "mime": mime, "column": label})
                        except ValueError as exc:
                            row["errors"].append(str(exc))
                    if row["images"]:
                        row["image"], row["image_mime"] = row["images"][0]["content"], row["images"][0]["mime"]
                rows.extend(current)
                if len(rows) > MAX_ROWS:
                    raise ValueError("Workbook exceeds 500 meaningful rows across all worksheets")
            if sheet_index is not None and not rows:
                raise ValueError("所选工作表没有可导入的产品行")
            duplicates = Counter(sku_key(row["sku"]) for row in rows if row["sku"])
            for row in rows:
                if duplicates[sku_key(row["sku"])] > 1:
                    row["errors"].append("Duplicate SKU in workbook")
            if entry_mode == 'direct':
                from supply_chain import jingpu_import
                jingpu_import.infer_blocks(rows)
                if direct_mode == 'jingpu':
                    for row in rows:
                        row[jingpu_import.KEY] = 1
                    jingpu_import.consolidate(rows)
            infer_combos(rows)
            if entry_mode == "direct":
                _direct_combo_cost_references(rows)
            return rows
    except ValueError:
        raise
    except (BadZipFile, ZlibError, ET.ParseError, CellCoordinatesException, LookupError,
            TypeError, ArithmeticError, OSError, RuntimeError, NotImplementedError):
        raise ValueError("Invalid or unsupported XLSX workbook") from None
