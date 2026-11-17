"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import statistics
import csv
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

MONTH_LABELS = ["1月", "2月", "3月", "4月", "5月", "6月",
                "7月", "8月", "9月", "10月", "11月", "12月"]


SITE_LABELS = {"GB": "英国", "DE": "德国", "FR": "法国", "ES": "西班牙",
               "IT": "意大利", "US": "美国", "CA": "加拿大", "AU": "澳大利亚",
               "NL": "荷兰", "SE": "瑞典", "PL": "波兰", "BE": "比利时"}

_FILENAME_RE = re.compile(
    r"^(?P<site>[A-Z]{2})-Market-(?P<keyword>.+?)-(?P<window>Last-\d+-days)-(?P<id>\d+)\.xlsx$"
)

MAPPING_FILENAMES = (
    "产品市场映射.xlsx",
    "产品市场映射.csv",
    "_product_market_mapping.xlsx",
    "_product_market_mapping.csv",
)

_MAPPING_HEADERS = {
    "site": {"站点", "site", "marketplace"},
    "asin": {"asin"},
    "local_sku": {"本地sku", "local_sku", "localsku"},
    "keyword": {"市场词", "关键词", "keyword", "market_keyword"},
    "note": {"备注", "note"},
}



DISTRIBUTION_SHEETS = (
    "品牌集中度",
    "卖家集中度",
    "卖家类型分布",
    "A+视频分布",
    "卖家所属地分布",
    "上架时间分布",
    "上架趋势分布",
    "评分数分布",
    "评分值分布",
    "价格分布",
)


@dataclass
class MarketFile:
    path: str
    site: str
    keyword: str
    window: str
    file_id: str
    mtime: float


@dataclass
class ProductMarketMapping:
    site: str
    asin: str
    local_sku: str
    keyword: str
    note: str = ""


def parse_filename(name: str) -> Optional[Dict[str, str]]:
    m = _FILENAME_RE.match(name)
    if not m:
        return None
    d = m.groupdict()
    d["keyword"] = d["keyword"].replace("_", " ")
    return d


def list_market_files(root: str) -> List[MarketFile]:
    """扫共享盘。目录不可达时返回空列表,由调用方向前端说明,不抛栈。"""
    out: List[MarketFile] = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for name in names:
        if not name.lower().endswith(".xlsx") or name.startswith("~$"):
            continue
        meta = parse_filename(name)
        if not meta:
            continue
        full = os.path.join(root, name)
        try:
            mtime = os.path.getmtime(full)
        except OSError:
            mtime = 0.0
        out.append(MarketFile(path=full, site=meta["site"], keyword=meta["keyword"],
                              window=meta["window"], file_id=meta["id"], mtime=mtime))
    out.sort(key=lambda f: (f.site, f.keyword))
    return out


def _to_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f


def _month_key(raw: Any) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    s = str(raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", s):
        return s
    if re.fullmatch(r"\d{6}", s):
        return f"{s[:4]}-{s[4:]}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", s):
        return s[:7]
    return None


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _json_value(value: Any) -> Any:
    """把工作簿单元格收敛成 JSON 可返回的标量。"""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _sheet_table(ws, limit: Optional[int] = None) -> Dict[str, Any]:
    rows = ws.iter_rows(values_only=True)
    raw_headers = next(rows, None) or ()
    headers = [_clean_text(v) or f"列{i + 1}" for i, v in enumerate(raw_headers)]
    data: List[Dict[str, Any]] = []
    for raw in rows:
        if not raw or not any(v is not None and _clean_text(v) for v in raw):
            continue
        data.append({
            header: _json_value(raw[i] if i < len(raw) else None)
            for i, header in enumerate(headers)
        })
        if limit is not None and len(data) >= limit:
            break
    return {"columns": headers, "rows": data}


def _canonical_mapping_row(row: Dict[str, Any]) -> Optional[ProductMarketMapping]:
    lowered = {_clean_text(k).lower(): _clean_text(v) for k, v in row.items()}

    def take(field: str) -> str:
        for alias in _MAPPING_HEADERS[field]:
            if alias.lower() in lowered:
                return lowered[alias.lower()]
        return ""

    site = take("site").upper()
    if site == "UK":
        site = "GB"
    keyword = take("keyword")
    asin = take("asin").upper()
    local_sku = take("local_sku").upper()
    if not site or not keyword or (not asin and not local_sku):
        return None
    return ProductMarketMapping(
        site=site,
        asin=asin,
        local_sku=local_sku,
        keyword=keyword,
        note=take("note"),
    )


def load_product_mappings(root: str) -> Dict[str, Any]:
    """读取共享盘根目录下的产品→市场词映射，不存在时返回未配置。"""
    path = next(
        (os.path.join(root, name) for name in MAPPING_FILENAMES
         if os.path.isfile(os.path.join(root, name))),
        "",
    )
    if not path:
        return {"configured": False, "file": "", "rows": []}

    raw_rows: List[Dict[str, Any]] = []
    if path.lower().endswith(".csv"):
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            raw_rows = list(csv.DictReader(handle))
    else:
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb["产品映射"] if "产品映射" in wb.sheetnames else wb.active
            raw_rows = _sheet_table(ws)["rows"]
        finally:
            wb.close()

    mappings = [m for row in raw_rows if (m := _canonical_mapping_row(row))]
    return {"configured": True, "file": os.path.basename(path), "rows": mappings}


def find_product_mapping(
    root: str, site: str, asin: str = "", local_sku: str = ""
) -> Dict[str, Any]:
    """按站点+ASIN优先、站点+本地SKU次之精确匹配。"""
    loaded = load_product_mappings(root)
    normalized_site = _clean_text(site).upper()
    if normalized_site == "UK":
        normalized_site = "GB"
    normalized_asin = _clean_text(asin).upper()
    normalized_sku = _clean_text(local_sku).upper()
    rows: List[ProductMarketMapping] = loaded["rows"]

    hit = next(
        (r for r in rows if r.site == normalized_site and normalized_asin
         and r.asin == normalized_asin),
        None,
    )
    matched_by = "asin" if hit else ""
    if not hit:
        hit = next(
            (r for r in rows if r.site == normalized_site and normalized_sku
             and r.local_sku == normalized_sku),
            None,
        )
        matched_by = "local_sku" if hit else ""

    return {
        "configured": loaded["configured"],
        "file": loaded["file"],
        "matchedBy": matched_by,
        "mapping": ({
            "site": hit.site,
            "asin": hit.asin,
            "localSku": hit.local_sku,
            "keyword": hit.keyword,
            "note": hit.note,
        } if hit else None),
    }


def seasonal_index(series: Dict[str, float]) -> Dict[int, float]:
    """月度季节指数 = 该月历年均值 ÷ 全期均值。样本不足 12 个月时返回空。"""
    if len(series) < 12:
        return {}
    by_month: Dict[int, List[float]] = {}
    for ym, v in series.items():
        by_month.setdefault(int(ym[5:7]), []).append(v)
    overall = statistics.mean(list(series.values()))
    if not overall:
        return {}
    return {m: round(statistics.mean(vs) / overall, 3)
            for m, vs in by_month.items() if vs}


def lead_months(traffic_peak: int, sales_peak: int) -> int:
    """流量峰值领先销量峰值几个月(带符号的最短环形距离)。

    ★ 必须走环形最短路:直接相减会把「7月流量 → 6月销量」算成领先 11 个月,
      实际是销量领先流量 1 个月(返回 -1)。
    """
    diff = (sales_peak - traffic_peak) % 12
    return diff - 12 if diff > 6 else diff


def analyze_file(mf: MarketFile, include_extended: bool = True) -> Dict[str, Any]:
    """解析单个市场文件。openpyxl read_only 流式读,不把整表塞进内存。"""
    from openpyxl import load_workbook

    wb = load_workbook(mf.path, read_only=True, data_only=True)
    traffic: Dict[str, float] = {}
    related: List[str] = []
    sales: Dict[str, float] = {}
    revenue: Dict[str, float] = {}
    overview: Dict[str, Any] = {}
    competitors: Dict[str, Any] = {"columns": [], "rows": []}
    distributions: Dict[str, Any] = {}
    try:
        if "行业需求及趋势" in wb.sheetnames:
            rows = wb["行业需求及趋势"].iter_rows(values_only=True)
            header = next(rows, None) or ()
            related = [str(h).strip() for h in header[1:6] if h]
            for r in rows:
                if not r:
                    continue
                ym = _month_key(r[0])
                v = _to_float(r[1] if len(r) > 1 else None)
                if ym and v is not None:
                    traffic[ym] = v
        if "行业销售趋势" in wb.sheetnames:
            rows = wb["行业销售趋势"].iter_rows(values_only=True)
            next(rows, None)
            for r in rows:
                if not r:
                    continue
                ym = _month_key(r[0])
                if not ym:
                    continue
                v = _to_float(r[1] if len(r) > 1 else None)
                rev = _to_float(r[2] if len(r) > 2 else None)
                if v is not None:
                    sales[ym] = v
                if rev is not None:
                    revenue[ym] = rev
        if "市场分析概况" in wb.sheetnames:
            rows = list(wb["市场分析概况"].iter_rows(values_only=True))
            if len(rows) >= 2:
                head, first = rows[0], rows[1]
                for i, key in enumerate(head or ()):
                    if key and i < len(first):
                        overview[str(key).strip()] = first[i]
        if include_extended and "商品集中度" in wb.sheetnames:
            competitors = _sheet_table(wb["商品集中度"], limit=20)
        if include_extended:
            for sheet_name in DISTRIBUTION_SHEETS:
                if sheet_name in wb.sheetnames:
                    distributions[sheet_name] = _sheet_table(wb[sheet_name])
    finally:
        wb.close()

    ti = seasonal_index(traffic)
    si = seasonal_index(sales)
    tpeak = max(ti, key=ti.get) if ti else None
    speak = max(si, key=si.get) if si else None

    return {
        "site": mf.site,
        "siteLabel": SITE_LABELS.get(mf.site, mf.site),
        "keyword": mf.keyword,
        "mainKeyword": related[0] if related else mf.keyword,
        "relatedKeywords": related[1:],
        "fileId": mf.file_id,
        "window": mf.window,
        "source": {
            "kind": "SellerSprite XLSX",
            "fileName": os.path.basename(mf.path),
            "updatedAt": time.strftime("%Y-%m-%d %H:%M", time.localtime(mf.mtime))
            if mf.mtime else "",
        },
        "overview": {k: (str(v) if v is not None else "") for k, v in overview.items()},
        "traffic": {
            "months": len(traffic),
            "range": [min(traffic), max(traffic)] if traffic else [],
            "index": {str(m): v for m, v in sorted(ti.items())},
            "peakMonth": tpeak,
            "peakLabel": MONTH_LABELS[tpeak - 1] if tpeak else "",
            "series": [{"month": k, "value": traffic[k]} for k in sorted(traffic)],
        },
        "sales": {
            "months": len(sales),
            "range": [min(sales), max(sales)] if sales else [],
            "index": {str(m): v for m, v in sorted(si.items())},
            "peakMonth": speak,
            "peakLabel": MONTH_LABELS[speak - 1] if speak else "",
            "series": [
                {"month": k, "value": sales[k], "revenue": revenue.get(k)}
                for k in sorted(sales)
            ],
        },
        
        "leadMonths": (lead_months(tpeak, speak)
                       if (tpeak and speak) else None),
        "seasonalStrength": (round(max(ti.values()) - min(ti.values()), 2)
                             if ti else None),
        "competitors": competitors,
        "distributions": distributions,
        "capabilities": {
            "marketOverview": bool(overview),
            "searchTrend": bool(traffic),
            "salesTrend": bool(sales),
            "competitors": bool(competitors["rows"]),
            "distributions": list(distributions.keys()),
            "abaRankTrend": False,
            "googleTrend": False,
            "ppcBidTrend": False,
        },
    }
