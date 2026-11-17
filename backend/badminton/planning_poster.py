"""A1 landscape worksheet. Blank draw slots, never fabricated team pairings."""
import io
import os
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A0, A1, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from badminton.planning import topology


def source_label(source):
    if source.get("match"):
        value = source["match"] + ("胜者" if source["outcome"] == "winner" else "负者")
    else:
        value = f"{source['seed']}号队"
    return (value + ("（首轮轮空）" if source.get("qualifier_bye") else "")
            + ("（复活轮空）" if source.get("bye") else "")
            + ("·主赛轮空" if source.get("main_bye") else ""))


def poster(category, count, rest=15):
    nodes = topology(category, count)
    root = Path(__file__).resolve().parents[2]
    logo_paths = [Path(os.environ.get("SPA_DIST_DIR", root / "pure-admin-thin/dist")) / "badminton/maiwei-logo.png",
                  root / "pure-admin-thin/public/badminton/maiwei-logo.png"]
    logo = next((p for p in logo_paths if p.is_file()), None)
    if logo is None:
        raise FileNotFoundError("Badminton logo missing from SPA distribution")
    font = Path(__file__).parent / "assets/NotoSansSC-Poster.ttf"
    if not font.is_file():
        raise FileNotFoundError("Badminton poster font missing from deployment")
    if "EventPoster" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("EventPoster", font))
    result = io.BytesIO()
    paper = "A0" if count >= 21 else "A1"
    width, height = landscape(A0 if paper == "A0" else A1)
    c = canvas.Canvas(result, pagesize=(width, height))
    name = "混双" if category == "mixed" else "女双"
    c.setTitle(f"迈为科技羽毛球赛-{name}-现场晋级图-方案")
    c.setAuthor("演示公司")
    blue, green, ink, muted = map(colors.HexColor, ("#075BB5", "#137461", "#182A37", "#566879"))

    def text(x, y, value, size=19, color=ink):
        c.setFillColor(color)
        c.setFont("EventPoster", size)
        c.drawString(x, y, value)

    c.drawImage(str(logo), 32, height - 186, width=175, height=175, mask="auto")
    text(215, height - 75, "迈步争锋 · 羽势而为", 46, blue)
    text(218, height - 128, "演示公司 · 第一届羽毛球赛", 30)
    text(width - 600, height - 74, f"{name}  /  {count}队  /  {len(nodes)}场", 38)
    text(width - 600, height - 115, "首轮分流 → 一次复活 → 合流争冠", 24)
    text(width - 600, height - 153, "方案签位 · 尚未正式抽签 · 日期：________", 20, muted)
    c.setStrokeColor(blue)
    c.setLineWidth(2)
    c.line(60, height - 185, width - 60, height - 185)

    stages = max(n["stage"] for n in nodes if n["lane"] in ("main", "final"))
    columns = [([n for n in nodes if n["lane"] == "qualifier"], "首轮分流 · 11分"),
               ([n for n in nodes if n["lane"] == "revival"], "一次复活 · 11分")]
    for stage in range(1, stages):
        group = [n for n in nodes if n["lane"] == "main" and n["stage"] == stage]
        if group:
            columns.append((group, "半决赛 · 21分" if all(n["points"] == 21 for n in group) else "合流主赛 · 15分"))
    columns.append(([n for n in nodes if n["lane"] in ("final", "bronze")], "冠亚季军"))
    column_width = (width - 120) / len(columns)
    box_width, box_height = column_width - 46, 96
    top, bottom = height - 245, 320
    positions = {}
    for col, (group, label) in enumerate(columns):
        x = 60 + col * column_width
        text(x, height - 220, label, 25, green if col == 1 else blue)
        spacing = (top - bottom) / max(len(group), 1)
        for i, node in enumerate(group):
            positions[node["id"]] = (x, top - i * spacing - box_height)

    
    
    for node in nodes:
        bx, by = positions[node["id"]]
        for side, source in enumerate(node["sources"]):
            if "match" not in source:
                continue
            ax, ay = positions[source["match"]]
            color = blue if source["outcome"] == "winner" else green
            c.setStrokeColor(color)
            c.setLineWidth(.9)
            c.setDash(4, 3) if source["outcome"] == "loser" else c.setDash()
            y1, y2 = ay + box_height / 2, by + box_height - 43 - side * 29
            path = c.beginPath()
            path.moveTo(ax + box_width, y1)
            path.curveTo(ax + box_width + 25, y1, bx - 25, y2, bx, y2)
            c.drawPath(path)
    c.setDash()
    for node in nodes:
        x, y = positions[node["id"]]
        accent = green if node["lane"] == "revival" else blue
        c.setStrokeColor(accent)
        c.setFillColor(colors.white)
        c.setLineWidth(1.2)
        c.roundRect(x, y, box_width, box_height, 4, fill=1)
        label = "决赛 · 21分三局两胜" if node["lane"] == "final" else "季军赛 · 21分一局" if node["lane"] == "bronze" else node["label"]
        text(x + 9, y + 76, f"{node['id']}  {label}", 16, accent)
        for i, source in enumerate(node["sources"]):
            label = source_label(source)
            text(x + 9, y + 50 - i * 29, label, 14, muted)
            c.setStrokeColor(colors.HexColor("#A0AAB0"))
            c.setLineWidth(.6)
            line_start = max(115, pdfmetrics.stringWidth(label, "EventPoster", 14) + 18)
            c.line(x + line_start, y + 47 - i * 29, x + box_width - 46, y + 47 - i * 29)
            text(x + box_width - 38, y + 50 - i * 29, "___", 16)
        if node["lane"] == "final":
            text(x + 8, y - 28, "逐局比分：____:____  ____:____  ____:____", 15)

    c.setStrokeColor(blue)
    c.line(60, 274, width - 60, 274)
    text(60, 237, "现场规则", 26, blue)
    rules = [
        "首轮胜者进主赛；首轮负者打一次复活赛，赢了回主赛，输了淘汰。合流后输球即淘汰，不再复活。",
        "主赛前期15分一局；半决赛、季军赛21分一局；总决赛21分三局两胜。到分即止，不加分。",
        f"每队上一场实际结束后，至少休息{rest}分钟。轮空不算打过一场，不保证每队两场。",
        "本图仅为赛制与空签位工作表，不是抽签结果。抽签后填写双方姓名，圈选胜者，划去被淘汰队伍。",
    ]
    if count % 2:
        rules += [f"本图{count}号队首轮轮空，进主赛。"]
    for i, line in enumerate(rules):
        text(60, 201 - i * 27, line, 18)
    text(width - 625, 195, "冠军：________________________", 24, blue)
    text(width - 625, 151, "亚军：________________________", 24)
    text(width - 625, 107, "季军：________________________", 24)
    text(60, 43, f"{paper}横版 · 建议哑面打印，便于手写 | 迈开阔步，顺势而为", 17, muted)
    text(width - 625, 43, "现场裁判签字：________________", 17, muted)
    c.showPage()
    c.save()
    return result.getvalue()
