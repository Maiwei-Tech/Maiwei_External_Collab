
"""物流洞察配置。

原本是独立项目 logistics-insight 的 config.py,搬进门户后收敛成这一份:
库连接不再自己读 .env —— 直接复用门户已有的 business_db(mwkj MySQL)连接池,
免得同一套凭证在两个地方各存一份、各自过期。
"""
import os

DATA_YEAR = int(os.environ.get("LGI_DATA_YEAR", "2026"))


MIN_SAMPLE_FOR_RANK = int(os.environ.get("LGI_MIN_SAMPLE", "5"))






































CARRIER_RENAMES = {
    "亨源": "亨源顺",
    "袋数": "袋你飞",
}


def canonical_carrier(name):
    """旧名换现用名。不在表里的原样返回(只 strip)。"""
    s = str(name or "").strip()
    return CARRIER_RENAMES.get(s, s)








_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "data")
_NET_QUOTE_DIR = os.path.join("\\\\192.0.2.1", "Finance", "Finance_Public",
                              "物流报价表汇总", "20260810")


def _first_existing(*paths: str) -> str:
    """返回第一个真实存在的路径;都不存在就返回第一个(让报错信息指向期望位置)。"""
    for p in paths:
        if p and os.path.exists(p):
            return p
    return paths[0]


QUOTE_DIR = os.environ.get("LGI_QUOTE_DIR") or _first_existing(
    os.path.join(_DATA_DIR, "quotes"), _NET_QUOTE_DIR)

CHANNEL_SHEET = os.environ.get("LGI_CHANNEL_SHEET") or _first_existing(
    os.path.join(_DATA_DIR, "2026年8月11日物流发货渠道.xlsx"),
    os.path.join("C:", os.sep, "Users", "Administrator", "Downloads",
                 "2026年8月11日物流发货渠道.xlsx"))





SCENE_WEIGHTS = {
    "balanced":   {"cost": 0.34, "speed": 0.33, "stability": 0.33},
    "high_value": {"cost": 0.20, "speed": 0.25, "stability": 0.55},
    "urgent":     {"cost": 0.20, "speed": 0.55, "stability": 0.25},
    "low_price":  {"cost": 0.55, "speed": 0.25, "stability": 0.20},
}
SCENE_LABELS = {
    "balanced": "综合",
    "high_value": "高货值(重稳定)",
    "urgent": "急补货(重时效)",
    "low_price": "低客单铺货(重成本)",
}
