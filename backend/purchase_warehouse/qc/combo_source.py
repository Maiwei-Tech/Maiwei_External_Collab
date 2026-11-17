"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import text

from purchase_warehouse import source




_TTL = 60
_CACHE: Dict[str, Any] = {}


def _cached(key: str, producer: Callable[[], Any]) -> Any:
    now = time.time()
    hit = _CACHE.get(key)
    if hit is not None and now - hit[0] < _TTL:
        return hit[1]
    val = producer()
    _CACHE[key] = (now, val)
    return val


def clear_cache() -> None:
    """给测试与手动排障用。"""
    _CACHE.clear()




def parse_recipe(raw: Optional[str]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    if not raw:
        return []
    return [s.strip() for s in str(raw).split(",") if s.strip()]


def parse_order_sns(raw: Any) -> List[str]:
    """See the collaboration README for environment and data scope."""
    if not raw:
        return []
    data = raw
    if isinstance(raw, (str, bytes)):
        try:
            data = json.loads(raw)
        except Exception:
            return []
    if not isinstance(data, list):
        return []
    out: List[str] = []
    for d in data:
        
        
        if isinstance(d, dict) and d.get("order_sn"):
            out.append(str(d["order_sn"]))
        elif isinstance(d, str) and d.strip():
            out.append(d.strip())
    return out




_SQL_PLAN = """
    SELECT plan_sn, sku, product_name, is_combo, is_related_process_plan, status,
           -- 🔴 **组合品的「采购应到(套)」就是这一列**(2026-08-20 生产库查证)。
           --   PP 的粒度**就是主 SKU** —— 一行一个 plan_sn,组合品那行的 sku 就是
           --   主 SKU(is_combo 挂同一行),所以 quantity_plan 是「要几**套**」,
           --   不是子件件数。实测 11215 行 **NULL 0 行**(填充率 100%);
           --   与 process_plan.group_quantity 对得上 2386/2800(85%),抽样 12 条全同。
           --
           --   ⚠️ **不能用「min(子件应到 // 配比)」折算代替** —— 子件常常跟着别的
           --   计划一起批量囤货,PP260819165 只要 **3 套**,三个子件的采购数却是
           --   50 / 3 / 50,折算出来会严重偏高。
           --
           --   ⚠️ 这张表是我们自己**增量同步**的,不像 process_plan 每晚 TRUNCATE
           --   重灌,所以**没有 T+1**。
           quantity_plan,
           -- 现场卡片要这两个人(用户 2026-08-15):
           --   creator_real_name  PP 发起人(运营)—— **新品质检找他沟通**,填充率 100%
           --   cg_opt_username    采购岗位同事   —— **缺加工计划催他补建**,填充率 93.8%(2026-08-27 实测 11606/12373)
           -- ⚠️ 不要用 purchaser_name:98% 为空,且实测值是「默认公司」不是人名。
           creator_real_name, cg_opt_username,
           -- 🔴 **「是不是新品」的权威判据**(用户 2026-08-24)。运营下计划时写
           --   「新品第一次采购-姓名」,含「新品」二字即新品。
           --
           --   ⚠️ 是 `plan_remark`(计划备注)**不是** `remark` —— 后者是采购选项
           --   (「采购选项:黑色 L」这种)。实测 11890 张:plan_remark 含新品 5602 张,
           --   remark 含新品只有 2 张、而且那 2 张的 plan_remark 也写了,
           --   所以**只取这一列零损失**。
           plan_remark
    FROM erp_purchase_plans WHERE plan_sn = :pp
"""





_SQL_PTP = """
    SELECT p.ptp_id, p.ptp_sn, p.sku AS combo_sku, p.status, p.sync_time,
           i.sku AS child_sku, i.product_name AS child_name,
           i.group_rate_count, i.quantity_purchase_real, i.purchase_order_sn
    FROM process_plan p
    JOIN process_plan_item i ON i.ptp_id = p.ptp_id
    WHERE p.purchase_plan_sn = :pp
"""

_SQL_RECIPE = "SELECT sku_list FROM productList WHERE sku = :sku"












CHILD_SOURCES = ("purchased", "stock", "unknown")


















_SQL_CHILD_ORDERS = """
    SELECT e.sku AS sku, e.order_sn AS order_sn
      FROM erp_purchase_order_items e
      JOIN erp_purchase_orders o ON o.order_sn = e.order_sn AND o.status <> -1
     WHERE e.plan_sn = :pp
     UNION
    SELECT e.sku, e.order_sn
      FROM erp_purchase_order_items e
      JOIN erp_purchase_orders o ON o.order_sn = e.order_sn AND o.status <> -1
     WHERE JSON_CONTAINS(e.relation_purchase_plan_json, JSON_QUOTE(:pp))
"""


def fetch_child_orders(plan_sn: str) -> Dict[str, List[str]]:
    """See the collaboration README for environment and data scope."""
    sn = (plan_sn or "").strip()
    if not sn:
        return {}

    def _go():
        with source.get_source_engine().connect() as conn:
            rows = conn.execute(text(_SQL_CHILD_ORDERS), {"pp": sn}).mappings().all()
        out: Dict[str, List[str]] = {}
        for r in rows:
            sku = (r["sku"] or "").strip()
            osn = (r["order_sn"] or "").strip()
            if sku and osn and osn not in out.setdefault(sku, []):
                out[sku].append(osn)
        for v in out.values():
            v.sort()            
        return out

    return _cached(f"childpo:{sn}", _go)


def apply_child_sources(children, plan_sn: str, *, fetch=None) -> List[Dict[str, Any]]:
    """给每个子件补 `order_sns`(反查)与 `source`(三态)。

    **只补不覆盖**:PTP 直挂的 `order_sns` 优先,空的才用反查结果填。
    直挂的是加工计划自己说的,权威性高于我们按 PP 猜的。
    """
    kids = [dict(c) for c in (children or [])]
    try:
        found = (fetch or fetch_child_orders)(plan_sn)
        ok = True
    except Exception:                                   # noqa: BLE001
        found, ok = {}, False                           
    for c in kids:
        direct = [s for s in (c.get("order_sns") or []) if s]
        if direct:
            c["order_sns"], c["source"], c["order_sns_from"] = direct, "purchased", "ptp"
        elif not ok:
            c["order_sns"], c["source"], c["order_sns_from"] = [], "unknown", ""
        else:
            got = found.get((c.get("sku") or "").strip()) or []
            c["order_sns"] = list(got)
            c["source"] = "purchased" if got else "stock"
            c["order_sns_from"] = "relation" if got else ""
    return kids


def fetch_plan(plan_sn: str) -> Optional[Dict[str, Any]]:
    """采购计划一行(含 `quantity_plan` = 组合品的采购应到**套**数)。

    **源库不可达向上抛,不吞** —— 见 resolve_combo 的说明。查不到那张 PP(号是空的、
    或者表里没有)返回 `None`,由调用方转成「算不出」,**不许自己编一个数**。
    """
    sn = (plan_sn or "").strip()
    if not sn:
        return None

    def _go():
        with source.get_source_engine().connect() as conn:
            row = conn.execute(text(_SQL_PLAN), {"pp": sn}).mappings().first()
        return dict(row) if row else None

    return _cached(f"plan:{sn}", _go)


def fetch_ptp(plan_sn: str) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sn = (plan_sn or "").strip()
    if not sn:
        return None

    def _go():
        with source.get_source_engine().connect() as conn:
            rows = conn.execute(text(_SQL_PTP), {"pp": sn}).mappings().all()
        if not rows:
            return None
        ptp_id = min(r["ptp_id"] for r in rows)
        mine = [r for r in rows if r["ptp_id"] == ptp_id]
        head = mine[0]
        return {
            "ptp_id": head["ptp_id"],
            "ptp_sn": head["ptp_sn"],
            "combo_sku": head["combo_sku"],
            "status": head["status"],
            "sync_time": head["sync_time"],
            "children": [
                {
                    "sku": r["child_sku"],
                    "product_name": r["child_name"],
                    
                    
                    "rate": r["group_rate_count"] or 1,
                    "order_sns": parse_order_sns(r["purchase_order_sn"]),
                    "quantity_purchase_real": r["quantity_purchase_real"] or 0,
                }
                for r in mine
            ],
        }

    return _cached(f"ptp:{sn}", _go)


_SQL_PTP_BY_ORDER = """
    SELECT p.ptp_id, p.ptp_sn, p.sku AS combo_sku, p.status, p.sync_time,
           i.sku AS child_sku, i.product_name AS child_name,
           i.group_rate_count, i.quantity_purchase_real, i.purchase_order_sn
    FROM process_plan_item x
    JOIN process_plan p       ON p.ptp_id = x.ptp_id
    JOIN process_plan_item i  ON i.ptp_id = p.ptp_id
    WHERE JSON_CONTAINS(x.purchase_order_sn, JSON_OBJECT('order_sn', :sn))
"""


def fetch_ptp_by_order_sn(order_sn: str) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sn = (order_sn or "").strip()
    if not sn:
        return None

    def _go():
        with source.get_source_engine().connect() as conn:
            rows = conn.execute(text(_SQL_PTP_BY_ORDER), {"sn": sn}).mappings().all()
        if not rows:
            return None
        ptp_id = min(r["ptp_id"] for r in rows)
        mine = [r for r in rows if r["ptp_id"] == ptp_id]
        head = mine[0]
        return {
            "ptp_id": head["ptp_id"], "ptp_sn": head["ptp_sn"],
            "combo_sku": head["combo_sku"], "status": head["status"],
            "sync_time": head["sync_time"],
            "children": [
                {"sku": r["child_sku"], "product_name": r["child_name"],
                 "rate": r["group_rate_count"] or 1,
                 "order_sns": parse_order_sns(r["purchase_order_sn"]),
                 "quantity_purchase_real": r["quantity_purchase_real"] or 0}
                for r in mine
            ],
        }

    return _cached(f"ptp_by_po:{sn}", _go)


def fetch_recipe(sku: str) -> List[str]:
    """See the collaboration README for environment and data scope."""
    s = (sku or "").strip()
    if not s:
        return []

    def _go():
        with source.get_source_engine().connect() as conn:
            row = conn.execute(text(_SQL_RECIPE), {"sku": s}).mappings().first()
        return parse_recipe(row["sku_list"]) if row else []

    return _cached(f"recipe:{s}", _go)



_SQL_DEVELOPER = ("SELECT product_developer FROM productList WHERE sku = :sku "
                  "ORDER BY id DESC LIMIT 1")


def fetch_product_developer(sku: str) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    s = (sku or "").strip()
    if not s:
        return None
    with source.get_source_engine().connect() as conn:
        row = conn.execute(text(_SQL_DEVELOPER), {"sku": s}).first()
    name = str((row[0] if row else None) or "").strip()
    return name or None


def _normalize_api_plan(row: Dict[str, Any]) -> Dict[str, Any]:
    """把 API 返回的一条加工计划整成跟 fetch_ptp 一样的形状。"""
    return {
        "ptp_id": row.get("ptp_id"),
        "ptp_sn": row.get("ptp_sn"),
        "combo_sku": row.get("sku"),
        "status": row.get("status"),
        
        "sync_time": None,
        "children": [
            {
                "sku": it.get("sku"),
                "product_name": it.get("product_name"),
                "rate": it.get("group_rate_count") or 1,
                "order_sns": parse_order_sns(it.get("purchase_order_sn")),
                "quantity_purchase_real": it.get("quantity_purchase_real") or 0,
            }
            for it in (row.get("items") or [])
        ],
    }


def fetch_ptp_from_api(
    combo_sku: str, plan_sn: str = "", order_sn: str = "", *, client=None
) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sku = (combo_sku or "").strip()
    if not sku:
        return None
    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx
    try:
        rows = lx.process_plan_list(sku=sku)
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 实时查加工计划失败(不影响质检): {exc}")
        return None
    if not rows:
        return None

    pp = (plan_sn or "").strip()
    if pp:
        for r in rows:
            if (r.get("purchase_plan_sn") or "").strip() == pp:
                return _normalize_api_plan(r)

    sn = (order_sn or "").strip()
    if sn:
        for r in rows:
            for it in (r.get("items") or []):
                if sn in parse_order_sns(it.get("purchase_order_sn")):
                    return _normalize_api_plan(r)
    return None




def resolve_combo(
    plan_sn: str,
    order_sn: str = "",
    *,
    fetch_plan: Callable[[str], Optional[Dict[str, Any]]] = fetch_plan,
    fetch_ptp: Callable[[str], Optional[Dict[str, Any]]] = fetch_ptp,
    fetch_recipe: Callable[[str], List[str]] = fetch_recipe,
    fetch_ptp_by_order_sn: Callable[[str], Optional[Dict[str, Any]]] = fetch_ptp_by_order_sn,
    fetch_ptp_from_api: Callable[..., Optional[Dict[str, Any]]] = fetch_ptp_from_api,
    fetch_child_orders=fetch_child_orders,
) -> Dict[str, Any]:
    """三态归一（设计 §4.3）。

    返回 `{kind, plan_source, plan_sn, target_sku, target_product_name,
           ptp_id, ptp_sn, sync_time, children}`。

    ⚠️ 返回的时间键是 `sync_time`,落库的列是 `WarehouseQcUnit.plan_sync_time` ——
       写单元时要显式映射,两边不同名。

    🔴 **源库不可达要向上抛,绝不能返回 kind=single。** 「查过了、是单品」与
       「没查成」返回同一个东西,故障就会被当成「这是散货」,质检员在不知情的
       情况下把组合品当单品做掉 —— 这是本模块最不该出的错。调用方负责 fail-soft
       (捕获后显示「组合信息暂不可用」,质检照常进行)。
    """
    plan = fetch_plan(plan_sn)          
    if not plan or not plan.get("is_combo"):
        return {
            "kind": "single",
            "plan_source": "none",
            "note": None,
            "plan_sn": (plan or {}).get("plan_sn") or (plan_sn or "").strip() or None,
            "target_sku": (plan or {}).get("sku"),
            "target_product_name": (plan or {}).get("product_name"),
            "plan_creator": (plan or {}).get("creator_real_name"),
            "plan_purchaser": (plan or {}).get("cg_opt_username"),
            "plan_remark": (plan or {}).get("plan_remark"),
            "ptp_id": None,
            "ptp_sn": None,
            "sync_time": None,
            "children": [],
        }

    ptp = fetch_ptp(plan_sn)
    if ptp is None and order_sn:
        
        
        ptp = fetch_ptp_by_order_sn(order_sn)
    if ptp is None:
        
        
        ptp = fetch_ptp_from_api(plan["sku"], plan_sn, order_sn)
    if ptp:
        return {
            "kind": "combo",
            "plan_source": "ptp",
            "note": None,
            "plan_sn": plan["plan_sn"],
            "target_sku": plan["sku"],
            "target_product_name": plan.get("product_name"),
            "plan_creator": plan.get("creator_real_name"),
            "plan_purchaser": plan.get("cg_opt_username"),
            "plan_remark": plan.get("plan_remark"),
            "ptp_id": ptp["ptp_id"],
            "ptp_sn": ptp["ptp_sn"],
            "sync_time": ptp.get("sync_time"),
            
            
            "children": apply_child_sources(
                ptp["children"], plan["plan_sn"], fetch=fetch_child_orders),
        }

    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    return {
        "kind": "combo",
        "plan_source": "missing_ptp",
        "note": "这批是组合品,但没有加工计划(PTP)。请联系采购补建后再上板 —— "
                "没有加工计划,组装不知道要装成什么。下面的子件清单来自产品档案,仅供催办参考。",
        "plan_sn": plan["plan_sn"],
        "target_sku": plan["sku"],
        "target_product_name": plan.get("product_name"),
        "plan_creator": plan.get("creator_real_name"),
        "plan_purchaser": plan.get("cg_opt_username"),
        "plan_remark": plan.get("plan_remark"),
        "ptp_id": None,
        "ptp_sn": None,
        "sync_time": None,
        "children": [
            {
                "sku": s,
                "product_name": None,
                "rate": 1,
                "order_sns": [],
                "quantity_purchase_real": 0,
                
                
                
                
                "source": "unknown",
                "order_sns_from": "",
            }
            for s in fetch_recipe(plan["sku"])
        ],
    }
