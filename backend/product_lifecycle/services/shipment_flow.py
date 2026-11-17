
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

TABLE = "`仓库出货数据`"


DATA_START = "2026-05-01"


WEIGHT_MIN, WEIGHT_MAX = 0.0, 100000.0


CARRIER_ALIAS = {"袋你飞": "袋数"}


_MODES = ("空派", "卡航", "海派", "海运", "铁路", "空运", "快递")





_COUNTRIES = (("澳大利亚", "澳洲"), ("澳洲", "澳洲"), ("英国", "英国"), ("UK", "英国"),
              ("德国", "德国"), ("加拿大", "加拿大"), ("法国", "法国"),
              ("意大利", "意大利"), ("西班牙", "西班牙"), ("罗马尼亚", "罗马尼亚"))


def country_of(raw: str) -> str:
    for k, v in _COUNTRIES:
        if k in raw:
            return v
    return ""


def _split_tails(s: str, carrier: str) -> List[str]:
    """把一个带承运商前缀的写法,拆出它所有可能的「后半段」。

    两种前缀形态都要处理:
      「鼎宸-海派-UK-35P …」  用 '-' 分段,逐段右移
      「八稳澳洲空派-澳大利亚空派(包税)」 前缀和后面没有分隔符,先按承运商名剥
    """
    out: List[str] = []
    parts = s.split("-")
    for i in range(1, len(parts)):
        t = "-".join(parts[i:]).strip()
        if t:
            out.append(t)
    if s.startswith(carrier):
        rest = s[len(carrier):].lstrip("-").strip()
        if rest:
            out.append(rest)
            rp = rest.split("-")
            for i in range(1, len(rp)):
                t = "-".join(rp[i:]).strip()
                if t:
                    out.append(t)
    return out


def build_index(conn) -> Dict[str, Any]:
    """从数据本身建归一索引 —— 承运商名单、后缀索引、运输方式独家表。

    ★ 全部来自库里的真实取值,**不写死任何映射**。运营新增一家货代、
      改一次命名规范,这里自动跟上;写死的话下次改名就悄悄归到「待认领」。
    """
    carriers = [r[0] for r in conn.execute(text(
        "SELECT DISTINCT carrier FROM logistics_plan WHERE carrier IS NOT NULL "
        "AND carrier <> ''")) if r[0]]
    known = sorted(set(carriers) | set(CARRIER_ALIAS), key=len, reverse=True)

    raws = [(r[0], int(r[1])) for r in conn.execute(text(f"""
        SELECT `发货渠道`, COUNT(*) FROM {TABLE}
         WHERE `发货渠道` IS NOT NULL AND `发货渠道` <> ''
         GROUP BY `发货渠道`"""))]

    def head(s: str) -> Optional[str]:
        for k in known:
            if s.startswith(k):
                return CARRIER_ALIAS.get(k, k)
        return None

    tail_index: Dict[str, set] = defaultdict(set)
    for s, _n in raws:
        cr = head(s)
        if not cr:
            continue
        for k in known:
            if s.startswith(k):
                for t in _split_tails(s, k):
                    tail_index[t].add(cr)
                break

    
    
    lane_carriers: Dict[str, set] = defaultdict(set)
    for cr, ch in conn.execute(text(
            "SELECT carrier, channel FROM logistics_plan "
            "WHERE carrier <> '' AND channel <> ''")):
        lane = f"{country_of(ch or '')}{mode_of(ch or '')}"
        if lane:
            lane_carriers[lane].add(cr)

    return {"known": known, "tail": {k: v for k, v in tail_index.items()},
            "lane_carriers": {k: v for k, v in lane_carriers.items()}}


def mode_of(raw: str) -> str:
    for m in _MODES:
        if m in raw:
            return "海派" if m == "海运" else ("空派" if m == "空运" else m)
    return ""


def normalize(raw: str, index: Dict[str, Any]) -> Dict[str, str]:
    """一个原始写法 → {carrier, mode, confidence, evidence}。认不出就 unknown,不猜。"""
    s = (raw or "").strip()
    if not s:
        return {"carrier": "", "mode": "", "confidence": "missing",
                "evidence": "这一行没有填发货渠道"}
    for k in index["known"]:
        if s.startswith(k):
            return {"carrier": CARRIER_ALIAS.get(k, k), "mode": mode_of(s),
                    "confidence": "direct", "evidence": "写法自带承运商前缀"}
    hit = index["tail"].get(s)
    if hit and len(hit) == 1:
        cr = next(iter(hit))
        return {"carrier": cr, "mode": mode_of(s), "confidence": "suffix",
                "evidence": f"与「{cr}-…-{s}」是同一个渠道名"}
    m, ctry = mode_of(s), country_of(s)
    lane = f"{ctry}{m}"
    owners = index["lane_carriers"].get(lane) or set()
    if lane and len(owners) == 1:
        cr = next(iter(owners))
        return {"carrier": cr, "mode": m, "confidence": "single_carrier",
                "evidence": f"logistics_plan 里「{lane}」历史上只有 {cr} 做过"
                            f"(弱证据,运营可改)"}
    return {"carrier": "", "mode": m, "confidence": "unknown",
            "evidence": (f"「{lane}」有 {len(owners)} 家做过,定不了" if owners
                         else "找不到承运商线索,等运营认领")}


_GROUP_SCOPES = _COUNTRIES + (("欧洲", "欧洲"), ("EU", "欧洲"), ("美国", "美国"), ("日本", "日本"))
_GROUP_TERMS = re.compile(r"不包税|不含税|自税|包税|含税|递延|PVA(?![A-Za-z0-9])|普货|带电|快递派|卡派|快递", re.I)


def _group_scopes(value: str) -> list[str]:
    found = set()
    for token, label in _GROUP_SCOPES:
        pattern = rf"(?<![A-Za-z]){token}(?![A-Za-z])" if token.isascii() else re.escape(token)
        if re.search(pattern, value, re.I):
            found.add(label)
    return sorted(found)


def _group_terms(value: str) -> tuple[str, list[str]]:
    terms = []

    def remove(match):
        if value[max(0, match.start() - 2):match.start()] in {"不接", "不收", "不含", "不可"}:
            return match.group()
        terms.append(match.group().upper() if match.group().isascii() else match.group())
        return ""

    rest = _GROUP_TERMS.sub(remove, value)
    rest = re.sub(r"\(\s*\)", "", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" -")
    return rest, sorted(set(terms))


def _without_group_scope(value: str) -> str:
    for token, _ in _GROUP_SCOPES:
        pattern = rf"(?<![A-Za-z]){token}(?![A-Za-z])" if token.isascii() else re.escape(token)
        value = re.sub(pattern, "", value, flags=re.I)
    return value


def _group_name(raw: str, carrier: str) -> tuple[str, list[str], list[str]]:
    """Only erase cosmetic/repeated classification text, never route codes or conditions."""
    value = unicodedata.normalize("NFKC", raw).replace("澳大利亚", "澳洲")
    value = re.sub(r"\s+", " ", value).strip()
    prefixes = sorted({carrier} | {alias for alias, name in CARRIER_ALIAS.items() if name == carrier}, key=len, reverse=True)
    for prefix in prefixes:
        if prefix and value.startswith(prefix):
            value = value[len(prefix):].lstrip(" -")
            break
    scopes = _group_scopes(value)
    extra_terms = []
    
    
    while "-" in value:
        head, tail = value.split("-", 1)
        if not mode_of(head):
            break
        head_scopes = _group_scopes(head)
        if head_scopes and head_scopes != _group_scopes(tail):
            break
        rest, terms = _group_terms(head)
        rest = _without_group_scope(rest)
        for token in _MODES:
            rest = rest.replace(token, "")
        if rest.strip(" ()"):
            break
        extra_terms.extend(terms)
        value = tail.strip()
    base, terms = _group_terms(value)
    return base, sorted(set(terms + extra_terms)), scopes


def group_channels(channels: list[dict]) -> list[dict]:
    """Read-only display groups; original channel rows and per-ticket totals stay intact."""
    entries, explicit_modes = [], defaultdict(set)
    for row in channels:
        base, terms, scopes = _group_name(row["raw"], row.get("carrier") or "")
        signature = (row.get("carrier") or "", tuple(scopes), base.casefold(), tuple(terms))
        entry = {"row": row, "base": base, "terms": terms, "scopes": scopes, "signature": signature, "mode": row.get("mode") or ""}
        entries.append(entry)
        if entry["mode"] and row.get("confidence") in {"direct", "suffix"}:
            explicit_modes[signature].add(entry["mode"])
    groups = {}
    for entry in entries:
        row, terms, scopes = entry["row"], entry["terms"], entry["scopes"]
        mode = entry["mode"]
        inferred = not mode and len(explicit_modes[entry["signature"]]) == 1
        if inferred:
            mode = next(iter(explicit_modes[entry["signature"]]))
        reasons = []
        if not row.get("carrier"):
            reasons.append("物流商待认领")
        if row.get("confidence") not in {"direct", "suffix"}:
            reasons.append("物流商归属证据不足")
        if len(scopes) != 1:
            reasons.append("国家/区域未注明" if not scopes else "涉及多个国家/区域")
        if not mode:
            reasons.append("运输方式未注明")
        detail = _without_group_scope(entry["base"])
        for token in _MODES:
            detail = detail.replace(token, "")
        if not detail.strip(" -()") and not (set(terms) & {"包税", "含税", "不包税", "不含税", "自税", "递延"} and set(terms) & {"卡派", "快递派", "快递"}):
            reasons.append("具体线路或派送方式未注明")
        if set(terms) & {"包税", "含税"} and set(terms) & {"不包税", "不含税", "自税", "递延", "PVA"}:
            reasons.append("税制描述需核实")
        key = (*entry["signature"], mode)
        
        if row.get("confidence") not in {"direct", "suffix"}:
            key += (row["raw"],)
        group = groups.setdefault(key, {
            "carrier": row.get("carrier") or "", "country": " / ".join(scopes), "mode": mode,
            "channel": " · ".join(filter(None, [entry["base"], *terms])) or row["raw"],
            "tax": " / ".join(t for t in terms if t in {"包税", "含税", "不包税", "不含税", "自税", "递延", "PVA"}),
            "delivery": " / ".join(t for t in terms if t in {"卡派", "快递派", "快递"}),
            "needs_review": False, "review_reasons": [], "tickets": 0, "qty": 0, "weight": 0.0, "weight_missing": 0, "aliases": [],
        })
        group["needs_review"] = group["needs_review"] or bool(reasons)
        group["review_reasons"] = sorted(set(group["review_reasons"]) | set(reasons))
        for metric in ("tickets", "qty", "weight"):
            group[metric] += row.get(metric) or 0
        group["weight_missing"] += row.get("weight_missing", row["tickets"] if row.get("weight") is None else 0)
        group["aliases"].append({**row, "mode_inferred": mode if inferred else ""})
    return sorted(groups.values(), key=lambda g: (g["needs_review"], g["carrier"], g["country"], g["mode"], -g["tickets"], g["channel"]))


def _rows(conn, since: Optional[str], until: Optional[str]) -> List[Dict[str, Any]]:
    """按票取数 —— 重量在这一层就去重,不给调用方按行 SUM 的机会。

    ★ MAX(总重量) 而不是 SUM:同一票的每个 SKU 行重量是同一个值(见模块注释坑①)。
      只算落在合理区间内的,把 -2^31 那批哨兵值挡在外面。
    """
    where = ["`审批编号` IS NOT NULL", "`审批编号` <> ''"]
    params: Dict[str, Any] = {}
    if since:
        where.append("`数据日期` >= :since")
        params["since"] = since
    if until:
        where.append("`数据日期` <= :until")
        params["until"] = until
    sql = f"""
        SELECT `审批编号` ticket,
               MAX(`数据日期`) ship_date,
               MAX(`发货渠道`) channel_raw,
               MAX(`营销小组`) team,
               MAX(`发货人`) shipper,
               MAX(`店铺`) shop,
               COUNT(*) sku_lines,
               SUM(COALESCE(`实际发货数量`, 0)) qty,
               MAX(CASE WHEN `总重量` BETWEEN :wmin AND :wmax
                        THEN `总重量` END) weight
          FROM {TABLE}
         WHERE {' AND '.join(where)}
         GROUP BY `审批编号`
    """
    params.update({"wmin": WEIGHT_MIN, "wmax": WEIGHT_MAX})
    return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def flow_summary(engine, *, since: Optional[str] = DATA_START,
                 until: Optional[str] = None) -> Dict[str, Any]:
    """发货流向汇总。返回覆盖率、小组×承运商矩阵、渠道明细、待认领清单。"""
    with engine.connect() as conn:
        index = build_index(conn)
        tickets = _rows(conn, since, until)
        cov = conn.execute(text(f"""
            SELECT DATE_FORMAT(`数据日期`, '%Y-%m') ym, COUNT(*) rows_n,
                   SUM(`发货渠道` IS NOT NULL AND `发货渠道` <> '') with_ch
              FROM {TABLE} WHERE `数据日期` IS NOT NULL
             GROUP BY ym ORDER BY ym""")).mappings().all()

    matrix: Dict[Tuple[str, str], Dict[str, Any]] = {}
    channels: Dict[str, Dict[str, Any]] = {}
    unresolved: Dict[str, Dict[str, Any]] = {}
    stat = defaultdict(int)

    for t in tickets:
        info = normalize(t.get("channel_raw") or "", index)
        stat[info["confidence"]] += 1
        team = (t.get("team") or "").strip() or "(未填小组)"
        
        
        
        carrier = (info["carrier"] or
                   ("未填渠道" if info["confidence"] == "missing" else "待认领"))
        qty = int(t.get("qty") or 0)
        wt = float(t["weight"]) if t.get("weight") is not None else 0.0

        cell = matrix.setdefault((team, carrier),
                                 {"team": team, "carrier": carrier,
                                  "tickets": 0, "qty": 0, "weight": 0.0})
        cell["tickets"] += 1
        cell["qty"] += qty
        cell["weight"] += wt

        raw = (t.get("channel_raw") or "").strip()
        if raw:
            ch = channels.setdefault(raw, {
                "raw": raw, "carrier": info["carrier"], "mode": info["mode"],
                "confidence": info["confidence"], "evidence": info["evidence"],
                "tickets": 0, "qty": 0, "weight": 0.0, "weight_missing": 0})
            ch["tickets"] += 1
            ch["qty"] += qty
            ch["weight"] += wt
            ch["weight_missing"] += int(t.get("weight") is None)
            if info["confidence"] in ("unknown", "single_carrier"):
                unresolved[raw] = ch

    return {
        "since": since, "until": until,
        "tickets": len(tickets),
        "qty": sum(int(t.get("qty") or 0) for t in tickets),
        "weight": round(sum(float(t["weight"]) for t in tickets
                            if t.get("weight") is not None), 1),
        "weight_missing": sum(1 for t in tickets if t.get("weight") is None),
        "confidence": dict(stat),
        "matrix": sorted(matrix.values(),
                         key=lambda x: (x["team"], -x["tickets"])),
        "channels": sorted(channels.values(), key=lambda x: -x["tickets"]),
        "channel_groups": group_channels(list(channels.values())),
        "unresolved": sorted(unresolved.values(), key=lambda x: -x["tickets"]),
        "coverage": [{"month": c["ym"], "rows": int(c["rows_n"]),
                      "with_channel": int(c["with_ch"] or 0),
                      "pct": round(100.0 * float(c["with_ch"] or 0)
                                   / max(float(c["rows_n"]), 1))}
                     for c in cov],
        "caveats": [
            "重量按「审批编号」去重后汇总 —— 原表把整票重量重复写在每个 SKU 行上,"
            "按行加会虚高约 18 倍。",
            f"发货渠道字段 2026-05 才开始填,默认从 {DATA_START} 起统计;"
            "再往前是空的,不是没发货。",
            "承运商归一只用证据:自带前缀 / 同名后缀 / 该运输方式独家。"
            "都不成立的标「待认领」,不猜。",
        ],
    }
