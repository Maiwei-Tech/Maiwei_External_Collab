"""只在工作副本中改目标 XML；原件经指纹复核和备份后另行发布。"""
from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path, PurePosixPath
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook, load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from ..images import parse_dispimg_id
from .columns import columns as _columns
from .blobs import Blobs, MAX_IMAGE_BYTES
from .merge import Change, FIELDS, NUMERIC, Snapshot, SyncError, value


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOCREL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006/main"
WPS = "http://www.wps.cn/officeDocument/2017/etCustomData"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
HEADER = ["图片", "SKU", "中文名称\n（领星）", "产品英文品名", "产品中文品名", "产品材质",
          "产品海关编码", "产品销售链接", "产品申报单价", "实重\n（KG)"]


def fingerprint(path: Path) -> str:
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _part(base: str, target: str) -> str:
    name = posixpath.normpath(posixpath.join(posixpath.dirname(base), target)) if not target.startswith("/") else target[1:]
    if not name.startswith("xl/") or ".." in PurePosixPath(name).parts:
        raise SyncError("Excel 关系路径超出工作簿")
    return name


def _relationships(zf: ZipFile, part: str) -> dict:
    parent, name = posixpath.split(part)
    rel = posixpath.join(parent, "_rels", name + ".rels")
    if rel not in zf.namelist():
        return {}
    return {e.attrib["Id"]: _part(part, e.attrib["Target"])
            for e in ET.fromstring(zf.read(rel)) if e.attrib.get("TargetMode") != "External"}


def sheet_parts(zf: ZipFile) -> dict[str, str]:
    rels = _relationships(zf, "xl/workbook.xml")
    return {sheet.attrib["name"]: rels[sheet.attrib[f"{{{DOCREL}}}id"]]
            for sheet in ET.fromstring(zf.read("xl/workbook.xml")).findall(f"{{{MAIN}}}sheets/{{{MAIN}}}sheet")}


def xml_bytes(root: ET.Element, original: bytes | None = None) -> bytes:
    """保留原根节点的命名空间（包括 mc:Ignorable 引用但没实际使用的前缀）。"""
    raw = ET.tostring(root, encoding="unicode")
    opening = re.search(r"<[^!?][^>]*>", raw).group()
    generated = dict((prefix or "", uri) for prefix, uri in re.findall(r'xmlns(?::([^=\s]+))?="([^"]+)"', opening))
    old_open = re.search(rb"<[^!?][^>]*>", original).group().decode() if original else ""
    existing = dict((prefix or "", uri) for prefix, uri in re.findall(r'xmlns(?::([^=\s]+))?="([^"]+)"', old_open))
    uri_prefix = {uri: prefix for prefix, uri in existing.items()}
    declarations = dict(existing)
    for prefix, uri in generated.items():
        chosen = uri_prefix.get(uri, prefix)
        if chosen in declarations and declarations[chosen] != uri:
            chosen = prefix + "sync"
        declarations[chosen] = uri
        if prefix and prefix != chosen:
            replacement = chosen + ":" if chosen else ""
            raw = re.sub(r"(<\/?)" + re.escape(prefix) + ":", lambda m: m[1] + replacement, raw)
            raw = re.sub(r"(\s)" + re.escape(prefix) + r":([\w.-]+)=", lambda m: m[1] + replacement + m[2] + "=", raw)
    opening = re.search(r"<[^!?][^>]*>", raw)
    tag = re.sub(r'\s+xmlns(?::[^=\s]+)?="[^"]+"', "", opening.group())
    declarations_text = "".join(f' xmlns{":" + prefix if prefix else ""}="{uri}"' for prefix, uri in declarations.items())
    at = tag.find(" ")
    if at < 0:
        at = len(tag) - (2 if tag.endswith("/>") else 1)
    tag = tag[:at] + declarations_text + tag[at:]
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + raw[:opening.start()] + tag + raw[opening.end():]).encode()


def _image_maps(zf: ZipFile, sheet_part: str):
    cell, floating = {}, {}
    if "xl/cellimages.xml" in zf.namelist():
        rels = _relationships(zf, "xl/cellimages.xml")
        for pic in ET.fromstring(zf.read("xl/cellimages.xml")).iter(f"{{{XDR}}}pic"):
            name, blip = pic.find(f".//{{{XDR}}}cNvPr"), pic.find(f".//{{{DRAW}}}blip")
            if name is not None and blip is not None:
                cell[name.attrib.get("name")] = rels.get(blip.attrib.get(f"{{{DOCREL}}}embed"))
    for part in _relationships(zf, sheet_part).values():
        if not part.startswith("xl/drawings/") or part not in zf.namelist():
            continue
        rels = _relationships(zf, part)
        for index, anchor in enumerate(ET.fromstring(zf.read(part))):
            start = anchor.find(f"{{{XDR}}}from/{{{XDR}}}row")
            blip = anchor.find(f".//{{{DRAW}}}blip")
            if start is not None and blip is not None:
                row = int(start.text) + 1
                floating.setdefault(row, []).append((part, index, rels.get(blip.attrib.get(f"{{{DOCREL}}}embed"))))
    return cell, floating


def read(path: Path, country: str, blobs: Blobs) -> Snapshot:
    path = Path(path)
    if not path.is_file():
        return Snapshot({}, "missing", exists=False)
    version = fingerprint(path)
    incoming = path.open("rb")
    formulas = None
    try:
        formulas = load_workbook(incoming, read_only=True, data_only=False)
        if country not in formulas.sheetnames:
            return Snapshot({}, version, exists=False)
        fs = formulas[country]
        if (fs.max_row or 0) > 50000 or (fs.max_column or 0) > 500:
            raise SyncError("本地资料工作表规模超出读取范围")
        header_rows = tuple(fs.iter_rows(min_row=1, max_row=1, values_only=True))
        headers = header_rows[0] if header_rows else ()
        columns = _columns(headers)
        snapshot = Snapshot({}, version, columns=columns)
        with ZipFile(path) as zf:
            cell_images, floating = _image_maps(zf, sheet_parts(zf)[country])
            for n, row in enumerate(fs.iter_rows(min_row=2, values_only=True), start=2):
                frow = row
                raw_sku = frow[columns["sku"]] if columns["sku"] < len(frow) else None
                if raw_sku is None or not str(raw_sku).strip():
                    continue
                if isinstance(raw_sku, str) and raw_sku.startswith("="):
                    raise SyncError("本地 SKU 不支持公式，避免错认商品")
                sku = str(raw_sku).strip()
                if len(sku) > 250:
                    raise SyncError("SKU 超过250字符")
                if sku in snapshot.rows:
                    snapshot.duplicates.append({"sku": sku, "first_row": snapshot.positions[sku], "row": n})
                    continue
                fields = {name: None for name in FIELDS}
                for name, col in columns.items():
                    if name in {"sku", "image"}:
                        continue
                    raw = row[col] if col < len(row) else None
                    try:
                        if col < len(frow) and isinstance(frow[col], str) and frow[col].startswith("="):
                            raise SyncError("公式字段保留原公式，需人工核对后同步")
                        fields[name] = value(name, raw)
                    except SyncError as error:
                        snapshot.errors.append({"sku": sku, "field": name, "message": str(error)})
                formula = frow[columns["image"]] if "image" in columns and columns["image"] < len(frow) else None
                image_id = parse_dispimg_id(formula)
                choices = floating.get(n, [])
                part = cell_images.get(image_id) if image_id else (choices[0][2] if len(choices) == 1 else None)
                try:
                    if image_id and not part:
                        raise SyncError("内嵌图片引用缺失")
                    if len(choices) > 1:
                        raise SyncError("同一行有多张浮动图，需人工确认")
                    if part:
                        if zf.getinfo(part).file_size > MAX_IMAGE_BYTES:
                            raise SyncError("本地原图超过32MiB")
                        fields["image"] = blobs.put(zf.read(part))
                except (SyncError, KeyError) as error:
                    snapshot.errors.append({"sku": sku, "field": "image", "message": str(error)})
                snapshot.rows[sku], snapshot.positions[sku] = fields, n
        if fingerprint(path) != version:
            raise SyncError("读取期间本地文件发生变化")
        return snapshot
    finally:
        if formulas is not None: formulas.close()
        incoming.close()


def _set_cell(row: ET.Element, column: int, raw, *, formula: bool = False, numeric: bool = False, style=None):
    ref = f'{get_column_letter(column + 1)}{row.attrib["r"]}'
    old = next((c for c in row if c.attrib.get("r") == ref), None)
    attributes = {"r": ref}
    if old is not None and old.attrib.get("s") is not None:
        attributes["s"] = old.attrib["s"]
    elif style is not None:
        attributes["s"] = style
    if old is not None:
        row.remove(old)
    cell = ET.Element(f"{{{MAIN}}}c", attributes)
    if formula:
        ET.SubElement(cell, f"{{{MAIN}}}f").text = raw.lstrip("=")
    elif numeric and raw is not None:
        ET.SubElement(cell, f"{{{MAIN}}}v").text = str(raw)
    elif raw is not None:
        cell.set("t", "inlineStr")
        ET.SubElement(ET.SubElement(cell, f"{{{MAIN}}}is"), f"{{{MAIN}}}t",
                      {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = str(raw)
    row.append(cell)
    row[:] = sorted(row, key=lambda c: column_index_from_string(re.match(r"[A-Z]+", c.attrib["r"])[0]))


def _embed(parts: dict, digest: str, blobs: Blobs) -> str:
    image_id = "ID_" + digest[:32].upper()
    name = "xl/cellimages.xml"
    rel_name = "xl/_rels/cellimages.xml.rels"
    tree = ET.fromstring(parts[name]) if name in parts else ET.Element(f"{{{WPS}}}cellImages")
    if any(p.attrib.get("name") == image_id for p in tree.iter(f"{{{XDR}}}cNvPr")):
        return f'=_xlfn.DISPIMG("{image_id}",1)'
    rels = ET.fromstring(parts[rel_name]) if rel_name in parts else ET.Element(f"{{{REL}}}Relationships")
    rid = "rIdSync" + digest
    filename = "material_sync_" + digest + "." + blobs.extension(digest)
    ids = [int(p.attrib["id"]) for p in tree.iter(f"{{{XDR}}}cNvPr") if p.attrib.get("id", "").isdigit()]
    wrapper = ET.SubElement(tree, f"{{{WPS}}}cellImage")
    pic = ET.SubElement(wrapper, f"{{{XDR}}}pic")
    nv = ET.SubElement(pic, f"{{{XDR}}}nvPicPr")
    ET.SubElement(nv, f"{{{XDR}}}cNvPr", {"id": str(max(ids, default=0) + 1), "name": image_id})
    ET.SubElement(nv, f"{{{XDR}}}cNvPicPr")
    fill = ET.SubElement(pic, f"{{{XDR}}}blipFill")
    ET.SubElement(fill, f"{{{DRAW}}}blip", {f"{{{DOCREL}}}embed": rid})
    ET.SubElement(ET.SubElement(fill, f"{{{DRAW}}}stretch"), f"{{{DRAW}}}fillRect")
    shape = ET.SubElement(pic, f"{{{XDR}}}spPr")
    with_picture = blobs.get(digest)
    from PIL import Image
    from io import BytesIO
    with Image.open(BytesIO(with_picture)) as image:
        transform = ET.SubElement(shape, f"{{{DRAW}}}xfrm")
        ET.SubElement(transform, f"{{{DRAW}}}off", {"x": "0", "y": "0"})
        ET.SubElement(transform, f"{{{DRAW}}}ext", {"cx": str(image.width * 9525), "cy": str(image.height * 9525)})
    ET.SubElement(ET.SubElement(shape, f"{{{DRAW}}}prstGeom", {"prst": "rect"}), f"{{{DRAW}}}avLst")
    ET.SubElement(rels, f"{{{REL}}}Relationship", {"Id": rid, "Type": DOCREL + "/image", "Target": "media/" + filename})
    parts[name], parts[rel_name] = xml_bytes(tree, parts.get(name)), xml_bytes(rels, parts.get(rel_name))
    parts["xl/media/" + filename] = with_picture
    types = ET.fromstring(parts["[Content_Types].xml"])
    ext = filename.rsplit(".", 1)[1]
    if not any(e.attrib.get("Extension") == ext for e in types):
        ET.SubElement(types, f"{{{CT}}}Default", {"Extension": ext, "ContentType": "image/jpeg" if ext == "jpg" else "image/" + ext})
    if not any(e.attrib.get("PartName") == "/xl/cellimages.xml" for e in types):
        ET.SubElement(types, f"{{{CT}}}Override", {"PartName": "/xl/cellimages.xml", "ContentType": "application/vnd.wps-officedocument.cellimage+xml"})
    parts["[Content_Types].xml"] = xml_bytes(types, parts["[Content_Types].xml"])
    workbook_rels = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    if not any(e.attrib.get("Target") == "cellimages.xml" for e in workbook_rels):
        ET.SubElement(workbook_rels, f"{{{REL}}}Relationship", {"Id": "rIdMaterialSyncImages", "Type": "http://www.wps.cn/officeDocument/2017/relationships/cellImage", "Target": "cellimages.xml"})
        parts["xl/_rels/workbook.xml.rels"] = xml_bytes(workbook_rels, parts["xl/_rels/workbook.xml.rels"])
    return f'=_xlfn.DISPIMG("{image_id}",1)'


def write(source: Path, destination: Path, sheets: dict[str, tuple[Snapshot, list[Change]]], blobs: Blobs):
    """一次生成同一文件各国家的结果；绝不调用 openpyxl 保存已有文件。"""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise SyncError("必须在副本中生成，禁止直接修改原件")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        workbook = Workbook()
        workbook.active.title = next(iter(sheets))
        workbook.active.append(HEADER)
        workbook.active.freeze_panes = "A2"
        
        source = destination.with_name(destination.stem + ".empty.xlsx")
        workbook.save(source)
        workbook.close()
    with ZipFile(source) as zin:
        infos = {i.filename: i for i in zin.infolist()}
        
        parts = {n: zin.read(n) for n in infos if n.endswith((".xml", ".rels"))}
        names = sheet_parts(zin)
        for country, (snapshot, changes) in sheets.items():
            if country not in names:
                book = ET.fromstring(parts["xl/workbook.xml"])
                rels = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
                entries = book.find(f"{{{MAIN}}}sheets")
                number = max(int(e.attrib["sheetId"]) for e in entries) + 1
                rid = "rIdMaterialSyncSheet" + str(number)
                part = f"xl/worksheets/material_sync_{number}.xml"
                ET.SubElement(entries, f"{{{MAIN}}}sheet", {"name": country, "sheetId": str(number), f"{{{DOCREL}}}id": rid})
                ET.SubElement(rels, f"{{{REL}}}Relationship", {"Id": rid, "Type": DOCREL + "/worksheet", "Target": part[3:]})
                types = ET.fromstring(parts["[Content_Types].xml"])
                ET.SubElement(types, f"{{{CT}}}Override", {"PartName": "/" + part, "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"})
                parts["xl/workbook.xml"] = xml_bytes(book, parts["xl/workbook.xml"])
                parts["xl/_rels/workbook.xml.rels"] = xml_bytes(rels, parts["xl/_rels/workbook.xml.rels"])
                parts["[Content_Types].xml"] = xml_bytes(types, parts["[Content_Types].xml"])
                root = ET.Element(f"{{{MAIN}}}worksheet")
                ET.SubElement(root, f"{{{MAIN}}}dimension", {"ref": "A1:J1"})
                views = ET.SubElement(root, f"{{{MAIN}}}sheetViews")
                ET.SubElement(ET.SubElement(views, f"{{{MAIN}}}sheetView", {"workbookViewId": "0"}), f"{{{MAIN}}}pane",
                              {"ySplit": "1", "topLeftCell": "A2", "activePane": "bottomLeft", "state": "frozen"})
                data = ET.SubElement(root, f"{{{MAIN}}}sheetData")
                header = ET.SubElement(data, f"{{{MAIN}}}row", {"r": "1"})
                for col, text in enumerate(HEADER): _set_cell(header, col, text)
                template = ET.fromstring(parts[next(iter(names.values()))])
                template_columns = template.find(f"{{{MAIN}}}cols")
                if template_columns is not None:
                    root.insert(list(root).index(data), deepcopy(template_columns))
                template_header = template.find(f"{{{MAIN}}}sheetData/{{{MAIN}}}row")
                if template_header is not None:
                    for cell in header:
                        previous = next((c for c in template_header if c.attrib.get("r") == cell.attrib["r"]), None)
                        if previous is not None and "s" in previous.attrib:
                            cell.set("s", previous.attrib["s"])
                    header.attrib.update({k: v for k, v in template_header.attrib.items() if k not in {"r", "spans"}})
                parts[part] = xml_bytes(root)
                names[country] = part
                columns = _columns(HEADER)
            else:
                part = names[country]
                columns = snapshot.columns or _columns(HEADER)
            original = parts[part]
            root = ET.fromstring(original)
            data = root.find(f"{{{MAIN}}}sheetData")
            rows = {int(r.attrib["r"]): r for r in data}
            style_row = rows.get(max(snapshot.positions.values())) if snapshot.positions else rows.get(2)
            styles = {re.match(r"[A-Z]+", c.attrib["r"])[0]: c.attrib.get("s") for c in style_row} if style_row is not None else {}
            positions = dict(snapshot.positions)
            next_row = max(rows, default=1) + 1
            _, floating = _image_maps(zin, part) if part in infos else ({}, {})
            for change in changes:
                if change.side != "local": continue
                if change.field == "__sheet__": continue
                if change.field == "__row__":
                    if change.sku in positions: raise SyncError("新增 SKU 已存在，须重新预览")
                    n = next_row
                    next_row += 1
                    positions[change.sku] = n
                    row = ET.Element(f"{{{MAIN}}}row", {"r": str(n)})
                    if style_row is not None:
                        row.attrib.update({k: v for k, v in style_row.attrib.items() if k not in {"r", "spans"}})
                    rows[n] = row
                    _set_cell(row, columns["sku"], change.sku, style=styles.get(get_column_letter(columns["sku"] + 1)))
                    fields = change.after
                else:
                    if change.sku not in positions: raise SyncError("目标 SKU 已消失")
                    n = positions[change.sku]
                    row = rows[n]
                    fields = {change.field: change.after}
                for name, raw in fields.items():
                    if raw is None: continue
                    if name not in columns: raise SyncError(f"本地缺少{name}列，请先核对表头")
                    if name == "image":
                        choices = floating.get(n, [])
                        if len(choices) > 1: raise SyncError("浮动图有歧义，停止图片回写")
                        if choices:
                            drawing, index, _ = choices[0]
                            tree = ET.fromstring(parts[drawing])
                            
                            anchor = list(ET.fromstring(zin.read(drawing)))[index]
                            target = ET.tostring(anchor)
                            for node in list(tree):
                                if ET.tostring(node) == target: tree.remove(node); break
                            parts[drawing] = xml_bytes(tree, parts[drawing])
                        _set_cell(row, columns[name], _embed(parts, raw, blobs), formula=True,
                                  style=styles.get(get_column_letter(columns[name] + 1)))
                    else:
                        old = next((c for c in row if c.attrib.get("r") == f'{get_column_letter(columns[name]+1)}{n}'), None)
                        if old is not None and old.find(f"{{{MAIN}}}f") is not None:
                            raise SyncError("不能覆盖原表公式")
                        _set_cell(row, columns[name], raw, numeric=name in NUMERIC,
                                  style=styles.get(get_column_letter(columns[name] + 1)))
            data[:] = [rows[n] for n in sorted(rows)]
            dimension = root.find(f"{{{MAIN}}}dimension")
            if dimension is not None:
                existing_last = dimension.attrib.get("ref", "A1").split(":")[-1]
                last_col = re.match(r"[A-Z]+", existing_last)[0]
                dimension.set("ref", f"A1:{last_col}{max(rows,default=1)}")
            parts[part] = xml_bytes(root, original)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(destination, "w", compression=ZIP_DEFLATED) as out:
            for name, info in infos.items():
                if name in parts:
                    out.writestr(info, parts.pop(name))
                else:
                    with zin.open(name) as incoming, out.open(info, "w") as outgoing:
                        import shutil
                        shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
            for name, raw in parts.items(): out.writestr(name, raw)
