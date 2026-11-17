"""发货计划表(Excel)解析 + 箱规校验 —— 纯函数,不碰数据库、不碰 Amazon。

移植自 `D:\\amz_hijacker` 的 `app/domain/fba_plan.py`(只读参考,该项目本身不改)。
口径**逐字保持一致**:同一份 Excel 在两边解析出的 `fingerprint` 必须相同 ——
指纹是 FBA 防重复的唯一凭据,一旦两边算不出同一个值,防重就形同虚设。

★ 为什么指纹**故意不含 ship_date**:过期的发货日期在解析时会被改写成今天,
  含进去的话同一批实物货每天都会得到新身份,防重复直接失效。

★ 箱规为什么设两档(warn / reject):Amazon 是在 setPackingInformation 那一步才拒收
  超规箱子的,而那时入仓计划已经建好了 —— 半成品会留在 Seller Central。所以在本地
  先拦一道。reject 阈值**故意放得比 Amazon 的标准限制宽**,让合法的超大单件货箱
  只被提示、不被拦死。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import xlrd
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


class FbaPlanValidationError(ValueError):
    """发货计划表有问题,不能据此安全地创建 FBA 入仓计划。"""


class FbaDuplicateMskuError(FbaPlanValidationError):
    """保留全部重复项及原表行号，供提交详情完整展示。"""

    def __init__(self, duplicates):
        self.duplicates = duplicates
        super().__init__(
            f"发货计划表有 {len(duplicates)} 个 MSKU 重复：" + "；".join(
                f"{item['msku']}（第{'、'.join(map(str, item['rows']))}行）"
                for item in duplicates
            ) + "。请检查这些商品行后重新上传。"
        )


def _has_plan_header(rows):
    return any(row and _text(row[0]).upper() == "SKU" and
               {"SKU", "MSKU", "计划发货数量"}.issubset(
                   re.sub(r"\s+", "", _text(value)).upper() for value in row)
               for row in rows)


def _single_plan_sheet(sheets):
    if len(sheets) > 1:
        raise FbaPlanValidationError(
            "这份文件包含多票发货计划，请将各方案逐票另存为独立 Excel 后上传；"
            "本次未读取首票，也未开始检查或创建入仓计划。"
        )
    return sheets[0] if sheets else 0


class FbaTransportUnknown(FbaPlanValidationError):
    """表格与文件名无法提供运输方式，可由已授权审批补充。"""


class FbaShipDateUnknown(FbaPlanValidationError):
    """原表日期无法识别，保留店铺供调用方先验证权限再读取审批兜底。"""

    def __init__(self, shop_name: str, message: str):
        self.shop_name = shop_name
        super().__init__(message)


class TransportKind(str, Enum):
    AIR = "AIR"
    TRUCK = "TRUCK"
    SEA = "SEA"


class FbaRunStatus(str, Enum):
    """一票实物货件在本服务里的生命周期。"""

    PLANNING = "PLANNING"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CONFIRMING = "CONFIRMING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    @property
    def is_running(self) -> bool:
        return self in {FbaRunStatus.PLANNING, FbaRunStatus.CONFIRMING}



_TRANSIT_DAYS = {
    TransportKind.AIR: 15,
    TransportKind.TRUCK: 36,
    TransportKind.SEA: 60,
}




BOX_WEIGHT_LIMIT_KG = 23.0
BOX_WEIGHT_REJECT_KG = 30.0
BOX_SIDE_WARN_CM = 63.5
BOX_SIDE_REJECT_CM = 150.0


@dataclass(frozen=True)
class FbaItem:
    sku: str
    name: str
    msku: str
    fnsku: str
    planned_quantity: int
    actual_quantity: int


@dataclass(frozen=True)
class BoxContent:
    msku: str
    quantity: int


@dataclass(frozen=True)
class FbaBox:
    number: int
    length_cm: float
    width_cm: float
    height_cm: float
    weight_kg: float
    contents: Tuple[BoxContent, ...]

    @property
    def dimensions_cm(self) -> Tuple[float, float, float]:
        return (self.length_cm, self.width_cm, self.height_cm)


@dataclass(frozen=True)
class FbaPlan:
    shop_name: str
    service_order: str
    ship_date: date
    logistics_channel: str
    transport_kind: TransportKind
    items: Tuple[FbaItem, ...]
    boxes: Tuple[FbaBox, ...]
    source_ship_date: Optional[date] = None
    warnings: Tuple[str, ...] = ()

    @property
    def total_actual_quantity(self) -> int:
        return sum(item.actual_quantity for item in self.items)

    @property
    def total_weight_kg(self) -> float:
        return sum(box.weight_kg for box in self.boxes)

    @property
    def box_count(self) -> int:
        return len(self.boxes)

    @property
    def fingerprint(self) -> str:
        """标识「这份计划描述的是哪一票实物货」。

        ★ 故意不含 ship_date(理由见模块 docstring)。
        ★ 字段顺序、排序规则、数字格式都必须与 amz_hijacker 一致,否则算出的
          指纹不同,防重复会失效。
        """
        payload = json.dumps(
            {
                "shop_name": self.shop_name,
                "service_order": self.service_order,
                "logistics_channel": self.logistics_channel,
                "transport_kind": self.transport_kind.value,
                "items": [
                    {
                        "msku": item.msku,
                        "fnsku": item.fnsku,
                        "actual_quantity": item.actual_quantity,
                    }
                    for item in sorted(self.items, key=lambda item: item.msku)
                ],
                "boxes": [
                    {
                        "number": box.number,
                        "dimensions_cm": [
                            _canonical_number(value) for value in box.dimensions_cm
                        ],
                        "weight_kg": _canonical_number(box.weight_kg),
                        "contents": [
                            {"msku": line.msku, "quantity": line.quantity}
                            for line in sorted(box.contents, key=lambda line: line.msku)
                        ],
                    }
                    for box in sorted(self.boxes, key=lambda box: box.number)
                ],
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_number(value: float) -> str:
    """把量值渲染成固定格式 —— 相等的值绝不能算出不同的哈希。"""
    return f"{round(float(value), 4):.4f}"


def check_box_limits(boxes: Tuple[FbaBox, ...]) -> Tuple[str, ...]:
    """拦下不可能被接收的箱子,并把「只是不寻常」的箱子描述出来。"""
    warnings: List[str] = []
    heavy: List[str] = []
    for box in boxes:
        longest_side = max(box.dimensions_cm)
        if box.weight_kg > BOX_WEIGHT_REJECT_KG:
            raise FbaPlanValidationError(
                f"{box.number}号箱重量 {box.weight_kg} kg 超过 "
                f"{BOX_WEIGHT_REJECT_KG} kg,Amazon 不会接收该货箱"
            )
        if longest_side > BOX_SIDE_REJECT_CM:
            raise FbaPlanValidationError(
                f"{box.number}号箱最长边 {longest_side} cm 超过 "
                f"{BOX_SIDE_REJECT_CM} cm,Amazon 不会接收该货箱"
            )
        if box.weight_kg > BOX_WEIGHT_LIMIT_KG:
            units = sum(content.quantity for content in box.contents)
            if units > 1:
                
                
                heavy.append(f"{box.number}号箱 {box.weight_kg:g} kg（{units} 件）")
            else:
                warnings.append(
                    f"{box.number}号箱重 {box.weight_kg:g} kg,超过 {BOX_WEIGHT_LIMIT_KG:g} kg。"
                    "只装一件超大商品的箱子才允许,请确认;箱子顶面和侧面都要贴「Heavy Package」标签。"
                )
        if longest_side > BOX_SIDE_WARN_CM:
            warnings.append(
                f"{box.number}号箱最长边 {longest_side} cm 超过 "
                f"{BOX_SIDE_WARN_CM} cm，只有单件超大商品才允许，请确认该箱确实装的是超大件"
            )
    if heavy:
        raise FbaPlanValidationError(
            f"{'、'.join(heavy)}超重:装多件商品的箱子 Amazon 限重 {BOX_WEIGHT_LIMIT_KG:g} kg,"
            "超了整票拒收。把超重的箱子拆开重新打包,改好发货计划表后重新上传;"
            "拆完超过 15 kg 的箱子,顶面和侧面都要贴「Heavy Package」标签。"
        )
    return tuple(warnings)


def expected_arrival_date(created_on: date, transport_kind: TransportKind) -> date:
    return created_on + timedelta(days=_TRANSIT_DAYS[transport_kind])


def parse_fba_plan(
    content: bytes,
    filename: str,
    *,
    minimum_ship_date: Optional[date] = None,
    fallback_transport: Optional[TransportKind] = None,
    fallback_ship_date: Optional[date] = None,
) -> FbaPlan:
    """解析发货计划表。任何格式问题都抛 FbaPlanValidationError(消息给运营看)。

    `fallback_transport` 用于已校验审批的运输方式兜底或发票重解析，见 `_logistics_channel`。
    `fallback_ship_date` 仅在原表日期无法识别时使用，由调用方校验审批后提供并随任务固定。
    """
    rows = _read_rows(content, filename)
    if len(rows) < 10:
        raise FbaPlanValidationError("发货计划表内容不完整")

    header_row = _find_row(rows, "SKU")
    box_parameter_row = _find_row(rows, "货箱参数")
    headers = rows[header_row]
    header_indexes = _header_indexes(headers)
    box_columns = _box_columns(headers, header_indexes["actual"])
    if not box_columns:
        raise FbaPlanValidationError("发货计划表没有箱号数量列")

    shop_name = _text(_cell(rows, 2, 0))
    
    
    if not re.fullmatch(r"[A-Za-z]{1,4}\d+-[A-Z]{2}", shop_name):
        raise FbaPlanValidationError(
            f"店铺名称格式无效:{shop_name!r}。应形如 DEMO-A3D7-UK 或 DEMO-47AE-UK,"
            "请检查发货计划表左上角的「店铺-国家」单元格。"
        )
    
    service_order = _text(_cell(rows, 2, 10))
    logistics_channel, transport_kind = _logistics_channel(
        read_channel_from_rows(rows), filename, fallback_transport
    )
    try:
        raw_ship_date = _optional_date_value(_cell(rows, 2, 6), "发货日期（G3）")
    except FbaPlanValidationError as error:
        if fallback_ship_date is None:
            raise FbaShipDateUnknown(shop_name, str(error)) from error
        raw_ship_date = _optional_date_value(fallback_ship_date, "审批中的发货日期")
        if raw_ship_date is None:
            raise FbaPlanValidationError("审批中的发货日期未填写，请补齐审批日期或修正表格 G3。") from None
    if raw_ship_date is None:
        if minimum_ship_date is None:
            raise FbaPlanValidationError("请填写发货日期（G3），例如 2026-10-23。")
        ship_date = minimum_ship_date
    elif minimum_ship_date is not None and raw_ship_date < minimum_ship_date:
        ship_date = minimum_ship_date
    else:
        ship_date = raw_ship_date

    
    item_rows, msku_rows = [], {}
    for row_number, row in enumerate(rows[header_row + 1 : box_parameter_row], start=header_row + 2):
        if _text(_cell_from_row(row, 0)).startswith("备注"):
            break
        msku = _text(_cell_from_row(row, header_indexes["msku"]))
        if msku:
            item_rows.append((row_number, row))
            msku_rows.setdefault(msku, []).append(row_number)
    duplicates = [{"msku": msku, "rows": numbers} for msku, numbers in msku_rows.items() if len(numbers) > 1]
    if duplicates:
        raise FbaDuplicateMskuError(duplicates)

    items: List[FbaItem] = []
    quantities_by_box: Dict[int, List[BoxContent]] = {
        number: [] for number in box_columns.values()
    }
    for row_number, row in item_rows:
        first = _text(_cell_from_row(row, 0))
        msku = _text(_cell_from_row(row, header_indexes["msku"]))
        fnsku = _text(_cell_from_row(row, header_indexes["fnsku"]))
        if not fnsku:
            raise FbaPlanValidationError(f"{msku} 缺少FNSKU")
        actual = _positive_int(
            _cell_from_row(row, header_indexes["actual"]), f"{msku} 实际发货数"
        )
        planned = _nonnegative_int(
            _cell_from_row(row, header_indexes["planned"]), f"{msku} 计划发货数"
        )
        packed = 0
        for column, box_number in box_columns.items():
            quantity = _nonnegative_int(
                _cell_from_row(row, column), f"{msku} {box_number}号箱数量"
            )
            if quantity:
                quantities_by_box[box_number].append(BoxContent(msku, quantity))
                packed += quantity
        
        
        if packed != actual:
            raise FbaPlanValidationError(
                f"第1张工作表，第{row_number}行：{msku} 实际发货数 {actual} 与装箱合计 {packed} 不一致；"
                f"实际数量 {get_column_letter(header_indexes['actual'] + 1)}{row_number}={actual}；"
                "逐箱数量：" + "、".join(
                    f"{get_column_letter(column + 1)}{row_number}={_cell_from_row(row, column)}"
                    for column in box_columns if _cell_from_row(row, column) not in (None, "", 0, "0")
                )
            )
        items.append(
            FbaItem(
                sku=first,
                name=_text(_cell_from_row(row, header_indexes["name"])),
                msku=msku,
                fnsku=fnsku,
                planned_quantity=planned,
                actual_quantity=actual,
            )
        )
    if not items:
        raise FbaPlanValidationError("发货计划表没有有效商品")

    box_parameters = _parse_box_parameters(rows, box_parameter_row)
    boxes: List[FbaBox] = []
    for box_number in sorted(box_columns.values()):
        contents = tuple(quantities_by_box[box_number])
        if not contents:
            if box_number not in box_parameters:
                continue
            raise FbaPlanValidationError(f"{box_number}号箱没有商品")
        try:
            length, width, height, weight = box_parameters[box_number]
        except KeyError:
            raise FbaPlanValidationError(f"{box_number}号箱缺少尺寸或重量") from None
        boxes.append(
            FbaBox(
                number=box_number,
                length_cm=length,
                width_cm=width,
                height_cm=height,
                weight_kg=weight,
                contents=contents,
            )
        )

    parsed_boxes = tuple(boxes)
    return FbaPlan(
        shop_name=shop_name,
        service_order=service_order,
        ship_date=ship_date,
        logistics_channel=logistics_channel,
        transport_kind=transport_kind,
        items=tuple(items),
        boxes=parsed_boxes,
        source_ship_date=raw_ship_date,
        warnings=check_box_limits(parsed_boxes),
    )




def _read_rows(
    content: bytes, filename: str, *, max_rows: Optional[int] = None,
    max_columns: Optional[int] = None,
) -> List[List[Any]]:
    """.xls 用 xlrd、.xlsx 用 openpyxl —— 两者门户 requirements 都已有。"""
    suffix = Path(filename).suffix.casefold()
    try:
        if suffix == ".xls":
            workbook = xlrd.open_workbook(file_contents=content)
            plan_sheets = [index for index, candidate in enumerate(workbook.sheets())
                           if _has_plan_header(candidate.row_values(n)
                               for n in range(min(candidate.nrows, 3000)))]
            sheet = workbook.sheet_by_index(_single_plan_sheet(plan_sheets))
            if ((max_rows is not None and sheet.nrows > max_rows)
                    or (max_columns is not None and sheet.ncols > max_columns)):
                raise FbaPlanValidationError("表格行列过多，请只保留本次发货计划后重传")
            rows: List[List[Any]] = []
            for row_index in range(sheet.nrows):
                row: List[Any] = []
                for column_index in range(sheet.ncols):
                    cell = sheet.cell(row_index, column_index)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(cell.value, workbook.datemode)
                    else:
                        value = cell.value
                    row.append(value)
                rows.append(row)
            return rows
        if suffix == ".xlsx":
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
            
            
            
            if getattr(workbook, "epoch", _EXCEL_EPOCH) != _EXCEL_EPOCH:
                raise FbaPlanValidationError(
                    "这份 Excel 用的是 1904 日期系统,发货日期会算错,请另存为普通格式后重传"
                )
            try:
                plan_sheets = [index for index, candidate in enumerate(workbook.worksheets)
                               if _has_plan_header(candidate.iter_rows(
                                   max_row=min(candidate.max_row or 0, 3000), max_col=256, values_only=True))]
                sheet = workbook.worksheets[_single_plan_sheet(plan_sheets)]
                if ((max_rows is not None and sheet.max_row > max_rows)
                        or (max_columns is not None and sheet.max_column > max_columns)):
                    raise FbaPlanValidationError("表格行列过多，请只保留本次发货计划后重传")
                return [list(row) for row in sheet.iter_rows(values_only=True)]
            finally:
                workbook.close()
    except FbaPlanValidationError:
        
        raise
    except Exception as error:  # noqa: BLE001
        raise FbaPlanValidationError("无法读取发货计划Excel文件") from error
    raise FbaPlanValidationError("只支持 .xls 或 .xlsx 发货计划")


def _find_row(rows: List[List[Any]], label: str) -> int:
    for index, row in enumerate(rows):
        if _text(_cell_from_row(row, 0)) == label:
            return index
    raise FbaPlanValidationError(f"发货计划表缺少「{label}」区域")


def _header_indexes(headers: List[Any]) -> Dict[str, int]:
    normalized = [_text(value).replace("\n", "") for value in headers]

    def exact(label: str) -> int:
        try:
            return normalized.index(label)
        except ValueError:
            raise FbaPlanValidationError(f"发货计划表缺少「{label}」列") from None

    
    actual = next(
        (index for index, value in enumerate(normalized) if "实际发货数量" in value),
        None,
    )
    if actual is None:
        raise FbaPlanValidationError("发货计划表缺少「实际发货数量」列")
    return {
        "name": exact("产品中文名"),
        "planned": exact("计划发货数量"),
        "msku": exact("MSKU"),
        "fnsku": exact("FNSKU"),
        "actual": actual,
    }


def _box_columns(headers: List[Any], actual_column: int) -> Dict[int, int]:
    """箱号列:表头是纯数字,或含「箱」字带数字。只看「实际发货数量」列之前的部分。"""
    result: Dict[int, int] = {}
    for column, value in enumerate(headers[:actual_column]):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if number.is_integer() and number >= 1:
                result[column] = int(number)
            continue
        text = _text(value).strip()
        
        
        
        if text.isdigit() and int(text) >= 1:
            result[column] = int(text)
            continue
        if "箱" not in text:
            continue
        numbers = re.findall(r"\d+", text)
        if numbers:
            result[column] = int(numbers[-1])
    return result


def _parse_box_parameters(
    rows: List[List[Any]], box_parameter_row: int
) -> Dict[int, Tuple[float, float, float, float]]:
    """「货箱参数」区:每行是 箱号 / 宽 / 长 / 高 / 重。注意列序是**宽在长前面**。"""
    result: Dict[int, Tuple[float, float, float, float]] = {}
    for row in rows[box_parameter_row + 1 :]:
        raw_number = _cell_from_row(row, 0)
        if _text(raw_number) == "总计":
            break
        if isinstance(raw_number, str) and re.fullmatch(
            r"\d+(?:\.0+)?", raw_number.strip()
        ):
            raw_number = int(float(raw_number))
        if isinstance(raw_number, float) and raw_number.is_integer():
            raw_number = int(raw_number)
        if not isinstance(raw_number, int) or raw_number < 1:
            continue
        parameter_values = tuple(_cell_from_row(row, column) for column in range(1, 5))
        if all(not _text(value) for value in parameter_values):
            continue
        width = _positive_float(parameter_values[0], f"{raw_number}号箱宽度")
        length = _positive_float(parameter_values[1], f"{raw_number}号箱长度")
        height = _positive_float(parameter_values[2], f"{raw_number}号箱高度")
        weight = _positive_float(parameter_values[3], f"{raw_number}号箱重量")
        result[raw_number] = (length, width, height, weight)
    return result


def _transport_kind(channel: str) -> TransportKind:
    if "海" in channel:
        return TransportKind.SEA
    if "空" in channel:
        return TransportKind.AIR
    if "卡" in channel:
        return TransportKind.TRUCK
    raise FbaTransportUnknown("物流渠道无法识别为空运、卡航或海运")


def read_channel_from_rows(rows: List[List[Any]]) -> str:
    """按表头读取渠道（合并单元格的值在左上角）；无表头旧版兼容 N3。"""
    for row_index, row in enumerate(rows[:4]):
        for column, value in enumerate(row):
            if re.sub(r"\s+", "", _text(value)).rstrip(":：") == "物流渠道":
                return _text(_cell(rows, row_index + 1, column))
    return _text(_cell(rows, 2, 13))


def _logistics_channel(
    sheet_channel: str, filename: str, fallback: Optional[TransportKind] = None
) -> Tuple[str, TransportKind]:
    """See the collaboration README for environment and data scope."""
    try:
        return sheet_channel, _transport_kind(sheet_channel)
    except FbaPlanValidationError:
        filename_channel = _filename_logistics_channel(filename)
        try:
            return filename_channel, _transport_kind(filename_channel)
        except FbaPlanValidationError:
            if fallback is None:
                raise
            return sheet_channel or filename_channel, fallback


def _filename_logistics_channel(filename: str) -> str:
    stem = Path(filename).stem.strip()
    without_shop = re.sub(
        r"^A\d+-[A-Z]{2}\s*(?:[（(][^）)]*[）)])?\s*[-_—–]*\s*",
        "",
        stem,
        flags=re.IGNORECASE,
    )
    before_plan = re.split(r"\s*[-_—–]*\s*发货计划", without_shop, maxsplit=1)[0]
    return before_plan.strip(" -_—–") or stem




def _cell(rows: List[List[Any]], row: int, column: int) -> Any:
    if row >= len(rows):
        return None
    return _cell_from_row(rows[row], column)


def _cell_from_row(row: List[Any], column: int) -> Any:
    if column >= len(row):
        return None
    return row[column]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _positive_int(value: Any, label: str) -> int:
    number = _nonnegative_int(value, label)
    if number < 1:
        raise FbaPlanValidationError(f"{label}必须大于0")
    return number


def _nonnegative_int(value: Any, label: str) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, bool):
        raise FbaPlanValidationError(f"{label}必须是整数")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise FbaPlanValidationError(f"{label}必须是整数") from None
    if not number.is_integer() or number < 0:
        raise FbaPlanValidationError(f"{label}必须是非负整数")
    return int(number)


def _positive_float(value: Any, label: str) -> float:
    if value in (None, ""):
        raise FbaPlanValidationError(f"{label}不能为空")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise FbaPlanValidationError(f"{label}必须是数字") from None
    if number <= 0:
        raise FbaPlanValidationError(f"{label}必须大于0")
    return number




_EXCEL_EPOCH = datetime(1899, 12, 30)
_SERIAL_MIN = 36526   
_SERIAL_MAX = 73050   


def _optional_date_value(value: Any, label: str) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    
    
    
    
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        serial = float(value)
        if not (_SERIAL_MIN <= serial <= _SERIAL_MAX):
            raise FbaPlanValidationError(
                f"{label}看起来不是日期(单元格里是 {value})。"
                "请确认这一格填的是日期,不是数量或单号。"
            )
        return (_EXCEL_EPOCH + timedelta(days=serial)).date()
    if isinstance(value, str):
        
        match = re.fullmatch(r"([0-9]{4})([-/.])([0-9]{1,2})\2([0-9]{1,2})", value.strip())
        if match:
            parts = (match[1], match[3], match[4])
        else:
            match = re.fullmatch(r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日", value.strip())
            parts = match.groups() if match else None
        if parts:
            try:
                return date(*(int(part) for part in parts))
            except ValueError:
                pass
    raise FbaPlanValidationError(
        f"{label}无法识别，当前内容为「{_text(value)[:80]}」。"
        "请填写完整年月日，例如 2026-10-23、2026.10.23 或 2026年10月23日。"
    )
