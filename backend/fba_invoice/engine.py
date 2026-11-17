"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Tuple

from openpyxl import load_workbook
from openpyxl.drawing.image import Image as XlImage

from fba_inbound.plan_parser import FbaPlan, TransportKind, _read_rows, parse_fba_plan, read_channel_from_rows

from . import params
from .materials import InvoiceMaterials, MaterialsIncomplete, validate_materials
from .deterministic import normalize_xlsx
from .destination import warehouse_row as amazon_warehouse_row
from .images import (
    PreparedImage,
    extract_dispimg,
    extract_floating,
    floating_cache_key,
    floating_image_index,
    parse_dispimg_id,
    prepare_for_embed,
)
from .vendors import get_vendor
from .vendors.base import CustomsRow, FillStats, ImageSink, InvoiceContext, TemplateError
from .xlsx_dispimg import CellImage, inject_cell_images

_ILLEGAL_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|]+')


class InvoiceError(RuntimeError):
    """给运营看的失败原因。"""


@dataclass(frozen=True)
class InvoiceRequest:
    plan_bytes: bytes
    plan_filename: str
    vendor_key: str
    fba_code: str
    department: str                 
    country: str                    
    warehouse_code: Optional[str]   
    reference_id: Optional[str]     
    today: date
    
    transport_kind: Optional[TransportKind] = None
    
    channel_raw: Optional[str] = None
    destination_address: Optional[Mapping[str, str]] = None
    
    fallback_ship_date: Optional[date] = None


@dataclass(frozen=True)
class InvoiceOutput:
    path: Path
    filename: str
    stats: FillStats
    plan: FbaPlan
    source: dict = field(default_factory=dict)


def read_channel_raw(plan_bytes: bytes, plan_filename: str) -> str:
    """读取物流渠道原文，按表头定位，兼容旧版 N3。"""
    return read_channel_from_rows(_read_rows(plan_bytes, plan_filename))


def _image_resolver(
    table_path: Path, cache_dir: Path, sheet_name: str
) -> Callable[[CustomsRow], Optional[PreparedImage]]:
    """See the collaboration README for environment and data scope."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    memo: Dict[str, Optional[PreparedImage]] = {}
    floating: Dict[str, Dict[int, str]] = {}   

    def _from_cache_or(key: str, extract) -> Optional[PreparedImage]:
        if key in memo:
            return memo[key]
        cached = next((p for p in cache_dir.glob(f"{key}.*") if p.is_file()), None)
        if cached is None:
            cached = extract()
        prepared = prepare_for_embed(cached) if cached else None
        memo[key] = prepared
        return prepared

    def resolve(row: CustomsRow) -> Optional[PreparedImage]:
        image_id = parse_dispimg_id(row.image_formula)
        if image_id:
            return _from_cache_or(image_id, lambda: extract_dispimg(row.image_formula, table_path, cache_dir))
        if not row.row_number:
            return None
        if "index" not in floating:
            floating["index"] = floating_image_index(table_path, sheet_name)
        media = floating["index"].get(row.row_number)
        if not media:
            return None
        return _from_cache_or(floating_cache_key(media), lambda: extract_floating(table_path, media, cache_dir))

    return resolve


def _totals_row(rows) -> Tuple[object, object]:
    """See the collaboration README for environment and data scope."""
    for row in rows:
        if row and str(row[0] or "").strip() == "总计":
            weight = row[4] if len(row) > 4 else None
            volume = row[6] if len(row) > 6 else None
            return (None if weight in (None, "") else weight), (None if volume in (None, "") else volume)
    return None, None


def _cell_pixels(col_width: float, row_height_pt: float) -> Tuple[int, int]:
    """Excel 惯例:列宽(字符)≈ ×7+5 px,行高(磅)= ×96/72 px。壹壹的浮动图按这个拉满单元格。"""
    return int(col_width * 7 + 5), int(row_height_pt * 96 / 72)


def generate_invoice(
    request: InvoiceRequest,
    *,
    source_root: Path,
    out_dir: Path,
    image_cache: Path,
    stamp: Optional[datetime] = None,
    on_progress: Optional[Callable[[str], None]] = None,
    materials: Optional[InvoiceMaterials] = None,
) -> InvoiceOutput:
    """See the collaboration README for environment and data scope."""
    report = on_progress or (lambda _step: None)
    vendor = get_vendor(request.vendor_key)
    source_root = Path(source_root)

    
    plan = parse_fba_plan(
        request.plan_bytes, request.plan_filename,
        minimum_ship_date=request.today, fallback_transport=request.transport_kind,
        fallback_ship_date=request.fallback_ship_date,
    )
    rows = _read_rows(request.plan_bytes, request.plan_filename)
    channel_raw = read_channel_from_rows(rows)
    if request.channel_raw is not None:
        channel_raw = request.channel_raw
    total_weight_raw, total_volume_raw = _totals_row(rows)

    
    skus = [item.sku for item in plan.items]
    report("检查在线产品资料" if materials is not None else f"读「{request.department}」海关编码表")
    customs = materials.customs if materials is not None else params.load_customs_rows(
        source_root, request.department, request.country, skus
    )
    vat_row = materials.vat_row if materials is not None else params.load_vat_row(source_root, plan.shop_name)
    destination_row = amazon_warehouse_row(request.destination_address, request.warehouse_code)
    warehouse_row = destination_row or (materials.warehouse_row if materials is not None else
                                        params.load_warehouse_row(source_root, request.warehouse_code))

    
    table_path = params.customs_table_path(source_root, request.department)
    resolve_image = materials.resolve_image if materials is not None else _image_resolver(
        table_path, Path(image_cache) / request.department, request.country
    )
    if materials is not None:
        issues = validate_materials(request.vendor_key, skus, materials)
        if issues:
            raise MaterialsIncomplete(issues, materials.evidence)
    if on_progress is not None:
        picked = {"n": 0}
        _resolve = resolve_image

        def resolve_image(row):  # noqa: F811 —— 只在要报进度时包一层,每张图报一句
            picked["n"] += 1
            report(f"{'填入在线产品图' if materials is not None else '从海关表取图'}(第 {picked['n']} 张)")
            return _resolve(row)

    context = InvoiceContext(
        plan=plan,
        channel_raw=channel_raw,
        shop_name=plan.shop_name,
        fba_code=request.fba_code,
        country=request.country,
        department=request.department,
        warehouse_code=request.warehouse_code or None,
        reference_id=request.reference_id or None,
        warehouse_row=warehouse_row,
        vat_row=vat_row,
        customs=customs,
        today=request.today,
        resolve_image=resolve_image,
        total_weight_raw=total_weight_raw,
        total_volume_raw=total_volume_raw,
        destination_address=request.destination_address if destination_row else None,
    )

    
    report(f"填写{vendor.display}发票")
    template = params.find_template(source_root, vendor.template_file)
    workbook = load_workbook(template)
    sheet = workbook.worksheets[0]   
    sink = ImageSink()
    try:
        stats = vendor.fill(context, sheet, sink)
    except TemplateError as error:
        raise InvoiceError(str(error)) from None

    
    for cell, image, col_width, row_height in sink.floating:
        column = re.match(r"[A-Z]+", cell).group(0)
        row_number = int(cell[len(column):])
        sheet.column_dimensions[column].width = col_width
        sheet.row_dimensions[row_number].height = row_height
        picture = XlImage(BytesIO(image.data))
        picture.width, picture.height = _cell_pixels(col_width, row_height)
        sheet.add_image(picture, cell)

    
    
    filename = re.sub(r"-{2,}", "-", _ILLEGAL_FILENAME_CHARS.sub("-", vendor.filename(context, stats)))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / filename
    workbook.save(out_path)
    workbook.close()

    
    if sink.dispimg:
        report(f"写入 {len(sink.dispimg)} 张单元格图片")
        inject_cell_images(
            str(out_path),
            [CellImage(cell, img.data, img.ext, img.width_px, img.height_px) for cell, img in sink.dispimg],
        )

    
    if stamp is not None:
        normalize_xlsx(str(out_path), stamp)

    return InvoiceOutput(path=out_path, filename=filename, stats=stats, plan=plan,
                         source=materials.evidence if materials is not None else {})
