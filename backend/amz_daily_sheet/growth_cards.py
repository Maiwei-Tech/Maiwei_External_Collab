"""雅典娜周五销量翻倍卡片；每位运营一张翻页表格，保留全部命中产品。"""
import json
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from .growth_rules import periods
from .weekly_cards import clean
from .weekly_rules import CN_TZ
from .writer import looks_like_asin

PAGE_SIZE = 10


def product_link(shop, asin, portal_url):
    parsed = urlsplit(portal_url)
    if (parsed.scheme not in ("https", "http") or not parsed.hostname
            or parsed.username or parsed.password or not looks_like_asin(asin)):
        return ""
    
    query = urlencode({"state": "all", "workspace": "business", "shop": shop, "search": asin})
    return portal_url.rstrip("/") + "/#/amz/restock-workbench?" + query


def build_cards(person, run_date, results, portal_url):
    first, split, end = periods(run_date)
    previous = f"{first} 至 {split - timedelta(days=1)}"
    current = f"{split} 至 {end - timedelta(days=1)}"
    entries, missing_count = [], 0
    for result in results:
        for item in result.get("alerts", []):
            route, asin = result["route"], item["asin"]
            url = product_link(result["shop"], asin, portal_url)
            label = f"[{asin}]({url})" if url else clean(asin)
            metrics = f"销量：{item['previous_units']:g} → {item['units']:g} 件"
            metrics += f"\n达到前期 {item['multiple']:.2f} 倍，新增 {item['increase']:g} 件"
            ranking = item.get("ranking") or {}
            ranks = ranking.get("ranks") or []
            rank_lines, missing = [], []
            for kind in ("大类", "子类"):
                values = [f"{r['category']} #{r['value']:,}"
                          for r in ranks if r["kind"] == kind]
                rank_lines.append(f"{kind}排名（{route['market']}）：" + ("；".join(values) if values else "暂未获取"))
                if not values:
                    missing.append(kind)
            if ranking.get("asOf"):
                as_of = datetime.fromisoformat(ranking["asOf"]).astimezone(CN_TZ)
                rank_lines.append("排名获取时间：" + as_of.strftime("%Y-%m-%d %H:%M:%S（北京时间）"))
            if missing:
                missing_count += 1
                rank_lines.append("说明：" + (ranking.get("reason") or f"Amazon 未返回{'、'.join(missing)}排名"))
            entries.append((item["increase"], item["units"], result["shop"], asin, {
                "product": f"**{clean(result['shop'])}**\n{label}",
                "metrics": metrics, "ranking": "\n".join(rank_lines)}))
    entries.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
    if not entries:
        return []
    count = len(entries)
    shop_count = len({entry[2] for entry in entries})
    elements = [{"tag": "markdown", "content":
        f"{clean(person)}，你负责的 **{shop_count} 家店铺、{count} 个 ASIN 销量翻倍**。\n"
        f"**前期：{previous}**\n**最近一周：{current}**\n"
        f"大小类排名齐全 {count - missing_count} 个，排名未齐 {missing_count} 个；缺排名仍保留销量提醒。\n"
        "销量按「前期 → 最近一周」展示，按新增件数排序。"},
        {"tag": "table", "page_size": PAGE_SIZE, "row_height": "auto", "row_max_height": "500px",
         "header_style": {"bold": True, "background_style": "grey", "lines": 2},
         "columns": [{"name": key, "display_name": title, "data_type": kind,
                      "width": width, "vertical_align": "top"}
                     for key, title, kind, width in (("product", "店铺 / ASIN", "lark_md", "180px"),
                         ("metrics", "销量增长（前期 → 最近一周）", "text", "260px"),
                         ("ranking", "本站排名及获取情况", "text", "390px"))],
         "rows": [entry[4] for entry in entries]},
        {"tag": "markdown", "content":
            "口径：每日单量表启用清单内的店铺；按本站点 ASIN 汇总销售件数，不合并其他站点。"
            "前期至少5件，最近一周达到前期2倍或以上，不限销量前20。已核实零销量正常计入。"
            "排名为所标获取时点的 Amazon 官方目录快照，不代表两周排名变化。"}]
    if product_link(entries[0][2], entries[0][3], portal_url):
        url = portal_url.rstrip("/") + "/#/listing-growth/index?" + urlencode({"run_date": str(run_date)})
        elements.append({"tag": "markdown", "content": f"[查看增长结果及发送记录]({url})"})
    card = {"schema": "2.0", "config": {"width_mode": "fill", "summary": {"content": f"销量翻倍：{count}个ASIN"}},
            "header": {"template": "green", "title": {"tag": "plain_text", "content": f"销量翻倍提醒 · {run_date}"},
                       "subtitle": {"tag": "plain_text", "content": f"每页{PAGE_SIZE}条 · 共{(count + PAGE_SIZE - 1) // PAGE_SIZE}页"}},
            "body": {"elements": elements}}
    if len(json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) >= 28000:
        raise ValueError("增长明细超过单张翻页卡片容量，未发送；完整结果可在每周销量增长页面查看")
    return [card]
