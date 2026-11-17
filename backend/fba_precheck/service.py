"""分批只读预检；不导入 workflow / runs，不创建计划或修改预处理设置。"""
import logging
import math
import random
import re
import time
from datetime import datetime, timedelta, timezone

from fba_inbound.catalog_check import package_gaps, read_package_catalog
from fba_inbound.inbound_client import FbaInboundClient
from fba_precheck.reasons import REASONS
from fba_precheck.schemas import CheckResult, ItemResult, PlanItem
from listing.services.sp_api_client import get_listings_item, sp_api_request

log = logging.getLogger(__name__)
LABELS = {"plan": "计划资料", "listing": "商品编码", "listingIssues": "刊登问题", "package": "包装资料",
          "eligibility": "入仓资格", "prep": "预处理与贴标"}
OWNER = {"NONE_ONLY": "无需处理", "SELLER_ONLY": "卖家处理", "AMAZON_ONLY": "Amazon 处理",
         "SELLER_OR_AMAZON": "卖家或 Amazon 处理"}
PREP = {"NONE": "无需预处理", "FRAGILE": "易碎品", "LIQUID": "液体", "SHARP": "尖锐物品",
        "SMALL": "小件", "TEXTILE": "纺织品", "BABY": "婴幼儿用品", "ADULT": "成人用品",
        "GRANULAR": "颗粒物", "PERFORATED": "易拆散包装", "SET": "套装", "HANGER": "带衣架商品"}
UNITS = {"centimeters": "cm", "millimeters": "mm", "meters": "m", "inches": "in", "feet": "ft",
         "kilograms": "kg", "grams": "g", "pounds": "lb", "ounces": "oz"}
LENGTH_UNITS = {"centimeters", "millimeters", "meters", "inches", "feet"}
WEIGHT_UNITS = {"kilograms", "grams", "pounds", "ounces"}
_THROTTLE_RETRY_DELAYS = (2.0, 4.0, 8.0)
_THROTTLE_WAIT_BUDGET = 30.0  


def check(key, status, message, action="", codes=()):
    return CheckResult(key=key, label=LABELS[key], status=status, message=message, action=action, codes=list(codes))


def unknown(key, message="本次未查到完整资料"):
    return check(key, "unknown", message, "稍后重查；持续未返回时到对应店铺的卖家平台核实")


class _Reader:
    def __init__(self, auth, sleep, clock):
        self.auth, self.sleep, self.clock = auth, sleep, clock
        self.errors = {}
        self.next_eligibility = 0.0
        self.retry_wait = 0.0

    def call(self, source, fn, *, retry_throttled=True):
        
        if source in self.errors:
            return None
        for attempt in range(len(_THROTTLE_RETRY_DELAYS) + 1):
            try:
                result = fn()
                if not isinstance(result, dict) or result.get("errors"):
                    raise ValueError("invalid Amazon response")
                return result
            except Exception as error:  
                status = getattr(error, "status_code", None)
                if status == 429 and retry_throttled and attempt < len(_THROTTLE_RETRY_DELAYS):
                    delay = _THROTTLE_RETRY_DELAYS[attempt] + random.uniform(0, 0.5)
                    if self.retry_wait + delay <= _THROTTLE_WAIT_BUDGET:
                        self.retry_wait += delay
                        log.info("event=fba_precheck.throttle_retry source=%s attempt=%s wait=%.2f",
                                 source, attempt + 1, delay)
                        self.sleep(delay)
                        continue
                reason = {401: "Amazon 授权失效", 403: "Amazon 拒绝访问，请核对授权",
                          429: "Amazon 限流，自动重试后仍未完成，请稍后重查",
                          404: "Amazon 未找到该商品"}.get(status, "Amazon 查询失败或返回不完整")
                log.warning("event=fba_precheck.read_failed source=%s status=%s type=%s", source, status, type(error).__name__)
                if status not in (400, 404):
                    self.errors[source] = reason
                return None

    def failure(self, key):
        return unknown(key, self.errors.get(key, "Amazon 未返回该商品的完整资料"))

    def eligibility(self, asin):
        def fetch():
            delay = self.next_eligibility - self.clock()
            if delay > 0:
                self.sleep(delay)
            try:
                return sp_api_request(**self.auth, method="GET", path="/fba/inbound/v1/eligibility/itemPreview",
                                      query={"marketplaceIds": self.auth["marketplace_id"], "asin": asin, "program": "INBOUND"})
            finally:
                
                self.next_eligibility = self.clock() + 1.05
        return self.call("eligibility", fetch)


def _plan_check(item):
    problems = list(item.input_issues)
    if not item.sku:
        problems.append("缺少内部 SKU")
    if not item.msku:
        problems.append("缺少 MSKU")
    if item.quantity is None:
        problems.append("计划发货数量须为 1 至 500000 的整数")
    if item.asin and not re.fullmatch(r"[A-Z0-9]{10}", item.asin):
        problems.append("ASIN 格式不正确")
    if problems:
        return check("plan", "blocked", "；".join(problems), "在原表修正后重新上传")
    return check("plan", "pass", f"计划发货 {item.quantity} 件；实际发货数和箱规待仓库填写")


def _listing_check(item, response, marketplace):
    if response.get("sku") != item.msku:
        return unknown("listing", "返回的 MSKU 与计划不一致"), {}
    entries = response.get("summaries")
    summaries = [s for s in entries if isinstance(s, dict) and s.get("marketplaceId") == marketplace] if isinstance(entries, list) else []
    if (len(summaries) != 1 or not isinstance(summaries[0].get("asin"), str)
            or not re.fullmatch(r"[A-Z0-9]{10}", summaries[0]["asin"])):
        return unknown("listing", "目标站点没有返回唯一的 ASIN 配对"), {}
    summary = summaries[0]
    problems = []
    if item.asin and item.asin != summary["asin"]:
        problems.append(f"计划 ASIN {item.asin} 与 Amazon 的 {summary['asin']} 不一致")
    fnsku = summary.get("fnSku")
    if not isinstance(fnsku, str):
        fnsku = ""
    if item.fnsku and fnsku and item.fnsku != fnsku:
        problems.append(f"计划 FNSKU {item.fnsku} 与 Amazon 的 {fnsku} 不一致")
    if problems:
        return check("listing", "blocked", "；".join(problems), "核对本店 MSKU 对应商品及标签，再更新原表"), summary
    if not fnsku:
        return unknown("listing", "已找到本店 MSKU 和 ASIN，但 Amazon 未返回 FNSKU，标签配对未完成"), summary
    if not item.fnsku:
        return check("listing", "review", f"计划未填 FNSKU；Amazon 当前为 {fnsku}", "核对实物商品标签后补入原表"), summary
    return check("listing", "pass", "本店 MSKU 已找到，计划提供的 ASIN / FNSKU 与 Amazon 返回值一致"), summary


def _listing_issues(response, item, marketplace):
    key = "listingIssues"
    if not response or response.get("sku") != item.msku:
        return [unknown(key, "未收到该 MSKU 的刊登问题清单")]
    summaries = response.get("summaries")
    if summaries and (not isinstance(summaries, list) or not any(
        isinstance(s, dict) and s.get("marketplaceId") == marketplace for s in summaries
    )):
        return [unknown(key, "返回的刊登信息与目标站点不匹配")]
    issues = response.get("issues")
    if not isinstance(issues, list):
        return [unknown(key, "Amazon 未返回刊登问题清单")]
    results = []
    statuses = {"ERROR": ("blocked", "错误"), "WARNING": ("review", "警告"), "INFO": ("pass", "提示")}
    for index, raw in enumerate(issues):
        issue = raw if isinstance(raw, dict) else {}
        sites = issue.get("marketplaceIds", [])
        valid_sites = isinstance(sites, list) and all(isinstance(site, str) for site in sites)
        if valid_sites and sites and marketplace not in sites:
            continue
        level = str(issue.get("severity") or "").upper()
        message = issue.get("message")
        if not valid_sites or level not in statuses or not isinstance(message, str) or not message.strip():
            finding = unknown(key, "Amazon 返回了一条无法完整识别的刊登问题")
            if isinstance(message, str) and valid_sites:
                finding.message += f" · {message}"
        else:
            status, label = statuses[level]
            enforcement = issue.get("enforcements")
            message = f"刊登{label} · {message}"
            if isinstance(enforcement, dict) and isinstance(enforcement.get("actions"), list):
                actions = [a["action"] for a in enforcement["actions"]
                           if isinstance(a, dict) and isinstance(a.get("action"), str)]
                if actions:
                    message += "（Amazon 列出的措施：" + "、".join("限制搜索展示" if a == "SEARCH_SUPPRESSED" else a for a in actions) + "）"
                exemption = enforcement.get("exemption")
                if isinstance(exemption, dict) and exemption.get("status") in {"EXEMPT", "EXEMPT_UNTIL_EXPIRY_DATE"}:
                    message += "（Amazon 标记了豁免）"
            advice = "在对应站点的卖家后台按此提示核对刊登，修改后重新检查。" if level != "INFO" else ""
            finding = check(key, status, message, advice)
        finding.key = f"{key}:{index}"
        if issue.get("code"):
            finding.codes = [str(issue["code"])]
        results.append(finding)
    return results or [check(key, "pass", "Amazon 本次未列出该站点的刊登问题")]


def _package_check(entry, marketplace):
    if entry is None:
        return unknown("package", "Amazon 目录未返回该 ASIN，可能尚未索引")
    dimensions = entry.get("dimensions") or []
    if not isinstance(dimensions, list):
        return unknown("package", "目录返回的尺寸资料格式异常")
    matches = [d for d in dimensions if isinstance(d, dict) and d.get("marketplaceId") == marketplace]
    if len(matches) > 1 or (dimensions and not matches):
        return unknown("package", "目录未返回目标站点唯一的包装资料")
    package = matches[0].get("package") if matches else None
    missing_dims, missing_weight = package_gaps(package)
    gaps = (["包装长宽高"] if missing_dims else []) + (["包装重量"] if missing_weight else [])
    values = []
    for field, label in (("length", "长"), ("width", "宽"), ("height", "高"), ("weight", "重")):
        measure = package.get(field) if isinstance(package, dict) else None
        if not measure:
            continue
        value = measure.get("value") if isinstance(measure, dict) else None
        unit = measure.get("unit") if isinstance(measure, dict) else None
        valid_units = WEIGHT_UNITS if field == "weight" else LENGTH_UNITS
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or value <= 0 or not isinstance(unit, str) or unit not in valid_units):
            gaps.append(f"包装{label}的有效数值或单位")
        else:
            values.append(f"{label} {value:g} {UNITS.get(unit, unit)}")
    if gaps:
        return check("package", "blocked", "目录缺少或未有效维护：" + "、".join(gaps),
                     "在卖家平台补充单件商品包装后的尺寸 / 重量，等待目录生效后重查")
    return check("package", "pass", "；".join(values), "资料完整性已检查；实物是否一致仍需核对")


def _eligibility_check(response, asin, marketplace):
    value = response.get("payload")
    if not isinstance(value, dict) or value.get("asin") != asin or value.get("program") != "INBOUND" or value.get("marketplaceId") != marketplace:
        return unknown("eligibility", "Amazon 未返回与本商品、目标站点匹配的资格结果")
    eligible = value.get("isEligibleForProgram")
    codes = value.get("ineligibilityReasonList", [])
    if type(eligible) is not bool or not isinstance(codes, list) or any(not isinstance(c, str) for c in codes):
        return unknown("eligibility", "Amazon 入仓资格结果不完整")
    if eligible and codes:
        return unknown("eligibility", "Amazon 同时返回可入仓和限制原因，需核实")
    if eligible:
        return check("eligibility", "pass", "Amazon 当前返回该商品具备入仓资格；未检查本批数量和账户库容")
    return check("eligibility", "blocked", "；".join(REASONS.get(c, f"Amazon 当前拒绝入仓（{c}）") for c in codes)
                 or "Amazon 当前不允许该商品入仓，未返回具体原因", "到本店卖家平台处理对应限制，再重新检查", codes)


def _prep_check(detail):
    if detail is None:
        return unknown("prep", "Amazon 未返回该 MSKU 的预处理要求")
    category = detail.get("prepCategory") or "UNKNOWN"
    if not isinstance(category, str):
        return unknown("prep", "预处理分类格式异常")
    if category == "UNKNOWN":
        return check("prep", "review", "尚未明确预处理分类", "按实际商品在卖家平台维护分类；不要直接假定无需预处理")
    prep_owner = str(detail.get("prepOwnerConstraint") or "")
    label_owner = str(detail.get("labelOwnerConstraint") or "")
    if prep_owner not in OWNER or label_owner not in OWNER:
        return unknown("prep", "预处理分类已返回，但处理或贴标责任方不完整")
    message = f"{PREP.get(category, category)}；预处理：{OWNER.get(prep_owner, prep_owner)}；贴标：{OWNER.get(label_owner, label_owner)}"
    types = detail.get("prepTypes", [])
    if not isinstance(types, list) or any(not isinstance(t, str) for t in types):
        return unknown("prep", "预处理要求格式异常")
    if types:
        message += "；要求：" + "、".join(str(t) for t in types)
    review = bool(types) or category != "NONE" or prep_owner != "NONE_ONLY" or label_owner not in {"NONE_ONLY", "SELLER_ONLY"}
    return check("prep", "review" if review else "pass", message, "仓库按实际要求处理；涉及 Amazon 服务时先核对费用" if review else "")


def check_batch(auth: dict, items: list[PlanItem], *, sleep=time.sleep, clock=time.monotonic) -> list[ItemResult]:
    credentials = {key: auth.get(key) for key in ("refresh_token", "marketplace_id", "region")}
    marketplace, seller = auth["marketplace_id"], auth["seller_id"]
    reader = _Reader(credentials, sleep, clock)
    summaries, listing_checks, listings = {}, {}, {}
    for item in items:
        if not item.msku:
            listing_checks[item.row_number] = unknown("listing", "计划缺少 MSKU，无法查询商品")
            continue
        if item.msku not in listings:
            listings[item.msku] = reader.call("listing", lambda: get_listings_item(
                **credentials, seller_id=seller, sku=item.msku, included_data="summaries,issues", issue_locale="zh_CN"))
        response = listings[item.msku]
        if response is None:
            listing_checks[item.row_number] = reader.failure("listing")
        else:
            listing_checks[item.row_number], summary = _listing_check(item, response, marketplace)
            if summary:
                summaries[item.row_number] = summary
    asins = list(dict.fromkeys(s["asin"] for s in summaries.values()))
    catalog = reader.call("package", lambda: read_package_catalog(
        **credentials, seller_id=seller, identifiers=asins, identifier_type="ASIN")) if asins else None
    catalog_items = {}
    catalog_entries = (catalog or {}).get("items")
    for entry in catalog_entries if isinstance(catalog_entries, list) else []:
        if isinstance(entry, dict) and entry.get("asin") in asins:
            asin = entry["asin"]
            
            catalog_items[asin] = entry if asin not in catalog_items else None
    mskus = list(dict.fromkeys(item.msku for item in items if item.row_number in summaries))
    client = FbaInboundClient(**credentials, sleep=sleep)
    
    encoded = [s.replace("%", "%25").replace("+", "%2B").replace(",", "%2C") for s in mskus]
    
    prep = reader.call("prep", lambda: client.list_prep_details(marketplace, encoded), retry_throttled=False) if mskus else None
    prep_items = {}
    prep_entries = (prep or {}).get("mskuPrepDetails")
    for detail in prep_entries if isinstance(prep_entries, list) else []:
        if isinstance(detail, dict) and detail.get("msku") in mskus:
            msku = detail["msku"]
            prep_items[msku] = detail if msku not in prep_items else None
    eligibility, results = {}, []
    for item in items:
        summary = summaries.get(item.row_number, {})
        asin = summary.get("asin", "")
        checks = [_plan_check(item), listing_checks[item.row_number]]
        checks.extend(_listing_issues(listings.get(item.msku), item, marketplace))
        if asin:
            checks.append(_package_check(catalog_items.get(asin), marketplace) if catalog is not None else reader.failure("package"))
            if asin not in eligibility:
                response = reader.eligibility(asin)
                eligibility[asin] = _eligibility_check(response, asin, marketplace) if response is not None else reader.failure("eligibility")
            checks.append(eligibility[asin])
            checks.append(_prep_check(prep_items.get(item.msku)) if prep is not None else reader.failure("prep"))
        else:
            checks.extend(unknown(key, "商品编码尚未核实，未执行此项检查") for key in ("package", "eligibility", "prep"))
        status = next(s for s in ("blocked", "unknown", "review", "pass") if any(c.status == s for c in checks))
        results.append(ItemResult(
            row_number=item.row_number, amazon_asin=asin, amazon_fnsku=str(summary.get("fnSku") or ""),
            amazon_name=str(summary.get("itemName") or ""), status=status,
            complete=all(c.status != "unknown" for c in checks), checks=checks,
            checked_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        ))
    return results
