"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 1 * 1024 * 1024
_JPEG_QUALITIES = (95, 85, 75, 65, 55, 45, 35)

_NS = {
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}
_NS_REL = {"rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
_NS_MAIN = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
_R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_DRAWING_REF = re.compile(rb'<drawing\s+[^>]*r:id="([^"]+)"')


@dataclass(frozen=True)
class PreparedImage:
    """整理好、可以直接嵌进发票的一张图。`ext` 不带点。"""

    data: bytes
    ext: str
    width_px: int
    height_px: int


def parse_dispimg_id(formula: object) -> Optional[str]:
    """从 `=DISPIMG("ID_xxx",1)` 里抠 ID;不是公式就 None。"""
    match = re.search(r'"([^"]+)"', str(formula or ""))
    return match.group(1) if match else None


def _compress_to_jpeg(src_path: Path, save_dir: Path, image_id: str) -> Optional[Path]:
    """转 JPEG 并压到 MAX_IMAGE_BYTES 以内:先降质 95→35,再按 0.9 逐级缩放到 0.3。"""
    dst_path = save_dir / f"{image_id}.jpg"
    try:
        with Image.open(src_path) as im:
            if im.mode in ("RGBA", "LA"):
                background = Image.new("RGB", im.size, (255, 255, 255))
                background.paste(im, mask=im.split()[-1])
                im = background
            elif im.mode != "RGB":
                im = im.convert("RGB")

            for quality in _JPEG_QUALITIES:
                im.save(dst_path, format="JPEG", quality=quality, optimize=True)
                if dst_path.stat().st_size <= MAX_IMAGE_BYTES:
                    return dst_path

            scale = 0.9
            while scale >= 0.3:
                width, height = im.size
                resized = im.resize(
                    (max(1, int(width * scale)), max(1, int(height * scale))), Image.LANCZOS
                )
                resized.save(dst_path, format="JPEG", quality=75, optimize=True)
                if dst_path.stat().st_size <= MAX_IMAGE_BYTES:
                    return dst_path
                scale -= 0.1
        return dst_path
    except Exception:
        try:
            if dst_path.exists():
                dst_path.unlink()
        except OSError:
            pass
        return None


def extract_dispimg(formula: object, xlsx_path: Path, save_dir: Path) -> Optional[Path]:
    """把海关表里某格的 DISPIMG 图片落盘成 `<save_dir>/<ID>.<ext>`;任何一步不成立都返回 None。"""
    image_id = parse_dispimg_id(formula)
    if not image_id or not Path(xlsx_path).is_file():
        return None
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(xlsx_path) as zf:
            names = set(zf.namelist())
            if "xl/cellimages.xml" not in names or "xl/_rels/cellimages.xml.rels" not in names:
                return None

            id_to_rid = {}
            for pic in ET.fromstring(zf.read("xl/cellimages.xml")).findall(".//xdr:pic", _NS):
                cnv = pic.find(".//xdr:cNvPr", _NS)
                blip = pic.find(".//xdr:blipFill/a:blip", _NS)
                if cnv is not None and blip is not None and cnv.get("name") and blip.get(_EMBED):
                    id_to_rid[cnv.get("name")] = blip.get(_EMBED)

            rid_to_file = {}
            for rel in ET.fromstring(zf.read("xl/_rels/cellimages.xml.rels")).findall(
                ".//rel:Relationship", _NS_REL
            ):
                if rel.get("Id") and rel.get("Target"):
                    rid_to_file[rel.get("Id")] = os.path.basename(rel.get("Target"))

            rid = id_to_rid.get(image_id)
            filename = rid_to_file.get(rid) if rid else None
            if not filename or f"xl/media/{filename}" not in names:
                return None

            ext = os.path.splitext(filename)[1] or ".png"
            out = save_dir / f"{image_id}{ext}"
            with zf.open(f"xl/media/{filename}") as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)

        return _shrink_if_needed(out, save_dir, image_id)
    except Exception:
        return None


def _shrink_if_needed(out: Path, save_dir: Path, key: str) -> Path:
    """落盘后超 1MB 就压成 jpg 并删掉原件;不超就原样返回。DISPIMG 与浮动图共用。"""
    if out.stat().st_size > MAX_IMAGE_BYTES:
        compressed = _compress_to_jpeg(out, save_dir, key)
        if compressed and compressed.resolve() != out.resolve():
            try:
                out.unlink()
            except OSError:
                pass
            return compressed
    return out





def _rels(zf: zipfile.ZipFile, part: str) -> Dict[str, str]:
    """某个 part 的 .rels:{rId: Target}。part 不存在返回空 dict。"""
    if part not in zf.namelist():
        return {}
    return {
        rel.get("Id"): rel.get("Target")
        for rel in ET.fromstring(zf.read(part)).findall(".//rel:Relationship", _NS_REL)
        if rel.get("Id") and rel.get("Target")
    }


def _resolve_part(base_dir: str, target: str) -> str:
    """把 rels 里的 Target 变成 zip 内的完整路径。`/xl/...` 是绝对的;`../media/x` 相对于 base_dir。"""
    if target.startswith("/"):
        return target.lstrip("/")
    return os.path.normpath(os.path.join(base_dir, target)).replace("\\", "/")


def _sheet_part(zf: zipfile.ZipFile, sheet_name: str) -> Optional[str]:
    """sheet 名 → `xl/worksheets/sheetN.xml`。"""
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    rid = next(
        (s.get(_R_ID) for s in workbook.findall(".//m:sheet", _NS_MAIN) if s.get("name") == sheet_name),
        None,
    )
    if not rid:
        return None
    target = _rels(zf, "xl/_rels/workbook.xml.rels").get(rid)
    return _resolve_part("xl", target) if target else None


def _drawing_part(zf: zipfile.ZipFile, sheet_part: str) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    match = _DRAWING_REF.search(zf.read(sheet_part))
    if not match:
        return None
    rid = match.group(1).decode()
    folder, name = sheet_part.rsplit("/", 1)
    target = _rels(zf, f"{folder}/_rels/{name}.rels").get(rid)
    return _resolve_part(folder, target) if target else None


def anchored_pics(drawing_xml: bytes) -> List[Tuple[int, int, str]]:
    """drawing XML → `[(0 基行, 0 基列, blip 的 rId)]`,按出现顺序。

    oneCellAnchor / twoCellAnchor / absoluteAnchor 都看:只要有 `<xdr:from>` 和 `<xdr:pic>` 就算。
    openpyxl 写出来的是 oneCellAnchor,WPS 那三张表里是 twoCellAnchor,两种都得认。
    """
    result: List[Tuple[int, int, str]] = []
    for anchor in ET.fromstring(drawing_xml):
        frm = anchor.find("xdr:from", _NS)
        pic = anchor.find(".//xdr:pic", _NS)
        if frm is None or pic is None:
            continue
        blip = pic.find(".//xdr:blipFill/a:blip", _NS)
        rid = blip.get(_EMBED) if blip is not None else None
        row = frm.find("xdr:row", _NS)
        col = frm.find("xdr:col", _NS)
        if not rid or row is None or col is None:
            continue
        result.append((int(row.text), int(col.text), rid))
    return result


def floating_image_index(xlsx_path: Path, sheet_name: str) -> Dict[int, str]:
    """See the collaboration README for environment and data scope."""
    xlsx_path = Path(xlsx_path)
    if not xlsx_path.is_file():
        return {}
    try:
        with zipfile.ZipFile(xlsx_path) as zf:
            names = set(zf.namelist())
            sheet_part = _sheet_part(zf, sheet_name)
            if not sheet_part or sheet_part not in names:
                return {}
            drawing_part = _drawing_part(zf, sheet_part)
            if not drawing_part or drawing_part not in names:
                return {}
            folder, name = drawing_part.rsplit("/", 1)
            rid_to_target = _rels(zf, f"{folder}/_rels/{name}.rels")
            index: Dict[int, str] = {}
            for row0, _col0, rid in anchored_pics(zf.read(drawing_part)):
                target = rid_to_target.get(rid)
                if not target:
                    continue
                media = _resolve_part(folder, target)
                if media in names:
                    index.setdefault(row0 + 1, media)
            return index
    except Exception:
        return {}


def floating_cache_key(media_part: str) -> str:
    """缓存文件名的主干。同一张 media 被多行引用时共用一份缓存。"""
    return "float-" + os.path.splitext(os.path.basename(media_part))[0]


def extract_floating(xlsx_path: Path, media_part: str, save_dir: Path) -> Optional[Path]:
    """把 `xl/media/xxx` 落盘成 `<save_dir>/float-xxx.<ext>`;任何一步不成立都返回 None。"""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    key = floating_cache_key(media_part)
    try:
        with zipfile.ZipFile(xlsx_path) as zf:
            if media_part not in zf.namelist():
                return None
            ext = os.path.splitext(media_part)[1] or ".png"
            out = save_dir / f"{key}{ext}"
            with zf.open(media_part) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
        return _shrink_if_needed(out, save_dir, key)
    except Exception:
        return None


def prepare_for_embed(path: Path) -> Optional[PreparedImage]:
    """嵌入前的整理:按 EXIF 方向转正;RGBA/LA 存 PNG(保留透明),其余转 RGB 存 JPEG,exif 清空。

    在内存里做,不像影刀那样原地覆盖临时文件(它覆盖后扩展名和内容会对不上)。
    """
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im) or im
            buffer = BytesIO()
            if im.mode in ("RGBA", "LA"):
                im.save(buffer, format="PNG", exif=b"")
                ext = "png"
            else:
                im.convert("RGB").save(buffer, format="JPEG", exif=b"")
                ext = "jpg"
            return PreparedImage(buffer.getvalue(), ext, im.width, im.height)
    except Exception:
        return None
