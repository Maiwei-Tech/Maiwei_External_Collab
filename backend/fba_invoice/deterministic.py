"""把生成好的 .xlsx 变成「同输入 → 同字节」。

openpyxl 每次 save 都往 `docProps/core.xml` 写当前时间(created / modified),zip 条目的 mtime 也是当下,
所以同一份发票重做两次 sha256 永远不同 —— 而发票评论的幂等键就是 `(instance_code, file_sha256)`
(设计 §3.3 / §6.6)。这里在**最后一步**(DISPIMG 注入之后)把这两处时间全部钉成给定值。

★ 必须最后调:后面再有任何写入(注图、改格子)都会把时间戳又变回去。
★ 只动时间戳,不动内容;compress_type 沿用原条目。
"""
from __future__ import annotations

import os
import re
import zipfile
from datetime import datetime
from typing import Tuple

_CORE = "docProps/core.xml"
_CREATED = re.compile(r"(<dcterms:created[^>]*>)[^<]*(</dcterms:created>)")
_MODIFIED = re.compile(r"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)")


def _w3cdtf(stamp: datetime) -> str:
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def _zip_time(stamp: datetime) -> Tuple[int, int, int, int, int, int]:
    
    year = max(stamp.year, 1980)
    return (year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second)


def normalize_xlsx(path: str, stamp: datetime) -> None:
    """原地改写:core.xml 的 created / modified 与全部 zip 条目 mtime 都设为 `stamp`。"""
    with zipfile.ZipFile(path) as zin:
        infos = zin.infolist()
        parts = {info.filename: zin.read(info.filename) for info in infos}

    if _CORE in parts:
        text = parts[_CORE].decode("utf-8")
        when = _w3cdtf(stamp)
        text = _CREATED.sub(lambda m: f"{m.group(1)}{when}{m.group(2)}", text)
        text = _MODIFIED.sub(lambda m: f"{m.group(1)}{when}{m.group(2)}", text)
        parts[_CORE] = text.encode("utf-8")

    when_tuple = _zip_time(stamp)
    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in sorted(infos, key=lambda i: i.filename):
            fresh = zipfile.ZipInfo(info.filename, date_time=when_tuple)
            fresh.compress_type = zipfile.ZIP_DEFLATED
            fresh.external_attr = info.external_attr
            zout.writestr(fresh, parts[info.filename])
    os.replace(tmp, path)
