"""岗位数据 —— 各环节按人的当日完成量。模块背景见 `__init__.py`。"""
from __future__ import annotations

from datetime import date as _date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session


def day_bounds(day: Optional[str] = None) -> tuple:
    """把 'YYYY-MM-DD' 变成 [当天 00:00, 次日 00:00) 的半开区间。

    🔴 **用半开区间不用 `date(col) = :day`**:后者对索引不友好(每行都要算函数),
       而这几张表都会长到几十万行。半开区间能直接走 `created_at` 的索引。
    """
    if day:
        try:
            d = datetime.strptime(day.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("日期要写成 YYYY-MM-DD")
    else:
        d = _date.today()
    start = datetime.combine(d, datetime.min.time())
    return d.isoformat(), start, start + timedelta(days=1)


def _rows_to_people(rows) -> List[Dict[str, Any]]:
    """[(名字, 数量, ...)] → 按数量倒序的人员清单。名字为空的归到「未记名」。

    ⚠️ **不能把未记名的丢掉**:那几笔活是真干了的,丢掉会让环节汇总对不上人员之和,
       看的人第一反应是「统计错了」。露出来反而能促使现场把名字填上。

    🔴 **要按规整后的名字合并**,不能一行行直接堆:SQL 的 GROUP BY 把 `NULL` 和
       `''` 和 `'  '` 当成不同的组,不合并的话「未记名」会裂成好几行;同一个人
       名字前后多打一个空格同样会裂。合并放在这里做,因为规整规则(strip + 空值
       归「未记名」)本来就在这一层。
    """
    merged: Dict[str, int] = {}
    for r in rows:
        name = (r[0] or "").strip() or "未记名"
        merged[name] = merged.get(name, 0) + int(r[1] or 0)
    out = [{"name": k, "count": v} for k, v in merged.items()]
    out.sort(key=lambda x: (-x["count"], x["name"]))
    return out


def _stage(key: str, name: str, unit: str, people: List[Dict[str, Any]],
           **extra) -> Dict[str, Any]:
    return {
        "key": key,
        "name": name,
        "unit": unit,
        "total": sum(p["count"] for p in people),
        "people": people,
        **extra,
    }


def _failed(key: str, name: str, unit: str, err: Exception) -> Dict[str, Any]:
    """某个环节查挂了 —— **只让这一格降级,不带塌整页**。

    这几张表分属不同模块、甚至不同库,任何一个出问题(表还没建、业务库连不上)
    都不该让人连别的环节也看不到。
    """
    return {
        "key": key, "name": name, "unit": unit,
        "total": None, "people": [], "error": str(err),
    }




def _receiving(db: Session, start, end) -> Dict[str, Any]:
    """收货员:当天收了几个快递单。"""
    from purchase_warehouse.receiving.models import WarehousePackage

    rows = (
        db.query(WarehousePackage.received_by_name, func.count())
        .filter(WarehousePackage.received_at >= start,
                WarehousePackage.received_at < end)
        .group_by(WarehousePackage.received_by_name)
        .all()
    )
    return _stage("receiving", "收货", "快递单", _rows_to_people(rows))


def _qc(db: Session, start, end) -> Dict[str, Any]:
    """质检员:当天质检完成的单元数,**按新品/老品 × 单品/组合品四象限拆**。

    需求原文要的就是这四类(还有子体、补货两类,库里暂时没有对应字段)。
    完成时间用 `qc_at` —— 那是提交那一刻,不是开始那一刻。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    rows = (
        db.query(
            WarehouseQcUnit.submitted_by_name,
            func.count(),
            WarehouseQcUnit.is_new_product,
            WarehouseQcUnit.kind,
        )
        .filter(WarehouseQcUnit.status != "已终止", WarehouseQcUnit.qc_at >= start, WarehouseQcUnit.qc_at < end)
        .group_by(
            WarehouseQcUnit.submitted_by_name,
            WarehouseQcUnit.is_new_product,
            WarehouseQcUnit.kind,
        )
        .all()
    )

    
    by_name: Dict[str, Dict[str, Any]] = {}
    for name, cnt, is_new, kind in rows:
        who = (name or "").strip() or "未记名"
        p = by_name.setdefault(who, {
            "name": who, "count": 0,
            "new_single": 0, "new_combo": 0, "old_single": 0, "old_combo": 0,
        })
        n = int(cnt or 0)
        p["count"] += n
        p[f"{'new' if is_new else 'old'}_{'combo' if kind == 'combo' else 'single'}"] += n

    people = sorted(by_name.values(), key=lambda x: (-x["count"], x["name"]))
    return _stage("qc", "质检", "单元", people,
                  columns=["new_single", "new_combo", "old_single", "old_combo"])


def _boarding(db: Session, start, end) -> Dict[str, Any]:
    """质检组长:当天把多少个单元装上了板。"""
    from purchase_warehouse.qc.models import WarehouseQcUnit

    rows = (
        db.query(WarehouseQcUnit.board_loaded_by_name, func.count())
        .filter(WarehouseQcUnit.board_loaded_at >= start,
                WarehouseQcUnit.board_loaded_at < end)
        .group_by(WarehouseQcUnit.board_loaded_by_name)
        .all()
    )
    return _stage("boarding", "上板", "单元", _rows_to_people(rows))


def _assembly(db: Session, start, end) -> Dict[str, Any]:
    """组装员:当天完工了几块板。

    ⚠️ 时间列叫 **`happened_at`** 不是 `created_at`(组装那张表跟别的表不同名)。
    ⚠️ 只算 `event='finish'`:开工 + 完工各是一行,两个都算的话每块板会被数两次,
       而「当天完成的板数」问的是完工。
    """
    from purchase_warehouse.assembly.models import WarehouseAssemblyEvent

    rows = (
        db.query(WarehouseAssemblyEvent.operator_name, func.count())
        .filter(WarehouseAssemblyEvent.happened_at >= start,
                WarehouseAssemblyEvent.happened_at < end,
                WarehouseAssemblyEvent.event == "finish")
        .group_by(WarehouseAssemblyEvent.operator_name)
        .all()
    )
    return _stage("assembly", "组装", "板", _rows_to_people(rows))


def _inbound(db: Session, start, end) -> Dict[str, Any]:
    """入库员:当天入了几笔、多少件,**单品与组合品分开**(需求原文要的)。"""
    from purchase_warehouse.inbound.models import WarehouseInboundRecord

    rows = (
        db.query(
            WarehouseInboundRecord.operator_name,
            func.count(),
            func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0),
            WarehouseInboundRecord.kind,
        )
        .filter(WarehouseInboundRecord.created_at >= start,
                WarehouseInboundRecord.created_at < end)
        .group_by(WarehouseInboundRecord.operator_name,
                  WarehouseInboundRecord.kind)
        .all()
    )

    by_name: Dict[str, Dict[str, Any]] = {}
    for name, cnt, qty, kind in rows:
        who = (name or "").strip() or "未记名"
        p = by_name.setdefault(who, {
            "name": who, "count": 0, "qty": 0, "single": 0, "combo": 0,
        })
        n = int(cnt or 0)
        p["count"] += n
        p["qty"] += int(qty or 0)
        p["combo" if kind == "combo" else "single"] += n

    people = sorted(by_name.values(), key=lambda x: (-x["count"], x["name"]))
    stage = _stage("inbound", "入库", "笔", people, columns=["single", "combo"])
    stage["qty"] = sum(p["qty"] for p in people)
    return stage




def _outbound_stages(day: str) -> List[Dict[str, Any]]:
    """拣货 / 打包 / 物流:当天各处理了几票。

    数据在**业务库**的 `shipping_process`(一票一行,三个 handler 列各是一个环节)。
    与 PG 那四个环节**不能 join**,所以单独查、应用层拼。

    ⚠️ 一票在同一天可能既被拣货又被打包 —— 那是两个环节各记一次,不是重复计数。
    ⚠️ 用 `end_time` 归属日期:那是整票走完的时刻,**不是各环节自己的完成时刻**。
       各环节的真实起止在 `raw_data.task_list` 里(做时效那块时会拍平成表),
       在那之前这里只能按整票的完成日近似 —— 界面上要标出来,别让人当精确值用。
    """
    from sqlalchemy import create_engine, text

    from db_url import build_board_db_url

    eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    out = []
    specs = [
        ("picking", "拣货", "picking_handler"),
        ("packing", "打包", "packing_handler"),
        ("logistics", "物流", "logistics_handler"),
    ]
    with eng.connect() as c:
        for key, name, col in specs:
            rows = c.execute(text(
                f"SELECT `{col}` AS who, COUNT(*) AS n "
                "  FROM shipping_process "
                " WHERE DATE(end_time) = :d AND `{c}` <> '' AND `{c}` IS NOT NULL "
                " GROUP BY `{c}` ORDER BY n DESC".replace("{c}", col)
            ), {"d": day}).fetchall()
            out.append(_stage(key, name, "票", _rows_to_people(rows),
                              approx=True))
    return out




def month_bounds(month: Optional[str] = None) -> tuple:
    """'YYYY-MM' → [当月 1 号 00:00, 次月 1 号 00:00)。不传就是当月。"""
    if month:
        try:
            y, m = (int(x) for x in month.split("-"))
            start = datetime(y, m, 1)
        except Exception:
            raise ValueError("月份要写成 YYYY-MM")
    else:
        t = _date.today()
        y, m = t.year, t.month
        start = datetime(y, m, 1)
    end = datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return f"{start:%Y-%m}", start, end


def staff_stats_range(db: Session, start, end) -> List[Dict[str, Any]]:
    """任意区间的岗位数据。按天看走 `staff_stats`,按月导出走这个 ——
    **两条路共用同一批内部查询**,不会出现「页面上的数和导出的数对不上」。"""
    stages: List[Dict[str, Any]] = []
    for key, name, unit, fn in (
        ("receiving", "收货", "快递单", _receiving),
        ("qc", "质检", "单元", _qc),
        ("boarding", "上板", "单元", _boarding),
        ("assembly", "组装", "板", _assembly),
        ("inbound", "入库", "笔", _inbound),
    ):
        try:
            stages.append(fn(db, start, end))
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            stages.append(_failed(key, name, unit, exc))
    return stages


def _outbound_stages_range(start, end) -> List[Dict[str, Any]]:
    """任意区间的出库三环节。按天看用 `_outbound_stages`(单日),导出用这个。

    ⚠️ 同样按**整票完成时间**归属,不是各环节自己的完成时刻 —— 近似值,
       说明写在导出的「口径说明」页里。
    """
    from sqlalchemy import create_engine, text

    from db_url import build_board_db_url

    eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    out = []
    specs = [("picking", "拣货", "picking_handler"),
             ("packing", "打包", "packing_handler"),
             ("logistics", "物流", "logistics_handler")]
    with eng.connect() as c:
        for key, name, col in specs:
            rows = c.execute(text(
                f"SELECT `{col}` AS who, COUNT(*) AS n FROM shipping_process "
                f" WHERE end_time >= :s AND end_time < :e "
                f"   AND `{col}` <> '' AND `{col}` IS NOT NULL "
                f" GROUP BY `{col}` ORDER BY n DESC"
            ), {"s": start, "e": end}).fetchall()
            out.append(_stage(key, name, "票", _rows_to_people(rows), approx=True))
    return out


def staff_stats(db: Session, day: Optional[str] = None) -> Dict[str, Any]:
    """一天里各环节按人的完成量。**任何一个环节挂了都只降级那一格**。"""
    iso, start, end = day_bounds(day)

    stages: List[Dict[str, Any]] = []
    for key, name, unit, fn in (
        ("receiving", "收货", "快递单", _receiving),
        ("qc", "质检", "单元", _qc),
        ("boarding", "上板", "单元", _boarding),
        ("assembly", "组装", "次", _assembly),
        ("inbound", "入库", "笔", _inbound),
    ):
        try:
            stages.append(fn(db, start, end))
        except Exception as exc:  # noqa: BLE001
            db.rollback()          
            stages.append(_failed(key, name, unit, exc))

    try:
        stages.extend(_outbound_stages(iso))
    except Exception as exc:  # noqa: BLE001
        for key, name in (("picking", "拣货"), ("packing", "打包"),
                          ("logistics", "物流")):
            stages.append(_failed(key, name, "票", exc))

    return {"date": iso, "stages": stages}
