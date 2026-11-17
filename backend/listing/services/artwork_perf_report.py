"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from io import BytesIO
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from listing import queries
from listing.constants import business_line_filter_sql
from listing.services import artwork_dashboard as ad
from listing.services import artwork_quota as aq
from listing.services.artwork_requester import UNRECORDED_SUBMITTER, submission_names


PER_ROW = 3

COLS = ["序号", "SKU", "产品名称", "完成日期", "上架套数", "提交开发人（账号）"]
BLOCK_COLS = len(COLS)
GAP_COLS = 1  


PH_TEAMS = ["演示业务组01", "演示业务组01-EMAG", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05"]



















_DEV_TEAM_OVERRIDES = {
    "演示人员003": "演示业务组01-EMAG",
    "演示人员051": "演示业务组01",
    "陈洁": "演示业务组01",
    
    "演示人员039": "演示业务组03",
    "唐慧": "演示业务组02",
    "黎婷": "演示业务组02",
    "刘通": "演示业务组05",
    "演示人员011": "演示业务组04",
}


def _dev_team_map(engine: Engine) -> Dict[str, str]:
    """开发人(=运营 Merchandising)→ 营销小组(Marketing_Team)映射。
    同名跨多组时取店铺数最多的组(amz_shop_list.Merchandising 与产品 developer 同名)。"""
    out: Dict[str, str] = {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT Merchandising AS person, Marketing_Team AS team, COUNT(*) AS n "
                "FROM amz_shop_list "
                "WHERE Merchandising IS NOT NULL AND TRIM(Merchandising) <> '' "
                "  AND Marketing_Team IS NOT NULL AND TRIM(Marketing_Team) <> '' "
                "GROUP BY Merchandising, Marketing_Team"
            )).mappings().all()
        best: Dict[str, tuple] = {}
        for r in rows:
            p = (r["person"] or "").strip()
            tm = (r["team"] or "").strip()
            n = int(r["n"] or 0)
            if not p or not tm:
                continue
            if p not in best or n > best[p][1]:
                best[p] = (tm, n)
        out = {p: v[0] for p, v in best.items()}
    except Exception as e:  # noqa: BLE001
        print(f"[artwork_perf] dev_team_map failed: {e}")

    
    
    
    
    
    
    
    
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT `姓名` AS person, `部门` AS dept FROM user_ids "
                "WHERE `姓名` IS NOT NULL AND TRIM(`姓名`) <> '' "
                "  AND `部门` IS NOT NULL AND TRIM(`部门`) <> ''"
            )).mappings().all()
        for r in rows:
            p = (r["person"] or "").strip()
            if not p or p in out:
                continue                      
            tm = _team_from_dept(r["dept"])
            if tm:
                out[p] = tm
    except Exception as e:  # noqa: BLE001
        print(f"[artwork_perf] dev_team_map feishu fallback failed: {e}")

    out.update(_DEV_TEAM_OVERRIDES)  
    return out


def _team_from_dept(dept: Any) -> str:
    """See the collaboration README for environment and data scope."""
    s = str(dept or "").strip()
    if not s:
        return ""
    parts = [x.strip() for x in s.replace("\\", "/").split("/") if x.strip()]
    if not parts:
        return ""
    if "铺货" in s:
        for i, seg in enumerate(parts):
            if "铺货" in seg and i + 1 < len(parts):
                return parts[i + 1]
        return ""
    
    if len(parts) < 2:
        return ""
    leaf = parts[-1]
    
    return leaf[:-1] if len(leaf) > 2 and leaf.endswith("部") else leaf


def _sku_prefix(sku: Any) -> str:
    """See the collaboration README for environment and data scope."""
    m = re.match(r"^(PH[A-Z]{1,2})", str(sku or "").strip().upper())
    return m.group(1) if m else ""


def _prefix_team_map(engine: Engine, dev2team: Dict[str, str]) -> Dict[str, str]:
    """SKU 前缀 → 小组,**从已归组开发人的存量品统计出来**(不写死)。

    ★ 为什么要这条:归组的三层(店铺表 / 通讯录 / 手动覆盖)都是「按人查」,
      而人一离职,通讯录整条删掉、店铺改派他人 —— 他做过的历史产出就没组了。
      每次都靠人工往覆盖表里补名字,意味着每有一个人离职就要改一次代码。
      SKU 前缀是**跟着品走的**,品不会离职。

    统计口径:只用「已经归到组的开发人」的品投票,得到 前缀→小组;
    要求样本 ≥ MIN_N 且第一名占比 ≥ DOMINANCE,否则这个前缀不出结论
    (宁可留在未归类,也不要把套数记到错误的组上 —— 归错比不归更难发现)。
    先试 2 字母前缀(PHXY),没有再退 1 字母(PHX)。
    """
    MIN_N, DOMINANCE = 20, 0.6
    votes: Dict[str, Dict[str, int]] = {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT sku, TRIM(developer) AS dev FROM listing_product_master "
                "WHERE developer IS NOT NULL AND TRIM(developer) <> '' "
                f"  AND {business_line_filter_sql('sku', 'puhuo')}")).mappings().all()
    except Exception as e:  # noqa: BLE001
        print(f"[artwork_perf] prefix_team_map failed: {e}")
        return {}
    for r in rows:
        team = dev2team.get((r["dev"] or "").strip())
        if not team:
            continue
        p2 = _sku_prefix(r["sku"])
        if not p2:
            continue
        for p in {p2, p2[:3]}:                     
            votes.setdefault(p, {})
            votes[p][team] = votes[p].get(team, 0) + 1
    out: Dict[str, str] = {}
    for p, tally in votes.items():
        n = sum(tally.values())
        top, cnt = max(tally.items(), key=lambda kv: kv[1])
        if n >= MIN_N and cnt / n >= DOMINANCE:
            out[p] = top
    return out


def _team_of(dev: str, sku: Any, dev2team: Dict[str, str],
             prefix2team: Dict[str, str]) -> tuple:
    """(小组, 来源)。按人查不到时用 SKU 前缀兜底,兜底也查不到才算未归类。"""
    tm = dev2team.get((dev or "").strip())
    if tm:
        return tm, "person"
    p = _sku_prefix(sku)
    if p:
        tm = prefix2team.get(p) or prefix2team.get(p[:3])
        if tm:
            return tm, "prefix"
    return "", ""


def build_store_summary(engine: Engine, per_designer_cards: List[Dict[str, Any]],
                        designers: List[Dict[str, Any]], *, month: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    dev2team = _dev_team_map(engine)
    prefix2team = _prefix_team_map(engine, dev2team)   
    team_sets: Dict[str, float] = {}
    unmatched = 0.0
    unknown_devs: Dict[str, float] = {}          
    by_prefix_sets = 0.0                         
    by_prefix_devs: Dict[str, str] = {}
    for entry in per_designer_cards:
        for it in entry["res"].get("items", []):
            s = float(it.get("completedSets") or 0)
            dev = (it.get("developer") or "").strip()
            tm, src = _team_of(dev, it.get("sku"), dev2team, prefix2team)
            if tm:
                team_sets[tm] = team_sets.get(tm, 0.0) + s
                if src == "prefix":
                    by_prefix_sets += s
                    by_prefix_devs[dev or "(开发人为空)"] = tm
            else:
                unmatched += s
                unknown_devs[dev or "(开发人为空)"] = unknown_devs.get(dev or "(开发人为空)", 0.0) + s
    rows: List[Dict[str, Any]] = []
    for t in PH_TEAMS:
        if t in team_sets:
            rows.append({"team": t, "sets": round(team_sets[t], 3), "isPu": True})
    
    
    
    
    for t in sorted(k for k in team_sets if k not in PH_TEAMS):
        rows.append({"team": t, "sets": round(team_sets[t], 3), "isPu": False})
    if unmatched > 0:
        who = "、".join(f"{d} {round(s, 3):g}套" for d, s in
                        sorted(unknown_devs.items(), key=lambda x: -x[1])[:6])
        rows.append({"team": "未归类(查不到所属小组)", "sets": round(unmatched, 3),
                     "isPu": False, "devs": who,
                     "hint": "这些开发人在店铺表和飞书通讯录里都查不到组 —— "
                             "补上通讯录部门或店铺表归属即可自动归位"})
    total = round(sum(r["sets"] for r in rows), 3)
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    if month and not aq.single_ledger_active(month):
        try:
            with engine.connect() as conn:
                quota_sum = conn.execute(text(
                    "SELECT COALESCE(SUM(completed), 0) FROM listing_artwork_monthly_quota "
                    "WHERE month = :m"), {"m": month}).scalar()
            gap = round(float(quota_sum or 0) - total, 3)
            if float(quota_sum or 0) > 0 and abs(gap) >= 0.25:
                rows.append({
                    "team": ("填报特殊项(无SKU,如EMAG改图)" if gap > 0
                             else "与月度填报的差额(明细多于填报)"),
                    "sets": gap,
                    "isPu": False,
                    
                    
                    "isReconcile": True,
                    "hint": ("填报合计 %g − 逐SKU明细 %g;本行不计入总共"
                             % (float(quota_sum or 0), total)),
                })
        except Exception as e:  # noqa: BLE001
            print(f"[artwork_perf] quota gap row failed: {e}")
    
    pu_total = round(sum(r["sets"] for r in rows
                         if r.get("isPu") and not r.get("isReconcile")), 3)
    out = {"rows": rows, "total": total, "puTotal": pu_total,
           "leads": [d["displayName"] for d in designers]}
    
    
    if by_prefix_sets > 0:
        out["inferred"] = {
            "sets": round(by_prefix_sets, 3),
            "note": "按 SKU 前缀归位(查不到本人时的兜底,前缀→小组由已归组开发人的存量品统计得出)",
            "devs": "、".join(f"{d}→{t}" for d, t in sorted(by_prefix_devs.items())),
        }
    return out


def _is_pu_sku(sku: Any) -> bool:
    """See the collaboration README for environment and data scope."""
    from listing.constants import is_puhuo_sku
    return is_puhuo_sku(sku)


def _member_children(card: Dict[str, Any]) -> List[str]:
    """组合卡的子件 SKU(成员里去掉根/父),保序去重。"""
    root = card.get("sku")
    seen, out = set(), []
    for s in (card.get("memberSkus") or []):
        if s and s != root and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _fetch_names(engine: Engine, skus: List[str]) -> Dict[str, str]:
    """批量取 SKU → 产品名称(子件行用)。"""
    skus = [s for s in dict.fromkeys(skus) if s]
    if not skus:
        return {}
    stmt = text(
        "SELECT sku, product_name FROM listing_product_master WHERE sku IN :skus"
    ).bindparams(bindparam("skus", expanding=True))
    out: Dict[str, str] = {}
    try:
        with engine.connect() as conn:
            for r in conn.execute(stmt, {"skus": skus}).mappings():
                out[r["sku"]] = r.get("product_name") or ""
    except Exception as e:  # noqa: BLE001
        print(f"[artwork_perf] fetch names failed: {e}")
    return out


def _all_completions(engine: Engine, name: str, month: str) -> Dict[str, Any]:
    """取某美工整月全部完成卡(get_artwork_designer_completions 单页硬限 200,这里翻页取全,
    并把跨页拆开的同一组合卡按根 SKU 合并回一张)。返回 {items, displayName, totalSets}。"""
    raw: List[Dict[str, Any]] = []
    display_name = name
    total_sets = 0
    page = 1
    while page <= 100:  
        res = ad.get_artwork_designer_completions(
            engine, designer=name, period="month", month=month, limit=200, page=page,
        )
        display_name = res.get("displayName") or name
        total_sets = res.get("totalSets") or 0  
        items = res.get("items", [])
        raw.extend(items)
        if page >= (res.get("totalPages") or 1) or not items:
            break
        page += 1
    
    
    
    
    
    
    
    
    
    
    merged: Dict[tuple, Dict[str, Any]] = {}
    order: List[tuple] = []
    for it in raw:
        kind = ("additional_artwork" if it.get("isAdditionalArtwork")
                else "revised_work" if it.get("isRevisedWork")
                else "combo" if it.get("isComboGroup")
                else "revision" if it.get("isRevisionCredit")
                else "single")
        key = (kind, it.get("requestId") if it.get("isAdditionalArtwork")
               else it.get("revisionId") if it.get("isRevisedWork") else it.get("sku"))
        if key in merged:
            
            if it.get("isAdditionalArtwork"):
                continue
            c = merged[key]
            for m in (it.get("memberSkus") or []):
                if m not in c.setdefault("memberSkus", []):
                    c["memberSkus"].append(m)
            c["completedSets"] = (c.get("completedSets") or 0) + (it.get("completedSets") or 0)
            if not c.get("productName") and it.get("productName"):
                c["productName"] = it["productName"]
            if not c.get("completedAt") and it.get("completedAt"):
                c["completedAt"] = it["completedAt"]
        else:
            merged[key] = dict(it)
            order.append(key)
    return {"items": [merged[k] for k in order], "displayName": display_name, "totalSets": total_sets}


def build_report(engine: Engine, month: str, *, business_line: str = "puhuo",
                 designer_names: Optional[List[str]] = None) -> Dict[str, Any]:
    """→ {month, designers:[{name, displayName, totalSets, rows:[{seq,sku,productName,
    completedAt,sets,mergeSets,isSub,submittedBy}]}], perRow}。前端/xlsx 共用此结构。"""
    aq.validate_business_line(business_line)
    if business_line == "jingpu":
        data = aq.get_month_rows(engine, month, business_line=business_line,
                                 designer_names=designer_names)
        designers = [{
            **item, "name": item["designer"], "displayName": item["designer"],
            "totalSets": item["recordedSets"],
            "rows": [{**row, "seq": i, "mergeSets": 1, "isSub": False,
                      "completedAt": row["completedAt"][:10]}
                     for i, row in enumerate(item["rows"], 1)],
        } for item in data["items"]]
        return {"month": month, "businessLine": business_line, "designers": designers,
                "perRow": PER_ROW, "grandTotalSets": data["recordedTotalSets"],
                "settlementStatus": "pending_verification", "storeSummary": None}
    names = (queries.fetch_artwork_designers(engine) if designer_names is None
             else list(dict.fromkeys(designer_names)))

    
    
    from listing.services.artwork_quota import group_only_completions_by_designer
    from listing.services.artwork_revision_credits import credit_cards_by_designer
    from listing.services.artwork_contributions import contribution_cards
    _start_m, _next_m, _ = ad._artwork_completion_range(period="month", month=month)
    with engine.connect() as _conn:
        group_cards_by_designer = group_only_completions_by_designer(_conn, month, ph_only=True)
        credit_cards_by_d = credit_cards_by_designer(
            _conn, start_dt=_start_m, next_dt=_next_m, ph_only=True,
        )
    extra_cards_by_d = contribution_cards(
        start_dt=_start_m, next_dt=_next_m, business_line="puhuo", strict=True,
    )
    
    all_names = list(dict.fromkeys(
        list(names) + list(group_cards_by_designer.keys()) + list(credit_cards_by_d.keys())
        + list(extra_cards_by_d.keys())
    ))
    if designer_names is not None:
        all_names = [name for name in all_names if name in designer_names]

    
    per_designer_cards: List[Dict[str, Any]] = []
    child_skus: List[str] = []
    for name in all_names:
        res = _all_completions(engine, name, month)
        
        
        
        
        res["items"] = [
            it for it in res.get("items", [])
            if _is_pu_sku(it.get("sku")) and not it.get("groupId") and not it.get("isRevisionCredit")
            and not it.get("isAdditionalArtwork")
        ]
        
        res["items"].extend(group_cards_by_designer.get(name, []))
        
        res["items"].extend(credit_cards_by_d.get(name, []))
        
        res["items"].extend(extra_cards_by_d.get(name, []))
        per_designer_cards.append({"name": name, "res": res})
        for card in res["items"]:
            if card.get("isComboGroup") or card.get("isRevisedWork") or card.get("isAdditionalArtwork"):
                child_skus.extend(_member_children(card))
    name_map = _fetch_names(engine, child_skus)
    submitters = submission_names(engine, [
        (sku, card.get("completedAt") or "")
        for entry in per_designer_cards for card in entry["res"]["items"]
        if not card.get("isAdditionalArtwork")
        for sku in [card.get("sku"), *(_member_children(card)
                    if card.get("isComboGroup") or card.get("isRevisedWork") or card.get("isAdditionalArtwork") else [])]
    ])

    designers: List[Dict[str, Any]] = []
    for entry in per_designer_cards:
        res = entry["res"]
        rows: List[Dict[str, Any]] = []
        seq = 0
        designer_total = 0.0
        for card in res.get("items", []):
            seq += 1
            designer_total += float(card.get("completedSets") or 0)
            date10 = (card.get("completedAt") or "")[:10]
            additional = bool(card.get("isAdditionalArtwork"))
            metadata = ({"source": "additional_artwork", "requestId": card.get("requestId"),
                         "businessLine": card.get("businessLine")}
                        if additional else {})

            def submitted_by(sku):
                if additional:
                    return card.get("submittedBy") or UNRECORDED_SUBMITTER
                return submitters.get((sku, card.get("completedAt") or ""), UNRECORDED_SUBMITTER)

            children = (_member_children(card)
                        if card.get("isComboGroup") or card.get("isRevisedWork") or card.get("isAdditionalArtwork") else [])
            if children:
                height = 1 + len(children)
                
                rows.append({
                    **metadata,
                    "seq": seq, "sku": card.get("sku"),
                    "productName": card.get("productName") or "",
                    "submittedBy": submitted_by(card.get("sku")),
                    "completedAt": date10,
                    "sets": card.get("completedSets"),
                    "mergeSets": height, "isSub": False,
                })
                for ch in children:
                    rows.append({
                        **metadata,
                        "seq": "", "sku": ch, "productName": name_map.get(ch, ""),
                        "submittedBy": submitted_by(ch),
                        "completedAt": "", "sets": None, "mergeSets": 1, "isSub": True,
                    })
            else:
                rows.append({
                    **metadata,
                    "seq": seq, "sku": card.get("sku"),
                    "productName": card.get("productName") or "",
                    "submittedBy": submitted_by(card.get("sku")),
                    "completedAt": date10,
                    "sets": card.get("completedSets"),
                    "mergeSets": 1, "isSub": False,
                })
        designers.append({
            "name": entry["name"],
            "displayName": res.get("displayName") or entry["name"],
            "totalSets": round(designer_total, 3),
            "rows": rows,
        })

    
    store_summary = build_store_summary(
        engine, per_designer_cards, [d for d in designers if d["rows"]], month=month,
    )
    
    designers = [d for d in designers if d["rows"]]
    return {"month": month, "businessLine": "puhuo", "designers": designers, "perRow": PER_ROW,
            "grandTotalSets": round(sum(d["totalSets"] for d in designers), 3),
            "storeSummary": store_summary}


def _fmt_sets(v: Any) -> Any:
    """套数展示:整数不带小数，保留最多三位折算套数。"""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f == int(f) else round(f, 3)


def render_report_xlsx(report: Dict[str, Any]) -> bytes:
    """多列块布局 xlsx(每月一个 sheet)。openpyxl 写法对齐 daily_sales_sheet/excel_codec。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    if report.get("businessLine") == "jingpu":
        return _render_jingpu_xlsx(report)

    month = report["month"]
    designers = report["designers"]
    per_row = report.get("perRow", PER_ROW)

    wb = Workbook()
    wb.remove(wb.active)

    thin = Side(style="thin", color="D0D0D0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    title_fill = PatternFill("solid", fgColor="C6E0B4")   
    hdr_fill = PatternFill("solid", fgColor="F2F2F2")
    total_fill = PatternFill("solid", fgColor="FFD966")   
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    
    ss = report.get("storeSummary") or {}
    sws = wb.create_sheet("铺货板块")
    sws.merge_cells("A1:C1")
    st = sws.cell(row=1, column=1, value=f"{month} 铺货板块")
    st.font = Font(bold=True, size=14); st.alignment = center; st.fill = title_fill
    for j, h in enumerate(["店铺组", "完成套数", "单位"]):
        c = sws.cell(row=2, column=1 + j, value=h)
        c.font = Font(bold=True); c.alignment = center; c.fill = hdr_fill; c.border = border
    
    
    
    
    
    rr = 3
    reconcile = [r for r in ss.get("rows", []) if r.get("isReconcile")]
    for row in ss.get("rows", []):
        if row.get("isReconcile"):
            continue
        sws.cell(row=rr, column=1, value=row["team"]).border = border
        vc = sws.cell(row=rr, column=2, value=_fmt_sets(row["sets"])); vc.border = border; vc.alignment = center
        sws.cell(row=rr, column=3, value="套").border = border
        rr += 1
    tc = sws.cell(row=rr, column=1, value="总共(逐SKU明细)"); tc.font = Font(bold=True); tc.fill = total_fill; tc.border = border
    tv = sws.cell(row=rr, column=2, value=_fmt_sets(ss.get("total"))); tv.font = Font(bold=True); tv.fill = total_fill; tv.border = border; tv.alignment = center
    sws.cell(row=rr, column=3, value="套").border = border
    
    for row in reconcile:
        rr += 2
        rc = sws.cell(row=rr, column=1, value=row["team"] + "(对账 · 不计入总共)")
        rc.font = Font(italic=True); rc.alignment = left
        rv = sws.cell(row=rr, column=2, value=_fmt_sets(row["sets"]))
        rv.font = Font(italic=True); rv.alignment = center
        if row.get("hint"):
            sws.cell(row=rr, column=3, value=row["hint"]).alignment = left
    sws.cell(row=rr + 2, column=1, value=f"铺货负责:{'、'.join(ss.get('leads') or [])}").alignment = left
    for j, w in enumerate([16, 12, 6]):
        sws.column_dimensions[get_column_letter(1 + j)].width = w

    
    ws = wb.create_sheet(month)

    
    total_block_cols = per_row * BLOCK_COLS + (per_row - 1) * GAP_COLS
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, total_block_cols))
    tc = ws.cell(row=1, column=1, value=f"{month} 美工铺货完成数量(共 {_fmt_sets(report.get('grandTotalSets'))} 套)")
    tc.font = Font(bold=True, size=14)
    tc.alignment = center
    tc.fill = title_fill

    ROW_BASE = 3  

    for idx, d in enumerate(designers):
        band = idx // per_row
        col_in_band = idx % per_row
        col0 = col_in_band * (BLOCK_COLS + GAP_COLS) + 1
        
        band_start = ROW_BASE
        for b in range(band):
            heights = [2 + len(designers[i]["rows"]) for i in range(b * per_row, min((b + 1) * per_row, len(designers)))]
            band_start += (max(heights) if heights else 0) + 1  
        row0 = band_start

        
        ws.merge_cells(start_row=row0, start_column=col0, end_row=row0, end_column=col0 + BLOCK_COLS - 1)
        bc = ws.cell(row=row0, column=col0, value=f"{d['displayName']}  ·  {_fmt_sets(d['totalSets'])} 套")
        bc.font = Font(bold=True, size=12)
        bc.alignment = center
        bc.fill = title_fill
        bc.border = border
        
        for j, h in enumerate(COLS):
            c = ws.cell(row=row0 + 1, column=col0 + j, value=h)
            c.font = Font(bold=True)
            c.alignment = center
            c.fill = hdr_fill
            c.border = border
        
        r = row0 + 2
        for row in d["rows"]:
            ws.cell(row=r, column=col0 + 0, value=row["seq"]).border = border
            ws.cell(row=r, column=col0 + 1, value=row["sku"]).border = border
            nc = ws.cell(row=r, column=col0 + 2, value=row["productName"])
            nc.border = border
            nc.alignment = left
            ws.cell(row=r, column=col0 + 3, value=row["completedAt"]).border = border
            submitter = ws.cell(row=r, column=col0 + 5, value=row.get("submittedBy") or UNRECORDED_SUBMITTER)
            submitter.data_type = "s"  
            submitter.border = border
            submitter.alignment = center
            if not row["isSub"]:
                sc = ws.cell(row=r, column=col0 + 4)
                if row["sets"] is not None:
                    sc.value = _fmt_sets(row["sets"])
                sc.border = border
                sc.alignment = center
                if row.get("mergeSets", 1) > 1:
                    ws.merge_cells(start_row=r, start_column=col0 + 4,
                                   end_row=r + row["mergeSets"] - 1, end_column=col0 + 4)
            r += 1

        
        for j, w in enumerate([6, 20, 34, 13, 9, 24]):
            ws.column_dimensions[get_column_letter(col0 + j)].width = w

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _render_jingpu_xlsx(report: Dict[str, Any]) -> bytes:
    """精铺导出是产出核验表，不复用铺货结算标题或权重。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    summary = wb.active
    summary.title = "精铺产出待核实"
    summary.append([f"{report['month']} 精铺已记录产出；套数标准与结算待核实"])
    summary.append(["美工", "已记录套数", "产出记录数", "套数未记录", "待确认套数",
                    "驳回未整改套数", "调整净额（未计入结算）", "结算状态",
                    "历史原表套数（不与系统数相加）", "历史原表任务数", "历史套数待核"])
    detail = wb.create_sheet("产出明细")
    detail.append(["美工", "SKU", "产品名称", "记录日期", "已记录套数", "记录来源", "核验状态"])
    sources = {"task": "作图任务", "group": "合并传图组", "revision_credit": "修图记录",
               "revised_work": "改图核定", "additional_artwork": "追加作图"}
    for d in report["designers"]:
        summary.append([d["displayName"], d["recordedSets"], d["recordedEntries"],
                        d["unknownSetEntries"], d["pendingSets"], d["rejectedSets"],
                        d["adjustmentSets"], "待核实", d.get("historyRecordedSets"),
                        d.get("historySourceRows"), d.get("historyUnknownSetRows")])
        for row in d["rows"]:
            sku = ("\n".join(row.get("memberSkus") or [row["sku"]])
                   if row["source"] == "additional_artwork" else row["sku"])
            detail.append([d["displayName"], sku, row["productName"], row["completedAt"],
                           row["sets"], sources.get(row["source"], "已记录"), "待核实"])
    for ws in wb:
        ws.freeze_panes = "B3" if ws == summary else "C2"
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 23
        for row in ws:
            for cell in row:
                
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="center", wrap_text=True)
        for cell in ws[2 if ws == summary else 1]:
            cell.font = Font(bold=True)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
