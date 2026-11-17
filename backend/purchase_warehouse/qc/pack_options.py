"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .models import WarehousePackOption


KINDS = ("material", "special_packing", "special_case")

KIND_LABELS = {
    "material": "包材",
    "special_packing": "特殊包装",
    "special_case": "特殊情况",
}

NAME_MAX = 255
CATEGORY_MAX = 64


def _row(o: WarehousePackOption) -> Dict[str, Any]:
    return {
        "id": o.id,
        "kind": o.kind,
        "category": o.category,
        "name": o.name,
        
        
        "unit_price": float(o.unit_price) if o.unit_price is not None else None,
        "sort_order": o.sort_order,
        "active": bool(o.active),
    }


def list_options(db: Session, kind: Optional[str] = None,
                 include_inactive: bool = False) -> List[Dict[str, Any]]:
    """列名录。默认只回启用的 —— 现场下拉里不该出现已经停用的包材。"""
    q = db.query(WarehousePackOption)
    if kind:
        q = q.filter(WarehousePackOption.kind == kind)
    if not include_inactive:
        q = q.filter(WarehousePackOption.active.is_(True))
    rows = q.order_by(WarehousePackOption.kind,
                      WarehousePackOption.sort_order,
                      WarehousePackOption.id).all()
    return [_row(o) for o in rows]


def options_for_workbench(db: Session) -> Dict[str, Any]:
    """质检工作台要的形状:包材**按大类分好组**,另外两块是平的名字列表。

    分组在后端做,不在前端 —— 91 条规格,前端每次进录入屏都自己 group 一遍
    既慢又容易和后台列表的排序对不上。大类的先后按每一组里最小的 sort_order,
    也就是表格里的原始顺序(免包材 → opp → 拉链袋 → …)。
    """
    rows = list_options(db)

    groups: List[Dict[str, Any]] = []
    index: Dict[str, Dict[str, Any]] = {}
    packings: List[str] = []
    cases: List[str] = []

    for o in rows:
        if o["kind"] == "material":
            cat = o["category"] or "未分类"
            g = index.get(cat)
            if g is None:
                g = {"category": cat, "items": []}
                index[cat] = g
                groups.append(g)
            g["items"].append(o["name"])
        elif o["kind"] == "special_packing":
            packings.append(o["name"])
        elif o["kind"] == "special_case":
            cases.append(o["name"])

    return {
        "materials": groups,            
        "special_packings": packings,
        "special_cases": cases,
    }


def _clean(v: Optional[str], limit: int) -> Optional[str]:
    if v is None:
        return None
    s = " ".join(str(v).split()).strip()
    return s[:limit] if s else None


def create_option(db: Session, kind: str, name: str, *,
                  category: Optional[str] = None,
                  unit_price=None) -> Dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"不认识的类别:{kind}")
    nm = _clean(name, NAME_MAX)
    if not nm:
        raise ValueError("名称不能为空")

    cat = _clean(category, CATEGORY_MAX) if kind == "material" else None
    if kind == "material" and not cat:
        raise ValueError("包材要填大类(如 opp / 拉链袋)")

    dup = (
        db.query(WarehousePackOption)
        .filter(WarehousePackOption.kind == kind, WarehousePackOption.name == nm)
        .one_or_none()
    )
    if dup is not None:
        
        
        if not dup.active:
            dup.active = True
            if cat:
                dup.category = cat
            db.flush()
            return _row(dup)
        raise ValueError(f"「{nm}」已经在{KIND_LABELS[kind]}名录里了")

    nxt = (
        db.query(WarehousePackOption)
        .filter(WarehousePackOption.kind == kind)
        .count()
    )
    row = WarehousePackOption(kind=kind, category=cat, name=nm,
                              unit_price=unit_price, sort_order=nxt, active=True)
    db.add(row)
    db.flush()
    return _row(row)


def rename_option(db: Session, option_id: int, name: str, *,
                  category: Optional[str] = None) -> Dict[str, Any]:
    """改名 / 改大类。

    🔴 **只影响以后**。历史单元上存的是名字快照,改了这里老单子一个字都不会变 ——
       和暂存位、组装拉线、货架别名同一条规矩。
    """
    row = db.get(WarehousePackOption, option_id)
    if row is None:
        raise ValueError("这一项不存在")
    nm = _clean(name, NAME_MAX)
    if not nm:
        raise ValueError("名称不能为空")

    dup = (
        db.query(WarehousePackOption)
        .filter(WarehousePackOption.kind == row.kind,
                WarehousePackOption.name == nm,
                WarehousePackOption.id != row.id)
        .one_or_none()
    )
    if dup is not None:
        raise ValueError(f"「{nm}」已经在{KIND_LABELS[row.kind]}名录里了")

    row.name = nm
    if row.kind == "material":
        cat = _clean(category, CATEGORY_MAX)
        if cat:
            row.category = cat
    db.flush()
    return _row(row)


def set_active(db: Session, option_id: int, active: bool) -> Dict[str, Any]:
    """停用 / 启用。停用的项现场选不到,历史单子照常显示。"""
    row = db.get(WarehousePackOption, option_id)
    if row is None:
        raise ValueError("这一项不存在")
    row.active = bool(active)
    db.flush()
    return _row(row)
