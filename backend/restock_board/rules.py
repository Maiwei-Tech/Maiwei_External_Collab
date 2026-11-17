"""紧急度分档 + 三维硬规则建议(库存 / 价格 / 广告)。

来源:`铺货AI提醒系统_技术总结.md` §3.4 + §10。
**不调用 LLM**,纯规则。
"""
from typing import Optional, Tuple


def compute_urgency(
    covered_7d: Optional[float],
    velocity: Optional[float],
    has_stock: bool = True,
) -> Tuple[int, str]:
    """返回 (urgency_level 1-5, label)。

    口径:
      5 危急  : covered_7d < 7
      4 紧急  : covered_7d < 15
      3 关注  : covered_7d < 30
      2 异动  : velocity > 1.5 或 < 0.5
      1 充足  : 其他
    无近期销量由调用方独立标为“暂无销量”，不生成补货/调价指令。
    """
    if covered_7d is not None and covered_7d != float("inf"):
        if covered_7d < 7:
            return 5, "危急<7天"
        if covered_7d < 15:
            return 4, "紧急<15天"
        if covered_7d < 30:
            return 3, "关注<30天"
    if velocity is not None and velocity > 0:
        if velocity > 1.5 or velocity < 0.5:
            return 2, "异动"
    return 1, "充足"



URGENCY_COLORS = {
    5: "danger",
    4: "warning",
    3: "yellow",
    2: "info",
    1: "muted",
}


def make_advice(
    urgency: int,
    ad_on: bool,
    velocity: Optional[float],
    fba_total: int,
    in_transit_qty: int,
) -> dict:
    """三维硬规则建议(库存 / 价格 / 广告)。"""
    
    if urgency == 5:
        stock = "立即空运补货"
    elif urgency == 4:
        stock = "海运补货,2 周内到仓"
    elif urgency == 3:
        stock = "提前筹备下一批"
    elif urgency == 2:
        if velocity and velocity > 1.5:
            stock = "销量异动加速,关注是否加单"
        else:
            stock = "销量衰退,放慢补货"
    else:
        stock = "维持,不动"

    
    if urgency == 5 and in_transit_qty == 0:
        price = "上调 +10~15%(无在途,延缓断货)"
    elif velocity is not None and velocity < 0.5:
        price = "下调 5~10%(衰退)"
    else:
        price = "持平"

    
    if urgency == 5 and ad_on:
        ad = "暂停广告(避免烧钱缺货)"
    elif urgency == 1 and not ad_on and fba_total > 0:
        ad = "重启广告"
    else:
        ad = "维持"

    return {"stock": stock, "price": price, "ad": ad}
