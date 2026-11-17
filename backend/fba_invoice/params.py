"""三张参数表 + 模板文件的读取 —— 直接读 R 盘(174 上是 `/mnt/nas-r`)。缓存层后加,接口不变。

★ 海关编码汇总表按「部门」选文件、按「发货国家」选 sheet、B 列**精确**匹配 SKU(影刀 lookat=1);
  A 列要读**公式原文**(`=DISPIMG(...)`),所以 load_workbook 不能 data_only。
★ 最大一张 568MB:read_only 流式扫,不整表 load;只找要的 SKU,找齐就停。
★ VAT.xlsx / 仓库地址汇总.xlsx 影刀用的是 lookat=2 **包含匹配**(A 列含店铺名 / 仓库代码就算命中,
  取第一个)。照抄,不收紧 —— 收紧了和机器人出的发票会不一样。
★ 部门白名单与归一化照影刀 process13:数字化部→数字化、演示业务组01开发组→演示业务组01;
  UK→英国、澳大利亚→澳洲、含 AU→澳洲。不在名单里的部门没有对应的海关表,直接报错说清楚。
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Optional

from openpyxl import load_workbook

from .vendors.base import CustomsRow

DEPARTMENTS = ("演示人员005", "演示人员046", "演示人员015", "演示业务组02", "演示业务组01", "演示业务组03", "演示业务组04", "演示业务组05", "学习小组", "数字化")
_DEPARTMENT_ALIASES = {"数字化部": "数字化", "演示业务组01开发组": "演示业务组01"}
_COUNTRY_ALIASES = {"UK": "英国", "澳大利亚": "澳洲"}

CUSTOMS_DIR = "海关编码表"
VAT_FILE = "VAT.xlsx"
WAREHOUSE_FILE = "仓库地址汇总.xlsx"
TEMPLATE_NEW_DIR = "new"


class ParamsError(RuntimeError):
    """参数表读不到 / 缺 sheet / 部门不在名单。消息给运营看。"""


def normalize_department(name: object) -> Optional[str]:
    text = str(name or "").strip()
    text = _DEPARTMENT_ALIASES.get(text, text)
    return text if text in DEPARTMENTS else None


def normalize_country(name: object) -> str:
    text = str(name or "").strip()
    if text in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[text]
    if "au" in text.lower():
        return "澳洲"
    return text




_SHOP_COUNTRY = (("UK", "英国"), ("DE", "德国"), ("AU", "澳洲"), ("FR", "法国"), ("CA", "加拿大"))


def country_from_shop(shop_name: object) -> Optional[str]:
    """从店铺名后缀推目的国。

    ★ 只在**没有审批编号**时用得上 —— 平时国家取自 `shipping_process.delivery_country`。
      推不出来返回 None,由页面让运营自己选,不瞎猜。
    """
    text = str(shop_name or "").strip().upper()
    for code, country in _SHOP_COUNTRY:
        if text.endswith(code):
            return country
    return None


def department_of_approval(approval: object) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    return normalize_department(getattr(approval, "department", None)) or normalize_department(
        getattr(approval, "initiator_department", None)
    )


def customs_table_path(root: Path, department: str) -> Path:
    return Path(root) / CUSTOMS_DIR / f"{department}海关编码汇总表.xlsx"


def find_template(root: Path, template_file: str) -> Path:
    """先 `new/` 再根目录 —— 转成 .xlsx 的三家放在 new/(放回原目录会影响影刀)。"""
    for candidate in (Path(root) / TEMPLATE_NEW_DIR / template_file, Path(root) / template_file):
        if candidate.is_file():
            return candidate
    raise ParamsError(f"找不到模板文件 {template_file}(在 {root} 的 new/ 与根目录都没有)")


def load_customs_rows(root: Path, department: str, country: str, skus: Iterable[str]) -> Dict[str, CustomsRow]:
    """按 SKU 精确匹配 B 列,返回 {sku: 行}。查不到的 SKU 不在返回里。第一次命中即用(影刀 Find 语义)。"""
    wanted = {str(s).strip() for s in skus if str(s or "").strip()}
    if not wanted:
        return {}
    path = customs_table_path(root, department)
    if not path.is_file():
        raise ParamsError(f"部门「{department}」的海关编码汇总表不存在:{path.name}")

    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        if country not in workbook.sheetnames:
            raise ParamsError(
                f"「{department}」的海关编码汇总表里没有「{country}」这个 sheet"
                f"(只有:{'、'.join(workbook.sheetnames)})"
            )
        sheet = workbook[country]
        found: Dict[str, CustomsRow] = {}
        
        
        for row_number, row in enumerate(
            sheet.iter_rows(min_row=1, min_col=1, max_col=12, values_only=True), start=1
        ):
            key = str(row[1]).strip() if row[1] is not None else ""
            if not key or key not in wanted or key in found:
                continue
            formula = row[0]
            found[key] = CustomsRow(
                sku=key,
                name_en=row[3],
                name_cn=row[4],
                material=row[5],
                hs_code=row[6],
                sale_url=row[7],
                unit_price=row[8],
                unit_weight=row[9],
                
                image_formula=formula if isinstance(formula, str) and "DISPIMG(" in formula else None,
                unit=row[10],
                purchase_price=row[11],
                row_number=row_number,
            )
            if len(found) == len(wanted):
                break
        return found
    finally:
        workbook.close()


def _first_row_containing(path: Path, needle: str) -> Optional[List[object]]:
    """活动 sheet 的 A 列里第一个「包含」needle 的整行(影刀 lookat=2 语义)。"""
    if not needle or not path.is_file():
        return None
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        for row in sheet.iter_rows(values_only=True):
            first = row[0] if row else None
            if first is not None and needle in str(first):
                return list(row)
        return None
    finally:
        workbook.close()


def load_vat_row(root: Path, shop_name: str) -> Optional[List[object]]:
    return _first_row_containing(Path(root) / CUSTOMS_DIR / VAT_FILE, str(shop_name or "").strip())


def load_warehouse_row(root: Path, warehouse_code: Optional[str]) -> Optional[List[object]]:
    return _first_row_containing(Path(root) / CUSTOMS_DIR / WAREHOUSE_FILE, str(warehouse_code or "").strip())
