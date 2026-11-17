"""See the collaboration README for environment and data scope."""
from decimal import Decimal, InvalidOperation
import re
import time
from urllib.parse import urlsplit
from supply_chain.sku import sku_key


class RegistrationError(RuntimeError):
    def __init__(self, message, *, status="retry_wait"):
        super().__init__(message)
        self.status = status


def jingpu_moq_default(sku):
    from listing.constants import is_puhuo_sku
    if not str(sku or "").strip() or is_puhuo_sku(sku):
        return None
    return {"value": 1, "source": "jingpu_direct_quote_floor",
            "label": "精铺起订量未提供，领星接口报价起点默认1"}


def quote_moq(snapshot):
    value = snapshot["candidate"].get("moq")
    if value is not None:
        return value
    expected = jingpu_moq_default(snapshot.get("sku"))
    if (snapshot.get("entry_mode") == "direct" and expected
            and snapshot.get("supplier_moq_default") == expected):
        return expected["value"]
    raise RegistrationError("供应商起订量缺失，请原运营补充或重新确认精铺资料", status="blocked")


def number(value, places=4):
    try:
        parsed = Decimal(str(value))
        if not parsed.is_finite():
            raise ValueError()
        return format(parsed.quantize(Decimal(10) ** -places), "f")
    except (InvalidOperation, ValueError, TypeError):
        raise RegistrationError("已审核数字资料无效，须更正后重新上传", status="blocked") from None


def groups(snapshot):
    req = snapshot["requirements"]
    kind = str(req.get("产品类型") or "普通").strip()
    raw = str(req.get("组合明细") or "").strip()
    if kind not in {"普通", "普通产品", "单品", "组合", "组合产品", "组合品"}:
        raise RegistrationError("产品类型须明确填写普通或组合", status="blocked")
    combo = kind in {"组合", "组合产品", "组合品"}
    if not combo and raw:
        raise RegistrationError("普通品填写了组合明细，请核对产品类型", status="blocked")
    if not combo:
        return []
    result = []
    for part in re.split(r"[;；\n]+", raw):
        match = re.fullmatch(r"\s*([A-Za-z0-9_.-]{1,100})\s*\*\s*([1-9][0-9]{0,5})\s*", part)
        if not match:
            raise RegistrationError("组合明细须为子SKU*数量，以分号分隔", status="blocked")
        result.append({"sku": match[1], "quantity": int(match[2])})
    skus = [sku_key(row["sku"]) for row in result]
    if not skus or len(skus) > 50 or len(set(skus)) != len(skus) or sku_key(snapshot["sku"]) in skus:
        raise RegistrationError("组合子SKU重复、包含自身或数量超过50项", status="blocked")
    return result


def _direct_component(snapshot):
    return (snapshot.get("sourcing_product_role") == "component" and bool(snapshot.get("bundle_parent_id"))) or (snapshot.get("entry_mode") == "direct"
            and snapshot.get("direct_product_role") == "component"
            and isinstance(snapshot.get("direct_parent_skus"), list)
            and bool(snapshot["direct_parent_skus"]))


def assert_direct_component_costs(snapshot, group, products):
    """Check derived parent costs against current children before any parent write."""
    for sku, reference in snapshot.get("direct_component_references", {}).items():
        from supply_chain.import_components import evidence
        try:
            current = evidence(sku, products.get(sku) or {})
            if current["product_id"] != reference["product_id"]:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise RegistrationError(f"已有子品{sku}身份或类型已变化，请原运营重新核验组合关系", status="blocked") from None
    if not snapshot.get("sourcing_component_costs") and not (snapshot.get("entry_mode") == "direct"
            and snapshot.get("direct_product_role") == "combo"
            and snapshot.get("direct_cost_source") == "components"):
        return

    def changed(sku):
        return RegistrationError(f"组合子品{sku}成本与本次计算依据不一致，请原运营重新核对组合成本", status="blocked")

    costs = snapshot.get("sourcing_component_costs") or snapshot.get("direct_component_costs")
    first_sku = group[0]["sku"]
    if not isinstance(costs, list) or any(not isinstance(row, dict) or not isinstance(row.get("sku"), str) for row in costs):
        raise changed(first_sku)
    expected_group = {row["sku"]: row["quantity"] for row in group}
    if len(costs) != len(group) or {row.get("sku") for row in costs} != set(expected_group):
        raise changed(first_sku)
    for row in costs:
        sku = row["sku"]
        if row.get("quantity") != expected_group[sku]:
            raise changed(sku)
        try:
            freight = row.get("purchase_freight")
            expected = Decimal(str(row.get("product_price"))) + Decimal(str(0 if freight is None else freight))
            product = products.get(sku) or {}
            if number(product.get("cg_price")) != number(expected):
                raise changed(sku)
            unit_prices = set()
            for supplier in product.get("supplier_quote") or []:
                if str(supplier.get("is_primary")) != "1":
                    continue
                for quote in supplier.get("quotes") or []:
                    if quote.get("currency") != "CNY" or str(quote.get("is_tax")) != "0":
                        continue
                    steps = quote.get("step_prices")
                    if not isinstance(steps, list) or not steps:
                        raise changed(sku)
                    for step in steps:
                        unit_prices.add(number(step.get("price_with_tax")))
            
            
            if unit_prices != {number(row.get("product_price"))}:
                raise changed(sku)
        except (RegistrationError, InvalidOperation, ValueError, TypeError, AttributeError):
            raise changed(sku) from None


def validate_snapshot(snapshot):
    c, req = snapshot["candidate"], snapshot["requirements"]
    from supply_chain import jingpu_import
    if jingpu_import.enabled(snapshot):
        jingpu_import.validate(snapshot)
        return groups(snapshot)
    if c.get("currency") != "CNY":
        raise RegistrationError("领星采购成本须为人民币，请将报价更正为CNY后重新上传", status="blocked")
    if not snapshot.get("developer") or not snapshot.get("image_asset_ids"):
        raise RegistrationError("缺少原运营姓名或商品图片，须补齐后重新上传", status="blocked")
    if len(snapshot["image_asset_ids"]) > 10:
        raise RegistrationError("商品图片超过领星单品10张限制，请整理后重新上传", status="blocked")
    if req.get("开发人") and str(req["开发人"]).strip() != snapshot["developer"]:
        raise RegistrationError("表格开发人与需求运营不一致，请核对后重新上传", status="blocked")
    freight = c["purchase_freight"]
    if freight is None and _direct_component(snapshot):
        
        freight = 0
    if Decimal(number(c["price"])) != Decimal(number(Decimal(str(c["product_price"])) + Decimal(str(freight)))):
        raise RegistrationError("已审核的商品价与物流费合计不一致", status="blocked")
    group = groups(snapshot)
    if snapshot.get("sourcing_product_role") == "component" and (group or c.get("purchase_freight") != 0):
        raise RegistrationError("采购子品不能变更组合关系或重复计入整套物流费", status="blocked")
    if snapshot.get("bundle_children"):
        costs = snapshot.get("sourcing_component_costs") or []
        expected = [{"sku": row["sku"], "quantity": row["quantity"]} for row in costs]
        total = sum((Decimal(str(row["product_price"])) * row["quantity"] for row in costs), Decimal(0))
        if group != expected or number(total) != number(c.get("product_price")):
            raise RegistrationError("组合关系或整套成本与已审核采购子品不一致，请先核对原方案", status="blocked")
    return group


def purchase_remark(snapshot):
    """Use the approved purchasing choice, never concatenate sourcing instructions."""
    if snapshot.get("entry_mode") == "direct":
        return str(snapshot["requirements"].get("采购注意事项") or "").strip()
    spec = str(snapshot["candidate"].get("sku_spec") or "").strip()
    if not spec:
        raise RegistrationError("已选采购候选缺少采购商品规格，请补齐后重新审核", status="blocked")
    return spec


def normalize_supplier_name(value):
    
    
    return str(value or "").replace("\r", "").replace("\n", "").strip()


def supplier_website_url(value):
    """Supplier profile URLs are limited to 255 characters; keep purchasing URLs intact."""
    url = str(value or "").strip()
    if len(url) > 255:
        parsed = urlsplit(url)
        
        
        if (parsed.scheme in {"http", "https"} and parsed.netloc.lower() == "detail.1688.com"
                and re.fullmatch(r"/offer/[0-9]+\.html", parsed.path)):
            url = f"https://detail.1688.com{parsed.path}"
    if len(url) > 255:
        raise RegistrationError("供应商网址超过255字符，请提供有效短链接后重新上传", status="blocked")
    return url


def product_payload(snapshot, urls, supplier_id=None, *, allow_unlisted_category=False):
    from supply_chain import jingpu_import
    flexible = jingpu_import.enabled(snapshot)
    c, req = snapshot["candidate"], snapshot["requirements"]
    group = validate_snapshot(snapshot)
    payload = {
        "sku": snapshot["sku"], "product_name": snapshot["product_name"],
        "product_developer": snapshot["developer"],
        "picture_list": [{"pic_url": url, "is_primary": int(index == 0)} for index, url in enumerate(urls)],
        "purchase_remark": purchase_remark(snapshot),
    }
    if c.get('price') is not None:
        payload['cg_price'] = number(c['price'])
    if flexible and not urls:
        payload.pop('picture_list')
    if (not flexible and not _direct_component(snapshot)) or c.get("net_weight_g") is not None:
        payload["cg_product_net_weight"] = number(c["net_weight_g"], 3)
    if snapshot.get("purchaser"):
        payload["cg_opt_username"] = snapshot["purchaser"]
    if c.get("lead_days") is not None:
        payload["cg_delivery"] = c["lead_days"]
    
    for src, dest in {
        "product_length_cm": "cg_product_length", "product_width_cm": "cg_product_width",
        "product_height_cm": "cg_product_height",
    }.items():
        if c.get(src) is not None:
            payload[dest] = number(c[src], 2)
    if group:
        payload.update(group_list=group, is_related=0)
    elif supplier_id or not flexible:
        if not supplier_id:
            raise RegistrationError("尚未核验领星供应商", status="blocked")
        from supply_chain.registration_risk import canonical_category
        payload["category"] = canonical_category(req.get("所属品类") or "")
        if allow_unlisted_category and not payload["category"]:
            payload["category"] = str(req.get("所属品类") or "").strip()
        if flexible and not payload['category']:
            payload['category'] = str(req.get('所属品类') or '').strip()
        if not payload["category"] and not flexible:
            raise RegistrationError("所属品类未命中白名单", status="blocked")
        if not payload['category']:
            payload.pop('category')
        payload["supplier_quote"] = [{
            "erp_supplier_id": int(supplier_id), "is_primary": 1,
            "supplier_product_url": [c["url"]],
            "quotes": [{"currency": "CNY", "is_tax": 0, "tax_rate": "0",
                        "step_prices": [{"moq": quote_moq(snapshot), "price_with_tax": number(c["product_price"])}]}],
        }]
        if c.get("lead_days") is not None:
            payload["supplier_quote"][0]["quote_cg_delivery"] = c["lead_days"]
    elif req.get('所属品类'):
        payload['category'] = str(req['所属品类'])
    return payload


def assert_product_matches(product, payload):
    mismatches = []
    text_fields = ["sku", "product_name", "product_developer", "purchase_remark"]
    if "cg_opt_username" in payload:
        text_fields.append("cg_opt_username")
    for field in text_fields:
        if str(product.get(field) or "").strip() != str(payload.get(field) or "").strip():
            mismatches.append(field)
    numeric_fields = ["cg_price"] if 'cg_price' in payload else []
    
    numeric_fields.extend(field for field in ("cg_product_net_weight", "cg_delivery", "cg_product_length", "cg_product_width", "cg_product_height",
                          "cg_package_length", "cg_package_width", "cg_package_height", "cg_product_gross_weight") if field in payload)
    for field in numeric_fields:
        if product.get(field) is None or Decimal(number(product[field])) != Decimal(number(payload[field])):
            mismatches.append(field)
    if bool(int(product.get("is_combo") or 0)) != bool(payload.get("group_list")):
        mismatches.append("is_combo")
    if payload.get("group_list"):
        actual = sorted((str(g.get("sku")), int(g.get("quantity") or 0)) for g in product.get("combo_product_list", []))
        if actual != sorted((g["sku"], g["quantity"]) for g in payload["group_list"]):
            mismatches.append("group_list")
    else:
        if 'category' in payload and product.get("category_name") != payload["category"]:
            mismatches.append("category")
        if 'supplier_quote' not in payload:
            if mismatches:
                raise RegistrationError("领星读回资料与录入版本不一致，未覆盖。请核对：" + ', '.join(mismatches), status='conflict')
            actual_pics = {(p.get('pic_url'), str(p.get('is_primary'))) for p in product.get('picture_list', [])}
            if not all((p['pic_url'], str(p['is_primary'])) in actual_pics for p in payload.get('picture_list', [])):
                raise RegistrationError('领星读回图片与录入版本不一致，未覆盖', status='conflict')
            return
        expected = payload["supplier_quote"][0]
        quotes = [s for s in product.get("supplier_quote", [])
                  if str(s.get("supplier_id")) == str(expected["erp_supplier_id"]) and str(s.get("is_primary")) == "1"]
        found = False
        for supplier in quotes:
            for quote in supplier.get("quotes", []):
                for step in quote.get("step_prices", []):
                    if (quote.get("currency") == "CNY" and str(quote.get("is_tax")) == "0"
                            and number(quote.get("tax_rate")) == number(0)
                            and ("quote_cg_delivery" not in expected or (supplier.get("quote_cg_delivery") is not None
                                 and number(supplier["quote_cg_delivery"]) == number(expected["quote_cg_delivery"])))
                            and step.get("moq") == expected["quotes"][0]["step_prices"][0]["moq"]
                            and number(step.get("price_with_tax")) == expected["quotes"][0]["step_prices"][0]["price_with_tax"]
                            and set(expected["supplier_product_url"]) <= set(supplier.get("supplier_product_url") or [])):
                        found = True
        if not found:
            mismatches.append("supplier_quote")
    actual_pics = {(p.get("pic_url"), str(p.get("is_primary"))) for p in product.get("picture_list", [])}
    if not all((p["pic_url"], str(p["is_primary"])) in actual_pics for p in payload.get("picture_list", [])):
        mismatches.append("picture_list")
    if mismatches:
        raise RegistrationError("领星读回资料与审核版本不一致，未覆盖。请核对：" + ", ".join(mismatches), status="conflict")


class Gateway:
    def request(self, path, body, *, write=False):
        from purchase_warehouse import lingxing_openapi as lx
        if not lx.is_configured():
            raise RegistrationError("领星OpenAPI凭据未配置", status="blocked")
        supplier_read = not write and path == '/erp/sc/data/local_inventory/supplier'
        for attempt in range(1 if write or supplier_read else 3):
            if not supplier_read:
                lx._serialize_write(min_gap=1.1)
            try:
                if supplier_read:
                    from .supplier_read import request
                    result = request(lx, body)
                else:
                    result = lx._request(path, body, _retry=not write, timeout=30)
            except Exception:
                message = ("领星写入请求未得到确定结果，将先查询核验，不重复写入" if write else
                           "领星只读查询未得到结果，不能认定商品或供应商不存在；本次未因查询失败发出创建请求")
                raise RegistrationError(message) from None
            if not write and not supplier_read and isinstance(result, dict) and str(result.get("code")) == "3001008" and attempt < 2:
                time.sleep(attempt + 1)
                continue
            break
        if not isinstance(result, dict) or result.get("code") not in (0, "0"):
            code = str(result.get("code"))[:20] if isinstance(result, dict) else "invalid"
            code = re.sub(r"[^a-zA-Z0-9_-]", "", code)
            if (path == "/erp/sc/routing/storage/supplier/edit" and isinstance(result, dict)
                    and result.get("error_details") == "供应商网址长度不能超过 255"):
                
                raise RegistrationError(f"领星创建供应商失败（code={code}）：供应商网址超过255字符；未自动重发写请求")
            if not write:
                raise RegistrationError(f"领星只读查询未成功（code={code}），请稍后核验；查询失败不代表不存在，未因此创建商品或供应商")
            raise RegistrationError(f"领星接口未成功（code={code}），请核对接口权限或资料；未自动重发写请求")
        return result

    def product(self, sku):
        
        
        listing = self.request("/erp/sc/routing/data/local_inventory/productList",
                               {"offset": 0, "length": 100, "sku_list": [sku]})
        rows, total = listing.get("data"), listing.get("total")
        if not isinstance(rows, list) or type(total) is not int or total != len(rows):
            raise RegistrationError("领星SKU列表查询不完整，不能按不存在创建")
        if total == 0:
            return None
        if total != 1 or not isinstance(rows[0], dict) or sku_key(rows[0].get("sku")) != sku_key(sku) or not rows[0].get("id"):
            raise RegistrationError("领星SKU列表返回重复或不匹配，不能创建或覆盖")
        product_id = rows[0]["id"]
        existing_sku = rows[0]["sku"]
        result = self.request("/erp/sc/routing/data/local_inventory/productInfo", {"id": product_id, "sku": existing_sku})
        data = result.get("data")
        rows = data if isinstance(data, list) else [data]
        if (len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("sku") != existing_sku
                or str(rows[0].get("id")) != str(product_id)):
            raise RegistrationError("领星SKU查询返回不完整或不匹配，不能按不存在创建")
        return rows[0]

    def supplier(self, name):
        name = normalize_supplier_name(name)
        matches = set()
        for offset in range(0, 100000, 200):
            result = self.request("/erp/sc/data/local_inventory/supplier", {"offset": offset, "length": 200})
            rows, total = result.get("data"), result.get("total")
            if not isinstance(rows, list) or not isinstance(total, int) or total < offset + len(rows) or (not rows and offset < total):
                raise RegistrationError("领星供应商列表不完整，不能创建新供应商")
            for row in rows:
                if normalize_supplier_name(row.get("supplier_name")) == name:
                    if not row.get("supplier_id"):
                        raise RegistrationError("领星供应商缺少ID")
                    matches.add(int(row["supplier_id"]))
            if offset + len(rows) >= total:
                if len(matches) > 1:
                    raise RegistrationError("领星存在多个同名供应商，请人工核对", status="conflict")
                return next(iter(matches), None)
        raise RegistrationError("供应商查询超出分页上限，未创建")

    def create_supplier(self, candidate):
        
        return self.request("/erp/sc/routing/storage/supplier/edit", {
            "supplier_name": normalize_supplier_name(candidate["supplier_name"]), "url": supplier_website_url(candidate["url"]),
            "contact_person": "", "contact_number": "", "settlement_method": 7,
        }, write=True)

    def create_product(self, payload):
        return self.request("/erp/sc/routing/storage/product/set", payload, write=True)

    def upload_product_images(self, sku, pictures):
        return self.request("/erp/sc/routing/storage/product/uploadPictures",
                            {"sku": sku, "picture_list": pictures}, write=True)

    def upload(self, asset):
        from listing.services.artwork_upload import _upload_to_superbed, _is_image_bed_url
        url = _upload_to_superbed(asset["filename"], asset["content"], asset["mime"], timeout=30)
        parsed = urlsplit(url or "")
        if (parsed.scheme != "https" or parsed.username or parsed.password
                or not _is_image_bed_url(url)):
            raise RegistrationError("商品图上传未返回受信任的HTTPS图床地址")
        return url
