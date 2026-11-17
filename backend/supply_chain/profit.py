
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from supply_chain.first_leg import first_leg_divisor
from supply_chain.first_leg_rates import COMMISSION_FIELD, RATE_FIELD, override


DEFAULT_PACKING_FEE_CNY = Decimal("2")





MARKETS = {
    "英国": {"key": "UK", "currency": "GBP", "fx": Decimal("9"),
             "commission_pct": Decimal("15"), "tax_pct": Decimal("17"), "tax_label": "VAT",
             "surcharge": {"label": "数字服务费", "base": Decimal("0"),
                           "on": "fba+commission", "pct": Decimal("2")}},
    "欧洲": {"key": "EU", "currency": "EUR", "fx": Decimal("7.5"),
             "commission_pct": Decimal("15"), "tax_pct": Decimal("17"), "tax_label": "VAT",
             "surcharge": {"label": "数字服务费", "base": Decimal("0.02"),
                           "on": "fba", "pct": Decimal("2")}},
    "加拿大": {"key": "CA", "currency": "CAD", "fx": Decimal("4.8"),
               "commission_pct": Decimal("15"), "tax_pct": Decimal("0"), "tax_label": "GST",
               "surcharge": {"label": "额外附加费", "base": Decimal("0"),
                             "on": "fba", "pct": Decimal("3.5")}},
    "澳洲": {"key": "AU", "currency": "AUD", "fx": Decimal("4.5"),
             "commission_pct": Decimal("13"), "tax_pct": Decimal("0"), "tax_label": "VAT",
             "surcharge": {"label": "配送费税费", "base": Decimal("0"),
                           "on": "fba", "pct": Decimal("10")}},
}
MARKETS["澳大利亚"] = MARKETS["澳洲"]


def number(value):
    """把表格/表单里的值读成数字。读不出来返回 None —— 绝不返回 0。

    只认「可选货币符号 + 数字（可带 %）」。公式列存下来的 `=Z2*0.05`、带单位的
    `12.5 cm`、以及「一批」这种描述，都在这里落到 None。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            parsed = Decimal(str(value))
        except InvalidOperation:
            return None
        return parsed if parsed.is_finite() else None
    text = str(value).strip()
    match = re.fullmatch(r"[¥￥$£€]?\s*(-?\d+(?:\.\d+)?)\s*%?", text.replace(",", "")) if text else None
    if not match:
        return None
    parsed = Decimal(match[1])
    return parsed / 100 if text.rstrip().endswith("%") else parsed


def market_of(requirements):
    country = str((requirements or {}).get("country") or (requirements or {}).get("目标国家") or "").strip()
    
    if country.casefold() in {"法国", "fr", "france"}:
        return country, MARKETS["欧洲"]
    return country, MARKETS.get(country)


def _first(requirements, *labels):
    for label in labels:
        value = number((requirements or {}).get(label))
        if value is not None:
            return value
    return None


def current_estimate(requirements, candidate):
    """运行时取空运均价，数学试算本身不执行网络请求。"""
    from supply_chain.first_leg_rates import lookup
    requirements = requirements or {}
    evidence = None
    raw_rate = requirements.get(RATE_FIELD)
    blank_rate = raw_rate is None or isinstance(raw_rate, str) and not raw_rate.strip()
    if candidate and market_of(requirements)[1] and blank_rate:
        evidence = lookup(requirements.get("country") or requirements.get("目标国家"))
    return estimate(requirements, candidate, first_leg_default=evidence)


def estimate(requirements, candidate, *, first_leg_default=None):
    """算一版利润。缺什么就在 missing 里列出来，不猜、不补零。"""
    requirements = requirements or {}
    candidate = candidate or {}
    country, spec = market_of(requirements)
    if not spec:
        return {"country": country, "supported": False, "missing": [] if country else ["目标国家"],
                "currency": "CNY", "profit": None, "margin": None, "roi": None}

    missing = []

    def need(value, label):
        if value is None:
            missing.append(label)
        return value

    
    
    
    
    price = need(_first(requirements, "sale_price", "建议售价"), "建议售价")
    if price is not None and price <= 0:
        missing.append("建议售价")
        price = None
    
    fx = _first(requirements, "汇率（人民币/站点币）", "汇率") or spec["fx"]
    fba = need(_first(requirements, "尾程"), "尾程（从毛利计算器查）")
    pack = _first(requirements, "打包费（¥）", "打包费")
    if pack is None:
        pack = DEFAULT_PACKING_FEE_CNY

    purchase = need(number(candidate.get("product_price")), "商品单价（采购填）")
    freight = need(number(candidate.get("purchase_freight")), "每件采购物流费（采购填）")

    dims = [number(candidate.get(k)) for k in ("product_length_cm", "product_width_cm", "product_height_cm")]
    net_g = number(candidate.get("net_weight_g"))
    net_kg = net_g / 1000 if net_g is not None else None
    divisor = need(first_leg_divisor(requirements.get("头程货代")), "头程货代（暂不支持该体积重规则）")
    has_dims = all(d is not None for d in dims)
    volumetric = (dims[0] * dims[1] * dims[2] / divisor) if has_dims and divisor is not None else None
    chargeable = (max([v for v in (volumetric, net_kg) if v is not None], default=None)
                  if divisor is not None else None)
    if not has_dims and net_kg is None:
        missing.append("长宽高或净重（算计费重用）")

    invalid_unit = False
    try:
        unit_rate = override(requirements, RATE_FIELD)
    except ValueError:
        unit_rate = None
        invalid_unit = True
        missing.append(RATE_FIELD + "（数值无效）")
    if unit_rate is not None:
        first_leg_basis = {"unit_price": _out(unit_rate, 6), "source": "手填", "samples": 0}
    else:
        first_leg_basis = dict((None if invalid_unit else first_leg_default) or
                               {"unit_price": None, "source": "未获取", "samples": 0})
        unit_rate = number(first_leg_basis.get("unit_price"))
        if unit_rate is None or not 0 < unit_rate <= 10000000:
            unit_rate = None
            first_leg_basis["unit_price"] = None
            if RATE_FIELD + "（数值无效）" not in missing:
                missing.append("空运头程单价（请获取站点均价或手填）")

    
    
    
    
    commission_pct, commission_source = spec["commission_pct"], "站点默认"
    invalid_commission = False
    try:
        commission_override = override(requirements, COMMISSION_FIELD)
    except ValueError:
        commission_override = None
        invalid_commission = True
        missing.append(COMMISSION_FIELD + "（数值无效）")
    commission = _first(requirements, "佣金")
    if invalid_commission:
        commission, commission_pct, commission_source = None, None, "无效比例"
    elif commission_override is not None:
        commission_pct, commission_source = commission_override, "手填比例"
        commission = price * commission_pct / 100 if price is not None else None
    elif commission is not None:
        commission_source = "原表金额"
        commission_pct = commission * 100 / price if price else None
    if commission is None and price is not None and not invalid_commission:
        commission = price * spec["commission_pct"] / 100
    platform_tax = _first(requirements, "VAT", "GST", "税费")
    if platform_tax is None and price is not None:
        platform_tax = price * spec["tax_pct"] / 100

    
    rule = spec["surcharge"]
    surcharge = _first(requirements, rule["label"])
    if surcharge is None:
        basis = fba if rule["on"] == "fba" else (
            None if None in (fba, commission) else fba + commission)
        if basis is not None:
            surcharge = rule["base"] + basis * rule["pct"] / 100
    
    extras = {label: value for label, value in
              ((label, _first(requirements, label))
               for label in ("数字服务费", "额外附加费", "配送费税费"))
              if value is not None and label != rule["label"]}

    result = {
        "country": country, "market": spec["key"], "supported": True,
        "currency": "CNY", "sale_currency": spec["currency"],
        "sale_currency_price": _out(price), "rate": _out(fx),
        "volumetric_kg": _out(volumetric), "chargeable_kg": _out(chargeable),
        "first_leg_cny": None,
        "first_leg_basis": first_leg_basis,
        "commission_source": commission_source,
        "deductions": {"尾程": _out(fba), "佣金": _out(commission),
                       "税费": _out(platform_tax), rule["label"]: _out(surcharge),
                       **{k: _out(v) for k, v in extras.items()}},
        "rates": {"佣金%": _out(commission_pct, 6), "税费%": float(spec["tax_pct"]),
                  "头程单价（元/kg）": _out(unit_rate, 6),
                  "%s%%" % rule["label"]: float(rule["pct"]),
                  "体积重除数": _out(divisor)},
        "missing": missing,
        "total_cost": None, "profit": None, "margin": None, "roi": None,
    }
    if spec is MARKETS["欧洲"] and country != "欧洲":
        result["basis_note"] = "按欧洲模板口径"
    if chargeable is not None and unit_rate is not None:
        result["first_leg_cny"] = _out(chargeable * unit_rate)
    if missing:
        return result

    first_leg = chargeable * unit_rate
    net_local = price - fba - commission - platform_tax - surcharge - sum(extras.values())
    total_cost = purchase + freight + pack + first_leg
    profit = net_local * fx - total_cost
    result["total_cost"] = _out(total_cost)
    result["profit"] = _out(profit)
    
    result["margin"] = _out((profit / fx) / price, 6)
    result["roi"] = _out(profit / total_cost, 6) if total_cost else None
    return result


def _out(value, places=4):
    if value is None:
        return None
    return float(round(Decimal(value), places))
