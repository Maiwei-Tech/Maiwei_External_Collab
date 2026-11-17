
"""表格契约 —— 模板生成器和解析器共用的**唯一**列定义。

分开写两份列名是这类功能最经典的腐烂方式:模板改了列名,解析器还认旧的,
运营填完上传报「缺少必填列」,谁都不知道是哪边错。所以这里定义一次,两边都 import。

列名匹配对运营宽容:大小写、全半角括号、首尾空格、常见别名都能认(ALIASES),
因为表格会在飞书/WPS/Excel 之间转几手,列名很容易被改动。
"""
from __future__ import annotations

from typing import Dict, List, Optional


CURRENCY_BY_SITE: Dict[str, str] = {
    "UK": "GBP", "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR",
    "NL": "EUR", "IE": "EUR", "BE": "EUR", "PL": "PLN", "SE": "SEK",
    "AU": "AUD", "CA": "CAD", "US": "USD",
}

MARKETPLACE_TO_SITE: Dict[str, str] = {
    "A1F83G8C2ARO7P": "UK", "A39IBJ37TRP1C6": "AU", "A1PA6795UKMFR9": "DE",
    "A13V1IB3VIYZZH": "FR", "APJ6JRA9NG5V4": "IT", "A1RKKUPIHCS9HS": "ES",
    "A2EUQ1WTGCTBG2": "CA", "ATVPDKIKX0DER": "US", "A1805IZSGTT6HS": "NL",
    "A1C3SOZRARQ6R3": "PL", "A2NODRKZP88ZB9": "SE", "A28R8C7NBKEWEA": "IE",
    "AMEN7PMS3EDWLA": "BE",
}













FBA_CODE_BY_SITE: Dict[str, str] = {
    
    "UK": "AMAZON_EU", "DE": "AMAZON_EU", "FR": "AMAZON_EU", "IT": "AMAZON_EU",
    "ES": "AMAZON_EU", "NL": "AMAZON_EU", "IE": "AMAZON_EU", "BE": "AMAZON_EU",
    "PL": "AMAZON_EU", "SE": "AMAZON_EU",
    
    "AU": "AMAZON_JP", "JP": "AMAZON_JP",
    
    "CA": "AMAZON_NA", "US": "AMAZON_NA", "MX": "AMAZON_NA",
}

VARIATION_THEMES = ("COLOR", "SIZE", "COLOR_SIZE")
FULFILLMENT_CHOICES = ("FBA", "FBM")


class Column:
    def __init__(self, key: str, label: str, required: bool, width: int,
                 group: str, help_text: str, aliases: Optional[List[str]] = None):
        self.key = key
        self.label = label            
        self.required = required
        self.width = width
        self.group = group            
        self.help_text = help_text
        self.aliases = aliases or []


COLUMNS: List[Column] = [
    Column("source_sku", "源SKU", True, 18, "req",
           "领星里的 SKU,例如 DEMO-SKU-6b41e60c。必填。",
           ["SKU", "本地SKU", "领星SKU", "源sku"]),
    Column("shop", "店铺", True, 14, "req",
           "从下拉里选。必填。",
           ["店铺名", "店铺名称", "shop"]),
    Column("price", "售价", True, 10, "req",
           "只填数字,不要货币符号。币种按店铺站点自动定。必填。",
           ["价格", "销售价", "售价(数字)"]),
    Column("msku", "MSKU", False, 22, "opt",
           "留空 = 系统按该店命名习惯自动生成并查重。有指定就填。",
           ["卖家SKU", "提交SKU", "seller_sku", "sellerSku"]),
    
    
    
    
    
    Column("fulfillment", "配送", False, 9, "opt",
           "FBA 或 FBM,留空默认 FBA。",
           ["发货方式", "配送方式", "履约"]),
    
    
    
    
    
    
    
    
    Column("package_length", "包装长(cm)", False, 12, "opt",
           "选填。留空 = 用领星的包装数据;填了以这里为准。单位固定 **cm**,只填数字。",
           ["长", "长度", "包装长", "length", "长(cm)", "包装长度"]),
    Column("package_width", "包装宽(cm)", False, 12, "opt",
           "选填。留空 = 用领星的包装数据;填了以这里为准。单位固定 **cm**,只填数字。",
           ["宽", "宽度", "包装宽", "width", "宽(cm)", "包装宽度"]),
    Column("package_height", "包装高(cm)", False, 12, "opt",
           "选填。留空 = 用领星的包装数据;填了以这里为准。单位固定 **cm**,只填数字。",
           ["高", "高度", "包装高", "height", "高(cm)", "包装高度"]),
    Column("gross_weight", "毛重(g)", False, 12, "opt",
           "选填。留空 = 用领星的毛重;填了以这里为准。单位固定 **g**,只填数字"
           "(1 kg 就填 1000)。",
           ["毛重", "重量", "包装重量", "weight", "毛重(g)", "克重"]),
    
    
    
    Column("copy_title", "标题", False, 40, "copy",
           "自己写的标题。留空 = 用系统生成的。"
           "★ 上限 75 字符;**填了「商品亮点」时上限是 74**(Amazon 规则)。超了会报错让你改。",
           ["title", "商品名称", "产品标题"]),
    Column("copy_highlights", "商品亮点", False, 34, "copy",
           "自己写的商品亮点(详情页显示在标题后面)。留空 = 用系统生成的。"
           "★ 上限 125 字符,且**同一个实词最多出现 2 次** —— 超了 Amazon 会拒掉整次提交。",
           ["highlights", "亮点", "item highlight"]),
    Column("copy_bullets", "五点", False, 46, "copy",
           "自己写的五点,一行一条(单元格内 Alt+Enter 换行),也可以用 | 分隔。"
           "最多 5 条,提交时每条 ≤255 字符(含小标题)。上传初校不代表提交通过,原文不会截断。留空 = 用系统生成的。",
           ["bullets", "五点描述", "卖点"]),
    Column("copy_description", "描述", False, 46, "copy",
           "自己写的长描述。分段用 <br>(纯换行 Amazon 不保留)。留空 = 用系统生成的。",
           ["description", "长描述", "产品描述"]),
    Column("copy_keywords", "搜索关键词", False, 34, "copy",
           "自己写的后台搜索词,小写空格分隔。★ 上限 250 **字节**(中文/重音字母占多个字节)。"
           "留空 = 用系统生成的。",
           ["search terms", "关键词", "后台关键词"]),
    Column("variation_group", "变体族", False, 14, "var",
           "【绑变体的关键】同一家人填**同一个标识**,内容随便起(A1 / 族1 / 用共同的 MSKU 后缀都行),"
           "系统只看「是不是同一个字符串」。**必须同店**;同族只有 1 行也能建"
           "(建成 1 父 1 子,以后同族新品直接挂上来),只是会提示你确认一下"
           "是不是族名打错了。"
           "父体不用填、系统自动建。普通品和组合品这一列留空 —— 留空就是各建各的,不绑。",
           ["变体组", "变体家族", "family"]),
    Column("variation_theme", "变体维度", False, 12, "var",
           "按什么区分同族的几个子体。下拉里是常见值(COLOR / SIZE / COLOR_SIZE / THEME / "
           "COLLECTION_NAME / STYLE_NAME),**也可以手填别的**(如 ITEM_SHAPE、PATTERN_NAME);"
           "多维度用 / 连,如 COLOR/SIZE。同族必须一致。"
           "合不合法最终按该类目的真实枚举判,不支持时报错会列出这个类目支持哪些。",
           ["变体主题", "theme"]),
    Column("variation_value", "维度值", False, 14, "var",
           "本行在该维度上的值,如 Black / M / Cherry。同族内**不可重复**(重复就不是变体了)。"
           "多维度时按维度顺序用 / 分开,如 COLOR/SIZE 对应填 Black/M。",
           ["变体值", "属性值", "value"]),
    Column("variation_note", "变体备注", False, 30, "var",
           "【可以用人话写】谁跟谁是一组变体,直接写 SKU 就行,例如"
           "「DEMO-SKU-44215ad1 和 DEMO-SKU-2995ba95、DEMO-SKU-e5b5ddb2 是一组变体」或「和 DEMO-SKU-12280bce 绑定」。"
           "系统会解析成变体族并在校验结果里列给你确认。"
           "★ 只认**这张表里真实存在**的源 SKU,写错或写了别批次的会被忽略并提示 —— "
           "宁可少绑也不能绑错(变体角色建成后改不了)。"
           "自己填了「变体族」的以你填的为准,备注不覆盖。",
           ["变体说明", "变体关系", "绑定说明"]),
    Column("note", "备注", False, 26, "opt",
           "给自己看的,系统不读。",
           ["remark", "说明"]),
]

BY_KEY: Dict[str, Column] = {c.key: c for c in COLUMNS}


def _norm(s: object) -> str:
    """列名归一:去空白、全角括号转半角、小写。表格转几手后列名很容易变形。"""
    t = str(s or "").strip().lower()
    for a, b in (("（", "("), ("）", ")"), ("　", ""), (" ", ""), ("\n", ""), ("\t", "")):
        t = t.replace(a, b)
    return t


_LOOKUP: Dict[str, str] = {}
for _c in COLUMNS:
    _LOOKUP[_norm(_c.label)] = _c.key
    _LOOKUP[_norm(_c.key)] = _c.key
    for _a in _c.aliases:
        _LOOKUP[_norm(_a)] = _c.key


def resolve_header(cell_value: object) -> Optional[str]:
    """把表头单元格的值映射成内部 key;认不出返回 None(该列忽略,不报错)。"""
    return _LOOKUP.get(_norm(cell_value))


def currency_for(site: str) -> str:
    return CURRENCY_BY_SITE.get((site or "").upper(), "")


def fba_code_for(site: str) -> str:
    return FBA_CODE_BY_SITE.get((site or "").upper(), "")


def site_of(marketplace_id: str) -> str:
    return MARKETPLACE_TO_SITE.get(marketplace_id or "", "")
