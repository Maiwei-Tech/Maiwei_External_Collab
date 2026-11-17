
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from openpyxl.utils import get_column_letter

from .profit import MARKETS
from .first_leg import CARRIER_ALIASES, DEFAULT_FIRST_LEG_DIVISOR, FIRST_LEG_DIVISORS


FEE_COLUMNS = ("尾程", "佣金", "数字服务费", "配送费税费", "额外附加费", "VAT", "GST")
COST_COLUMNS = ("头程（¥）", "产品成本（¥）", "打包费（¥）", "采购物流费")

OPERATOR_COLUMNS = ("尾程", "额外附加费", "汇率（人民币/站点币）")


def _plain(value):
    """See the collaboration README for environment and data scope."""
    text = format(value, "f")
    return (text.rstrip("0").rstrip(".") or "0") if "." in text else text


def _pct(value):
    """百分比写成小数（15 → 0.15）。"""
    return _plain(value / 100)


def formulas(country, headers, row):
    """生成某国某行的公式表：{列名: 公式或常量}。

    headers 是 {列名: 列号}；缺的列直接跳过，不假设模板一定有哪一列。
    """
    spec = MARKETS[country]

    def ref(label):
        return "%s%d" % (get_column_letter(headers[label]), row)

    def has(*labels):
        return all(label in headers for label in labels)

    out = {}
    if has("体积重(kg)", "长(cm)", "宽(cm)", "高(cm)"):
        dims = [ref("长(cm)"), ref("宽(cm)"), ref("高(cm)")]
        ready = "COUNT(%s)=3" % ",".join(dims)
        divisor = _plain(DEFAULT_FIRST_LEG_DIVISOR)
        if has("头程货代"):
            carrier = "TRIM(%s)" % ref("头程货代")
            rules = {**FIRST_LEG_DIVISORS, **{
                alias: FIRST_LEG_DIVISORS[name] for alias, name in CARRIER_ALIASES.items()}}
            known = ",".join('%s="%s"' % (carrier, name) for name in ("", *rules))
            ready = "AND(%s,OR(%s))" % (ready, known)
            for name, value in rules.items():
                if value != DEFAULT_FIRST_LEG_DIVISOR:
                    divisor = 'IF(%s="%s",%s,%s)' % (carrier, name, _plain(value), divisor)
        out["体积重(kg)"] = '=IF(%s,(%s)/%s,"")' % (ready, "*".join(dims), divisor)
    if has("计费重(kg)", "体积重(kg)", "实重(kg)"):
        pair = [ref("体积重(kg)"), ref("实重(kg)")]
        out["计费重(kg)"] = '=IF(COUNT(%s)=2,MAX(%s),"")' % (",".join(pair), ",".join(pair))
    if has("头程（¥）", "计费重(kg)", "头程单价（元/kg）"):
        weight, rate = ref("计费重(kg)"), ref("头程单价（元/kg）")
        out["头程（¥）"] = '=IF(COUNT(%s,%s)=2,%s*%s,"")' % (weight, rate, weight, rate)
    if has("佣金", "建议售价"):
        rate = _pct(spec["commission_pct"])
        if has("佣金比例%"):
            field = ref("佣金比例%")
            rate = 'IF(ISNUMBER(%s),%s/100,%s)' % (field, field, rate)
        out["佣金"] = '=IF(ISNUMBER(%s),%s*%s,"")' % (
            ref("建议售价"), ref("建议售价"), rate)

    
    
    
    used, unused = spec["tax_label"], "GST" if spec["tax_label"] == "VAT" else "VAT"
    if has(used, "建议售价"):
        out[used] = ('=IF(ISNUMBER(%s),%s*%s,"")' % (
            ref("建议售价"), ref("建议售价"), _pct(spec["tax_pct"]))) if spec["tax_pct"] else 0
    if has(unused):
        out[unused] = None

    
    
    
    
    
    
    rule = spec["surcharge"]
    for label in ("数字服务费", "配送费税费", "额外附加费"):
        if not has(label):
            continue
        if label != rule["label"]:
            out[label] = None
        elif rule["on"] == "fba" and has("尾程"):
            out[label] = '=IF(ISNUMBER(%s),%s%s*%s,"")' % (
                ref("尾程"), (_plain(rule["base"]) + "+") if rule["base"] else "",
                ref("尾程"), _pct(rule["pct"]))
        elif rule["on"] == "fba+commission" and has("尾程", "佣金"):
            pair = [ref("尾程"), ref("佣金")]
            out[label] = '=IF(COUNT(%s)=2,%s(%s)*%s,"")' % (
                ",".join(pair), (_plain(rule["base"]) + "+") if rule["base"] else "",
                "+".join(pair), _pct(rule["pct"]))

    cost_columns = COST_COLUMNS if country == "英国" else COST_COLUMNS[:-1]
    if has("总成本（¥）", *cost_columns):
        parts = [ref(label) for label in cost_columns]
        out["总成本（¥）"] = '=IF(COUNT(%s)=%d,SUM(%s),"")' % (
            ",".join(parts), len(parts), ",".join(parts))

    if has("利润（¥）", "建议售价", "总成本（¥）", "尾程"):
        fees = [ref(label) for label in FEE_COLUMNS if label in headers]
        rate = ('IF(ISNUMBER(%s),%s,%s)' % (ref("汇率（人民币/站点币）"), ref("汇率（人民币/站点币）"),
                                            _plain(spec["fx"]))
                if "汇率（人民币/站点币）" in headers else _plain(spec["fx"]))
        gate = [ref("建议售价"), ref("总成本（¥）"), ref("尾程")]
        out["利润（¥）"] = '=IF(COUNT(%s)=3,(%s-SUM(%s))*%s-%s,"")' % (
            ",".join(gate), ref("建议售价"), ",".join(fees), rate, ref("总成本（¥）"))
        if has("毛利率%"):
            
            out["毛利率%"] = '=IF(AND(ISNUMBER(%s),ISNUMBER(%s),%s>0),(%s/%s)/%s,"")' % (
                ref("利润（¥）"), ref("建议售价"), ref("建议售价"),
                ref("利润（¥）"), rate, ref("建议售价"))
        if has("投资回报率%"):
            out["投资回报率%"] = '=IF(AND(ISNUMBER(%s),ISNUMBER(%s),%s>0),%s/%s,"")' % (
                ref("利润（¥）"), ref("总成本（¥）"), ref("总成本（¥）"),
                ref("利润（¥）"), ref("总成本（¥）"))
    return out
