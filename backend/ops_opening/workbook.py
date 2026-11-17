from datetime import date, datetime, timedelta
from io import BytesIO
from math import isfinite
from xml.etree.ElementTree import ParseError
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill

MAX_BYTES = 5 * 1024 * 1024



CALENDAR_MARKS = {
    "holiday": ("假期", "FFE8E8E8"),
    "rest": ("休息日", "FFE8E8E8"),
    "makeup": ("调休补班", "FFFFF0C8"),
    "workday": ("工作日", None),
}


def template(people, week_start, calendar=()):
    """`calendar` = 这一周里**录了例外**的日子,[(date, day_type), ...]。

    ★ 只标 HR 录过的,后端不补「周末休息」这种默认值 —— 那份默认规则的唯一实现在
      前端 utils/companyCalendar.ts(见 company_calendar/models.py 的说明),
      两边各写一份迟早对不上。要标的本来也正是例外:中秋那个周五放假、
      那个周日补班,照「周一到周五」填两头都错。
    ★ 表头**文字**一个字都不能动:parse() 拿它和 expected 逐字比,
      加个「(假期)」整张模板就再也导不回来了。所以只动底色和批注。
    """
    book = Workbook()
    sheet = book.active
    sheet.title = "开品周计划"
    sheet.append(["员工ID", "员工姓名", "团队", *[(week_start + timedelta(days=d)).isoformat() for d in range(7)]])
    for p in people:
        sheet.append([p["id"], p["name"], p["team_name"]])
    sheet.freeze_panes = "D2"
    for col in "ABCDEFGHIJ":
        sheet.column_dimensions[col].width = 18 if col != "C" else 32
    
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    marks = {day.isoformat() if hasattr(day, "isoformat") else str(day): day_type for day, day_type in calendar}
    for d in range(7):
        label, color = CALENDAR_MARKS.get(marks.get((week_start + timedelta(days=d)).isoformat(), ""), (None, None))
        if not label:
            continue
        cell = sheet.cell(row=1, column=4 + d)
        if color:
            cell.fill = PatternFill("solid", fgColor=color)
        cell.comment = Comment(f"{label}（公司日历）", "开品周计划")
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def parse(content, people, week_start):
    if len(content) > MAX_BYTES or not content:
        raise HTTPException(422, "仅支持不超过 5MB 的非空 xlsx 文件")
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 30 * 1024 * 1024:
                raise ValueError("expanded workbook too large")
            if any("vbaproject" in i.filename.lower() or "externallinks/" in i.filename.lower() for i in archive.infolist()):
                raise ValueError("external links or macros")
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, ValueError, KeyError, OSError, ParseError):
        raise HTTPException(422, "工作簿无效、含宏/外链或解压后过大") from None
    try:
        sheet = book.active
        if sheet is None or (sheet.max_column and sheet.max_column > 10):
            raise HTTPException(422, "工作表不存在或包含模板外的列，请使用本周模板")
        rows = list(sheet.iter_rows(min_row=1, max_row=202, max_col=11, values_only=True))
        if len(rows) > 201 and any(v is not None for v in rows[201]):
            raise HTTPException(422, "一次最多导入 200 名员工")
        if sheet.max_row and sheet.max_row > 201:
            raise HTTPException(422, "一次最多导入 200 行，请去掉多余行")
        header = rows[0] if rows else ()
        expected = ["员工ID", "员工姓名", "团队", *[(week_start + timedelta(days=d)).isoformat() for d in range(7)]]
        def normalize(v):
            return v.date().isoformat() if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else str(v or "").strip()
        if [normalize(v) for v in header[:10]] != expected:
            raise HTTPException(422, "表头或日期与所选周不一致，请使用本周模板")
        people_map = {p["id"]: p for p in people}
        items, errors, seen = [], [], set()
        for index, row in enumerate(rows[1:201], start=2):
            if not any(v is not None for v in row):
                continue
            if row[10] is not None:
                errors.append(f"第 {index} 行存在模板外的列")
            uid = row[0]
            if isinstance(uid, bool) or not isinstance(uid, (int, float)) or not isfinite(uid) or int(uid) != uid:
                errors.append(f"第 {index} 行员工ID格式无效，请保留本周模板中的数字员工ID")
                continue
            if uid not in people_map:
                errors.append(f"第 {index} 行员工不在本周可安排名单中，请核对开品人员范围、在职状态和管理权限")
                continue
            uid = int(uid)
            person = people_map[uid]
            if str(row[1] or "").strip() not in {person["name"], *person.get("name_aliases", [])}:
                errors.append(f"第 {index} 行员工ID与姓名不一致")
            if uid in seen:
                errors.append(f"第 {index} 行重复员工")
            seen.add(uid)
            for d, value in enumerate(row[3:10]):
                if value is None:
                    count = None
                elif isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 10000 or int(value) != value:
                    errors.append(f"第 {index} 行 {expected[d + 3]} 需填写 0 至 10000 的整数，不能填写公式")
                    continue
                else:
                    count = int(value)
                items.append({"employee_id": uid, "work_date": expected[d + 3], "target_count": count, "note": ""})
        if not seen:
            errors.append("没有可导入的员工")
        return {"items": [] if errors else items, "errors": errors, "people_count": len(seen),
                "total_target": sum(i["target_count"] or 0 for i in items) if not errors else None}
    except (BadZipFile, ValueError, KeyError, OSError, ParseError):
        raise HTTPException(422, "无法读取工作表，请重新导出 xlsx 后重试") from None
    finally:
        book.close()
