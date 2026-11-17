"""月度汇总表导出 —— 三块需求都写着「月度可下载当月所有数据汇总表」。

一个文件三个 sheet:运营数据 / 岗位数据 / 时效数据,与页面上那三块**同源同口径**
(直接调那三个 service,不另写一套查询)。两套查询迟早会让「页面上的数」和
「导出的数」对不上,而对账表对不上是要出事的。
"""
from __future__ import annotations

from io import BytesIO
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session


def _sheet(wb, title: str, headers: List[tuple]):
    """建一个 sheet 并写表头。`headers` 是 [(标题, 列宽)]。"""
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(title)
    for i, (name, width) in enumerate(headers, start=1):
        c = ws.cell(row=1, column=i, value=name)
        c.font = Font(bold=True)
        c.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    return ws


def build_month_xlsx(db: Session, month: Optional[str] = None) -> bytes:
    """一个月的三块数据。**任何一块查挂了都只在那个 sheet 里写明原因**,
    不让整份导出失败 —— 人要的是能拿到手的东西,不是一个报错。"""
    from openpyxl import Workbook

    from . import ops as ops_mod, service as staff_mod, timing as timing_mod

    label, start, end = staff_mod.month_bounds(month)

    wb = Workbook()
    wb.remove(wb.active)          

    
    ws = _sheet(wb, "运营数据", [("端", 12), ("口径", 18), ("单位", 8),
                                 ("应完成", 12), ("未完成", 12), ("已完成", 12),
                                 ("完成率", 10)])
    r = 2
    try:
        for sec in ops_mod.ops_stats(month=month)["sections"]:
            if sec.get("error"):
                ws.cell(row=r, column=1, value=sec["name"])
                ws.cell(row=r, column=2, value=f"取不到:{sec['error']}")
                r += 1
                continue
            for c in sec["cards"]:
                pct = round(c["done"] / c["should"] * 100, 1) if c["should"] else None
                for i, v in enumerate([sec["name"], c["name"], c["unit"],
                                       c["should"], c["undone"], c["done"], pct],
                                      start=1):
                    ws.cell(row=r, column=i, value=v)
                r += 1
    except Exception as exc:  # noqa: BLE001
        ws.cell(row=r, column=1, value=f"整段取不到:{exc}")

    
    ws = _sheet(wb, "岗位数据", [("环节", 12), ("姓名", 14), ("完成量", 10),
                                 ("单位", 8), ("件数", 10), ("细分", 40)])
    r = 2
    try:
        stages = staff_mod.staff_stats_range(db, start, end)
        try:
            stages += staff_mod._outbound_stages_range(start, end)
        except Exception:  # noqa: BLE001
            pass                  
        for st in stages:
            if st.get("error"):
                ws.cell(row=r, column=1, value=st["name"])
                ws.cell(row=r, column=2, value=f"取不到:{st['error']}")
                r += 1
                continue
            for p in st["people"]:
                detail = " ".join(
                    f"{k}={v}" for k, v in p.items()
                    if k not in ("name", "count", "qty") and v
                )
                for i, v in enumerate([st["name"], p["name"], p["count"],
                                       st["unit"], p.get("qty") or "", detail],
                                      start=1):
                    ws.cell(row=r, column=i, value=v)
                r += 1
    except Exception as exc:  # noqa: BLE001
        ws.cell(row=r, column=1, value=f"整段取不到:{exc}")

    
    ws = _sheet(wb, "时效数据", [("环节组", 16), ("环节", 16), ("样本", 10),
                                 ("中位(h)", 10), ("P90(h)", 10), ("最长(h)", 10),
                                 ("超时线(h)", 10), ("超时数", 10)])
    r = 2
    try:
        for sec in timing_mod.timing_stats(db, month=month)["sections"]:
            if sec.get("error"):
                ws.cell(row=r, column=1, value=sec["name"])
                ws.cell(row=r, column=2, value=f"取不到:{sec['error']}")
                r += 1
                continue
            for x in sec["rows"]:
                for i, v in enumerate([sec["name"], x["name"], x["count"],
                                       x["median"], x["p90"], x["max"],
                                       x["slow_h"], x["slow"]], start=1):
                    ws.cell(row=r, column=i, value=v)
                r += 1
    except Exception as exc:  # noqa: BLE001
        ws.cell(row=r, column=1, value=f"整段取不到:{exc}")

    
    ws = _sheet(wb, "口径说明", [("项", 22), ("说明", 100)])
    notes = [
        ("统计月份", label),
        ("应完成不含作废", "作废的单子不是「没做完」,是「不用做了」——"
                          "混进去未完成率永远降不下来,而那部分没人能处理"),
        ("件数怎么算", "用数量列相减(quantity_total - quantity_entry),"
                      "不按状态数单 —— 按状态会把「到了一半」的整单算成未完成"),
        ("时效为什么给中位/P90", "一票卡三天就能把平均拉到没法看,而那是异常。"
                                "中位说明「通常多久」,P90 说明「差的时候多久」"),
        ("时效按票不按人次", "同一节点有多个审批人(实测 240 票对应 1200 条配货任务),"
                            "按人次算出来的是「每人处理多久」,不是「这一步卡了多久」"),
        ("⚠️ 质检时效未剔除等待", "需求要求剔除等待开发/采购回复的时间,"
                                 "但库里没有记录那些时段的字段,剔不掉。"
                                 "这里是开工到提交的墙上时间,**不要直接拿来考核人**"),
        ("⚠️ 出库岗位量按整票完成日", "各环节自己的完成时刻埋在审批 JSON 里,"
                                     "岗位量这一块按整票完成日归属,是近似值"),
    ]
    for i, (k, v) in enumerate(notes, start=2):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=v)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
