"""雅典娜只读电子表格资料源；不改变现役 NAS 来源和模板写法。"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
from threading import Lock
from typing import Iterable
import uuid
from urllib.parse import urlsplit

from openpyxl.utils import get_column_letter
from PIL import Image
import requests

from .images import MAX_IMAGE_BYTES, _compress_to_jpeg, prepare_for_embed
from .materials import InvoiceMaterials
from .vendors.base import CustomsRow

_BASE = "https://open.feishu.cn/open-apis/"
_CHUNK = 1000
_MAX_IMAGE = 32 * 1024 * 1024
_HEADERS = {
    "sku": ("SKU",), "image": ("图片", "产品图片"),
    "name_en": ("产品英文品名", "英文品名"), "name_cn": ("产品中文品名", "中文品名"),
    "material": ("产品材质", "材质"), "hs_code": ("产品海关编码", "海关编码", "HS编码"),
    "sale_url": ("产品销售链接", "销售链接"), "unit_price": ("产品申报单价", "申报单价"),
    "unit_weight": ("实重(KG)", "实重KG", "单件重量", "实重"),
    "unit": ("单位",), "purchase_price": ("采购单价(RMB)", "采购单价"),
}


class OnlineSourceError(RuntimeError):
    """来源不可读或版本不一致；与业务资料缺项分开处理。"""


def _token(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", value):
        raise OnlineSourceError("在线表格标识无效")
    return value


@dataclass(frozen=True)
class SheetBinding:
    spreadsheet_token: str
    sheet_id: str
    url: str = ""

    def __post_init__(self):
        _token(self.spreadsheet_token)
        _token(self.sheet_id)
        if self.url:
            parsed = urlsplit(self.url)
            if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port
                    or not (parsed.hostname or "").endswith((".feishu.cn", ".larksuite.com"))
                    or parsed.path.rstrip("/") != "/sheets/" + self.spreadsheet_token):
                raise OnlineSourceError("在线表格链接与绑定的文档不一致")

    @property
    def sheet_url(self):
        parsed = urlsplit(self.url)
        origin = "https://" + parsed.netloc if self.url else "https://feishu.cn"
        return f"{origin}/sheets/{self.spreadsheet_token}?sheet={self.sheet_id}"


class AthenaReader:
    """固定官方域名、应用身份；不返回凭证或上游错误原文。"""

    def __init__(self):
        from config import config

        cfg = config.get("feishu") or {}
        if not cfg.get("enabled") or not cfg.get("app_id") or not cfg.get("app_secret"):
            raise OnlineSourceError("雅典娜资料读取凭据未配置")
        self.identity = str(cfg["app_id"])
        self.session = requests.Session()
        try:
            response = self.session.post(_BASE + "auth/v3/tenant_access_token/internal",
                                         json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]},
                                         timeout=(8, 20))
            payload = response.json()
            if response.status_code != 200 or payload.get("code") != 0 or not payload.get("tenant_access_token"):
                raise OnlineSourceError("雅典娜认证失败")
            self.session.headers["Authorization"] = "Bearer " + payload["tenant_access_token"]
            if (self.get("bot/v3/info").get("bot") or {}).get("app_name") != "雅典娜":
                raise OnlineSourceError("资料读取应用实际名称不是雅典娜")
        except (requests.RequestException, ValueError):
            self.close()
            raise OnlineSourceError("连接雅典娜资料读取接口失败") from None
        except OnlineSourceError:
            self.close()
            raise

    def close(self):
        self.session.close()

    def get(self, path, params=None):
        try:
            response = self.session.get(_BASE + path, params=params, timeout=(8, 25))
            result = response.json()
        except (requests.RequestException, ValueError):
            raise OnlineSourceError("读取飞书资料失败，请稍后重试") from None
        if response.status_code != 200 or result.get("code") != 0:
            code = result.get("code")
            raise OnlineSourceError(f"飞书资料不可读（代码 {code if isinstance(code, int) else '未知'}），请检查应用权限或稍后重试")
        return result

    def image(self, token):
        response = None
        try:
            response = self.session.get(_BASE + "drive/v1/medias/" + _token(token) + "/download",
                                        timeout=(8, 25), stream=True, allow_redirects=False)
            if response.status_code != 200:
                raise OnlineSourceError("表内图片读取失败，请检查素材权限或稍后重试")
            raw = bytearray()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw) > _MAX_IMAGE:
                    raise OnlineSourceError("表内图片超过32MiB，请更换较小的图片")
            return bytes(raw)
        except requests.RequestException:
            raise OnlineSourceError("表内图片下载中断，请稍后重试") from None
        finally:
            if response is not None:
                response.close()


def _text(value, *, link=False):
    if value is None:
        return ""
    if isinstance(value, list):
        return "".join(_text(v, link=link) for v in value)
    if isinstance(value, dict):
        return str((value.get("link") if link else None) or value.get("text") or "")
    return str(value)


def _header(value):
    return re.sub(r"[\s*]", "", _text(value)).replace("（", "(").replace("）", ")").upper()


def _columns(header):
    mapping = {}
    for name, aliases in _HEADERS.items():
        hits = [i for i, value in enumerate(header) if _header(value) in {_header(a) for a in aliases}]
        if len(hits) > 1:
            raise OnlineSourceError(f"资料表存在多个对应 {name} 的表头，请管理员核对")
        if hits:
            mapping[name] = hits[0]
    if "sku" not in mapping:
        raise OnlineSourceError("资料表第一行没有 SKU 表头")
    return mapping


class SkuIndexCache:
    """有界进程缓存；按应用、文档、sheet及成功版本合并同版本并发冷读取。"""

    def __init__(self, limit=40):
        self.limit = limit
        self._lock = Lock()
        self._entries = OrderedDict()

    def get(self, key, build):
        with self._lock:
            future = self._entries.get(key)
            leader = future is None
            if leader:
                future = Future()
                self._entries[key] = future
            self._entries.move_to_end(key)
        if leader:
            try:
                future.set_result(build())
            except BaseException as error:
                future.set_exception(error)
                with self._lock:
                    self._entries.pop(key, None)
                raise
            finally:
                with self._lock:
                    for old in list(self._entries):
                        if len(self._entries) <= self.limit:
                            break
                        if self._entries[old].done():
                            self._entries.pop(old)
        return future.result()


_INDEX = SkuIndexCache()


class OnlineSource:
    def __init__(self, reader, cache_dir: Path, *, index_cache=None, on_progress=None):
        self.reader = reader
        self.cache_dir = Path(cache_dir)
        self.index_cache = index_cache if index_cache is not None else _INDEX
        self.report = on_progress or (lambda message: None)
        self.original_hashes = {}

    def _meta(self, binding):
        data = self.reader.get("sheets/v2/spreadsheets/" + binding.spreadsheet_token + "/metainfo").get("data") or {}
        revision = (data.get("properties") or {}).get("revision")
        sheet = next((s for s in data.get("sheets", []) if s.get("sheetId") == binding.sheet_id), None)
        if sheet is None or not isinstance(revision, int):
            raise OnlineSourceError("绑定的工作表不存在或未返回版本号，请管理员检查资料绑定")
        if not 1 <= sheet.get("rowCount", 0) <= 50000 or not 1 <= sheet.get("columnCount", 0) <= 500:
            raise OnlineSourceError("资料工作表行列规模超出读取范围")
        return revision, sheet

    def _values(self, binding, revision, ranges, *, render="UnformattedValue"):
        data = self.reader.get("sheets/v2/spreadsheets/" + binding.spreadsheet_token + "/values_batch_get",
                               {"ranges": ",".join(ranges), "valueRenderOption": render}).get("data") or {}
        if data.get("revision") != revision:
            raise OnlineSourceError("资料表在读取过程中发生变更，请重新检查")
        returned = {r["range"]: r.get("values") or [] for r in data.get("valueRanges") or []}
        if any(r not in returned for r in ranges):
            raise OnlineSourceError("飞书未完整返回请求的资料范围")
        return returned

    def _check_revision(self, binding, revision):
        current, _ = self._meta(binding)
        if current != revision:
            raise OnlineSourceError("资料表在读取过程中发生变更，请重新检查")

    def _image(self, token):
        self.report("读取本票产品原图")
        key = hashlib.sha256((self.reader.identity + ":" + token).encode()).hexdigest()
        path = self.cache_dir / (key + ".bin")
        if not path.is_file():
            raw = self.reader.image(token)
            try:
                with Image.open(BytesIO(raw)) as image:
                    image.verify()
            except Exception:
                return None  
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temp = self.cache_dir / (key + "." + uuid.uuid4().hex + ".tmp")
            try:
                temp.write_bytes(raw)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        with path.open("rb") as original:
            self.original_hashes[token] = hashlib.file_digest(original, "sha256").hexdigest()
        prepared_path = path
        if path.stat().st_size > MAX_IMAGE_BYTES:
            prepared_path = self.cache_dir / (key + ".jpg")
            if not prepared_path.is_file():
                temporary_key = key + "." + uuid.uuid4().hex
                compressed = _compress_to_jpeg(path, self.cache_dir, temporary_key)
                if compressed is None:
                    raise OnlineSourceError("产品图片压缩失败，请重新检查图片")
                try:
                    os.replace(compressed, prepared_path)
                finally:
                    compressed.unlink(missing_ok=True)
        prepared = prepare_for_embed(prepared_path)
        if prepared is None:
            prepared_path.unlink(missing_ok=True)
            raise OnlineSourceError("本地资料图片缓存不可读，请重新检查")
        return prepared

    def customs(self, binding: SheetBinding, skus: Iterable[str], *, include_images=False) -> InvoiceMaterials:
        wanted = list(dict.fromkeys(str(s).strip() for s in skus if str(s).strip()))
        revision, sheet = self._meta(binding)  
        sid = binding.sheet_id
        width = sheet["columnCount"]
        header_range = f"{sid}!A1:{get_column_letter(width)}1"
        header_rows = self._values(binding, revision, [header_range])[header_range]
        columns = _columns(header_rows[0] if header_rows else [])
        sku_col = get_column_letter(columns["sku"] + 1)

        def build():
            index = {}
            for start in range(2, sheet["rowCount"] + 1, _CHUNK):
                self.report("定位在线资料 SKU")
                end = min(start + _CHUNK - 1, sheet["rowCount"])
                area = f"{sid}!{sku_col}{start}:{sku_col}{end}"
                rows = self._values(binding, revision, [area], render="ToString")[area]
                for offset, row in enumerate(rows):
                    sku = _text(row[0] if row else None).strip()
                    if sku:
                        index.setdefault(sku, start + offset)  
            return index

        index = self.index_cache.get((self.reader.identity, binding.spreadsheet_token, sid, revision, sku_col), build)
        selected = [(sku, index[sku]) for sku in wanted if sku in index]
        raw_rows = {}
        for start in range(0, len(selected), 25):
            self.report("读取本票在线产品资料")
            areas = [f"{sid}!A{n}:{get_column_letter(width)}{n}" for _, n in selected[start:start + 25]]
            raw_rows.update(self._values(binding, revision, areas))
        floating = {}
        if include_images:
            data = self.reader.get(f"sheets/v3/spreadsheets/{binding.spreadsheet_token}/sheets/{sid}/float_images/query").get("data") or {}
            if not isinstance(data.get("items"), list) or data.get("has_more"):
                raise OnlineSourceError("在线浮动图片列表未完整返回")
            for item in data["items"]:
                match = re.fullmatch(re.escape(sid) + r"!\$?[A-Z]+\$?([1-9][0-9]*)(?::\$?[A-Z]+\$?\1)?", item.get("range", ""))
                if match and item.get("float_image_token"):
                    floating.setdefault(int(match.group(1)), item["float_image_token"])
        rows, images, products = {}, {}, {}
        base_url = binding.sheet_url
        for sku in wanted:
            products[sku] = {"url": base_url, "row": index.get(sku), "cells": {}}
        for sku, n in selected:
            area = f"{sid}!A{n}:{get_column_letter(width)}{n}"
            values = raw_rows[area]
            row = values[0] if values else []

            def value(name):
                col = columns.get(name)
                return row[col] if col is not None and col < len(row) else None

            if _text(value("sku")).strip() != sku:
                raise OnlineSourceError("在线 SKU 定位与明细不一致，请重新检查")
            cells = {name: f"{get_column_letter(col + 1)}{n}" for name, col in columns.items()}
            fields = {name: value(name) for name in _HEADERS if name not in {"sku", "image"}}
            for name in ("name_en", "name_cn", "material", "unit"):
                if isinstance(fields[name], (dict, list)):
                    fields[name] = _text(fields[name]) or None
            fields["sale_url"] = _text(value("sale_url"), link=True).strip() or None
            for name in ("unit_price", "unit_weight", "purchase_price"):
                raw = fields[name]
                if isinstance(raw, str):
                    try:
                        number = float(raw.strip())
                        if number == number and abs(number) != float("inf"):
                            fields[name] = number
                    except ValueError:
                        pass  
            rows[sku] = CustomsRow(sku=sku, image_formula=None, row_number=n, **fields)
            products[sku] = {"url": base_url, "row": n, "cells": cells}
            if include_images:
                cell_image = value("image")
                image_token = (cell_image.get("fileToken") if isinstance(cell_image, dict)
                               and cell_image.get("type") == "embed-image" else None) or floating.get(n)
                images[sku] = self._image(image_token) if image_token else None
                products[sku]["image_token"] = image_token
                if images[sku]:
                    products[sku]["original_image_sha256"] = self.original_hashes[image_token]
                    products[sku]["image_sha256"] = hashlib.sha256(images[sku].data).hexdigest()
        self._check_revision(binding, revision)
        return InvoiceMaterials(rows, lambda row: images.get(row.sku), evidence={
            "kind": "feishu", "spreadsheet_token": binding.spreadsheet_token, "sheet_id": sid,
            "sheet_title": sheet["title"], "revision": revision, "products": products,
        })

    def auxiliary(self, binding: SheetBinding, needle: str, *, width: int):
        """VAT/仓库地址沿用第一条包含匹配；绑定具体 sheet，避免读到备份页。"""
        if not needle:
            return None, {}
        revision, sheet = self._meta(binding)
        found = None
        for start in range(1, sheet["rowCount"] + 1, _CHUNK):
            end = min(start + _CHUNK - 1, sheet["rowCount"])
            area = f"{binding.sheet_id}!A{start}:A{end}"
            for offset, row in enumerate(self._values(binding, revision, [area])[area]):
                if row and needle in _text(row[0]):
                    found = start + offset
                    break
            if found:
                break
        result = None
        if found:
            area = f"{binding.sheet_id}!A{found}:{get_column_letter(width)}{found}"
            rows = self._values(binding, revision, [area])[area]
            result = rows[0] if rows else None
        self._check_revision(binding, revision)
        return result, {"spreadsheet_token": binding.spreadsheet_token, "sheet_id": binding.sheet_id,
                        "revision": revision, "row": found}
