"""See the collaboration README for environment and data scope."""
import re

TEMPLATE_VERSION = "3.3"
SHEETS = ("英国", "欧洲", "澳洲", "加拿大")
SOURCING_REQUIREMENTS = ("性价比优先", "质量优先", "利润优先")  
PRODUCT_TYPES = ("普通", "组合")



MARKET_FEE_COLUMNS = {
    "英国": ("数字服务费", "VAT"),
    "欧洲": ("数字服务费", "VAT"),
    "澳洲": ("配送费税费", "VAT"),
    "加拿大": ("额外附加费", "GST"),
}


_BEFORE_FEES = (
    "产品SKU", "主SKU图片", "子SKU图片", "产品名称", "寻源要求", "所属品类", "目标国家",
    "日期", "开发人", "预计首批采购量", "尺寸范围", "重量范围",
    "产品成本范围（含物流费）", "利润控制",
    "Amazon参考链接1", "Amazon参考链接2", "Amazon参考链接3", "供应商起订量",
    "长(cm)", "宽(cm)", "高(cm)", "实重(kg)", "建议售价", "尾程", "佣金",
)

_AFTER_FEES = (
    "体积重(kg)", "计费重(kg)", "头程（¥）", "打包费（¥）",
    "产品成本（¥）", "采购物流费",
    "总成本（¥）", "利润（¥）", "毛利率%", "投资回报率%",
    "头程货代", "头程单价（元/kg）", "佣金比例%",
)

BUYER_COLUMNS = ("产品成本（¥）", "采购物流费")


def headers_for(sheet):
    """某个国家 sheet 的完整表头。未知 sheet 名按英国的来（导入器只按名字读，不会错位）。"""
    fees = MARKET_FEE_COLUMNS.get(sheet, MARKET_FEE_COLUMNS["英国"])
    return _BEFORE_FEES + fees + _AFTER_FEES



ALL_HEADERS = tuple(dict.fromkeys(
    label for sheet in SHEETS for label in headers_for(sheet)))
HEADERS = headers_for("英国")


REFERENCE_COLUMNS = {"体积重(kg)", "计费重(kg)", "总成本（¥）", "利润（¥）", "毛利率%", "投资回报率%",
                     "尾程", "佣金", "数字服务费", "配送费税费", "额外附加费", "VAT", "GST", "头程（¥）"}
IMAGE_COLUMNS = {"产品图片", "子SKU图片"}


def _key(value):
    return re.sub(r"\s+", "", str(value or "")).lower().replace("（", "(").replace("）", ")")




_ALIASES = {_key(label): label for label in ALL_HEADERS}

_ALIASES.update({_key(label): label for label in (
    "产品分析及竞争力说明", "供应商名称", "供应商链接1", "售价币种",
    "汇率（人民币/站点币）", "风险说明", "配送费税费", "额外附加费", "VAT", "GST",
    
    
    "产品类型", "组合明细",
    
    "采购需求", "采购要求", "采购注意事项",
)})
_ALIASES.update({_key(label): target for target, labels in {
    "selection_date": ("选品时间", "selection_date"),
    "产品sku": ("产品SKU",), "产品图片": ("主SKU图片", "产品图片"),
    "预计首批采购量": ("采购量",), "产品成本范围（含物流费）": ("产品成本范围（含物流费）",),
    "长(cm)": ("长",), "宽(cm)": ("宽",), "高(cm)": ("高",),
    "实重(kg)": ("实重",), "计费重(kg)": ("计费重",),
    
    "佣金": ("佣金(£)",), "VAT": ("VAT(£)",),
}.items() for label in labels})


def canonical_header(value):
    text = str(value or "").strip()
    return _ALIASES.get(_key(text), text)
