
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from product_lifecycle.services.logistics_config import canonical_carrier

EXCEL_EPOCH = date(1899, 12, 30)


SHIP_HEADERS: Dict[str, Tuple[str, ...]] = {
    "ship_date": ("发货日期",),
    "carrier": ("物流商", "物流公司"),
    "channel": ("渠道",),
    "fba": ("货件号",),
    "kg": ("实际计费重量",),
    "unit_price": ("实际单价",),
    "extra_fee": ("实际额外费",),
    "fee": ("实际物流费",),
    "sign_date": ("签收日期",),
}

SHIP_FALLBACK = {"carrier": 1}


SHIP_REQUIRED = ("ship_date", "carrier", "channel", "sign_date", "kg", "fee")

OPS_REQUIRED = ("channel", "tax")
OPS_HEADERS: Dict[str, Tuple[str, ...]] = {
    "fba": ("货件号",),
    "carrier": ("物流公司",),
    "channel": ("渠道（写清楚）", "渠道(写清楚)", "渠道"),
    "tax": ("是否包税",),
    "wh_ship_date": ("仓库发货日期",),
}


COUNTRIES = (("英国", "英国"), ("德国", "德国"), ("澳洲", "澳洲"), ("澳大利亚", "澳洲"),
             ("加拿大", "加拿大"), ("罗马尼亚", "罗马尼亚"), ("法国", "法国"),
             ("意大利", "意大利"), ("西班牙", "西班牙"), ("美国", "美国"), ("日本", "日本"))



MODE_TOKENS = (("空派", "空派"), ("空运", "空派"), ("海派", "海派"), ("海运", "海派"),
               ("铁路", "铁路"), ("铁运", "铁路"), ("班列", "铁路"),
               ("卡航", "卡航"), ("卡派", "卡航"), ("陆运", "卡航"))
MODE_ORDER = ("空派", "卡航", "铁路", "海派")


WEIGHT_TIERS = (("45kg 以下", 0.0, 45.0), ("45–100kg", 45.0, 100.0), ("100kg 及以上", 100.0, float("inf")))

MIN_COUNTRY_SHIPMENTS = 30   
THIN_DAYS_SAMPLES = 20       
PRICE_OUTLIER_RATIO = 2.0    
VALID_DAYS = (0, 200)        




def norm_header(v: Any) -> str:
    return re.sub(r"\s+", "", str(v or ""))


def num(v: Any) -> Optional[float]:
    """数字单元格。飞书 UnformattedValue 下数字多为 int/float,也见过 "1" 这样的字符串。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def to_date(v: Any, year: int) -> Optional[date]:
    """See the collaboration README for environment and data scope."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        
        return EXCEL_EPOCH + timedelta(days=int(v)) if 30000 < v < 80000 else None
    s = str(v).strip()
    m = re.match(r"^(\d{4})\s*[/\-.年]\s*(\d{1,2})\s*[/\-.月]\s*(\d{1,2})", s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.match(r"^(\d{1,2})\s*[月/.]\s*(\d{1,2})", s)
        if not m:
            return None
        y, mo, d = year, int(m.group(1)), int(m.group(2))
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def parse_channel(channel: str) -> Tuple[Optional[str], Optional[str]]:
    """「英国空派」→(英国, 空派)。认不出的那一半给 None。"""
    s = channel or ""
    country = next((c for k, c in COUNTRIES if s.startswith(k)), None)
    if country is None:
        country = next((c for k, c in COUNTRIES if k in s), None)
    mode = next((m for k, m in MODE_TOKENS if k in s), None)
    return country, mode


def tax_of(ops_channel: str, ops_tax: str) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    if "PVA" in (ops_channel or "").upper():
        return "递延"
    t = (ops_tax or "").strip()
    return "包税" if t == "是" else ("不包税" if t == "否" else None)




def _header_map(rows: Sequence[Sequence[Any]], spec: Dict[str, Tuple[str, ...]],
                fallback: Dict[str, int] = None) -> Tuple[Optional[int], Dict[str, int]]:
    """在前 8 行里找含「货件号」的那一行当表头,返回 (表头行号, {字段: 列号})。"""
    for i, row in enumerate(rows[:8]):
        cells = [norm_header(c) for c in row]
        if "货件号" not in cells:
            continue
        cols: Dict[str, int] = {}
        for key, names in spec.items():
            for name in names:
                if name in cells:
                    cols[key] = cells.index(name)
                    break
        for key, idx in (fallback or {}).items():
            if key not in cols and idx < len(cells) and not cells[idx]:
                cols[key] = idx
        return i, cols
    return None, {}


def _cell(row: Sequence[Any], cols: Dict[str, int], key: str) -> Any:
    idx = cols.get(key)
    return row[idx] if idx is not None and idx < len(row) else None


def _fba(v: Any) -> str:
    s = str(v or "").strip().upper()
    return s if s.startswith("FBA") else ""


def parse_shipment_sheet(rows: Sequence[Sequence[Any]], year: int, sheet: str = "") -> List[Dict[str, Any]]:
    """物流表的一个月份工作表 → 发货行。表头找不到就返回空(并由调用方记一条待补)。"""
    head, cols = _header_map(rows, SHIP_HEADERS, SHIP_FALLBACK)
    if head is None:
        return []
    out = []
    for row in rows[head + 1:]:
        carrier_raw = text(_cell(row, cols, "carrier"))
        channel = text(_cell(row, cols, "channel"))
        fba = _fba(_cell(row, cols, "fba"))
        if not (fba or (carrier_raw and channel)):
            continue                      
        ship = to_date(_cell(row, cols, "ship_date"), year)
        sign_raw = _cell(row, cols, "sign_date")
        sign = to_date(sign_raw, year)
        sign_text = "" if sign else text(sign_raw)
        kg = num(_cell(row, cols, "kg"))
        kg = kg if kg and kg > 0 else None
        fee = num(_cell(row, cols, "fee"))
        if not (fee and fee > 0):
            
            up = num(_cell(row, cols, "unit_price"))
            fee = kg * up + (num(_cell(row, cols, "extra_fee")) or 0.0) if kg and up else None
        days = (sign - ship).days if sign and ship else None
        
        bad_days = days is not None and not (VALID_DAYS[0] < days < VALID_DAYS[1])
        if bad_days:
            days = None
        country, mode = parse_channel(channel)
        out.append({
            "sheet": sheet,
            "fba": fba,
            "carrier": canonical_carrier(carrier_raw) or "未填",
            "carrier_raw": carrier_raw or "未填",
            "channel": channel,
            "country": country,
            "mode": mode,
            "ship_date": ship,
            "sign_date": sign,
            "sign_text": sign_text,
            "days": days,
            "bad_days": bad_days,
            "kg": kg,
            "fee": fee if fee and fee > 0 else None,
        })
    return out


def _check_book(sheets: Sequence[Dict[str, Any]], spec: Dict[str, Tuple[str, ...]],
                required: Sequence[str], fallback: Dict[str, int] = None):
    """逐个工作表定位表头,返回 [(工作表, 能不能解析)] 和问题清单。

    问题两种:整张找不到「货件号」表头(这张不解析);表头在、但必需列缺了(照常解析,报缺哪列)。
    「找不到表头」只看前 8 行有没有「货件号」,**不看解析出几行** —— 10–12 月的表
    建好了表头、还没填数据,解析出 0 行是正常的,不能每年报三条「缺表头」。
    """
    usable, problems = [], []
    for s in sheets:
        values = s.get("values") or []
        title = s.get("title") or ""
        head, cols = _header_map(values, spec, fallback)
        if head is None:
            if any(any(c not in (None, "") for c in r) for r in values):
                problems.append({"sheet": title, "missing": ["货件号"], "skipped": True})
            continue
        lack = [spec[k][0] for k in required if k not in cols]
        if lack:
            problems.append({"sheet": title, "missing": lack, "skipped": False})
        usable.append(s)
    return usable, problems


def parse_shipment_book(sheets: Sequence[Dict[str, Any]], year: int
                        ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """物流表全部月份工作表 → (发货行, 表头问题)。"""
    usable, problems = _check_book(sheets, SHIP_HEADERS, SHIP_REQUIRED, SHIP_FALLBACK)
    ships: List[Dict[str, Any]] = []
    for s in usable:
        ships.extend(parse_shipment_sheet(s["values"], year, s.get("title") or ""))
    return ships, problems


def parse_ops_book(sheets: Sequence[Dict[str, Any]], year: int
                   ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """运营表全部月份工作表 → (运营行, 表头问题)。"""
    usable, problems = _check_book(sheets, OPS_HEADERS, OPS_REQUIRED)
    return [o for s in usable for o in parse_ops_sheet(s["values"], year)], problems


def parse_ops_sheet(rows: Sequence[Sequence[Any]], year: int) -> List[Dict[str, Any]]:
    head, cols = _header_map(rows, OPS_HEADERS)
    if head is None:
        return []
    out = []
    for row in rows[head + 1:]:
        fba = _fba(_cell(row, cols, "fba"))
        if not fba:
            continue
        channel = text(_cell(row, cols, "channel"))
        out.append({
            "fba": fba,
            "carrier": text(_cell(row, cols, "carrier")),
            "channel": channel,
            "tax": tax_of(channel, text(_cell(row, cols, "tax"))),
            "wh_shipped": to_date(_cell(row, cols, "wh_ship_date"), year) is not None,
        })
    return out


def merge_tax(ships: List[Dict[str, Any]], ops: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按货件号把运营表的税务口径挂到发货行上,返回 {货件号: 运营行}(同号取第一行)。"""
    by_fba: Dict[str, Dict[str, Any]] = {}
    for o in ops:
        by_fba.setdefault(o["fba"], o)
    for s in ships:
        o = by_fba.get(s["fba"]) if s["fba"] else None
        s["tax"] = o["tax"] if o else None
        s["ops_carrier"] = o["carrier"] if o else ""
    return by_fba




def pct(values: Sequence[float], p: float) -> Optional[float]:
    """最近秩百分位 —— 返回的永远是某一票的真实天数,不插值出 12.5 天这种没人经历过的数。"""
    if not values:
        return None
    xs = sorted(values)
    return xs[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))]


def _r1(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 1)


def weighted_ykg(rows: Iterable[Dict[str, Any]]) -> Optional[float]:
    """See the collaboration README for environment and data scope."""
    pairs = [(r["fee"], r["kg"]) for r in rows if r["fee"] and r["kg"]]
    kg = sum(k for _, k in pairs)
    return round(sum(f for f, _ in pairs) / kg, 1) if kg else None


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    days = [r["days"] for r in rows if r["days"]]
    return {"shipments": len(rows), "days_n": len(days),
            "p50": pct(days, 0.5), "p90": pct(days, 0.9), "ykg": weighted_ykg(rows)}


def _month_key(d: Optional[date]) -> Optional[str]:
    return d.strftime("%Y-%m") if d else None


def _lane(rows: List[Dict[str, Any]], label: str, months: List[str]) -> Dict[str, Any]:
    base = summarize(rows)
    n = len(rows)
    carriers = []
    for name, cnt in Counter(r["carrier"] for r in rows).most_common():
        cr = [r for r in rows if r["carrier"] == name]
        merged = Counter(r["carrier_raw"] for r in cr if r["carrier_raw"] != name)
        carriers.append(dict(summarize(cr), name=name, share=round(cnt / n * 100),
                             merged_from=dict(merged), price_flag=False))
    
    main = carriers[0]
    if main["ykg"] and main["shipments"] >= THIN_DAYS_SAMPLES:
        for c in carriers[1:]:
            if c["ykg"] and not (main["ykg"] / PRICE_OUTLIER_RATIO <= c["ykg"] <= main["ykg"] * PRICE_OUTLIER_RATIO):
                c["price_flag"] = True
    tiers = []
    for tl, lo, hi in WEIGHT_TIERS:
        vals = [r["fee"] / r["kg"] for r in rows if r["fee"] and r["kg"] and lo <= r["kg"] < hi]
        tiers.append({"label": tl, "shipments": len(vals), "ykg": _r1(pct(vals, 0.5))})
    taxes = []
    for tx in ("递延", "包税", "不包税"):
        tr = [r for r in rows if r.get("tax") == tx]
        if tr:
            taxes.append(dict(summarize(tr), tax=tx))
    monthly = []
    for mk in months:
        mr = [r for r in rows if _month_key(r["ship_date"]) == mk]
        days = [r["days"] for r in mr if r["days"]]
        monthly.append({"month": mk, "shipments": len(mr),
                        "signed": sum(1 for r in mr if r["sign_date"]),
                        "days_n": len(days), "p50": pct(days, 0.5),
                        "ykg": weighted_ykg(mr)})
    return dict(base, label=label, carriers=carriers, tiers=tiers, taxes=taxes, monthly=monthly,
                signed=sum(1 for r in rows if r["sign_date"]),
                sign_text=sum(1 for r in rows if r["sign_text"]),
                unsigned=sum(1 for r in rows if not r["sign_date"] and not r["sign_text"]))


def _mode_rank(mode: Optional[str]) -> int:
    return MODE_ORDER.index(mode) if mode in MODE_ORDER else len(MODE_ORDER)


def _country_block(key: str, label: str, rows: List[Dict[str, Any]], months: List[str],
                   *, split_by_country: bool) -> Dict[str, Any]:
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[(r["country"], r["mode"])].append(r)
    order = sorted(groups, key=lambda k: (-len(groups[k]) if split_by_country else 0,
                                          _mode_rank(k[1]), k[0]))
    lanes = []
    for country, mode in order:
        lab = f"{country}·{mode}" if split_by_country else mode
        lanes.append(dict(_lane(groups[(country, mode)], lab, months), country=country, mode=mode))
    return {
        "key": key, "label": label,
        "shipments": len(rows),
        "kg": round(sum(r["kg"] for r in rows if r["kg"])),
        "fee": round(sum(r["fee"] for r in rows if r["fee"])),
        "ykg": weighted_ykg(rows),
        "signed": sum(1 for r in rows if r["sign_date"]),
        "sign_text": sum(1 for r in rows if r["sign_text"]),
        "unsigned": sum(1 for r in rows if not r["sign_date"] and not r["sign_text"]),
        "countries": sorted({r["country"] for r in rows}) if split_by_country else [label],
        "lanes": lanes,
    }


def build_overview(ships: List[Dict[str, Any]], ops_by_fba: Dict[str, Dict[str, Any]],
                   sheet_problems: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """发货行(已 merge_tax)→ 页面要的整份数据。sheet_problems = {表名: _check_book 的问题清单}。"""
    ok = [r for r in ships if r["country"] and r["mode"]]
    months = sorted({mk for mk in (_month_key(r["ship_date"]) for r in ok) if mk})
    per_country: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in ok:
        per_country[r["country"]].append(r)
    big = sorted((c for c, rs in per_country.items() if len(rs) >= MIN_COUNTRY_SHIPMENTS),
                 key=lambda c: -len(per_country[c]))
    blocks = [_country_block(c, c, per_country[c], months, split_by_country=False) for c in big]
    small = [r for c, rs in per_country.items() if c not in big for r in rs]
    if small:
        blocks.append(_country_block("其它", "其它", small, months, split_by_country=True))
    return {"months": months, "countries": blocks,
            "shipments": len(ships), "recognized": len(ok),
            "issues": sheet_issues(sheet_problems or {}) + build_issues(ships, ops_by_fba, blocks)}


def sheet_issues(sheet_problems: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """表头问题 → 「数据待补」。放在最前面:它们会让整月数据缺失或算错。"""
    out = []
    for book, problems in sheet_problems.items():
        skipped = [p["sheet"] for p in problems if p["skipped"]]
        if skipped:
            out.append({"code": "header_missing", "title": f"{book}有工作表找不到表头",
                        "count": len(skipped), "unit": "个工作表",
                        "detail": "、".join(skipped) + "(前 8 行里没有「货件号」这一格)",
                        "impact": "这些月份整张没进统计。"})
        lacking = [p for p in problems if not p["skipped"]]
        if lacking:
            out.append({"code": "columns_missing", "title": f"{book}有月份找不到必需的列",
                        "count": len(lacking), "unit": "个工作表",
                        "detail": "、".join(f"{p['sheet']}缺「{'」「'.join(p['missing'])}」" for p in lacking),
                        "impact": "多半是表头被改了名。缺签收日期整月会算成在途,缺计费重或运费整月没有单价。"})
    return out


def build_issues(ships: List[Dict[str, Any]], ops_by_fba: Dict[str, Dict[str, Any]],
                 blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """两张表里要回源头改的地方。只列条数大于 0 的。"""
    issues = []

    def add(code, title, count, detail, impact):
        if count:
            issues.append({"code": code, "title": title, "count": count, "unit": "票",
                           "detail": detail, "impact": impact})

    st = [r for r in ships if r["sign_text"]]
    top = Counter((r["carrier"], (r["country"] or "") + (r["mode"] or "")) for r in st).most_common(4)
    words = "、".join(f"「{w}」" for w, _ in Counter(r["sign_text"] for r in st).most_common(2))
    add("sign_text", "签收栏写了字、没有日期", len(st),
        f"多为{words};" + "、".join(f"{a} {b} {n} 票" for (a, b), n in top),
        "这些票货已经到了,但算不出时效,时效样本会偏少。")

    mism = Counter()
    for r in ships:
        oc = canonical_carrier(r.get("ops_carrier") or "")
        if oc and r["carrier"] != "未填" and oc not in r["carrier"] and r["carrier"] not in oc:
            mism[(r["ops_carrier"], r["carrier"])] += 1
    add("carrier_mismatch", "两张表的货代对不上", sum(mism.values()),
        "、".join(f"运营表写「{a}」、物流表是「{b}」{n} 票" for (a, b), n in mism.most_common(4)),
        "统计按物流表的货代算;运营表那一格多半是填错了列。")

    flagged = []
    for b in blocks:
        for ln in b["lanes"]:
            main = ln["carriers"][0]
            for c in ln["carriers"]:
                if c["price_flag"]:
                    flagged.append((c, ln, main))
    add("price_outlier", "渠道和单价对不上", sum(c["shipments"] for c, _, _ in flagged),
        "、".join(f"{c['name']} · {ln['country']}{ln['mode']} {c['shipments']} 票 {c['ykg']} 元/kg"
                 f"(同方式主力 {main['name']} {main['ykg']})" for c, ln, main in flagged[:4]),
        "多半是渠道填错了;这些票会把所在方式的单价拉偏。")

    fbas = {r["fba"] for r in ships if r["fba"]}
    only_ship = sum(1 for r in ships if r["fba"] and r["fba"] not in ops_by_fba)
    only_ops = sum(1 for f, o in ops_by_fba.items() if o["wh_shipped"] and f not in fbas)
    add("fba_unmatched", "两张表对不上的货件号", only_ship + only_ops,
        f"物流表有、运营表没有 {only_ship} 票;运营表写了仓库已发货、物流表没有 {only_ops} 票",
        "物流表有、运营表没有的票拿不到包税 / 递延口径。")

    alias = Counter(r["carrier_raw"] for r in ships if r["carrier_raw"] != r["carrier"])
    add("carrier_alias", "货代还在用旧名", sum(alias.values()),
        "、".join(f"「{k}」{n} 票(现名 {canonical_carrier(k)})" for k, n in alias.most_common()),
        "页面已按现名合并显示;源表改过来以后这条会消失。")

    bd = [r for r in ships if r.get("bad_days")]
    top = Counter((r["carrier"], (r["country"] or "") + (r["mode"] or "")) for r in bd).most_common(3)
    add("bad_days", "签收日和发货日对不上", len(bd),
        "签收早于发货,或者隔了 200 天以上;" + "、".join(f"{a} {b} {n} 票" for (a, b), n in top),
        "多半是年份或月份打错了;这些票不进时效统计。")

    bad = [r for r in ships if not (r["country"] and r["mode"])]
    add("channel_unknown", "认不出国家或运输方式的渠道", len(bad),
        "、".join(f"「{k or '空'}」{n} 票" for k, n in Counter(r["channel"] for r in bad).most_common(4)),
        "这些票不进任何统计。")

    no_kg = sum(1 for r in ships if r["country"] and r["mode"] and not (r["kg"] and r["fee"]))
    add("fee_missing", "没有计费重或运费", no_kg, "按表里的「实际计费重量」「实际物流费」判断",
        "这些票不进单价统计,时效照算。")
    return issues
