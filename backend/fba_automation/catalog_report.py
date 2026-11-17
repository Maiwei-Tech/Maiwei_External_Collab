"""把当次包装检查整理成门户明细和群通知共用的摘要。"""
import re


CATALOG_CODES = {"CATALOG_UNAVAILABLE", "CATALOG_INCOMPLETE", "PACKAGE_DATA_MISSING"}


def catalog_items(result):
    return {
        "unknown": [{"msku": sku} for sku in result.get("unknownMskus", [])],
        "missing": [{key: item[key] for key in ("msku", "asin", "what") if item.get(key)}
                    for item in result.get("issues", [])],
    }


def _saved_items(message):
    
    groups = {}
    for key, header in (
        ("unknown", r"Amazon 未返回商品数据\s*[（(]共\s*(\d+)\s*个[）)]\s*[：:]\s*"),
        ("missing", r"以下\s*(\d+)\s*个商品的包装资料缺失\s*[：:]\s*"),
    ):
        match = re.search(header, message)
        if not match:
            continue
        items = []
        body, ending, _ = message[match.end():].partition("。")
        labels = re.split("[；;]", body)
        if not ending:
            labels.pop()  
        for label in labels:
            label = label.strip()
            if not label or re.fullmatch(r"另有\s*\d+\s*个", label):
                continue
            if key == "unknown":
                items.append({"msku": label})
            else:
                item = re.fullmatch(r"(.+?)(?:[（(]ASIN ([^）)]+)[）)])?\s*[：:]\s*缺(.+)", label)
                if item:
                    items.append({"msku": item[1], "asin": item[2], "what": item[3]})
        groups[key] = (int(match[1]), items)
    return groups


def catalog_report(code, message, snapshot=None):
    if code not in CATALOG_CODES:
        return None
    message = message or ""
    rows = ({key: (len(items), items) for key, items in snapshot.items()}
            if snapshot is not None else _saved_items(message))
    groups = []
    for key, title, summary, instruction in (
        ("unknown", "未查到的商品", "按 MSKU 查 Amazon 商品目录，有 {count} 个商品没查到，无法核实包装尺寸和重量。",
         "在卖家后台「管理商品」按 MSKU 核对拼写、ASIN 和刊登状态。"),
        ("missing", "包装资料缺项", "以下 {count} 个商品在 Amazon 目录里缺少包装尺寸或重量。",
         "在卖家后台补齐标出的包装后长宽高或重量（含单位）。"),
    ):
        count, items = rows.get(key, (0, []))
        if count:
            groups.append(dict(title=title, summary=summary.format(count=count), count=count,
                               instruction=instruction, items=items))
    if groups:
        return {"summary": "".join(group["summary"] for group in groups), "groups": groups,
                "nextStep": "等 Amazon 同步后点「重试失败步骤」。"}
    if code == "CATALOG_INCOMPLETE":
        summary = "部分商品的包装资料尚未查完。"
    elif message.startswith("查询 Amazon 商品资料失败"):
        summary = "Amazon 商品目录查询连续 3 次失败，包装资料尚未核实。"
    else:
        return None  
    return {"summary": summary, "groups": [],
            "nextStep": "稍后重试。仍然失败时，将审批号交给技术人员排查。"}
