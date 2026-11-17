"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import os
import re
import zipfile
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple


CELLIMAGES_CONTENT_TYPE = "application/vnd.wps-officedocument.cellimage+xml"
CELLIMAGES_REL_TYPE = "http://www.wps.cn/officeDocument/2020/cellImage"
_NS_DECL = (
    'xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:etc="http://www.wps.cn/officeDocument/2017/etCustomData"'
)
_IMAGE_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
_EMU_PER_PX = 9525

_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp"}


class DispimgError(RuntimeError):
    """文件结构不对,注入不进去。消息面向开发者,不直接给运营看。"""


@dataclass(frozen=True)
class CellImage:
    """要嵌进某一格的一张图。`ext` 不带点,小写。"""

    cell: str
    data: bytes
    ext: str
    width_px: int
    height_px: int

    @property
    def image_id(self) -> str:
        return image_id_for(self.data)


def image_id_for(data: bytes) -> str:
    """内容哈希当 ID:`ID_` + 32 位大写十六进制,与 WPS 自己生成的 GUID 形态一致。

    ★ 同一张图永远同一个 ID —— 同一份发票重做两次,字节完全相同,幂等键才成立。
    """
    return "ID_" + hashlib.sha256(data).hexdigest()[:32].upper()


def dispimg_formula(image_id: str) -> str:
    """写进单元格的公式文本,openpyxl 直接 `ws[cell] = dispimg_formula(...)`。

    ★ 用 WPS 自己落盘的写法 `=_xlfn.DISPIMG(...)`(`_xlfn.` 是 OOXML 存非标准函数的前缀),
      与影刀产物逐字一致;裸的 `=DISPIMG(...)` WPS 也认(spike 验过),但对拍会多一处差异。
    """
    return f'=_xlfn.DISPIMG("{image_id}",1)'


def _build_cellimages(entries: Iterable[Tuple[str, str, int, int]]) -> bytes:
    """entries: (image_id, rId, cx_emu, cy_emu)。spPr 里的 noFill / ln 照 WPS 产出补齐。"""
    pics = []
    for index, (image_id, rid, cx, cy) in enumerate(entries, start=1):
        pics.append(
            "<etc:cellImage><xdr:pic>"
            f'<xdr:nvPicPr><xdr:cNvPr id="{index}" name="{image_id}"/>'
            '<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr></xdr:nvPicPr>'
            f'<xdr:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
            f'<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '<a:noFill/><a:ln w="9525"><a:noFill/></a:ln></xdr:spPr>'
            "</xdr:pic></etc:cellImage>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<etc:cellImages {_NS_DECL}>{''.join(pics)}</etc:cellImages>"
    )
    return xml.encode("utf-8")


def _build_rels(entries: Iterable[Tuple[str, str]]) -> bytes:
    """entries: (rId, media 文件名)。★ Target 是 `media/x`,不带 `../`。"""
    rels = "".join(
        f'<Relationship Id="{rid}" Type="{_IMAGE_REL_TYPE}" Target="media/{filename}"/>'
        for rid, filename in entries
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{rels}</Relationships>"
    )
    return xml.encode("utf-8")


def _add_content_types(ct: str, exts: Iterable[str]) -> str:
    """图片扩展名的 <Default> 插在 <Types> 开标签后,cellimages 的 <Override> 追加在末尾 ——
    与 WPS / Excel 自己的排布一致。已声明过的扩展名(大小写不敏感)不重复加。"""
    declared = {m.lower() for m in re.findall(r'<Default Extension="([^"]+)"', ct)}
    head_end = ct.index(">", ct.index("<Types")) + 1
    defaults = "".join(
        f'<Default Extension="{ext}" ContentType="{_MIME.get(ext, "image/" + ext)}"/>'
        for ext in sorted(set(exts))
        if ext not in declared
    )
    ct = ct[:head_end] + defaults + ct[head_end:]
    return ct.replace(
        "</Types>",
        f'<Override PartName="/xl/cellimages.xml" ContentType="{CELLIMAGES_CONTENT_TYPE}"/></Types>',
    )


def _add_workbook_rel(rels: str) -> str:
    used = [int(x) for x in re.findall(r'Id="rId(\d+)"', rels)]
    next_id = max(used, default=0) + 1
    return rels.replace(
        "</Relationships>",
        f'<Relationship Id="rId{next_id}" Type="{CELLIMAGES_REL_TYPE}" Target="cellimages.xml"/></Relationships>',
    )


def inject_cell_images(
    xlsx_path: str,
    images: Iterable[CellImage],
    *,
    zip_datetime: Optional[Tuple[int, int, int, int, int, int]] = None,
) -> Dict[str, str]:
    """把图片作为 DISPIMG part 塞进已保存的 .xlsx(原地改写)。返回 {cell: image_id}。

    调用方必须已经用 openpyxl 把 `dispimg_formula(image_id)` 写进对应单元格。
    `zip_datetime` 给定时,包里**所有**条目的时间戳都改成它 —— 输出确定性用。
    同一张图(同内容)出现在多格只存一份 media。
    """
    images = list(images)
    if not images:
        return {}

    with zipfile.ZipFile(xlsx_path) as zin:
        names = zin.namelist()
        if "xl/cellimages.xml" in names:
            raise DispimgError("这个 xlsx 已经带 cellimages.xml,不支持二次注入")
        parts = {name: zin.read(name) for name in names}
        infos = {info.filename: info for info in zin.infolist()}

    
    unique: Dict[str, CellImage] = {}
    result: Dict[str, str] = {}
    for image in images:
        ext = image.ext.lower().lstrip(".")
        if ext not in _MIME:
            raise DispimgError(f"不支持的图片格式:{image.ext}")
        image_id = image.image_id
        result[image.cell] = image_id
        unique.setdefault(image_id, image)

    ordered = sorted(unique.items())  
    rel_entries, pic_entries, exts = [], [], []
    for index, (image_id, image) in enumerate(ordered, start=1):
        ext = image.ext.lower().lstrip(".")
        rid = f"rId{index}"
        filename = f"cellimage_{image_id}.{ext}"
        rel_entries.append((rid, filename))
        pic_entries.append((image_id, rid, image.width_px * _EMU_PER_PX, image.height_px * _EMU_PER_PX))
        exts.append(ext)
        parts[f"xl/media/{filename}"] = image.data

    parts["[Content_Types].xml"] = _add_content_types(
        parts["[Content_Types].xml"].decode("utf-8"), exts
    ).encode("utf-8")
    parts["xl/_rels/workbook.xml.rels"] = _add_workbook_rel(
        parts["xl/_rels/workbook.xml.rels"].decode("utf-8")
    ).encode("utf-8")
    parts["xl/cellimages.xml"] = _build_cellimages(pic_entries)
    parts["xl/_rels/cellimages.xml.rels"] = _build_rels(rel_entries)

    tmp_path = xlsx_path + ".tmp"
    with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in sorted(parts):
            info = infos.get(name) or zipfile.ZipInfo(name)
            if zip_datetime is not None:
                info.date_time = zip_datetime
            info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(info, parts[name])
    os.replace(tmp_path, xlsx_path)
    return result
