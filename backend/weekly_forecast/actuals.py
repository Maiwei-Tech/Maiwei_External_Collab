"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text

from weekly_forecast.schema import (
    KIND_PERSON,
    KIND_SHOP,
    KIND_TEAM,
    KIND_WAREHOUSE,
)


_EXCLUDE = "c.is_delete = 0 AND c.status_text <> '已作废'"


def _people_of(engine: Any, *, team: Optional[str] = None,
               shop_prefix: Optional[str] = None) -> List[str]:
    """团队/店铺 → 归属到它的运营姓名(去重)。

    取 `amz_shop_list` 的 Merchandising(运营)+ person_in_charge(负责人),只看在营店铺。
    ★ 这是 sid 不可用之后的唯一可行路线,见模块 docstring。
    """
    if team:
        sql = ("SELECT DISTINCT Merchandising m, person_in_charge p FROM amz_shop_list "
               "WHERE Marketing_Team = :k AND Store_status = '正常'")
        key = team
    else:
        sql = ("SELECT DISTINCT Merchandising m, person_in_charge p FROM amz_shop_list "
               "WHERE Shop_Name LIKE :k AND Store_status = '正常'")
        key = f"{shop_prefix}-%"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), {"k": key}).mappings().all()
    return sorted({
        str(v).strip() for r in rows for v in (r["m"], r["p"])
        if v and str(v).strip()
    })


def _scope(engine: Any, kind: str, target: str) -> tuple[str, Dict[str, Any]]:
    """归属口径 → (WHERE 条件, 参数)。四种都已用飞书历史数据对账。

    ★ team/shop 不走 `JOIN ... ON sid`(sid 全是 '0',只命中 64 行),
    改成先查出这个团队/店铺的运营名单,再按 principal_name IN (...) 求和。
    """
    if kind == KIND_WAREHOUSE:
        return "AND c.ware_house_name = :tg", {"tg": target}
    if kind == KIND_PERSON:
        return "AND c.principal_name = :tg", {"tg": target}
    if kind in (KIND_TEAM, KIND_SHOP):
        people = _people_of(
            engine,
            team=target if kind == KIND_TEAM else None,
            shop_prefix=target if kind == KIND_SHOP else None,
        )
        if not people:
            raise LookupError(f"{kind}={target!r} 查不到任何在营店铺的运营,无法归因")
        return "AND c.principal_name IN :ps", {"ps": tuple(people)}
    raise ValueError(f"未知归属口径: {kind}")


def compute_actual(engine: Any, kind: str, target: str,
                   start: date, end: date,
                   warehouse: Optional[str] = None) -> Dict[str, Optional[float]]:
    """某单元在 [start, end] 内的实际采购金额与数量。

    返回 {"amount": float, "purchase_qty": int} —— 无数据时是 0 而不是 None
    (0 是「这周确实没下单」,与「算不出来」要分开;算不出来的情况由调用方按异常处理)。
    """
    cond, params = _scope(engine, kind, target)
    params |= {"s": start, "e": end}
    
    
    
    
    if warehouse:
        cond += " AND c.ware_house_name = :wh"
        params["wh"] = warehouse

    
    
    
    
    sql = text(
        f"SELECT COUNT(*) orders, "
        f"       COALESCE(SUM(t.goods), 0) goods, "
        f"       COALESCE(SUM(t.fee), 0)   fee, "
        f"       COALESCE(SUM(t.qty), 0)   qty "
        f"FROM ("
        f"  SELECT c.order_sn,"
        f"         SUM(c.amount)         AS goods,"          
        f"         SUM(c.quantity_real)  AS qty,"            
        f"         MAX(COALESCE(c.shipping_price, 0)"        
        f"           + COALESCE(c.other_fee, 0)) AS fee"     
        f"  FROM caigoudan c "
        f"  WHERE {_EXCLUDE} AND DATE(c.create_time) BETWEEN :s AND :e {cond} "
        f"  GROUP BY c.order_sn"
        f") t"
    )
    if "ps" in params:  
        sql = sql.bindparams(bindparam("ps", expanding=True))
    with engine.connect() as conn:
        r = conn.execute(sql, params).mappings().first() or {}
    return {
        "amount": round(float(r.get("goods") or 0) + float(r.get("fee") or 0), 2),
        "purchase_qty": int(r.get("qty") or 0),
        "orders": int(r.get("orders") or 0),
    }


def week_total(engine: Any, start: date, end: date) -> Dict[str, Any]:
    """该周**全部**采购单的真实合计(不做任何归因)—— 对账的分母。

    有了它才能回答「各单元加起来 = 全公司吗」:
      多了 → 有单元重复归因;少了 → 有采购单没被任何单元覆盖。
    两种偏差都会在回算结果里显式报出来,而不是悄悄给出一个错的数。
    """
    sql = text(
        f"SELECT COUNT(*) orders, COALESCE(SUM(t.goods), 0) goods, "
        f"       COALESCE(SUM(t.fee), 0) fee, COALESCE(SUM(t.qty), 0) qty "
        f"FROM (SELECT c.order_sn, SUM(c.amount) goods, SUM(c.quantity_real) qty, "
        f"             MAX(COALESCE(c.shipping_price,0)+COALESCE(c.other_fee,0)) fee "
        f"      FROM caigoudan c WHERE {_EXCLUDE} "
        f"      AND DATE(c.create_time) BETWEEN :s AND :e GROUP BY c.order_sn) t"
    )
    with engine.connect() as conn:
        r = conn.execute(sql, {"s": start, "e": end}).mappings().first() or {}
    return {
        "orders": int(r.get("orders") or 0),
        "amount": round(float(r.get("goods") or 0) + float(r.get("fee") or 0), 2),
        "purchase_qty": int(r.get("qty") or 0),
    }


def build_coverage(engine: Any, units: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    out: List[Dict[str, Any]] = []
    for u in units:
        if not int(u.get("auto_actual") or 0):
            continue
        if not int(u.get("count_in_total", 1) or 0):
            continue
        if u["match_kind"] == KIND_WAREHOUSE:
            out.append({"warehouse": u["match_target"], "people": None})
            continue
        try:
            people = unit_people(engine, u)
        except LookupError:
            continue      
        out.append({"warehouse": u.get("warehouse"), "people": people})
    return out


def _coverage_sql(coverages: Sequence[Dict[str, Any]]) -> tuple[str, Dict[str, Any], List[str]]:
    """覆盖面 → (SQL 布尔表达式, 参数, 需要 expanding 的参数名)。无覆盖时返回 '0'。"""
    parts: List[str] = []
    params: Dict[str, Any] = {}
    expanding: List[str] = []
    for i, cv in enumerate(coverages):
        bits = []
        if cv.get("warehouse"):
            params[f"cw{i}"] = cv["warehouse"]
            bits.append(f"c.ware_house_name = :cw{i}")
        if cv.get("people"):
            params[f"cp{i}"] = tuple(cv["people"])
            expanding.append(f"cp{i}")
            bits.append(f"c.principal_name IN :cp{i}")
        if bits:
            parts.append("(" + " AND ".join(bits) + ")")
    return (" OR ".join(parts) if parts else "0"), params, expanding


def covered_total(engine: Any, start: date, end: date,
                  coverages: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """被覆盖面命中的采购单合计 —— **去重后**的真实覆盖额。

    与「各单元之和」的差 = 重复计数额(同一批单被两个单元都算了)。
    这里按 order_sn 分组,一张单无论被几个单元覆盖都只算一次。
    """
    expr, params, expanding = _coverage_sql(coverages)
    params |= {"s": start, "e": end}
    sql = text(
        f"SELECT COUNT(*) orders, COALESCE(SUM(t.goods), 0) goods, "
        f"       COALESCE(SUM(t.fee), 0) fee, COALESCE(SUM(t.qty), 0) qty "
        f"FROM (SELECT c.order_sn, SUM(c.amount) goods, SUM(c.quantity_real) qty, "
        f"             MAX(COALESCE(c.shipping_price,0)+COALESCE(c.other_fee,0)) fee "
        f"      FROM caigoudan c WHERE {_EXCLUDE} "
        f"      AND DATE(c.create_time) BETWEEN :s AND :e AND ({expr}) "
        f"      GROUP BY c.order_sn) t"
    )
    if expanding:
        sql = sql.bindparams(*[bindparam(n, expanding=True) for n in expanding])
    with engine.connect() as conn:
        r = conn.execute(sql, params).mappings().first() or {}
    return {
        "orders": int(r.get("orders") or 0),
        "amount": round(float(r.get("goods") or 0) + float(r.get("fee") or 0), 2),
        "purchase_qty": int(r.get("qty") or 0),
    }


def unattributed(engine: Any, start: date, end: date,
                 coverages: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    expr, params, expanding = _coverage_sql(coverages)
    params |= {"s": start, "e": end}
    
    
    cond = f"AND NOT COALESCE({expr}, 0)"
    sql = text(
        f"SELECT t.person, t.warehouse, COUNT(*) orders, "
        f"       SUM(t.goods + t.fee) amount "
        f"FROM ("
        f"  SELECT c.order_sn,"
        f"         MAX(c.principal_name)   AS person,"
        f"         MAX(c.ware_house_name)  AS warehouse,"
        f"         SUM(c.amount)           AS goods,"
        f"         MAX(COALESCE(c.shipping_price, 0)"
        f"           + COALESCE(c.other_fee, 0)) AS fee"
        f"  FROM caigoudan c WHERE {_EXCLUDE} "
        f"  AND DATE(c.create_time) BETWEEN :s AND :e {cond} "
        f"  GROUP BY c.order_sn"
        f") t GROUP BY t.person, t.warehouse "
        f"HAVING amount <> 0 ORDER BY amount DESC"
    )
    if expanding:
        sql = sql.bindparams(*[bindparam(n, expanding=True) for n in expanding])
    with engine.connect() as conn:
        return [{
            "person": r["person"], "warehouse": r["warehouse"],
            "orders": int(r["orders"] or 0), "amount": round(float(r["amount"] or 0), 2),
        } for r in conn.execute(sql, params).mappings()]


def unit_people(engine: Any, unit: Dict[str, Any]) -> Optional[List[str]]:
    """单元 → 它归因到的人名集合。warehouse 口径不按人归因,返回 None。"""
    kind, target = unit["match_kind"], unit["match_target"]
    if kind == KIND_PERSON:
        return [target]
    if kind == KIND_TEAM:
        return _people_of(engine, team=target)
    if kind == KIND_SHOP:
        return _people_of(engine, shop_prefix=target)
    return None


def detect_overlaps(engine: Any, units: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    keyed: List[tuple] = []
    for u in units:
        if not int(u.get("auto_actual") or 0):
            continue
        if not int(u.get("count_in_total", 1) or 0):
            continue
        people = unit_people(engine, u)
        if people is None:
            continue
        wh = u.get("warehouse")
        keyed.append((f'{u["platform"]}/{u["group_name"]}', set(people), wh))

    out: List[Dict[str, Any]] = []
    for i in range(len(keyed)):
        for j in range(i + 1, len(keyed)):
            a_name, a_ppl, a_wh = keyed[i]
            b_name, b_ppl, b_wh = keyed[j]
            if a_wh != b_wh:          
                continue
            both = a_ppl & b_ppl
            if not both:
                continue
            out.append({
                "units": [a_name, b_name],
                "warehouse": a_wh,
                "sharedPeople": sorted(both),
                "identical": a_ppl == b_ppl,
            })
    return out
