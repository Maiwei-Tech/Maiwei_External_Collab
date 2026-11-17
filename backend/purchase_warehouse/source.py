"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from config import config


LOGISTICS_SENTINELS = {"", "不需要物流", "无需物流", "无物流"}


NOT_DELETED = "(is_delete = 0 OR is_delete IS NULL)"


_SELECT_COLS = """
    id                AS source_row_id,
    order_sn,
    custom_order_sn,
    purchase_order_id,
    purchase_order_sn,
    item_id,
    product_id,
    product_name,
    sku,
    fnsku,
    msku,
    supplier_id,
    supplier_name,
    COALESCE(item_wid, wid)                         AS warehouse_id,
    COALESCE(item_ware_house_name, ware_house_name) AS warehouse_name,
    logistics_company,
    logistics_order_no,
    pol_id,
    quantity_plan     AS quantity_expected,
    quantity_receive,
    quantity_real,
    quantity_entry,
    expect_arrive_time
"""

_engine: Optional[Engine] = None


def _get_mwkj_config() -> Dict[str, Any]:
    cfg = dict(config.get("business_db") or config.get("database", {}))
    override = (config.get("listing") or {}).get("database") or {}
    for key in ("host", "port", "username", "password", "database"):
        value = override.get(key)
        if value not in (None, ""):
            cfg[key] = value
    return cfg


def get_source_engine() -> Engine:
    """mwkj 只读引擎 —— lazy 单例。首次调用才建连,源库不可达不影响门户启动。"""
    global _engine
    if _engine is None:
        cfg = _get_mwkj_config()
        url = (
            f"mysql+pymysql://{cfg['username']}:{cfg['password']}"
            f"@{cfg['host']}:{cfg['port']}/{cfg['database']}"
        )
        _engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args={"connect_timeout": 5},
        )
    return _engine


def is_scannable_logistics(no: Optional[str]) -> bool:
    """物流单号是否可作为扫码/分组键(排除空串与哨兵)。"""
    return bool(no) and no.strip() not in LOGISTICS_SENTINELS


def _run_query(where_sql: str, params: Dict[str, Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """执行只读投影查询:自动追加未删除过滤 + 稳定排序。返回 SKU 级 dict 列表。"""
    sql = (
        f"SELECT {_SELECT_COLS} FROM caigoudan "
        f"WHERE ({where_sql}) AND {NOT_DELETED} "
        f"ORDER BY order_sn, logistics_order_no, item_id"
    )
    if limit:
        sql += f" LIMIT {int(limit)}"
    with get_source_engine().connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return [dict(r) for r in rows]


def fetch_items_by_logistics(logistics_order_no: str) -> List[Dict[str, Any]]:
    """按物流单号查采购子项(SKU 级明细),供收货/质检扫码。

    返回每行一个采购子项 dict(粒度 = source_row_id = caigoudan.id)。哨兵/空物流号
    直接返回空列表(不可扫码)。「按采购单分组」在 services 层组织。
    """
    if not is_scannable_logistics(logistics_order_no):
        return []
    return _run_query("logistics_order_no = :no", {"no": logistics_order_no.strip()})


def fetch_purchasers_by_orders(order_sns) -> Dict[str, Optional[str]]:
    """{order_sn: 采购员姓名(opt_realname)} —— 采购员挂在采购单(caigoudan.opt_realname),
    productList/master 常为空,故按采购单号直接查源表。只读、失败静默 {}(不拖垮扫码)。"""
    sns = [s for s in {(str(x) or "").strip() for x in (order_sns or []) if x} if s]
    if not sns:
        return {}
    placeholders = ",".join([f":o{i}" for i in range(len(sns))])
    params = {f"o{i}": v for i, v in enumerate(sns)}
    sql = (f"SELECT order_sn, opt_realname FROM caigoudan "
           f"WHERE order_sn IN ({placeholders}) AND {NOT_DELETED} "
           f"AND opt_realname IS NOT NULL AND opt_realname <> ''")
    try:
        with get_source_engine().connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
    except Exception:
        return {}
    out: Dict[str, Optional[str]] = {}
    for r in rows:
        osn = r.get("order_sn")
        if osn and osn not in out:
            out[osn] = (r.get("opt_realname") or "").strip() or None
    return out


def fetch_items_search(
    logistics_order_no: Optional[str] = None,
    order_sn: Optional[str] = None,
    sku: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """按物流单 / 采购单 / SKU 组合查询(多条件 AND,至少一个有效条件)。

    物流单为哨兵/空 → 该条件视为无效跳过;三条件都无效 → 返回空列表。
    """
    conds: List[str] = []
    params: Dict[str, Any] = {}
    if is_scannable_logistics(logistics_order_no):
        conds.append("logistics_order_no = :lo")
        params["lo"] = logistics_order_no.strip()
    if order_sn and order_sn.strip():
        conds.append("order_sn = :os")
        params["os"] = order_sn.strip()
    if sku and sku.strip():
        conds.append("sku = :sku")
        params["sku"] = sku.strip()
    if not conds:
        return []
    return _run_query(" AND ".join(conds), params, limit=limit)
