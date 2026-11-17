"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine


class FbaShopAuthError(RuntimeError):
    """拿不到这家店铺可用的 SP-API 授权。消息直接给运营看。"""


def fetch_shop_auth(engine: Engine, shop_name: str) -> Dict[str, Any]:
    """取 `sp_shop_auth` 里该店铺在用的授权行。

    Returns:
        {id, name, seller_id, marketplace_id, region, refresh_token}

    Raises:
        FbaShopAuthError: 店铺不存在、已停用,或没有 refresh_token。
    """
    name = (shop_name or "").strip()
    if not name:
        raise FbaShopAuthError("发货计划表没有店铺名称")

    sql = """
        SELECT id, name, seller_id, marketplace_id, region, refresh_token, is_active
        FROM sp_shop_auth
        WHERE name = :name
        ORDER BY is_active DESC, id DESC
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), {"name": name}).mappings().all()

    if not rows:
        raise FbaShopAuthError(
            f"门户里没有店铺 {name} 的 Amazon 授权。"
            "请确认发货计划表左上角的店铺名写对了，"
            "或先在店铺授权管理里为这家店完成 SP-API 授权。"
        )

    row = rows[0]
    if not row["is_active"]:
        raise FbaShopAuthError(
            f"店铺 {name} 的 Amazon 授权已停用，请重新授权后再试。"
        )
    if not (row["refresh_token"] or "").strip():
        raise FbaShopAuthError(
            f"店铺 {name} 没有可用的 Amazon 授权令牌，请重新授权后再试。"
        )
    if not (row["marketplace_id"] or "").strip():
        raise FbaShopAuthError(f"店铺 {name} 的授权缺少站点(marketplace)信息。")

    return {
        "id": row["id"],
        "name": row["name"],
        "seller_id": row["seller_id"],
        "marketplace_id": row["marketplace_id"],
        "region": row["region"],
        "refresh_token": row["refresh_token"],
    }


def build_client(engine: Engine, shop_name: str, *, sleep=None):
    """按店铺名拼好一个可直接调用的 Inbound 客户端。"""
    from .inbound_client import FbaInboundClient

    auth = fetch_shop_auth(engine, shop_name)
    kwargs = {
        "refresh_token": auth["refresh_token"],
        "marketplace_id": auth["marketplace_id"],
        
        
        "region": auth["region"],
    }
    if sleep is not None:
        kwargs["sleep"] = sleep
    return FbaInboundClient(**kwargs), auth


def resolve_marketplace(engine: Engine, shop_name: str) -> Optional[str]:
    """只要站点 id 时的轻量入口(预览页用)。"""
    return fetch_shop_auth(engine, shop_name)["marketplace_id"]
