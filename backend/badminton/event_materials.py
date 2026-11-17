"""Printable field materials for the confirmed group-stage event.

These are blank worksheets, not a published draw. All fonts are embedded and
all assets are resolved relative to this module, including on Linux.
"""
import io
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A1, A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from badminton.group_stage import FORMAT, GROUP_SIZES as CATEGORY_GROUPS, fixtures, group_sizes, slots


FONT = "BadmintonEventMaterials"
INK = colors.HexColor("#172C38")
BLUE = colors.HexColor("#175A82")
MUTED = colors.HexColor("#52616A")
LINE = colors.HexColor("#B8C5CC")
PALE = colors.HexColor("#F0F5F7")
GROUP_SIZES = CATEGORY_GROUPS


def _document(title, size):
    if FONT not in pdfmetrics.getRegisteredFontNames():
        path = Path(__file__).parent / "assets" / "NotoSansSC-Event.ttf"
        pdfmetrics.registerFont(TTFont(FONT, str(path)))
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=size, pageCompression=1)
    pdf.setTitle(title)
    pdf.setAuthor("演示公司")
    return pdf, output


def _text(pdf, x, y, text, size=12, color=INK):
    pdf.setFont(FONT, size)
    pdf.setFillColor(color)
    pdf.drawString(x, y, str(text))


def _line(pdf, x1, y1, x2, y2, color=LINE, width=.7):
    pdf.setStrokeColor(color)
    pdf.setLineWidth(width)
    pdf.line(x1, y1, x2, y2)


def _finish(pdf, output):
    pdf.save()
    return output.getvalue()


def knockout_sources(category):
    if category not in ("women", "mixed"):
        raise ValueError("category must be women or mixed")
    if category == "women":
        return [("名单1", "名单8"), ("名单4", "名单5"), ("名单2", "名单7"), ("名单3", "名单6")]
    return [("A组第一", "B组第二"), ("C组第一", "D组第二"),
            ("B组第一", "A组第二"), ("D组第一", "C组第二")]



def _poster_page(pdf, category, format=FORMAT):
    sources = knockout_sources(category)
    width, height = landscape(A1)
    name, prefix = ("女双", "W") if category == "women" else ("混双", "M")
    _text(pdf, 72, height - 97, f"{name}  /  八强晋级图", 55, BLUE)
    _text(pdf, 74, height - 148, "迈为科技羽毛球赛  ·  现场手写记分版", 26)
    _text(pdf, width - 620, height - 90, "日期：____________    场馆：____________", 22)
    _text(pdf, width - 620, height - 135, "先填永久队号与姓名，再记比分；打完圈出胜者。", 20, MUTED)
    _line(pdf, 72, height - 182, width - 72, height - 182, BLUE, 2)

    xs = [74, 861, 1650]
    box_w = 650
    qys = [height - 502, height - 782, height - 1062, height - 1342]
    sys = [(qys[0] + qys[1]) / 2, (qys[2] + qys[3]) / 2]
    final_y, bronze_y = height - 823, height - 1270
    _text(pdf, xs[0], height - 242, "八强赛  /  8 进 4", 32, BLUE)
    _text(pdf, xs[1], height - 242, "半决赛  /  4 进 2", 32, BLUE)
    _text(pdf, xs[2], height - 242, "决赛  /  冠亚军", 32, BLUE)

    def connect(x1, y1, x2, y2, dashed=False):
        pdf.setDash(8, 7) if dashed else pdf.setDash()
        pdf.setStrokeColor(MUTED if dashed else BLUE)
        pdf.setLineWidth(1.6)
        midpoint = (x1 + x2) / 2
        path = pdf.beginPath()
        path.moveTo(x1, y1)
        path.lineTo(midpoint, y1)
        path.lineTo(midpoint, y2)
        path.lineTo(x2, y2)
        pdf.drawPath(path)
        pdf.setDash()

    for i, y in enumerate(qys):
        connect(xs[0] + box_w, y + 108, xs[1], sys[i // 2] + 146 - (i % 2) * 76)
    for i, y in enumerate(sys):
        connect(xs[1] + box_w, y + 120, xs[2], final_y + 266 - i * 90)
        connect(xs[1] + box_w, y + 52, xs[2], bronze_y + 146 - i * 76, True)

    def match_box(x, y, code, label, teams, final=False):
        h = 340 if final else 220
        pdf.setFillColor(colors.white)
        pdf.setStrokeColor(BLUE)
        pdf.setLineWidth(1.3)
        pdf.roundRect(x, y, box_w, h, 7, fill=1, stroke=1)
        pdf.setFillColor(PALE)
        pdf.rect(x + 1, y + h - 45, box_w - 2, 44, fill=1, stroke=0)
        _text(pdf, x + 16, y + h - 31, f"{code}  {label}", 24, BLUE)
        for i, team in enumerate(teams):
            row_y = y + h - 81 - i * (90 if final else 76)
            _text(pdf, x + 18, row_y, team, 21, MUTED)
            _text(pdf, x + 18, row_y - 29, "队号_____  姓名__________ / __________", 23)
            if not final:
                pdf.setStrokeColor(LINE)
                pdf.rect(x + box_w - 92, row_y - 31, 73, 50, fill=0, stroke=1)
                _text(pdf, x + box_w - 92, row_y + 28, "得分", 15, MUTED)
        if final:
            _text(pdf, x + 18, y + 66, "逐局比分（上方队 : 下方队）", 20, MUTED)
            for i in range(3):
                score_x = x + 18 + i * 210
                _text(pdf, score_x, y + 23, f"第{i + 1}局  ____ : ____", 20)
        else:
            _text(pdf, x + 18, y + 9, "胜者队号：________  完赛：____:____  裁判：______", 15, MUTED)

    for i, teams in enumerate(sources):
        match_box(xs[0], qys[i], f"{prefix}Q{i + 1}", "15分一局", teams)
    for i in range(2):
        match_box(xs[1], sys[i], f"{prefix}S{i + 1}", "15分一局",
                  (f"{prefix}Q{i * 2 + 1} 胜者", f"{prefix}Q{i * 2 + 2} 胜者"))
    match_box(xs[2], final_y, f"{prefix}F1", "每局21分 · 三局两胜",
              (f"{prefix}S1 胜者", f"{prefix}S2 胜者"), final=True)
    _text(pdf, xs[2], bronze_y + 260, "季军赛  /  三四名", 32, BLUE)
    match_box(xs[2], bronze_y, f"{prefix}B1", "15分一局",
              (f"{prefix}S1 负者", f"{prefix}S2 负者"))

    podium_y = 245
    _line(pdf, 74, podium_y + 49, width - 74, podium_y + 49, BLUE, 1.8)
    for i, label in enumerate(("冠军", "亚军", "季军")):
        x = 74 + i * 787
        _text(pdf, x, podium_y, label, 32, BLUE)
        _text(pdf, x + 100, podium_y, "队号______  姓名________ / ________", 24)
    _text(pdf, 74, 160, "计分：八强、半决赛、季军15分一局；决赛21分三局两胜，20平领先2分，29平先到30分。", 23)
    _text(pdf, 74, 120, "换边：15分到8分；决赛局间换边，决胜局到11分。上一场实际结束后至少休息15分钟。", 22)
    _text(pdf, 74, 84, "女双名单：6个第一列1-6，最佳2个第二列7-8；同组交换7、8。" if category == "women" else "混双每组前二按固定交叉进入八强；实线胜者，虚线走半决赛负者。", 20)
    groups = group_sizes(category, format)
    codes = f"{next(iter(groups))}1-{next(reversed(groups))}3"
    _text(pdf, 74, 43, f"队号{codes} · A1横版100%打印 · 空白工作表，不是已公布抽签结果", 18, MUTED)
    pdf.showPage()


def poster(category, format=FORMAT):
    """Return one A1 landscape knockout worksheet (women or mixed)."""
    knockout_sources(category)
    pdf, output = _document("羽毛球赛淘汰赛手写海报", landscape(A1))
    _poster_page(pdf, category, format)
    return _finish(pdf, output)


def posters(format=FORMAT):
    """Return both A1 worksheets in women/mixed order."""
    pdf, output = _document("女双与混双八强晋级图", landscape(A1))
    for category in ("women", "mixed"):
        _poster_page(pdf, category, format)
    return _finish(pdf, output)


def _page_header(pdf, title, subtitle, page):
    width, height = A4
    _text(pdf, 40, height - 55, title, 23, BLUE)
    _text(pdf, 40, height - 81, subtitle, 11, MUTED)
    _line(pdf, 40, height - 96, width - 40, height - 96, BLUE, 1.2)
    _line(pdf, 40, 40, width - 40, 40)
    _text(pdf, 40, 24, "迈为科技羽毛球赛  |  A4按实际尺寸打印  |  公司活动简化规则", 9, MUTED)
    _text(pdf, width - 73, 24, f"{page:02d}", 10, MUTED)


def _paragraph(pdf, y, heading, lines, leading=22, gap=34, size=12):
    _text(pdf, 40, y, heading, 15, BLUE)
    for line in lines:
        y -= leading
        _text(pdf, 40, y, line, size)
    return y - gap


def _table(pdf, y, widths, headers, rows, row_height=25, font_size=11):
    x, total = 40, sum(widths)
    pdf.setFillColor(PALE)
    pdf.rect(x, y - 26, total, 26, fill=1, stroke=0)
    for index, (row, h) in enumerate([(headers, 26)] + [(row, row_height) for row in rows]):
        cursor = x
        _line(pdf, x, y, x + total, y)
        for col, cell in enumerate(row):
            _line(pdf, cursor, y, cursor, y - h)
            _text(pdf, cursor + 5, y - h / 2 - 4, cell,
                  font_size if index else min(font_size, 11), BLUE if not index else INK)
            cursor += widths[col]
        _line(pdf, cursor, y, cursor, y - h)
        y -= h
    _line(pdf, x, y, x + total, y)
    return y


def _player_page(pdf, format=FORMAT):
    _page_header(pdf, "选手须知 · 一页看懂", "认准队号，听检录叫场；打完别急着走，先确认比分。", 1)
    y = 712
    y = _paragraph(pdf, y, "01  我们怎么比赛", [
        f"女双18队：{'E-J' if format == FORMAT else 'A-F'}六组各3队；六个第一及最佳两个第二进入八强。",
        "混双12队：A-D四组各3队；每组前两名进入八强。",
        "两项分别进入八强，随后半决赛、决赛和季军赛，决出一二三名。",
    ])
    y = _paragraph(pdf, y, "02  小组循环：每一对只打一次", [
        "每组3队，每队打2场，全组共3场：1对2、1对3、2对3。",
        "输一场仍继续打完本组其他对手，不能按赢家留场安排。",
        "以固定场次清单为准，不重复约战；全组打完才结算排名。",
    ])
    y = _paragraph(pdf, y, "03  记住四个比分规则", [
        "小组赛：11分一局；10平下一球胜；一方先到6分换边。",
        "八强、半决赛、季军赛：15分一局；14平下一球胜；8分换边。",
        "小组和跨组排名：胜场、净胜分、总得分；仍相同公开抽签。",
        "决赛：21分三局两胜；20平领先2分，29平先到30分赢。",
    ])
    y = _paragraph(pdf, y, "04  抽签后，队号从头用到尾", [
        ("每队一名代表抽一个球，球上只写A1等队号，不写项目；现场登记两人姓名。"
         if format == FORMAT else "每队一名代表抽一个“组别+号码”球，例如混双A3；现场登记两人姓名，项目必须写清。"),
        "A3是永久队号，不是小组第三名；“A组第一”才表示小组排名。",
        "同队两人贴同一个队号，各写本人姓名。贴上背或胸前，不影响活动。",
    ])
    _paragraph(pdf, y, "05  上场与离场", [
        "看叫场信息核对场次、队号、场地；至少提前一场到检录处候场。",
        "上一场实际结束后至少休息15分钟；不因赶时间取消必要休息。",
        "正式叫场后5分钟未到齐，交总裁判确认本场弃权。",
        "比赛结束，双方确认比分、胜者和完赛时间后离场；争议先找裁判。",
    ])
    pdf.showPage()


def _referee_page(pdf):
    _page_header(pdf, "裁判与记分员 · 操作清单", "一场一个编号，一场一行记录；不得凭记忆换对手、重赛或晋级。", 2)
    def section(y, title, lines):
        return _paragraph(pdf, y, title, lines, leading=19, gap=25, size=11.5)
    y = 715
    y = section(y, "01  开赛前：四项核对", [
        "核对场次编号、双方永久队号和姓名、比赛阶段、每局目标分。",
        "核对双方上一场实际完赛时间，均已满15分钟才通知管理员开赛。",
    ])
    y = section(y, "02  比赛中：计分与基本判罚", [
        "小组11分一局（6分换边）；八强/季军15分一局（8分换边）。",
        "半决赛15分一局；决赛21分三局两胜，决胜局到11分换边。",
        "小组10平、淘汰14平下一球胜；决赛20平领先2分，29平先到30分。",
        "先报发球方分数；发球方偶数从右区、奇数从左区，对角发球。",
        "赢球一方得分并发下一球；发球方得分才交换其发球区，接方不换。",
        "落在有效界线算界内；球碰网后过网并落在有效区，不能只因碰网判负。",
        "球仍在比赛时，人或球拍触网违例；越网争议暂停交总裁判。",
        "在己方先击球后球拍随挥过网，并不等于违例；留意发接球顺序。",
    ])
    y = section(y, "03  完赛后：先确认，再上报", [
        "按表格左右顺序写比分，记录胜者队号与实际完赛时间。",
        "双方确认、裁判签名后交管理员录入；决赛逐局写，未打第三局划斜线。",
    ])
    y = section(y, "04  小组排名：全部打完才确认", [
        "按全组胜场、净胜分、总得分排序，仍相同公开抽签。",
        "女双跨组比较使用相同口径；六组成绩全部收齐才确定八强。",
        "八强6个第一排1-6、最佳2个第二排7-8；完全同分交总裁判公开抽签。",
        "抽签结果未确认前，不填写出线队。组内不重复比赛、不现场加赛。",
    ])
    y = section(y, "05  淘汰赛：八强、半决赛、决赛共三轮", [
        "半决赛胜者进决赛、负者进季军赛；按海报编号填写，不再抽签。",
    ])
    y = section(y, "06  弃权或争议：交总裁判，不自编比分", [
        "正式叫场5分钟未齐由总裁判确认本场弃权，登记原因与判定时间。",
        "小组弃权按11:0技术分计入得失分，纸表注明“弃权”，不冒充实打。",
        "系统选择“弃权”并填写原因，无需填实打比分；淘汰赛弃权直接晋级。",
    ])
    _text(pdf, 40, 63, "基本判罚参考BWF规则第1、9、11、13条；本次小组11/淘汰15分为公司简化规则，决赛21分加分。", 9, MUTED)
    pdf.linkURL("https://hkbadmintonassn.org.hk/wp-content/uploads/2023/06/Section-4.1-Laws-of-Badminton-29-May-2023-V2.0.pdf",
                (40, 60, 554, 75), relative=0)
    pdf.showPage()


def _group_matches(group, category="women", format=FORMAT):
    assignments = [{"slot": slot, "team_id": i + 1}
                   for i, slot in enumerate(slots(category, format))]
    return [(match["code"], match["sources"][0]["slot"], match["sources"][1]["slot"])
            for match in fixtures(category, assignments, format).values() if match["group"] == group]


def _group_page(pdf, group, page, category, format=FORMAT):
    size = group_sizes(category, format)[group]
    name = "女双" if category == "women" else "混双"
    _page_header(pdf, f"{name} {group}组 · 循环赛记录表",
                 f"{size}队 / 每队{size - 1}场 / 全组{size * (size - 1) // 2}场 / 11分一局 / "
                 + ("请报完整队号" if format == FORMAT else "请带项目报队号"), page)
    _text(pdf, 40, 716, "永久队号与参赛人（组内排名不会改变队号）", 12, BLUE)
    y = _table(pdf, 703, [65, 175, 175, 100], ["队号", "队员一", "队员二", "签到确认"],
               [[f"{group}{i}", "", "", ""] for i in range(1, size + 1)], 24)
    _text(pdf, 40, y - 25, "以下是配对清单，实际开打顺序以检录叫场为准；打过一行就划完成。", 11, BLUE)
    matches = _group_matches(group, category, format)
    rows = [[code, f"{a} / {b}", "___ : ___", "", "___:___", "", ""]
            for code, a, b in matches]
    y = _table(pdf, y - 39, [70, 65, 67, 55, 65, 95, 98],
               ["场次编号", "左 / 右队", "左 : 右分", "胜者队号", "实际完赛", "左队/右队确认", "裁判/异常记录"], rows, 23, 10)
    _text(pdf, 40, y - 25, "全组完赛后由管理员结算；同分公开抽签需记录过程。", 11, BLUE)
    rows = [[f"{group}{i}", "", "", "", "", ""] for i in range(1, size + 1)]
    y = _table(pdf, y - 39, [65, 75, 95, 95, 85, 100],
               ["队号", "总胜场", "总得分", "总失分", "最终名次", "管理员确认"], rows, 20)
    _text(pdf, 40, y - 22, "第一：__________    第二：__________    复核人：__________", 12)
    _text(pdf, 40, y - 42, "按全组胜场、净胜分、总得分排序；同分抽签。弃权11:0技术分需注明。", 10, MUTED)
    pdf.showPage()


def _draw_page(pdf, category, page, format=FORMAT):
    name = "女双" if category == "women" else "混双"
    groups = group_sizes(category, format)
    codes = slots(category, format)
    _page_header(pdf, f"{name} · 现场抽签登记表", "一队一球，抽出“组别+号”；登记后不放回、不重抽。", page)
    y = 716
    for line in [f"准备{len(codes)}个外观一致的球：" + " / ".join(f"{g}1-{g}{groups[g]}" for g in groups),
                 "按签到队伍顺序派一名代表抽取，现场唱号并填双方姓名、签名。",
                 "一人登记、一人复核；管理员按此表保存签位，不再点击系统随机抽签。"]:
        _text(pdf, 40, y, line, 11)
        y -= 23
    rows = [[slot, "", "", "", ""] for slot in codes]
    y = _table(pdf, y - 7, [60, 130, 130, 100, 95],
               ["抽中队号", "队员一", "队员二", "代表签名", "复核人"], rows, 25)
    _text(pdf, 40, y - 29, "抽签日期：____________   主持人：____________   录入复核：____________", 11)
    example = next(iter(groups))
    _text(pdf, 40, y - 52,
          f"球上只写{example}1等队号，不写项目；队号与最终名次无关。" if format == FORMAT else
          f"球上不写“小组第一”；例如{example}1只代表{example}组1号队，与最终名次无关。", 11, BLUE)
    pdf.showPage()


def manual(format=FORMAT):
    """Return A4 player/referee instructions, group sheets and draw register."""
    pdf, output = _document("羽毛球赛现场手册与循环赛记录表", A4)
    _player_page(pdf, format)
    _referee_page(pdf)
    page = 3
    for category in CATEGORY_GROUPS:
        groups = group_sizes(category, format)
        for group in groups:
            _group_page(pdf, group, page, category, format)
            page += 1
    _qualification_page(pdf, page)
    _draw_page(pdf, "women", page + 1, format)
    _draw_page(pdf, "mixed", page + 2, format)
    _schedule_page(pdf, page + 3, format)
    return _finish(pdf, output)


def _qualification_page(pdf, page):
    _page_header(pdf, "女双 · 八强名单与跨组核对", "收齐六组成绩：胜场 → 净胜分 → 总得分 → 公开抽签。", page)
    _text(pdf, 40, 714, "6个小组第一排序为名单1-6；最好的2个第二排序为名单7、8。", 12)
    _text(pdf, 40, 688, "首轮1对8、4对5、2对7、3对6；同组相遇先交换7、8。", 12)
    rows = [[str(i), "", "", "", "", ""] for i in range(1, 9)]
    _table(pdf, 661, [45, 65, 145, 75, 90, 95], ["名单", "原队号", "两位队员", "胜场", "净胜分", "总得分"], rows, 42)
    _text(pdf, 40, 250, "同分抽签顺序及见证人：________________________________________", 12)
    _text(pdf, 40, 215, "是否交换7、8：________   汇总：________   复核：________", 12)
    pdf.showPage()


def _schedule_page(pdf, page, format=FORMAT):
    from badminton.event_schedule import event_plan
    plan = event_plan(format)
    for offset in range(0, len(plan["schedule"]), 24):
        _page_header(pdf, "检录台 · 46场叫场清单", "原计划与预计时段分列；双方实际休息满15分钟才开赛，第5场热身。", page + offset // 24)
        rows = [[r["code"], r["source_start"], r["start"], str(r["court"]), r["left"], r["right"]]
                for r in plan["schedule"][offset:offset + 24]]
        _table(pdf, 721, [60, 62, 62, 40, 145, 146], ["场次", "原计划", "预计", "场地", "左队/来源", "右队/来源"], rows, 23, 9.5)
        _text(pdf, 40, 92, f"预计{plan['estimated_finish']}赛毕；{plan['awards_start']}-{plan['awards_end']}颁奖；目标18:00。", 10)
        _text(pdf, 40, 68, f"较慢耗时颁奖至{plan['sensitivity']['awards_end']}；预算不是时限，不能取消15分钟休息。", 10, MUTED)
        pdf.showPage()


def labels(format=FORMAT):
    """Return 60 cut-out labels: two matching permanent codes per team."""
    pdf, output = _document("羽毛球赛队号贴纸", A4)
    slots = [(category, group, i) for category in CATEGORY_GROUPS for group, size in group_sizes(category, format).items()
             for i in range(1, size + 1) for _ in range(2)]
    for start in range(0, len(slots), 12):
        page = start // 12 + 1
        _page_header(pdf, "队号贴纸 · 同队两人同号", "普通A4不干胶打印后沿线裁切；各填本人姓名，贴上背或胸前。", page)
        for index, (category, group, number) in enumerate(slots[start:start + 12]):
            x = 40 + (index % 3) * 176
            y = 566 - (index // 3) * 166
            pdf.setStrokeColor(LINE)
            pdf.setLineWidth(.7)
            pdf.setDash(3, 3)
            pdf.rect(x, y, 163, 154, fill=0, stroke=1)
            pdf.setDash()
            _text(pdf, x + 13, y + 126, "队号" if format == FORMAT else "女双" if category == "women" else "混双", 15, BLUE)
            _text(pdf, x + 12, y + 57, f"{group}{number}", 52, INK)
            _text(pdf, x + 12, y + 25, "姓名：__________", 13)
        pdf.showPage()
    return _finish(pdf, output)
