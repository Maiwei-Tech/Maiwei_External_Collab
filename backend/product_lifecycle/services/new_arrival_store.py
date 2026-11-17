
"""发货安排的读写(门户 PostgreSQL)。

候选集在 mwkj MySQL、决定在门户 PG,**跨库没有 JOIN** ——
两边各自取完在 Python 里按 SKU 合并。候选集 4,595 行、计划表最多同量级,
都是几千行,合并成本可以忽略;而为了 JOIN 去建外部表或做同步,
代价远大于收益,还会让「只读 mwkj」那条不变式变得可破。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from product_lifecycle.models import NewArrivalPlan
from product_lifecycle.services.new_arrival import STATUS_LABELS


def _row(o: NewArrivalPlan) -> Dict[str, Any]:
    return {
        "sku": o.sku,
        "target_shop": o.target_shop,
        "status": o.status,
        "note": o.note,
        "suggested_shop": o.suggested_shop,
        "suggest_basis": o.suggest_basis,
        "decided_by": o.decided_by,
        "decided_by_name": o.decided_by_name,
        "decided_at": o.decided_at,
    }


def load_all(db: Session) -> Dict[str, Dict[str, Any]]:
    """全部计划,按 SKU 索引。

    ★ 不做分页也不按 SKU 过滤:这张表只有人动过的行,量级是「今天有人管了几个品」,
      几百到几千。为了少读几百行去拼 IN 子句(还得防 IN 列表过长)不划算。
    """
    return {o.sku: _row(o) for o in db.execute(select(NewArrivalPlan)).scalars()}


def load_many(db: Session, skus: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    skus = [s for s in {str(x).strip() for x in skus} if s]
    if not skus:
        return {}
    stmt = select(NewArrivalPlan).where(NewArrivalPlan.sku.in_(skus))
    return {o.sku: _row(o) for o in db.execute(stmt).scalars()}


def load_one(db: Session, sku: str) -> Optional[Dict[str, Any]]:
    o = db.execute(select(NewArrivalPlan)
                   .where(NewArrivalPlan.sku == (sku or "").strip())).scalar_one_or_none()
    return _row(o) if o else None


def save(db: Session, sku: str, *, target_shop: str = None, status: str = None,
         note: str = None, suggested_shop: str = None, suggest_basis: str = None,
         actor_uid: int = None, actor_name: str = "") -> Dict[str, Any]:
    """写一条发货安排。返回写完之后的行(**回读同一个对象**,不是把入参原样吐回去)。

    ★ 只更新**这次真的传了**的字段(None = 没传)。全字段覆盖的话,
      前端漏传一个 note 就会把别人写的备注清空,而且清空没有任何痕迹。
      —— 空串是「清空」、None 是「没动」,两者语义不同,别合并。
    """
    sku = (sku or "").strip()
    if not sku:
        raise ValueError("sku 不能为空")
    if status is not None and status not in STATUS_LABELS:
        raise ValueError("status 只能是 %s" % "/".join(STATUS_LABELS))

    o = db.execute(select(NewArrivalPlan)
                   .where(NewArrivalPlan.sku == sku)).scalar_one_or_none()
    if o is None:
        o = NewArrivalPlan(sku=sku, status="pending")
        db.add(o)

    if target_shop is not None:
        o.target_shop = target_shop.strip() or None
    if status is not None:
        o.status = status
    if note is not None:
        o.note = note.strip() or None
    
    
    if suggested_shop is not None and not o.suggested_shop:
        o.suggested_shop = suggested_shop.strip() or None
        o.suggest_basis = (suggest_basis or "").strip() or None

    o.decided_by = actor_uid
    o.decided_by_name = (actor_name or "").strip()[:64] or None
    from datetime import datetime
    o.decided_at = datetime.now()

    db.commit()
    db.refresh(o)
    return _row(o)


def stats(db: Session) -> List[Dict[str, Any]]:
    """按状态计数 —— 给顶部小结用。"""
    from sqlalchemy import func
    rows = db.execute(
        select(NewArrivalPlan.status, func.count())
        .group_by(NewArrivalPlan.status)).all()
    by = {r[0]: int(r[1]) for r in rows}
    return [{"status": k, "label": v, "count": by.get(k, 0)}
            for k, v in STATUS_LABELS.items()]
