"""按运营合并一张原生翻页卡片；保留全部异常，不发送纯缺数通知。"""
import json
import re
from datetime import date, timedelta
from urllib.parse import urlencode, urlsplit

from .writer import looks_like_asin

PAGE_SIZE = 10


def clean(value, limit=160):
    return re.sub(r"[\x00-\x1f\x7f<>\[\]\*\_\|]", " ", str(value or ""))[:limit]


def link(route, asin, portal_url):
    parsed = urlsplit(portal_url)
    if (parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username
            and not parsed.password and looks_like_asin(asin) and str(route.get("sid") or "").strip()):
        query = urlencode({"sid": str(route["sid"]), "asin": asin})
        return portal_url.rstrip("/") + "/#/ops-terminal/product?" + query
    return ""


def advice(item):
    """仅按已核实的异常和样本量安排核查顺序，不把单次排名当成趋势。"""
    flags = item["flags"]
    sessions = item.get("sessions")
    previous = item.get("previous_sessions")
    low_sample = sessions is not None and min(previous, sessions) < 100
    if "近3天无销量" in flags:
        follow = ("对照两周广告曝光、点击及自然搜索入口，定位访客减少的来源"
                  if "访客量下降" in flags else "回看无销量日期的实际订单、促销结束及流量变化")
        return f"① 优先核查标出的3天内是否可售、FBA可用库存及购物车归属；② 可售正常后，{follow}。"
    if "转化变差" in flags:
        if "访客量下降" in flags:
            first = "访客和件数/访客同时下降。① 先对照两周广告曝光、点击及自然搜索入口，定位流量损失"
        elif sessions > previous:
            first = "访客增加，但件数/访客下降。① 先对比两周广告搜索词和流量来源，核查新增访客与产品的匹配度"
        else:
            first = "件数/访客下降。① 先对比两周搜索词及广告流量构成，检查流量质量是否变化"
        return first + "；② 再核对购物车归属、到手价与优惠券、近期评价及变体默认选项。"
    if "访客量下降" in flags:
        clue = "销量和访客同步下降" if "销量下降" in flags else "访客量下降"
        sample = "监测周访客不足100，暂不下转化结论。" if low_sample else ""
        return (f"{clue}，先排查流量入口。① 对照两周广告曝光、点击、预算及投放状态；"
                f"② 查看主力词的自然搜索曝光和历史排名，确认下降集中在哪个入口。{sample}")
    if sessions is None:
        return ("销量下降，完整两周访客数据尚未取得。① 回看逐日销量，定位开始下滑的日期；"
                "② 核对该时段库存、可售状态与促销变化，待访客数据齐全后再区分流量或转化问题。")
    if low_sample:
        return ("两周中至少一周访客不足100，暂不下转化结论。① 回看逐日销量和实际订单，判断是否少数日期集中少卖；"
                "② 核对这些日期的库存、购物车归属及促销结束情况。")
    return ("访客和件数/访客均未触发异常阈值。① 回看逐日销量，定位少卖集中在哪几天；"
            "② 对照这些日期的到手价、优惠券及促销变化，检查是否由活动结束或销量波动带来。")


def build_cards(person, start, results, portal_url):
    old = start - timedelta(days=7)
    end = start + timedelta(days=6)
    baseline = f"{old} 至 {start - timedelta(days=1)}"
    monitored = f"{start} 至 {end}"
    entries, notes = [], []
    
    if any(r.get("problem") or r.get("missing_days") or r.get("reports_complete") is False
           or (r.get("checked_count", 0) > 0 and r.get("comparable_count", 0) == 0)
           for r in results):
        return []
    for row in results:
        route = row.get("route") or {}
        name = clean(row["shop"])
        gaps = row.get("traffic_gaps") or []
        if "checked_count" in row:
            notes.append(f"{name}：共核查{row['checked_count']}条，{row['comparable_count']}条访客数据完整，{len(gaps)}条缺失。")
        for item in row.get("alerts", []):
            asin = item["asin"]
            url = link(route, asin, portal_url)
            label = f"[{asin}]({url})" if url else clean(asin)
            metrics = []
            if item["units"] is not None:
                previous = item["previous_units"]
                delta = f"（{(item['units'] / previous - 1) * 100:+.0f}%）" if previous else ""
                metrics.append(f"销量：{previous:g} → {item['units']:g} 件{delta}")
            if "sessions" in item:
                previous = item["previous_sessions"]
                delta = f"（{(item['sessions'] / previous - 1) * 100:+.0f}%）" if previous else ""
                metrics.append(f"访客：{previous:g} → {item['sessions']:g}{delta}")
            if "unit_session_pct" in item:
                delta = item["unit_session_pct"] - item["previous_unit_session_pct"]
                metrics.append(f"件数/访客：{item['previous_unit_session_pct']:.1f}% → "
                               f"{item['unit_session_pct']:.1f}%（{delta:+.1f}个百分点）")
            if "近3天无销量" in item["flags"]:
                metrics.append(f"无销量日期：{start + timedelta(days=4)} 至 {end}")
            suggestion = advice(item)
            evidence = item.get("sorftime") or {}
            if evidence.get("available"):
                terms = "；".join(f"{clean(k.get('keyword'), 60)} 月搜索量 "
                                 f"{k.get('monthlySearchVolume') if k.get('monthlySearchVolume') is not None else '未知'}"
                                 + (f"，自然位次 {clean(k['organicPosition'], 60)}" if k.get("organicPosition") else "")
                                 for k in evidence.get("keywords", [])[:2])
                suggestion += f"\n市场词参考（{clean(evidence.get('market'))}，采集 {clean(evidence.get('fetchedAt'))}）：{terms}"
            entries.append({"product": f"{name}\n{label}", "metrics": " / ".join(item["flags"]) + "\n" + "\n".join(metrics),
                            "action": suggestion})
        
        gap_groups = {}
        for gap in gaps:
            for period in gap["periods"]:
                key = (period["shop"], period["week_start"], period["reason"])
                gap_groups.setdefault(key, []).append(clean(gap["asin"]))
        for (shop, first, reason), asins in gap_groups.items():
            last = date.fromisoformat(first) + timedelta(days=6)
            notes.append(f"{name} · {clean(shop)} · {first} 至 {last}：{clean(reason)}；ASIN：" + "、".join(asins))
        if row.get("sales_scope") == "pan_eu":
            notes.append(f"{name}：销量及访客按泛欧关联站点汇总（不含英国）")
    if not entries:
        return []  
    count = len(entries)
    card = {
        "schema": "2.0",
        "config": {"width_mode": "fill", "summary": {"content": f"Listing周异常：{count}条"}},
        "header": {"template": "orange", "title": {"tag": "plain_text", "content": f"Listing异常提醒 · {monitored}"},
                   "subtitle": {"tag": "plain_text", "content": f"每页10条 · 共{(count + PAGE_SIZE - 1) // PAGE_SIZE}页"}},
        "body": {"elements": [
            {"tag": "markdown", "content": f"{clean(person)}，请关注以下异常。\n"
                f"**监测周：{monitored}**\n**前一周：{baseline}**\n"
                f"以下指标均按「前一周 → 监测周」展示。共{count}条，在下方表格翻页，只发送这一条消息。"},
            {"tag": "table", "page_size": PAGE_SIZE, "row_height": "auto", "row_max_height": "500px",
             "header_style": {"bold": True, "background_style": "grey", "lines": 2},
             "columns": [{"name": key, "display_name": title, "data_type": kind, "width": width, "vertical_align": "top"}
                         for key, title, kind, width in (("product", "店铺 / ASIN", "lark_md", "180px"),
                             ("metrics", "异常及指标（前一周 → 监测周）", "text", "300px"),
                             ("action", "核查建议", "text", "350px"))], "rows": entries},
            {"tag": "markdown", "content": "\n".join(notes) or "全部异常已列入上表。"},
            {"tag": "markdown", "content": "口径：单量表内两周销量前20名的并集。近3天无销量是核查线索。"
             "个别ASIN缺明细不判断访客/转化，缺数不按0计算，不影响其他Listing分析。"
             "转化为同站点同窗口的件数/访客，可能超过100%。Sorftime为所标采集时点的市场参考；"
             "单次排名不代表两周排名变化，月搜索量不代替本店周访客或转化率。"}]},
    }
    if len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) >= 28000:
        raise ValueError("异常分析超过单张翻页卡片容量，未发送；不会拆成多条或丢弃明细")
    return [card]
