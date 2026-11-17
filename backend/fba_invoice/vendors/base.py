"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterator, List, Mapping, Optional, Sequence, Tuple

from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.worksheet import Worksheet

from fba_inbound.plan_parser import FbaBox, FbaPlan

from ..images import PreparedImage
from ..xlsx_dispimg import dispimg_formula, image_id_for


MISSING_DATA = "数据缺失"
MISSING_ADDRESS = "地址信息缺失！！！"


def missing_hs_text(sku: str) -> str:
    return f"sku: {sku}在海关编码表中不存在！请手动填写数据！"


def missing_image_text(sku: str) -> str:
    return f"sku：{sku}图片缺失！"


class TemplateError(RuntimeError):
    """模板或数据不符合这家服务商的前提,发票不产出。消息给运营看。"""


@dataclass(frozen=True)
class CustomsRow:
    """See the collaboration README for environment and data scope."""

    sku: str
    name_en: object
    name_cn: object
    material: object
    hs_code: object
    sale_url: object
    unit_price: object
    unit_weight: object
    image_formula: Optional[str]
    unit: object = None            
    purchase_price: object = None  
    
    
    row_number: Optional[int] = None


@dataclass(frozen=True)
class InvoiceContext:
    """`fill()` 能拿到的全部输入。引擎负责把各路数据先取好,模板文件只管往格子里写。"""

    plan: FbaPlan
    channel_raw: str                 
    shop_name: str                   
    fba_code: str                    
    country: str                     
    department: str
    warehouse_code: Optional[str]    
    reference_id: Optional[str]      
    warehouse_row: Optional[Sequence[object]]   
    vat_row: Optional[Sequence[object]]         
    customs: Mapping[str, CustomsRow]           
    today: date
    resolve_image: Callable[[CustomsRow], Optional[PreparedImage]]
    
    
    total_weight_raw: object = None
    total_volume_raw: object = None
    destination_address: Optional[Mapping[str, str]] = None  


@dataclass
class FillStats:
    rows: int = 0
    boxes: int = 0
    missing_hs: int = 0
    missing_images: int = 0
    
    notes: List[str] = field(default_factory=list)


class ImageSink:
    """`fill()` 登记要嵌的图;引擎按登记统一处理。"""

    def __init__(self) -> None:
        self.dispimg: List[Tuple[str, PreparedImage]] = []
        self.floating: List[Tuple[str, PreparedImage, float, float]] = []

    def cell_image(self, cell: str, image: PreparedImage) -> str:
        """WPS 单元格内嵌图(坤元 / 八稳)。返回要写进格子的公式文本。"""
        self.dispimg.append((cell, image))
        return dispimg_formula(image_id_for(image.data))

    def floating_image(self, cell: str, image: PreparedImage, col_width: float, row_height: float) -> None:
        """浮动图锚到格子(壹壹)。"""
        self.floating.append((cell, image, col_width, row_height))


@dataclass(frozen=True)
class VendorTemplate:
    key: str                          
    display: str                      
    template_file: str                
    fill: Callable[[InvoiceContext, Worksheet, ImageSink], FillStats]
    filename: Callable[[InvoiceContext, FillStats], str]
    has_images: bool = False




def write(ws: Worksheet, cell: str, value: object) -> None:
    target = ws[cell]
    if isinstance(target, MergedCell):
        raise TemplateError(f"{cell} 是合并区域的非锚点格,模板与配置对不上")
    target.value = value


def write_row(ws: Worksheet, row: int, start_col: str, values: Sequence[object]) -> None:
    """从 `start_col` 起横向铺开(影刀 write_range="area" 的写法)。"""
    from openpyxl.utils import column_index_from_string, get_column_letter

    start = column_index_from_string(start_col)
    for offset, value in enumerate(values):
        write(ws, f"{get_column_letter(start + offset)}{row}", value)


def num_text(value: object) -> str:
    """把量值渲染成人看的文本:整数不带小数尾(50.0 → "50"),其余原样。

    ★ 影刀经 COM 读出来的整数就是 `50`,`str()` 出来是 "50";openpyxl 读出来是 `50.0`,
      直接 f-string 会写成 "50.0*40.0*30.0"。易达的 B 列尺寸串对拍时暴露的就是这个。
    """
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def box_id(fba_code: str, number: int, width: int = 6) -> str:
    """影刀 test.format_integer:`fba_code + 'U' + 六位零填充箱号`,那个 U 是写死的。"""
    return f"{fba_code}U{str(number).zfill(width)}"



_COUNTRY_CURRENCY = {
    "英国": ("GBP", "英镑"),
    "德国": ("EUR", "欧元"),
    "澳洲": ("AUD", "澳元"),
    "法国": ("EUR", "欧元"),
    "加拿大": ("CAD", "加元"),
    "美国": ("USD", "美元"),
}


def currency_for(country: str, *, chinese: bool = False) -> str:
    """币种缺配置时在发票标出待补填,不把币种表当服务商的国家准入名单。"""
    currency = _COUNTRY_CURRENCY.get(country)
    if currency is None:
        return "币种待补填"
    return currency[1] if chinese else currency[0]


def box_lines(plan: FbaPlan) -> Iterator[Tuple[int, FbaBox, List[Tuple[str, str, int]]]]:
    """See the collaboration README for environment and data scope."""
    for serial, box in enumerate(sorted(plan.boxes, key=lambda b: b.number), start=1):
        qty_of = {line.msku: line.quantity for line in box.contents}
        lines = [
            (item.sku, item.msku, qty_of[item.msku])
            for item in plan.items
            if item.msku in qty_of
        ]
        yield serial, box, lines
