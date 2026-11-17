"""云仓 BI API。模块背景见 `__init__.py`。

挂在**云仓管理**菜单(`warehouse_admin`)—— 这是给主管看的统计,不是现场作业页。
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu

from . import service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/purchase-warehouse/bi",
    tags=["云仓 BI"],
    dependencies=[Depends(require_menu("warehouse_admin"))],
)


@router.get("/overview")
def overview(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """看板顶部那七个数 —— **「现在各节点堆了多少活」**。

    这七个数原来是页面里硬编码的模拟数组(刷新提示原文就是「已刷新模拟 BI 数据」),
    这里换成真的。

    🔴 除了「今日入库」是当日累计,其余六个都是**当前存量** —— 顶部要回答的是
       「现在哪一步最堵」,那是瞬时快照,跟日期无关。
    🔴 **查挂了给 None 不给 0**:0 会被读成「这一步没积压」,而那是完全相反的结论。
       七个数分属四张表两个库,一格挂了只降级那一格。
    """
    from . import overview as ov

    try:
        return ov.overview(db)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 概览失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/charts")
def charts(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """看板那四张图的真数据(原来吃的是页面里硬编码的模拟数组)。

    🔴 **节点分布与顶部七个数同源**(内部调 overview,不另算一遍)——
       各自查的话同一页上两处数字对不上,而看的人分不出该信哪个。
    🔴 每张图**单独降级**:四张图分属不同表、其中一张还跨库,
       一张挂了只让那张空着并给出原因。
    """
    from . import charts as ch

    try:
        return ch.charts(db)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 图表数据失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/twin")
def twin_board(
    date: Optional[str] = Query(None, description="YYYY-MM-DD,不传就是今天"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """**入库全流程数字孪生看板** —— 收货 → 质检 → 组装 → 入库 四个工位此刻的状态。

    与 `/overview` 的分工:那边是七个孤立的存量数,这边回答「这条线现在是怎么流的」——
    每个节点的在制量怎么构成、今天流进流出多少、这一步要多久、谁在干、堵在哪,
    外加节点间交接量、储位占用和一条驱动场景动画的事件流。

    🔴 **四个节点的单位互不相同**(箱 / 单元 / 板 / 笔),返回体里每个节点都带 `unit`,
       前端必须各自标注,**不能相加**。
    🔴 **只读 PG 主库,一条跨库查询都不发** —— 四个节点的表全在 PG,
       跨到业务库 MySQL 的只有「待到货」,那不是本看板的节点。
    🔴 整份响应按日期**缓存 20 秒**:这是要挂在车间大屏上轮询的端点,而
       `warehouse_packages.status` / `received_at` 和组装事件的 `happened_at`
       在库里都没有索引。

    口径细节(哪些反直觉、为什么这么算)全部写在 `twin.py` 的模块注释里,改之前先读。
    """
    from . import twin as tw

    try:
        return tw.twin(db, day=date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 数字孪生看板失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/rows")
def work_rows(
    status: Optional[str] = Query(None, max_length=16, description="只看某一种状态"),
    limit: int = Query(300, ge=1, le=300),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """看板底部那张明细表 —— **现在有哪些活在手上**(原来是硬编码的模拟数组)。

    一行 = 一个质检单元(面单条码编的就是它,贯穿质检 → 组装 → 入库)。

    🔴 **状态是推出来的,不是某一列**:单元自己的 status 只到「质检完成」,
       后面的进度分散在板状态和入库记录里。这里按「最靠后的事实」倒推 ——
       有入库记录就是已入库,否则看板,再否则看单元自身。
    """
    from . import rows as rw

    try:
        return rw.work_rows(db, status=status, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 明细表失败")
        raise HTTPException(status_code=500, detail=f"查询失败: {exc}")


@router.get("/staff")
def staff_stats(
    date: Optional[str] = Query(None, description="YYYY-MM-DD,不传就是今天"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """**岗位数据** —— 一天里各环节按人的完成量(需求 Excel 的第二块)。

    七个环节:收货 / 质检 / 上板 / 组装 / 入库(PG 主库)+ 拣货 / 打包 / 物流
    (MySQL 业务库)。两边**不能 join**,各查各的、应用层拼。

    🔴 **任何一个环节查挂了只降级那一格**,那一格带 `error`,别的照常显示 ——
       这几张表分属不同模块甚至不同库,一个出问题不该让人连别的环节都看不到。

    ⚠️ 出库那三个环节的日期归属用的是**整票完成时间**,不是各环节自己的完成时刻
       (真实起止埋在 `raw_data.task_list` 里,做时效那块时才会拍平成表)。
       所以它们带 `approx: true`,前端要标出来,别让人当精确值用。
    """
    try:
        return service.staff_stats(db, day=date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 岗位统计失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/ops")
def ops_stats(
    month: Optional[str] = Query(None, description="YYYY-MM,不传就是本月"),
    _user: User = Depends(get_current_active_user),
):
    """**运营数据** —— 各端应完成 vs 未完成(需求 Excel 的第一块)。

    三端的数据**全在业务库 MySQL**,与 PG 无关,所以这个端点不需要 db 依赖。

    🔴 **「应完成」不含作废**:作废的单子不是「没做完」,是「不用做了」。
       混进去会让未完成率永远降不下来,而那部分根本没人能去处理。
    🔴 **件数用数量列相减,不按状态推**:采购单有 quantity_total / quantity_entry,
       按状态数单会把「到了一半」的整单算成未完成。单数看进度、件数看体量,两个都给。
    """
    from . import ops

    try:
        return ops.ops_stats(month=month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 运营统计失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/timing")
def timing_stats(
    month: Optional[str] = Query(None, description="YYYY-MM,不传就是本月"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from . import timing

    try:
        return timing.timing_stats(db, month=month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 时效统计失败")
        raise HTTPException(status_code=500, detail=f"统计失败: {exc}")


@router.get("/export.xlsx")
def export_month(
    month: Optional[str] = Query(None, description="YYYY-MM,不传就是本月"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """**月度汇总表** —— 三块需求都写着「月度可下载当月所有数据汇总表」。

    一个文件四个 sheet:运营数据 / 岗位数据 / 时效数据 / 口径说明。
    与页面上那三块**同源同口径**(直接调那三个 service)——
    两套查询迟早会让「页面上的数」和「导出的数」对不上,而对账表对不上是要出事的。

    🔴 前端**必须 fetch + blob 下载**,不能 window.open:新标签页不带
       Authorization 头,直接开就是 Not authenticated。
    """
    from fastapi import Response

    from . import export as bi_export

    try:
        blob = bi_export.build_month_xlsx(db, month=month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pw-bi] 月度导出失败")
        raise HTTPException(status_code=500, detail=f"导出失败: {exc}")

    
    
    
    
    
    
    name = (month or "").replace("-", "").strip() or _dt.date.today().strftime("%Y%m")
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 f'attachment; filename="warehouse-bi-{name}.xlsx"'},
    )
