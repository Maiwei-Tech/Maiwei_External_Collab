"""Display-only channel enrichment from this shipment's submitted attachments."""
import json
import re


def attachment_names(value):
    if isinstance(value, str):
        try:
            yield from attachment_names(json.loads(value))
            return
        except (ValueError, TypeError):
            if re.fullmatch(r"[^\r\n/\\<>]{1,240}\.xlsx?", value, re.I):
                yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in ("name", "title", "ext", "value"):
                yield from attachment_names(child)
    elif isinstance(value, list):
        for child in value:
            yield from attachment_names(child)


def channel_evidence(raw, shop, channel, mode):
    result = {"display": "", "attachment_names": [], "warning": "附件渠道未取得，待核验", "source": "附件文件名"}
    if isinstance(raw, str):
        try: raw = json.loads(raw)
        except (ValueError, TypeError): return result
    if not isinstance(raw, dict) or not shop:
        return result
    
    data = raw.get("data") or {}
    if not isinstance(data, dict): return result
    names = sorted(set(attachment_names(data.get("form", []))))
    prefixes = set()
    for name in names:
        match = re.fullmatch(re.escape(str(shop)) + r"[-－](.+?)[-－]发货计划[-－].+\.xlsx?", name, re.I)
        if not match: continue
        prefix = match[1].strip()
        
        prefix = re.sub(r"(.{2,}?)\1+", r"\1", prefix)
        if not prefix: continue
        prefixes.add(prefix)
        result["attachment_names"].append(name)
    if len(prefixes) > 1:
        result["warning"] = "附件包含多个不同渠道，待核验"
        return result
    if not prefixes: return result
    prefix = next(iter(prefixes))
    result["display"] = prefix
    result["warning"] = ""
    return result
