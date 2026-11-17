"""One editable requirement representation, including compatibility with old imports."""
import json
import re
from decimal import Decimal
from supply_chain.first_leg import FIRST_LEG_DIVISORS, canonical_carrier, first_leg_divisor
from supply_chain.first_leg_rates import COMMISSION_FIELD, RATE_FIELD, override
from supply_chain.selection_date import normalize as normalize_selection_date

MAX_QUANTITY = 2**53 - 1
MAX_TEXT = 5000
MAX_TOTAL = 20000
NOTE_FIELDS = ("寻源要求", "采购需求", "采购要求", "采购注意事项", "purchase_requirements", "purchase_priority")
ALIASES = {
    "purchase_requirements": "采购需求", "dimension_limit": "尺寸范围",
    "weight_limit": "重量范围", "cost_range": "产品成本范围（含物流费）",
    "profit_requirement": "利润控制", "purchase_priority": "采购要求",
}
PRODUCT_ALIASES = {"目标国家": "country", "建议售价": "sale_price", "选品时间": "selection_date"}
QUANTITY = re.compile(r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.0+)?)\s*(?:个|件|套|pcs?|pieces?)?", re.I)


def quantity_value(value):
    match = QUANTITY.fullmatch(str(value).strip()) if value is not None else None
    number = Decimal(match[1].replace(",", "")) if match else None
    return int(number) if number is not None and 0 < number <= MAX_QUANTITY else None


def requirement_note(values):
    """Read old and current notes without losing distinct content or repeating lines."""
    lines = []
    seen = set()
    for key in NOTE_FIELDS:
        value = values.get(key)
        if value is None:
            continue
        for line in str(value).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            line = line.strip()
            if line and line not in seen:
                seen.add(line)
                lines.append(line)
    return "\n".join(lines)


def requirement_note_label(entry_mode):
    if entry_mode not in {"sourcing", "direct"}:
        raise ValueError("需求模式须为 sourcing 或 direct")
    return "采购注意事项" if entry_mode == "direct" else "寻源要求"


def normalize_requirements(values, *, entry_mode=None):
    
    
    result = {k: v for k, v in values.items()
              if k not in {*set(ALIASES).difference(NOTE_FIELDS), *PRODUCT_ALIASES, "first_quantity", "产品sku", "产品SKU", "产品图片", "主SKU图片", "子SKU图片", "产品名称"}}
    for alias, key in PRODUCT_ALIASES.items():
        if key not in result and alias in values:
            result[key] = values[alias]
    for alias, label in ALIASES.items():
        if alias not in NOTE_FIELDS and label not in result and alias in values:
            result[label] = values[alias]
    if "预计首批采购量" not in result and values.get("first_quantity") is not None:
        result["预计首批采购量"] = str(values["first_quantity"])
    result["first_quantity"] = quantity_value(result.get("预计首批采购量"))
    if entry_mode is not None:
        label = requirement_note_label(entry_mode)
        for key in NOTE_FIELDS:
            result.pop(key, None)
        result[label] = requirement_note(values)
    return result


def validate_requirements(product_name, values, *, entry_mode=None):
    if not product_name.strip():
        raise ValueError("请填写产品名称")
    if len(product_name) > 300:
        raise ValueError("产品名称不能超过300字")
    result = normalize_requirements(values)
    for field in (RATE_FIELD, COMMISSION_FIELD):
        if field in result:
            value = override(result, field)
            result[field] = float(value) if value is not None else None
    if "头程货代" in result:
        carrier = canonical_carrier(result["头程货代"])
        if carrier is None:
            raise ValueError("头程货代须为文字")
        if first_leg_divisor(carrier) is None:
            raise ValueError("头程货代暂不支持，请选择" + "、".join(FIRST_LEG_DIVISORS) + "；未选择可留空")
        result["头程货代"] = carrier
    if "selection_date" in result:
        result["selection_date"] = normalize_selection_date(result["selection_date"])
    for key in (*NOTE_FIELDS, *ALIASES.values(), "预计首批采购量", "country", "shipping_mode"):
        value = result.get(key)
        limit = (40 if key in {"country", "shipping_mode"}
                 else MAX_TOTAL if key in {"寻源要求", "采购注意事项"} else MAX_TEXT)
        label = {"country": "目标国家", "shipping_mode": "运输方式"}.get(key, key)
        if value is not None and (not isinstance(value, (str, int, float)) or isinstance(value, bool)):
            raise ValueError(f"{label}须为文字或数值")
        if len(str(value or "")) > limit:
            raise ValueError(f"{label}不能超过{limit}字")
    if len(requirement_note(result)) > MAX_TOTAL:
        raise ValueError(f"需求说明合并后不能超过{MAX_TOTAL}字")
    quantity = result.get("预计首批采购量")
    if quantity is not None and str(quantity).strip() and result["first_quantity"] is None:
        raise ValueError("预计首批采购量须为明确的正整数，可填写10个、10件或10套，不能填写区间")
    bounded = normalize_requirements(result, entry_mode=entry_mode or "sourcing")
    if len(json.dumps(bounded, ensure_ascii=False, allow_nan=False)) > MAX_TOTAL:
        raise ValueError("需求说明总长度不能超过20000字")
    return normalize_requirements(result, entry_mode=entry_mode) if entry_mode is not None else result
