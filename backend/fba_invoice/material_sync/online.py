"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from io import BytesIO
import json
import re

from openpyxl.utils import get_column_letter
from PIL import Image
import requests

from ..online_source import AthenaReader, OnlineSource, SheetBinding, _text
from .blobs import Blobs
from .columns import columns
from .countries import country_matches
from .merge import Change, FIELDS, NUMERIC, Snapshot, SyncError, UnknownWrite, value


BASE = "https://open.feishu.cn/open-apis/"
class Online:
    def __init__(self, token, url, country, sheet_id, blobs: Blobs, *, reader=None,
                 writable=False, guard=lambda: None):
        self.token, self.url, self.country, self.sheet_id = token, url, country, sheet_id
        self.blobs, self.reader = blobs, reader or AthenaReader()
        self.writable, self.guard = writable, guard
        self.source = OnlineSource(self.reader, blobs.root)
        self.image_tokens = {}
        self.float_images = {}

    def close(self):
        self.reader.close()

    @property
    def binding(self):
        if not self.sheet_id:
            raise SyncError("在线国家页尚未创建")
        return SheetBinding(self.token, self.sheet_id, self.url)

    def meta(self):
        return self.reader.get(f"sheets/v2/spreadsheets/{self.token}/metainfo").get("data") or {}

    def details(self, area, *, styles=False):
        """读取原公式/完整样式，显式索引定位；截断绝不当成完整来源。"""
        try:
            response = self.reader.session.post(BASE + f"sheet_ai/v2/spreadsheets/{self.token}/tools/invoke_read",
                json={"tool_name": "get_cell_ranges", "input": json.dumps({"excel_id": self.token,
                      "sheet_id": self.sheet_id, "ranges": [area], "include_styles": styles,
                      "max_chars": 4000000, "cell_limit": 500000})}, timeout=(8, 40))
            data = self._response(response)
            result = data.get("output")
            result = json.loads(result) if isinstance(result, str) else result
        except (requests.RequestException, ValueError, UnknownWrite):
            raise SyncError("在线原公式或样式读取失败") from None
        if not isinstance(result, dict) or result.get("has_more") is not False:
            raise SyncError("在线原公式或样式未完整返回")
        ranges = result.get("ranges") or []
        if len(ranges) != 1 or ranges[0].get("truncated") or not ranges[0].get("actual_range"):
            raise SyncError("在线区域读取被截断")
        item = ranges[0]
        if len(item.get("cells", [])) != len(item.get("row_indices", [])):
            raise SyncError("在线区域行索引不完整")
        cells = {}
        for n, row in zip(item["row_indices"], item["cells"]):
            if len(row) != len(item.get("col_indices", [])): raise SyncError("在线区域列索引不完整")
            for col, cell in zip(item["col_indices"], row):
                cells[n, col] = cell
        return cells, result.get("revision")

    def read(self):
        self.guard()
        meta = self.meta()
        revision = (meta.get("properties") or {}).get("revision")
        if not isinstance(revision, int): raise SyncError("在线未返回资料版本")
        if self.sheet_id:
            sheet = next((s for s in meta.get("sheets", []) if s["sheetId"] == self.sheet_id), None)
            if sheet is None: raise SyncError("已绑定的在线页已消失，不能自动重建")
            if not country_matches(sheet["title"], self.country): raise SyncError("绑定的工作表与国家不符")
        else:
            found = [s for s in meta.get("sheets", []) if country_matches(s["title"], self.country)]
            if len(found) > 1: raise SyncError("在线存在多个同国家页，请管理员明确绑定")
            if not found: return Snapshot({}, str(revision), exists=False)
            sheet, = found
            self.sheet_id = sheet["sheetId"]
        _, checked = self.source._meta(self.binding)
        width, height = checked["columnCount"], checked["rowCount"]
        header_range = f"{self.sheet_id}!A1:{get_column_letter(width)}1"
        header = self.source._values(self.binding, revision, [header_range])[header_range]
        mapping = columns(header[0] if header else [])
        snapshot = Snapshot({}, str(revision), columns=mapping)
        sku_col = get_column_letter(mapping["sku"] + 1)
        for start in range(2, height + 1, 1000):
            self.guard()
            end = min(start + 999, height)
            area = f"{self.sheet_id}!A{start}:{get_column_letter(width)}{end}"
            sku_area = f"{self.sheet_id}!{sku_col}{start}:{sku_col}{end}"
            rows = self.source._values(self.binding, revision, [area])[area]
            sku_rows = self.source._values(self.binding, revision, [sku_area], render="ToString")[sku_area]
            details, checked_revision = self.details(f"A{start}:{get_column_letter(width)}{end}")
            if checked_revision != revision: raise SyncError("在线原公式读取期间版本变化")
            for (n, _), cell in details.items():
                if cell.get("formula"): snapshot.last_row = max(snapshot.last_row, n)
            for offset, row in enumerate(rows):
                n = start + offset
                if any(v is not None and v != "" and v != [] for v in row): snapshot.last_row = max(snapshot.last_row, n)
                sku = _text(sku_rows[offset][0] if offset < len(sku_rows) and sku_rows[offset] else None).strip()
                if not sku: continue
                if details.get((n, sku_col), {}).get("formula"): raise SyncError("在线 SKU 不支持公式，避免错认商品")
                if len(sku) > 250: raise SyncError("SKU 超过250字符")
                if sku in snapshot.rows:
                    snapshot.duplicates.append({"sku": sku, "first_row": snapshot.positions[sku], "row": n})
                    continue
                fields = {name: None for name in FIELDS}
                for name, col in mapping.items():
                    if name in {"sku", "image"}: continue
                    try:
                        cell = details.get((n, get_column_letter(col + 1)))
                        if cell is None: raise SyncError("在线原公式检查缺少单元格")
                        if cell.get("formula"): raise SyncError("公式字段保留原公式，需人工核对后同步")
                        fields[name] = value(name, row[col] if col < len(row) else None)
                    except SyncError as error: snapshot.errors.append({"sku": sku, "field": name, "message": str(error)})
                image = row[mapping["image"]] if "image" in mapping and mapping["image"] < len(row) else None
                if isinstance(image, dict) and image.get("type") == "embed-image" and image.get("fileToken"):
                    fields["image"] = image["fileToken"]  
                elif image not in (None, "", []):
                    snapshot.errors.append({"sku": sku, "field": "image", "message": "图片单元格不是可识别内嵌图"})
                snapshot.rows[sku], snapshot.positions[sku] = fields, n
        floating, float_objects, next_page, seen = {}, {}, None, set()
        while True:
            self.guard()
            params = {"page_size": 100}
            if next_page: params["page_token"] = next_page
            body = self.reader.get(f"sheets/v3/spreadsheets/{self.token}/sheets/{self.sheet_id}/float_images/query", params).get("data") or {}
            if not isinstance(body.get("items"), list): raise SyncError("在线浮图列表未完整返回")
            for item in body["items"]:
                match = re.fullmatch(re.escape(self.sheet_id) + r"!\$?[A-Z]+\$?([1-9][0-9]*)(?::\$?[A-Z]+\$?\1)?", item.get("range", ""))
                if not match or not item.get("float_image_token"):
                    raise SyncError("在线浮图位置或原图标识无法识别，停止同步")
                if match and item.get("float_image_token"):
                    floating.setdefault(int(match[1]), []).append(item["float_image_token"])
                    float_objects.setdefault(int(match[1]), []).append(item)
                    snapshot.last_row = max(snapshot.last_row, int(match[1]))
            if not body.get("has_more"): break
            next_page = body.get("next_page_token") or body.get("page_token")
            if not next_page or next_page in seen: raise SyncError("浮图分页不完整，停止同步")
            seen.add(next_page)
        for sku, fields in snapshot.rows.items():
            choices = floating.get(snapshot.positions[sku], [])
            token = fields["image"] or (choices[0] if len(choices) == 1 else None)
            try:
                if len(choices) > 1 or (choices and fields["image"]): raise SyncError("同一行多张图片，需人工核对")
                if token:
                    self.guard()
                    if token not in self.image_tokens:
                        self.image_tokens[token] = self.blobs.put(self.reader.image(token))
                    fields["image"] = self.image_tokens[token]
            except SyncError as error:
                fields["image"] = None
                snapshot.errors.append({"sku": sku, "field": "image", "message": str(error)})
        self.source._check_revision(self.binding, revision)
        self.float_images = {row: items[0] for row, items in float_objects.items() if len(items) == 1}
        return snapshot

    def _response(self, response):
        try: body = response.json()
        except ValueError: raise UnknownWrite("飞书写入结果未知，须回读核实") from None
        if response.status_code != 200 or body.get("code") != 0:
            raise UnknownWrite(f"飞书写入未确认（HTTP {response.status_code}，代码 {body.get('code')}）")
        return body.get("data") or {}

    def call(self, name, payload):
        self.guard()
        if not self.writable: raise SyncError("在线同步写入尚未启用")
        try:
            response = self.reader.session.post(BASE + f"sheet_ai/v2/spreadsheets/{self.token}/tools/invoke_write",
                json={"tool_name": name, "input": json.dumps({"excel_id": self.token, **payload}, ensure_ascii=False)}, timeout=(8, 40))
            data = self._response(response)
        except requests.RequestException:
            raise UnknownWrite("飞书写入响应中断，须回读核实") from None
        output = data.get("output")
        try: output = json.loads(output) if isinstance(output, str) else output
        except ValueError: raise UnknownWrite("飞书写入回执无法解析，须回读核实") from None
        if not isinstance(output, dict) or output.get("error") or output.get("success") is False:
            raise UnknownWrite("飞书没有确认写入完成")
        self.guard()
        return output

    def _upload(self, digest):
        self.guard()
        if not self.writable: raise SyncError("在线同步写入尚未启用")
        data = self.blobs.get(digest)
        name = digest + "." + self.blobs.extension(digest)
        parent = {"file_name": name, "parent_type": "sheet_image", "parent_node": self.token, "size": len(data)}
        try:
            if len(data) < 20 * 1024 * 1024:
                result = self._response(self.reader.session.post(BASE + "drive/v1/medias/upload_all",
                    data={**parent, "size": str(len(data))}, files={"file": (name, data)}, timeout=(8, 60)))
            else:
                prepared = self._response(self.reader.session.post(BASE + "drive/v1/medias/upload_prepare", json=parent, timeout=(8, 30)))
                size, count, upload_id = prepared["block_size"], prepared["block_num"], prepared["upload_id"]
                for seq in range(count):
                    self.guard()
                    chunk = data[seq * size:(seq + 1) * size]
                    self._response(self.reader.session.post(BASE + "drive/v1/medias/upload_part",
                        data={"upload_id": upload_id, "seq": str(seq), "size": str(len(chunk))},
                        files={"file": (name, chunk)}, timeout=(8, 60)))
                result = self._response(self.reader.session.post(BASE + "drive/v1/medias/upload_finish",
                    json={"upload_id": upload_id, "block_num": count}, timeout=(8, 30)))
        except requests.RequestException:
            raise UnknownWrite("原图上传结果未知，保留原图等待核实") from None
        with Image.open(BytesIO(data)) as picture:
            return {"rich_text": [{"type": "embed-image", "text": "", "image_token": result["file_token"],
                                   "image_width": picture.width, "image_height": picture.height}]}

    def apply(self, change: Change, expected: Snapshot):
        self.guard()
        current = self.read()
        if current.version != expected.version or current.rows != expected.rows or current.positions != expected.positions:
            raise SyncError("在线资料已被修改，请重新预览")
        if change.field == "__row__":
            if change.sku in current.rows: raise SyncError("新增 SKU 已存在")
            row = current.last_row + 1
            width = max(current.columns.values()) + 1
            template_row = max(current.positions.values(), default=2)
            template, revision = self.details(f"A{template_row}:{get_column_letter(width)}{template_row}", styles=True)
            if str(revision) != current.version: raise SyncError("读取追加行样式时在线版本变化")
            
            cells = [{key: raw for key, raw in template.get((template_row, get_column_letter(col + 1)), {}).items()
                      if key in {"cell_styles", "border_styles"}} for col in range(width)]
            cells[current.columns["sku"]].update(value=change.sku)
            cells[current.columns["sku"]].setdefault("cell_styles", {})["number_format"] = "@"
            fields = change.after
            height = next(s["rowCount"] for s in self.meta()["sheets"] if s["sheetId"] == self.sheet_id)
            if row > height:
                self.call("modify_sheet_structure", {"operation": "insert", "sheet_id": self.sheet_id,
                          "position": str(height), "side": "after", "count": max(100, row - height)})
        else:
            row = current.positions[change.sku]
            fields = {change.field: change.after}
            cells = None
        for name, raw in fields.items():
            if raw is None: continue
            if name not in current.columns: raise SyncError(f"在线缺少{name}列")
            cell = self._upload(raw) if name == "image" else {"value": float(raw) if name in NUMERIC else raw}
            if name == "image" and row in self.float_images:
                item = self.float_images[row]
                if not item.get("float_image_id"): raise SyncError("浮图标识缺失，不能替换")
                anchor = re.fullmatch(re.escape(self.sheet_id) + r"!\$?([A-Z]+)\$?([1-9][0-9]*)(?::\$?[A-Z]+\$?\2)?", item["range"])
                if not anchor: raise SyncError("浮图锚点无法识别，不能替换")
                
                self.call("manage_float_image_object", {"operation": "update", "sheet_id": self.sheet_id,
                    "float_image_id": item["float_image_id"], "properties": {
                        "image_name": raw + "." + self.blobs.extension(raw),
                        "image_token": cell["rich_text"][0]["image_token"],
                        "position": {"col": anchor[1], "row": int(anchor[2]) - 1},
                        "size": {"width": item["width"], "height": item["height"]},
                        "offset": {"col_offset": item.get("offset_x", 0), "row_offset": item.get("offset_y", 0)}}})
                self.image_tokens.pop(item["float_image_token"], None)
                continue
            if name not in NUMERIC and name != "image": cell["cell_styles"] = {"number_format": "@"}
            if cells is not None:
                previous = cells[current.columns[name]]
                styles = {**previous.get("cell_styles", {}), **cell.get("cell_styles", {})}
                cells[current.columns[name]] = {**previous, **cell, "cell_styles": styles}
            else:
                col = get_column_letter(current.columns[name] + 1)
                self.call("set_cell_range", {"sheet_id": self.sheet_id, "range": f"{col}{row}", "cells": [[cell]]})
        if cells is not None:
            self.call("set_cell_range", {"sheet_id": self.sheet_id,
                "range": f"A{row}:{get_column_letter(len(cells))}{row}", "cells": [cells],
                "allow_overwrite": False})
        after = self.read()
        actual = after.rows.get(change.sku)
        expected_fields = fields if change.field == "__row__" else {change.field: change.after}
        if actual is None or any(actual.get(name) != raw for name, raw in expected_fields.items()):
            raise UnknownWrite("在线写后回读不一致，停止继续写入")
        return after
