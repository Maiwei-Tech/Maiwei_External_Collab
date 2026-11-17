"""采购单明细 → 飞书「采购计划对应表」的行:一张采购单里的一个 SKU 一行。

数据全在 mwkj 的领星同步表里,不再调领星:
    erp_purchase_order_items(明细) ⋈ erp_purchase_orders(单头)
        → 明细挂的计划号(plan_sn + relation_purchase_plan_json)
        → erp_purchase_plans.creator_real_name(计划创建人)

「负责人」= `运营,采购`(照运营手填的那两行):
    采购 = 采购单 opt_realname(领星上建采购单的人)
    运营 = 计划创建人。门户建的计划走 OpenAPI,领星记成「超级管理员」,要拿计划号去门户库
           ops_purchase_actions(kind=plan,result.plan_sns)反查 owner → users.full_name;
           查不到就留空(不写「超级管理员」这种没意义的值)。多个运营用 / 连,逗号只分隔两半。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

HEADER = ["采购单号", "采购仓库", "供应商", "负责人", "1688订单号", "下单时间", "品名", "SKU", "采购量", "更新时间"]
LINGXING_API_ACCOUNT = "超级管理员"  
ORDER_STATUS_VOIDED = -1  
_EXCEL_EPOCH = date(1899, 12, 30)  

_ROWS_SQL = text(
    """
    SELECT o.order_sn, o.ware_house_name AS order_warehouse, i.ware_house_name AS item_warehouse,
           o.supplier_name, o.opt_realname, o.alibaba_order_sn, o.order_time,
           i.product_name, i.sku, i.quantity_plan, i.plan_sn, i.relation_purchase_plan_json
    FROM erp_purchase_order_items i
    JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
    WHERE i.is_deleted = 0 AND o.order_time >= :since AND o.status <> :voided
    ORDER BY o.order_time DESC, o.order_sn DESC, i.id
    """
)
_CREATORS_SQL = text(
    "SELECT plan_sn, creator_real_name FROM erp_purchase_plans WHERE plan_sn IN :sns"
).bindparams(bindparam("sns", expanding=True))
_PORTAL_OWNERS_SQL = text(
    """
    SELECT a.result, u.full_name
    FROM ops_purchase_actions a
    JOIN users u ON u.id = a.owner_id
    WHERE a.kind = 'plan'
    ORDER BY a.created_at
    """
)


@dataclass(frozen=True)
class SheetRow:
    order_sn: str
    warehouse: str
    supplier: str
    owner: str  
    alibaba_order_sn: str  
    order_date: Optional[int]  
    product_name: str
    sku: str
    quantity: Optional[int]
    synced_at: Optional[float] = None  

    def cells(self) -> List[Any]:
        return [
            self.order_sn,
            self.warehouse,
            self.supplier,
            self.owner,
            self.alibaba_order_sn,
            "" if self.order_date is None else self.order_date,
            self.product_name,
            self.sku,
            "" if self.quantity is None else self.quantity,
            "" if self.synced_at is None else self.synced_at,
        ]


def excel_date_serial(value: Any) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        return None
    return (value - _EXCEL_EPOCH).days


def excel_datetime_serial(value: Any) -> Optional[float]:
    """See the collaboration README for environment and data scope."""
    if not isinstance(value, datetime):
        return None
    days = (value.date() - _EXCEL_EPOCH).days
    seconds = value.hour * 3600 + value.minute * 60 + value.second
    return days + (seconds + 0.2) / 86400


def owner_cell(operators: Iterable[str], purchaser: Optional[str]) -> str:
    """`运营,采购`。运营去重保序、多个用 / 连;运营一个都查不到就空着(",吴扬")。"""
    names = dict.fromkeys(name.strip() for name in operators if name and name.strip())
    return f"{'/'.join(names)},{(purchaser or '').strip()}"


def _plan_sns_in_json(raw: Any) -> List[str]:
    """See the collaboration README for environment and data scope."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "ignore")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    found: List[str] = []
    for item in raw:
        sn = item.get("plan_sn") if isinstance(item, dict) else item
        if isinstance(sn, str) and sn.strip():
            found.append(sn.strip())
    return found


def item_plan_sns(plan_sn: Any, relation_json: Any) -> List[str]:
    """一条明细挂的全部计划号:主 plan_sn 在前,relation_purchase_plan_json 里的按原顺序补在后,去重。"""
    sns: List[str] = []
    for sn in [plan_sn, *_plan_sns_in_json(relation_json)]:
        sn = sn.strip() if isinstance(sn, str) else ""
        if sn and sn not in sns:
            sns.append(sn)
    return sns


def resolve_operators(
    plan_sns: Sequence[str],
    creators: Dict[str, str],
    portal_owners: Dict[str, str],
) -> List[str]:
    """每个计划号 → 运营名。门户建单人优先;领星的「超级管理员」不算人名。"""
    names: List[str] = []
    for sn in plan_sns:
        name = portal_owners.get(sn) or ""
        if not name:
            creator = (creators.get(sn) or "").strip()
            name = "" if creator == LINGXING_API_ACCOUNT else creator
        if name:
            names.append(name)
    return names


def load_plan_creators(engine: Engine, plan_sns: Sequence[str], *, chunk: int = 1000) -> Dict[str, str]:
    sns = list(dict.fromkeys(sn for sn in plan_sns if sn))
    creators: Dict[str, str] = {}
    if not sns:
        return creators
    with engine.connect() as conn:
        for start in range(0, len(sns), chunk):
            for sn, name in conn.execute(_CREATORS_SQL, {"sns": sns[start:start + chunk]}):
                creators[str(sn)] = (name or "").strip()
    return creators


def load_portal_plan_owners(session_factory) -> Dict[str, str]:
    """门户库(bi_portal):从门户点出去的采购计划 → 建单人真名。{plan_sn: full_name}"""
    owners: Dict[str, str] = {}
    with session_factory() as session:
        rows = session.execute(_PORTAL_OWNERS_SQL).all()
    for result, full_name in rows:
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                continue
        plan_sns = result.get("plan_sns") if isinstance(result, dict) else None
        name = (full_name or "").strip()
        for sn in plan_sns or []:
            if isinstance(sn, str) and sn.strip() and name:
                owners[sn.strip()] = name
    return owners


def _person(name: Any) -> str:
    """领星上的人名;「超级管理员」是 API 账号不是人,当空。"""
    name = (name or "").strip() if isinstance(name, str) else ""
    return "" if name == LINGXING_API_ACCOUNT else name


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_rows(
    engine: Engine,
    *,
    since: date,
    portal_owners: Dict[str, str],
    synced_at: Optional[datetime] = None,
) -> List[SheetRow]:
    """下单时间 ≥ since、未作废的全部明细,下单时间倒序(新的在上面)。synced_at 写进每行「更新时间」。"""
    with engine.connect() as conn:
        raw = conn.execute(
            _ROWS_SQL, {"since": datetime.combine(since, time.min), "voided": ORDER_STATUS_VOIDED}
        ).mappings().all()
    per_item = [item_plan_sns(r["plan_sn"], r["relation_purchase_plan_json"]) for r in raw]
    creators = load_plan_creators(engine, [sn for sns in per_item for sn in sns])
    stamp = excel_datetime_serial(synced_at)
    return [
        SheetRow(
            order_sn=(r["order_sn"] or "").strip(),
            warehouse=(r["order_warehouse"] or r["item_warehouse"] or "").strip(),
            supplier=(r["supplier_name"] or "").strip(),
            owner=owner_cell(resolve_operators(sns, creators, portal_owners), _person(r["opt_realname"])),
            alibaba_order_sn=(r["alibaba_order_sn"] or "").strip(),
            order_date=excel_date_serial(r["order_time"]),
            product_name=(r["product_name"] or "").strip(),
            sku=(r["sku"] or "").strip(),
            quantity=_int_or_none(r["quantity_plan"]),
            synced_at=stamp,
        )
        for r, sns in zip(raw, per_item)
    ]
