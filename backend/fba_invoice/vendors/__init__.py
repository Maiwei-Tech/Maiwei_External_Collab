"""九家服务商的发票模板,一家一个文件。

`REGISTRY` 的 key 是稳定的英文短名(存库、进 URL、做配置键),`display` 才是给人看的中文。
影刀按发货计划表**文件名**里的关键词猜服务商(`check_keywords`),门户改成页面上选;
`guess_vendor()` 只用来给下拉框填默认值,猜不到返回 None,**不拦**。
"""
from __future__ import annotations

from typing import Dict, Optional

from .base import VendorTemplate
from .bawen import BAWEN
from .dainifei import DAINIFEI
from .dingcheng import DINGCHENG
from .hengyuanshun import HENGYUANSHUN
from .kunyuan import KUNYUAN
from .meibang import MEIBANG
from .xunjie import XUNJIE
from .yida import YIDA
from .yiyi import YIYI



REGISTRY: Dict[str, VendorTemplate] = {
    v.key: v
    for v in (DINGCHENG, YIDA, KUNYUAN, BAWEN, XUNJIE, MEIBANG, DAINIFEI, YIYI, HENGYUANSHUN)
}


_KEYWORDS = (
    ("八稳", "bawen"),
    ("鼎宸", "dingcheng"),
    ("亨源顺", "hengyuanshun"),
    ("坤元", "kunyuan"),
    ("美邦", "meibang"),
    ("易达", "yida"),
    ("迅捷", "xunjie"),
    ("鼎辰", "dingcheng"),
    ("袋你飞", "dainifei"),
    ("壹壹", "yiyi"),
)


def guess_vendor(text: str) -> Optional[str]:
    """从发货计划表文件名猜服务商 key。只给默认值用,猜不到就 None。"""
    for keyword, key in _KEYWORDS:
        if keyword in str(text or ""):
            return key
    return None


def get_vendor(key: str) -> VendorTemplate:
    try:
        return REGISTRY[key]
    except KeyError:
        raise KeyError(f"未知的服务商:{key}") from None
