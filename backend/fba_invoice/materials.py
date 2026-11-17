"""发票资料快照与逐字段检查；不访问数据库或外部接口。"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import re
from typing import Callable, Mapping, Optional, Sequence

from .images import PreparedImage
from .vendors import get_vendor
from .vendors.base import CustomsRow


FIELD_NAMES = {
    "name_en": "英文品名", "name_cn": "中文品名", "material": "材质",
    "hs_code": "海关编码", "sale_url": "销售链接", "unit_price": "申报单价",
    "unit_weight": "单件重量", "unit": "单位", "purchase_price": "采购单价",
    "image": "产品图片", "sku": "SKU资料",
}


@dataclass(frozen=True)
class MaterialIssue:
    sku: str
    field: str
    reason: str
    cell: Optional[str] = None
    url: Optional[str] = None

    def to_json(self):
        return {"sku": self.sku, "field": self.field, "label": FIELD_NAMES[self.field],
                "reason": self.reason, "cell": self.cell, "url": self.url}


@dataclass(frozen=True)
class InvoiceMaterials:
    customs: Mapping[str, CustomsRow]
    resolve_image: Callable[[CustomsRow], Optional[PreparedImage]]
    vat_row: Optional[Sequence[object]] = None
    warehouse_row: Optional[Sequence[object]] = None
    evidence: dict = field(default_factory=dict)


class MaterialsIncomplete(RuntimeError):
    def __init__(self, issues: Sequence[MaterialIssue], evidence: dict):
        self.issues = list(issues)
        self.evidence = evidence
        super().__init__(f"有 {len({i.sku for i in issues})} 个 SKU 的产品资料需要补齐")


def required_fields(vendor_key: str) -> tuple[str, ...]:
    get_vendor(vendor_key)  
    common = ("name_en", "name_cn", "material", "hs_code", "unit_price")
    if vendor_key == "bawen":
        
        return common + ("image",)
    result = common if vendor_key == "dainifei" else common + ("sale_url",)
    if vendor_key == "yida":
        result += ("unit_weight",)
    if get_vendor(vendor_key).has_images:
        result += ("image",)
    return result


def validate_materials(vendor_key: str, skus: Sequence[str], materials: InvoiceMaterials) -> list[MaterialIssue]:
    """每个 SKU/字段只列一次；接口失败应由读取层抛出，不能当成缺资料。"""
    issues = []
    fields = required_fields(vendor_key)
    sources = materials.evidence.get("products", {})
    for sku in dict.fromkeys(skus):
        row = materials.customs.get(sku)
        source = sources.get(sku, {})
        cells = source.get("cells", {})

        def add(name, reason):
            cell = cells.get(name)
            url = source.get("url")
            if url and cell:
                url += "&range=" + cell
            issues.append(MaterialIssue(sku, name, reason, cell, url))

        if row is None:
            add("sku", "未找到该 SKU，请新增资料行")
            continue
        row_fields = fields
        
        if vendor_key == "dainifei" and row.sale_url is not None and str(row.sale_url).strip():
            row_fields += ("sale_url",)
        for name in row_fields:
            if name == "image":
                if materials.resolve_image(row) is None:
                    add(name, "缺少图片")
                continue
            value = getattr(row, name)
            if value is None or (isinstance(value, str) and not value.strip()):
                add(name, "未填写" if name in cells else "未填写或缺少对应资料列")
            elif name in {"unit_price", "unit_weight", "purchase_price"}:
                try:
                    number = Decimal(str(value))
                    valid = not isinstance(value, bool) and number.is_finite() and number > 0
                except InvalidOperation:
                    valid = False
                if not valid:
                    add(name, "需要填写大于零的有效数字")
            elif name == "hs_code":
                text = str(value)
                if isinstance(value, float) and value.is_integer():
                    text = str(int(value))
                if not re.fullmatch(r"[0-9]{6,12}", re.sub(r"\s+", "", text)):
                    add(name, "编码应为6至12位数字，可分组留空格，请核对隐藏字符")
            elif name == "sale_url" and not re.match(r"^https?://[^\s/]+(?:/|$)", str(value)):
                add(name, "需要填写完整的 HTTP/HTTPS 销售链接")
    return issues
