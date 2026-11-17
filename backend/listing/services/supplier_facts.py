"""Procurement context, exact variant matching and evidence-preserving normalization."""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import unicodedata

from sqlalchemy import text

from listing.services import ali1688

TEXT_FIELDS = {"material": "材质", "fabric_type": "面料成分", "color": "颜色", "size": "规格"}
NUMBER_FIELDS = {"item_length_cm": "商品长(cm)", "item_width_cm": "商品宽(cm)",
    "item_height_cm": "商品高(cm)", "item_depth_cm": "商品深度(cm)",
    "item_thickness_cm": "商品厚度(cm)",
    "package_length_cm": "包装长(cm)", "package_width_cm": "包装宽(cm)",
    "package_height_cm": "包装高(cm)", "gross_weight_g": "含包装毛重(g)",
    "fabric_weight_gsm": "面料克重(g/㎡)", "manufacturer_minimum_age_months": "最低适用月龄"}
FIELD_LABELS = {**TEXT_FIELDS, **NUMBER_FIELDS}
PACK_FIELDS = {"package_length_cm": "package_length", "package_width_cm": "package_width",
               "package_height_cm": "package_height", "gross_weight_g": "gross_weight"}


def positive(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else None
    except (TypeError, ValueError):
        return None


def norm(value):
    s = unicodedata.normalize("NFKC", str(value or "")).lower()
    s = s.replace("厘米", "cm").replace("毫米", "mm").replace("×", "*")
    s = re.sub(r"(米白|黑|白|灰|咖啡|卡其)色", r"\1", s)
    return re.sub(r"[\s\W_]+", "", s)


def parse_json(value, default):
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value) if value else default
    except (ValueError, TypeError):
        return default


def procurement_links(value):
    quotes = parse_json(value, [])
    if isinstance(quotes, dict):
        quotes = next((quotes[k] for k in ("data", "items", "list", "records", "supplier_quotes", "supplierQuotes")
                       if isinstance(quotes.get(k), list)), [quotes])
    quotes = [q for q in quotes if isinstance(q, dict)] if isinstance(quotes, list) else []
    primary = next((q for q in quotes if str(q.get("is_primary") or q.get("isPrimary") or q.get("primary") or "").lower()
                    in {"1", "true", "yes"}), quotes[0] if quotes else {})
    urls = []
    for key in ("supplier_product_url", "supplierProductUrl", "supplier_product_urls", "supplierProductUrls",
                "product_url", "productUrl", "productUrls", "offer_url", "offerUrl", "detail_url", "detailUrl", "url", "link", "links"):
        value = primary.get(key)
        for item in value if isinstance(value, list) else [value]:
            for url in re.findall(r"https?://[^\s<>\"，；]+", html.unescape(str(item or ""))):
                try:
                    oid = ali1688.offer_id(url.rstrip(")】]。;"))
                except ali1688.DetailError:
                    continue
                canonical = f"https://detail.1688.com/offer/{oid}.html"
                if canonical not in urls:
                    urls.append(canonical)
    return urls


def load_context(engine, sku):
    
    with engine.connect() as conn:
        master = conn.execute(text("""SELECT sku, product_name, is_combo, supplier_quote_json,
            package_length, package_width, package_height, gross_weight
            FROM listing_product_master WHERE sku=:sku"""), {"sku": sku}).mappings().first()
        product = conn.execute(text("""SELECT purchase_remark, supplier_quote, cg_package_length,
            cg_package_width, cg_package_height, cg_product_gross_weight
            FROM productList WHERE sku=:sku ORDER BY id DESC LIMIT 1"""), {"sku": sku}).mappings().first()
        legacy = conn.execute(text("SELECT purchase_notes FROM fs_data WHERE sku=:sku LIMIT 1"),
                              {"sku": sku}).mappings().first()
    master, product, legacy = dict(master or {}), dict(product or {}), dict(legacy or {})
    ctx = dict(sku=master.get("sku") or sku, productName=master.get("product_name") or "",
               notes=str(product.get("purchase_remark") or legacy.get("purchase_notes") or "")[:12000],
               isCombo=bool(master.get("is_combo")))
    ctx["links"] = procurement_links(product.get("supplier_quote")) or procurement_links(master.get("supplier_quote_json"))
    ctx["fingerprint"] = hashlib.sha256(json.dumps(ctx, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    ctx["internal"] = {}
    for field, column in PACK_FIELDS.items():
        pcol = "cg_product_gross_weight" if column == "gross_weight" else "cg_" + column
        val = positive(master.get(column)) or positive(product.get(pcol))
        if val is not None:
            ctx["internal"][field] = fact(val, "internal", "商品档案/领星现有包装资料")
    return ctx


def fact(value, source, evidence, **extra):
    return dict(value=value, source=source, evidence=str(evidence)[:400], status="available", **extra)


def safe_images(description):
    result = []
    for url in re.findall(r'(?:src|data-src)=[\"\']([^\"\']+)', str(description or ""), re.I):
        url = html.unescape(url)
        if url.startswith("//"):
            url = "https:" + url
        from urllib.parse import urlsplit
        try:
            p = urlsplit(url)
            allowed = p.hostname == "alicdn.com" or str(p.hostname or "").endswith(".alicdn.com")
            if allowed and p.scheme == "https" and not p.username and not p.password and p.port in (None, 443):
                if url not in result:
                    result.append(url)
        except ValueError:
            continue
    return result[:20]


def variants(detail):
    out = []
    for row in (detail.get("productSkuInfos") or [])[:1000]:
        attrs = row.get("skuAttributes") or []
        out.append(dict(skuId=str(row.get("skuId") or ""), specId=str(row.get("specId") or ""),
            label=" / ".join(str(a.get("value") or "") for a in attrs),
            values=[str(a.get("value") or "") for a in attrs if a.get("value")], attrs=attrs))
    return out


def match_variants(detail, notes):
    choices = variants(detail)
    
    note = norm(notes)
    def axes(variant):
        return {str(a.get("attributeId") or a.get("attributeName")): norm(a.get("value")) for a in variant["attrs"]}
    maps = {v["skuId"]: axes(v) for v in choices}
    keys = {k for values in maps.values() for k in values}
    common = {k for k in keys if all(k in m for m in maps.values())
              and len({m[k] for m in maps.values()}) == 1}
    def contains(value):
        v = norm(value)
        if not v:
            return False
        pattern = (r"(?<!\d)" if v[0].isdigit() else "") + re.escape(v) + (r"(?!\d)" if v[-1].isdigit() else "")
        return bool(re.search(pattern, note))
    matches = [v for v in choices if v["values"] and all(k in common or contains(value) for k, value in maps[v["skuId"]].items())]
    
    
    def more_specific(other, candidate):
        a, b = maps[other["skuId"]], maps[candidate["skuId"]]
        return (a.keys() == b.keys() and all(b[k] in a[k] for k in b)
                and any(len(a[k]) > len(b[k]) for k in b))
    matches = [v for v in matches if not any(more_specific(other, v) for other in matches)]
    if len(matches) != 1:
        return []
    v = matches[0]
    
    raw = unicodedata.normalize("NFKC", str(notes))
    quantity = 1
    multipliers = re.findall(r"(?:装|包|条|件|个)\s*[＊*×]\s*(\d+)", raw)
    if multipliers:
        if len(multipliers) != 1:
            return []
        quantity = int(multipliers[0])
    elif (re.search(r"[＊*×]\s*\d+(?:套|份|条|件|个|包|pcs|packs?)?(?:\s*[，,;；]|$)", raw, re.I)
          and not any(norm(raw).endswith(norm(s)) for s in v["values"])):
        return []  
    if not 1 <= quantity <= 1000:
        return []
    return [dict(skuId=v["skuId"], specId=v["specId"], quantity=quantity)]


def merge_fact(facts, key, candidate):
    if key not in facts:
        facts[key] = candidate
    elif str(facts[key]["value"]) != str(candidate["value"]):
        a, b = positive(facts[key]["value"]), positive(candidate["value"])
        if a is not None and b is not None and math.isclose(a, b, rel_tol=1e-6):
            return
        facts[key] = {**facts[key], "status": "conflict",
                      "alternatives": [*(facts[key].get("alternatives") or []), candidate]}


def selected_facts(detail, bindings):
    out = {}
    attr_names = {"材质": "material", "面料": "material", "布料材质": "material", "面料成分": "fabric_type", "克重": "fabric_weight_gsm"}
    for a in detail.get("productAttribute") or []:
        key = attr_names.get(a.get("attributeName"))
        if not key or not a.get("value"):
            continue
        value = a.get("valueTrans") or a["value"]
        if key in {"material", "fabric_type"} and str(a["value"]).strip() == "毛线":
            
            value = "Yarn"
        if key == "fabric_weight_gsm":
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:g/?(?:m2|m²|㎡)|gsm)?\s*", str(a["value"]), re.I)
            value = positive(m[1]) if m else None
        if value:
            merge_fact(out, key, fact(value, "1688_attribute", f"{a['attributeName']}：{a['value']}"))
    selected = {str(b["skuId"]): b for b in bindings}
    available = {v["skuId"]: v for v in variants(detail)}
    for sid in selected:
        if sid not in available:
            raise ValueError("已选供应商规格不存在，请刷新后重新匹配")
    for sid in selected:
        for a in available[sid]["attrs"]:
            key = {"颜色": "color", "尺码": "size", "规格": "size"}.get(a.get("attributeName"))
            if key:
                merge_fact(out, key, fact(a.get("valueTrans") or a.get("value"), "1688_variant", a.get("value"), skuId=sid))
            if a.get("attributeName") in ("尺码", "规格"):
                
                m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[*×x]\s*(\d+(?:\.\d+)?)(?:\s*[*×x]\s*(\d+(?:\.\d+)?))?\s*(cm|mm)\s*",
                                 str(a.get("value") or ""), re.I)
                if m:
                    factor = 0.1 if m[4].lower() == "mm" else 1
                    for axis, raw in zip(("length", "width", "height"), m.group(1, 2, 3)):
                        if raw and positive(raw):
                            merge_fact(out, f"item_{axis}_cm", fact(float(raw) * factor, "1688_variant",
                                str(a["value"]) + "（供应商规格，非包装尺寸）", skuId=sid))
    
    single = len(bindings) == 1 and bindings[0].get("quantity", 1) == 1
    if single:
        sid = str(bindings[0]["skuId"])
        shipping = detail.get("productShippingInfo") or {}
        predicted = any(str(r.get("skuId")) == sid and re.search(r"预测|预估|推算|ai|predict|estimat", str(r.get("pkgSizeSource") or ""), re.I)
                        for r in shipping.get("skuShippingDetails") or [])
        for kind, rows, weight_factor in (("skuShippingInfoList", shipping.get("skuShippingInfoList") or [], 1),
                                          ("skuShippingDetails", shipping.get("skuShippingDetails") or [], 1000)):
            for row in rows:
                if str(row.get("skuId")) != sid or predicted:
                    continue
                for axis in ("length", "width", "height", "weight"):
                    val = positive(row.get(axis))
                    if val is None:
                        continue
                    key = "gross_weight_g" if axis == "weight" else f"package_{axis}_cm"
                    value = val * weight_factor if axis == "weight" else val
                    merge_fact(out, key, fact(value, "1688_shipping", f"{kind}.{axis}；{row.get('pkgSizeSource') or '供应商物流资料'}", skuId=sid))
    return out


def validate_confirmed(values):
    out = {}
    for key, value in values.items():
        if key not in FIELD_LABELS:
            raise ValueError("不支持的商品资料字段")
        if value is None or value == "":
            continue
        if key in NUMBER_FIELDS:
            if key == "manufacturer_minimum_age_months":
                try:
                    value = float(value)
                    if not math.isfinite(value) or value < 0 or value != int(value):
                        raise ValueError
                    value = int(value)
                except (TypeError, ValueError, OverflowError):
                    raise ValueError("最低适用月龄须为非负整数") from None
            else:
                value = positive(value)
            if value is None or value > 1000000:
                raise ValueError(FIELD_LABELS[key] + "须为有效数值")
        else:
            value = str(value).strip()
            if not value or len(value) > 300:
                raise ValueError(FIELD_LABELS[key] + "过长或为空")
        out[key] = value
    return out


def retain_row_confirmations(prod, previous):
    """Keep explicit pre-existing confirmations on the same immutable batch row, never global defaults."""
    entry = (previous.get("userFactConfirmations") or {}).get("manufacturer_minimum_age")
    if (not isinstance(entry, dict) or entry.get("source") not in ("user_confirmed_chat", "user_confirmed")
            or entry.get("unit") != "months" or entry.get("sku", prod["sku"]) != prod["sku"]):
        return
    try:
        value = validate_confirmed({"manufacturer_minimum_age_months": entry.get("value")})["manufacturer_minimum_age_months"]
    except (ValueError, KeyError):
        return
    bundle = prod.setdefault("supplier_facts", {"sku": prod["sku"], "facts": {}})
    facts = bundle.setdefault("facts", {})
    key = "manufacturer_minimum_age_months"
    if (facts.get(key) or {}).get("source") != "user_confirmed":
        facts[key] = fact(value, "user_confirmed", entry.get("statement") or "该批次原已确认的最低适用月龄",
                          confirmedAt=entry.get("confirmed_at"))
