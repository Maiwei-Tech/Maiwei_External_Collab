"""受菜单权限保护的原始报价文件读取；公式只展示，不执行。

原表是佐证而非候选渠道。分页遍历所有非空行、所有列，保留原始坐标；
不使用普通模式 openpyxl，避免供应商文件损坏的 table ref 阻断全文读取。
"""
from __future__ import annotations

import hashlib
import posixpath
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import coordinate_from_string, column_index_from_string, get_column_letter, range_boundaries
from openpyxl.utils.datetime import from_excel, CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900

from product_lifecycle.services import logistics_config as cfg

EXTENSIONS = {".xlsx", ".xlsm", ".xls"}
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"


def guarded_path(path: str, directory: str | None = None) -> Path:
    root = Path(directory or cfg.QUOTE_DIR).resolve()
    resolved = Path(path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise PermissionError("只允许读取报价表目录内的文件") from None
    if resolved.suffix.lower() not in EXTENSIONS:
        raise PermissionError("只允许读取 Excel 报价文件")
    if not resolved.is_file():
        raise FileNotFoundError("原始报价文件不存在")
    return resolved


def file_info(path: Path) -> dict:
    stat = path.stat()
    return {"id": hashlib.sha256(path.name.encode("utf-8")).hexdigest()[:24],
            "name": path.name, "carrier": re.split(r"[-_ .]", path.name)[0],
            "size_kb": round(stat.st_size / 1024),
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "version": f"{stat.st_size:x}-{stat.st_mtime_ns:x}"}


def list_files() -> dict:
    root = Path(cfg.QUOTE_DIR)
    if not root.is_dir():
        return {"files": [], "error": "原始报价目录不可用，请检查 LGI_QUOTE_DIR 挂载"}
    files = []
    for path in sorted(root.iterdir(), key=lambda p: p.name):
        if path.suffix.lower() not in EXTENSIONS or path.name.startswith("~$"):
            continue
        try:
            files.append(file_info(guarded_path(str(path))))
        except (OSError, PermissionError):
            continue
    return {"files": files}


def resolve_file(file_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{24}", file_id):
        raise FileNotFoundError("报价文件不存在，请刷新资料列表")
    for info in list_files()["files"]:
        if info["id"] == file_id:
            return guarded_path(str(Path(cfg.QUOTE_DIR) / info["name"]))
    raise FileNotFoundError("报价文件不存在，请刷新资料列表")


def _xml(zipfile: ZipFile, name: str):
    data = zipfile.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("报价文件含不支持的 XML 实体定义")
    return ET.fromstring(data)


def _rels(zipfile: ZipFile, part: str) -> dict:
    name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if name not in zipfile.namelist():
        return {}
    return {r.attrib["Id"]: posixpath.normpath(posixpath.join(posixpath.dirname(part), r.attrib["Target"].lstrip("/")))
            if not r.attrib["Target"].startswith("/") else r.attrib["Target"].lstrip("/")
            for r in _xml(zipfile, name) if r.attrib.get("TargetMode") != "External"}


def _open(path: str):
    z = ZipFile(path)
    if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
        z.close()
        raise ValueError("原表展开后超过 200 MB，请下载原件核对或拆分文件")
    return z


def _sheets(z: ZipFile) -> dict:
    relations = _rels(z, "xl/workbook.xml")
    return {s.attrib["name"]: relations[s.attrib[_RID]]
            for s in _xml(z, "xl/workbook.xml").findall("{*}sheets/{*}sheet")}


def _sheet_hidden(z: ZipFile) -> dict:
    return {s.attrib["name"]: s.attrib.get("state", "visible") != "visible"
            for s in _xml(z, "xl/workbook.xml").findall("{*}sheets/{*}sheet")}


def _signature(path: Path) -> tuple:
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


@lru_cache(maxsize=12)
def _index(path: str, _size: int, _mtime: int) -> list:
    if Path(path).suffix.lower() == ".xls":
        import xlrd
        with xlrd.open_workbook(path, on_demand=True) as wb:
            return [{"name": s.name, "rows": s.nrows, "columns": s.ncols,
                     "hidden": bool(s.visibility)} for s in wb.sheets()]
    with _open(path) as z:
        out = []
        hidden = _sheet_hidden(z)
        for name, part in _sheets(z).items():
            
            with z.open(part) as stream:
                dimension = "A1"
                for _, node in ET.iterparse(stream, events=("start",)):
                    tag = node.tag.rsplit("}", 1)[-1]
                    if tag == "dimension":
                        dimension = node.attrib.get("ref", "A1")
                        break
                    if tag == "sheetData":
                        break
            try:
                col, row = coordinate_from_string(dimension.split(":")[-1])
                out.append({"name": name, "rows": row, "columns": column_index_from_string(col),
                            "hidden": hidden.get(name, False)})
            except ValueError:
                out.append({"name": name, "rows": None, "columns": None,
                            "hidden": hidden.get(name, False)})
        return out


def sheet_index(path: Path) -> dict:
    warnings = (["旧版 .xls 的内嵌图片请下载原件查看；全文单元格仍可阅读"]
                if path.suffix.lower() == ".xls" else [])
    return {"file": file_info(path), "sheets": _index(*_signature(path)), "warnings": warnings}


def _texts(node) -> str:
    return "".join(t.text or "" for t in node.findall(".//{*}t"))


def _styles(z: ZipFile):
    if "xl/styles.xml" not in z.namelist():
        return []
    root = _xml(z, "xl/styles.xml")
    formats = dict(BUILTIN_FORMATS)
    formats.update({int(n.attrib["numFmtId"]): n.attrib["formatCode"]
                    for n in root.findall("{*}numFmts/{*}numFmt")})
    return [formats.get(int(n.attrib.get("numFmtId", "0")), "General")
            for n in root.findall("{*}cellXfs/{*}xf")]


def _value(cell, strings, styles, epoch):
    kind = cell.attrib.get("t")
    v = cell.findtext("{*}v", "")
    if kind == "s":
        return strings[int(v)] if v else ""
    if kind == "inlineStr":
        return _texts(cell)
    if kind == "b":
        return "TRUE" if v == "1" else "FALSE"
    style = int(cell.attrib.get("s", "0"))
    if kind not in {"str", "e"} and v and style < len(styles) and is_date_format(styles[style]):
        try:
            converted = from_excel(float(v), epoch)
            return converted.isoformat(sep=" ") if isinstance(converted, datetime) else converted.isoformat()
        except (ValueError, OverflowError, TypeError):
            pass
    if kind not in {"str", "e"} and v and style < len(styles):
        return _number_text(v, styles[style])
    return v


def _number_text(raw: str, fmt: str) -> str:
    """保留百分号、货币与邮编前导零；底层数值仍在 rawValue 供核对。"""
    if fmt in {"General", "@"}:
        return raw
    try:
        value = Decimal(raw)
        sections = fmt.split(";")
        section = sections[1] if value < 0 and len(sections) > 1 else sections[0]
        negative_section = value < 0 and len(sections) > 1
        section = re.sub(r"\[\$([^\]-]*)-[^\]]+\]", r'"\1"', section)
        section = re.sub(r"\[[^\]]*\]|_.|\*.", "", section)
        pattern = re.search(r"[0#][0#,]*(?:\.[0#]+)?", section)
        if not pattern or "/" in section or re.search(r"[Ee][+-]", section):
            return raw
        def literal(text):
            return re.sub(r"\\(.)", r"\1", text.replace('"', ""))
        prefix, suffix = literal(section[:pattern.start()]), literal(section[pattern.end():])
        if "%" in suffix:
            value *= 100
        if negative_section:
            value = abs(value)
        spec = pattern.group()
        integer, _, fractional = spec.partition(".")
        value = value.quantize(Decimal(1).scaleb(-len(fractional)), rounding=ROUND_HALF_UP)
        rendered = f"{value:,.{len(fractional)}f}" if "," in integer else f"{value:.{len(fractional)}f}"
        if "#" in fractional:
            required = len(fractional.rstrip("#"))
            while "." in rendered and len(rendered.partition(".")[2]) > required and rendered.endswith("0"):
                rendered = rendered[:-1]
            rendered = rendered.rstrip(".")
        if re.fullmatch(r"0+", integer):
            head, dot, tail = rendered.partition(".")
            head = head.zfill(len(integer) + (1 if head.startswith("-") else 0))
            rendered = head + dot + tail
        return prefix + rendered + suffix
    except (InvalidOperation, ValueError):
        return raw


def _images(z: ZipFile, sheet_part: str, sheet_root, cells: list) -> list:
    result = []
    relations = _rels(z, sheet_part)
    for drawing in sheet_root.findall("{*}drawing"):
        part = relations.get(drawing.attrib.get(_RID))
        if not part:
            continue
        image_rels = _rels(z, part)
        for anchor in _xml(z, part):
            start = anchor.find("{*}from")
            row = int(start.findtext("{*}row", "0")) + 1 if start is not None else 1
            col = int(start.findtext("{*}col", "0")) + 1 if start is not None else 1
            for blip in anchor.findall(".//{*}blip"):
                target = image_rels.get(blip.attrib.get(_EMBED))
                if target:
                    result.append({"part": target, "ref": f"{get_column_letter(col)}{row}", "row": row, "column": col})
    
    if "xl/cellimages.xml" in z.namelist():
        cell_rels = _rels(z, "xl/cellimages.xml")
        by_name = {}
        for item in _xml(z, "xl/cellimages.xml"):
            props, blip = item.find(".//{*}cNvPr"), item.find(".//{*}blip")
            if props is not None and blip is not None:
                target = cell_rels.get(blip.attrib.get(_EMBED))
                if target:
                    by_name[props.attrib.get("name")] = target
        for cell in cells:
            for name in re.findall(r'DISPIMG\("([^\"]+)"', cell.get("formula") or "", re.I):
                if name in by_name:
                    col, row = coordinate_from_string(cell["ref"])
                    result.append({"part": by_name[name], "ref": cell["ref"], "row": row,
                                   "column": column_index_from_string(col)})
    seen, images = set(), []
    for image in result:
        key = (image["part"], image["ref"])
        if key in seen:
            continue
        seen.add(key)
        mime = _MIME.get(Path(image["part"]).suffix.lower())
        images.append({**image, "id": hashlib.sha256(image["part"].encode()).hexdigest()[:24],
                       "mediaType": mime, "supported": bool(mime)})
    return images


def _annotations(z: ZipFile, part: str, root) -> list:
    out = []
    relations = _rels(z, part)
    for target in relations.values():
        if "comments" in target.lower() and target.endswith(".xml"):
            for node in _xml(z, target).findall("{*}commentList/{*}comment"):
                out.append({"ref": node.attrib.get("ref", ""), "kind": "批注", "text": _texts(node)})
    for drawing in root.findall("{*}drawing"):
        target = relations.get(drawing.attrib.get(_RID))
        if not target:
            continue
        for anchor in _xml(z, target):
            start = anchor.find("{*}from")
            row = int(start.findtext("{*}row", "0")) + 1 if start is not None else 1
            col = int(start.findtext("{*}col", "0")) + 1 if start is not None else 1
            for shape in anchor.findall(".//{*}sp"):
                paragraphs = [_texts(n) for n in shape.findall(".//{*}p")]
                if any(paragraphs):
                    out.append({"ref": f"{get_column_letter(col)}{row}", "kind": "图形文字",
                                "text": "\n".join(paragraphs)})
    
    
    rel_part = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    targets = ({r.attrib["Id"]: r.attrib.get("Target", "") for r in _xml(z, rel_part)}
               if rel_part in z.namelist() else {})
    for link in root.findall("{*}hyperlinks/{*}hyperlink"):
        values = [link.attrib.get("display", ""), targets.get(link.attrib.get(_RID), ""),
                  link.attrib.get("location", ""), link.attrib.get("tooltip", "")]
        text = "\n".join(dict.fromkeys(v for v in values if v))
        if text:
            out.append({"ref": link.attrib.get("ref", ""), "kind": "链接原文", "text": text})
    return out


def _table_labels(z: ZipFile, part: str, root, rows: list) -> None:
    """只采用有范围、且与真实表头逐列一致的 table 定义，不猜多层表头。"""
    relations = _rels(z, part)
    by_row = {row["row"]: {cell["column"]: cell for cell in row["cells"]} for row in rows}
    for table_part in root.findall("{*}tableParts/{*}tablePart"):
        target = relations.get(table_part.attrib.get(_RID))
        if not target:
            continue
        try:
            table = _xml(z, target)
        except (KeyError, ValueError, ET.ParseError):
            continue  
        columns = table.findall("{*}tableColumns/{*}tableColumn")
        if table.attrib.get("headerRowCount", "1") != "1" or not columns:
            continue
        try:
            left, top, right, bottom = range_boundaries(table.attrib.get("ref", ""))
            if left is None and right is None:  
                left, right = 1, len(columns)
            if (not all(isinstance(v, int) for v in (left, top, right, bottom))
                    or not 1 <= left <= right <= 16384 or not 1 <= top < bottom <= 1048576
                    or right - left + 1 != len(columns)):
                continue
            bottom -= int(table.attrib.get("totalsRowCount", "0"))
        except (ValueError, TypeError):
            continue
        header = by_row.get(top, {})
        labels = {}
        valid = True
        for col, metadata in zip(range(left, right + 1), columns):
            name = metadata.attrib.get("name", "")
            letter = get_column_letter(col)
            cell = header.get(letter)
            if not cell or cell["formula"] or cell["value"] != name:
                valid = False
                break
            if name and not re.fullmatch(r"(?:列|Column)\d+", name, re.I):
                labels[letter] = name
        if not valid or len(labels) < 2:
            continue
        for row in rows:
            if top < row["row"] <= bottom:
                for cell in row["cells"]:
                    if cell["column"] in labels:
                        cell["label"] = labels[cell["column"]]
                        cell["headerRef"] = f'{cell["column"]}{top}'


@lru_cache(maxsize=3)
def _sheet(path: str, _size: int, _mtime: int, sheet: str) -> dict:
    if Path(path).suffix.lower() == ".xls":
        return _xls_sheet(path, sheet)
    with _open(path) as z:
        parts = _sheets(z)
        if sheet not in parts:
            raise KeyError("工作表不存在")
        root = _xml(z, parts[sheet])
        strings = [_texts(n) for n in _xml(z, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
        styles = _styles(z)
        prop = _xml(z, "xl/workbook.xml").find("{*}workbookPr")
        epoch = CALENDAR_MAC_1904 if prop is not None and prop.attrib.get("date1904") in {"1", "true"} else CALENDAR_WINDOWS_1900
        merges = [n.attrib["ref"] for n in root.findall("{*}mergeCells/{*}mergeCell")]
        merge_anchors = {r.split(":")[0]: r for r in merges}
        hidden_columns = [(int(c.attrib["min"]), int(c.attrib["max"]))
                          for c in root.findall("{*}cols/{*}col") if c.attrib.get("hidden") in {"1", "true"}]
        shared = {}
        for cell in root.findall("{*}sheetData/{*}row/{*}c"):
            f = cell.find("{*}f")
            if f is not None and f.attrib.get("t") == "shared" and f.text:
                shared[f.attrib.get("si")] = (cell.attrib["r"], "=" + f.text)
        rows, flat = [], []
        for row in root.findall("{*}sheetData/{*}row"):
            cells = []
            for node in row.findall("{*}c"):
                ref = node.attrib["r"]
                col, row_number = coordinate_from_string(ref)
                formula_node = node.find("{*}f")
                formula = "=" + (formula_node.text or "") if formula_node is not None else None
                if formula_node is not None and formula_node.attrib.get("t") == "shared" and not formula_node.text:
                    origin, base = shared.get(formula_node.attrib.get("si"), (ref, ""))
                    try:
                        formula = Translator(base, origin=origin).translate_formula(ref) if base else "（共享公式原文缺失）"
                    except Exception:
                        formula = f"共享公式原文（基于 {origin}）：{base}"
                cached = _value(node, strings, styles, epoch)
                if not cached and not formula:
                    continue
                value = cached or formula
                style = int(node.attrib.get("s", "0"))
                cells.append({"ref": ref, "column": col, "label": f"{col}列", "value": value,
                              "formula": formula, "cachedValue": cached if formula else None,
                              "rawValue": node.findtext("{*}v") if node.attrib.get("t") in {None, "n"} else None,
                              "numberFormat": styles[style] if style < len(styles) else "General",
                              "hiddenColumn": any(lo <= column_index_from_string(col) <= hi for lo, hi in hidden_columns),
                              "mergedRange": merge_anchors.get(ref)})
            if cells:
                rows.append({"row": int(row.attrib.get("r", row_number)), "cells": cells,
                             "hidden": row.attrib.get("hidden") in {"1", "true"}})
                flat.extend(cells)
        images = _images(z, parts[sheet], root, flat)
        annotations = _annotations(z, parts[sheet], root)
        _table_labels(z, parts[sheet], root, rows)
        warnings = []
        if any(not i["supported"] for i in images):
            warnings.append("部分图片格式浏览器不支持，请下载完整原件核对")
        if any(c["formula"] and not c["cachedValue"] for c in flat):
            warnings.append("部分公式没有缓存结果，已保留公式原文，未执行计算")
        if root.find("{*}oleObjects") is not None or root.find("{*}extLst") is not None:
            warnings.append("原表包含扩展或嵌入对象，请同时下载原件核对")
        return {"rows": rows, "images": images, "annotations": annotations, "warnings": warnings}


def _xls_sheet(path: str, sheet: str) -> dict:
    import xlrd
    with xlrd.open_workbook(path, on_demand=True) as wb:
        ws = wb.sheet_by_name(sheet)
        rows = []
        for r in range(ws.nrows):
            cells = []
            for c in range(ws.ncols):
                cell = ws.cell(r, c)
                if cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                    continue
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(value, wb.datemode).isoformat(sep=" ")
                col = get_column_letter(c + 1)
                cells.append({"ref": f"{col}{r + 1}", "column": col, "label": f"{col}列", "value": str(value),
                              "formula": None, "cachedValue": None, "mergedRange": None})
            if cells:
                rows.append({"row": r + 1, "cells": cells})
    return {"rows": rows, "images": [], "annotations": [],
            "warnings": ["旧版 .xls 仅显示单元格缓存值；公式和内嵌图片请下载完整原件核对"]}


def read_page(path: Path, sheet: str, offset: int = 0, limit: int = 60, query: str = "") -> dict:
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("分页参数无效")
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("检索文字最多 200 字")
    data = _sheet(*_signature(path), sheet)
    info = file_info(path)
    images = [{k: v for k, v in i.items() if k != "part"} | {
        "url": f'/api/product-lifecycle/quote-files/{info["id"]}/images/{i["id"]}'} for i in data["images"]]
    needle = query.casefold()
    rows = ([row for row in data["rows"] if any(
        needle in str(cell.get("value") or "").casefold()
        or needle in str(cell.get("formula") or "").casefold() for cell in row["cells"])]
        if needle else data["rows"])
    total = len(rows)
    return {"fileId": info["id"], "version": info["version"], "sheet": sheet, "totalRows": total,
            "sourceTotalRows": len(data["rows"]), "query": query,
            "offset": offset, "limit": limit, "nextOffset": offset + limit if offset + limit < total else None,
            "rows": rows[offset:offset + limit], "images": images,
            "annotations": data["annotations"], "warnings": data["warnings"]}


def image_bytes(path: Path, image_id: str) -> tuple[bytes, str]:
    if not re.fullmatch(r"[0-9a-f]{24}", image_id) or path.suffix.lower() == ".xls":
        raise FileNotFoundError("图片不存在")
    with _open(str(path)) as z:
        for name in z.namelist():
            mime = _MIME.get(Path(name).suffix.lower())
            if mime and name.startswith("xl/media/") and hashlib.sha256(name.encode()).hexdigest()[:24] == image_id:
                return z.read(name), mime
    raise FileNotFoundError("图片格式不支持或图片不存在")
