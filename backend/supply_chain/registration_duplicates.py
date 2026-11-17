"""Exact internal competitor references; no plagiarism verdict or external writes."""
import logging
from html import unescape
import re
from urllib.parse import parse_qs, unquote, urlsplit

from sqlalchemy import bindparam, text

from company_insights.references import identity_map, name_key
from company_insights.similarity import asin_refs

logger = logging.getLogger(__name__)
POLICY_KEY = "company_reference_policy"
POLICY_VERSION = 1
BLOCK_MESSAGE = "公司已经有类似产品，因同质化产品数据过多，暂不允许录入。请核对已有产品后再处理。"
REVIEW_MESSAGE = "公司类似产品匹配依据待核对，暂不允许录入；请核对竞品站点、卖家和人员归属后重试。"
URLS = re.compile(r"(?:https?://|(?<![\w.-])(?:www\.)?amazon\.[a-z.]+/).*?(?=https?://|[\s<>\"',，;；]|$)", re.I)
LIMIT = 200


def public_audit(value):
    """Keep cross-shop identities in the job, not an operator's task audit response."""
    if isinstance(value, list):
        items = [public_audit(v) for v in value]
        return value if all(a is b for a, b in zip(items, value)) else items
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        result[key] = ({k: v for k, v in item.items() if k != "matches"}
                       if key == "company_reference" and isinstance(item, dict) and "matches" in item
                       else public_audit(item))
    return value if all(result[k] is v for k, v in value.items()) else result


def references(requirements):
    from listing.services.competitor_rapidapi import country_from_amazon_url, extract_asin
    result = set()
    for key in ("Amazon参考链接1", "Amazon参考链接2", "Amazon参考链接3", "competitor_asin", "竞品ASIN"):
        raw = unescape(str(requirements.get(key) or ""))
        for match in URLS.finditer(raw):
            url = match.group().rstrip(")）]。")
            try:
                parts = urlsplit(url if "://" in url else "https://" + url)
                host = (parts.hostname or "").lower()
                country = country_from_amazon_url(parts.geturl()) if re.search(r"(?:^|\.)amazon\.[a-z.]+$", host) else None
                site = "UK" if country == "GB" else country
                query = parse_qs(parts.query)
                sellers = {v.strip() for k in ("m", "smid", "seller", "me") for v in query.get(k, []) if v.strip()}
                seller = next(iter(sellers)) if len(sellers) == 1 else "conflicting" if sellers else ""
            except ValueError:
                site, seller = None, ""
            decoded = unquote(url)
            asin = extract_asin(decoded)
            if asin and re.search(rf"(?<![A-Z0-9]){re.escape(asin)}(?![A-Z0-9])", decoded, re.I):
                result.add((site, asin, seller))
        result.update((None, asin, "") for _, asin in asin_refs(URLS.sub(" ", raw)))
    known = {asin for site, asin, _ in result if site}
    return {r for r in result if r[0] or r[1] not in known}


def load_matches(asins):
    from supply_chain.source import get_db_engine
    with get_db_engine().connect() as conn:
        rows = [dict(r) for r in conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */
            sid, local_sku, asin, seller_sku FROM listing
            WHERE asin IN :asins AND status=1 AND is_delete=0
            AND (parent_asin IS NULL OR parent_asin='' OR parent_asin<>asin)
            ORDER BY sid, asin, seller_sku LIMIT 201""").bindparams(bindparam("asins", expanding=True)),
            {"asins": asins}).mappings()]
        if not rows or len(rows) > LIMIT:
            return rows, {}
        shops = {str(r["sid"]): dict(r) for r in conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */
            sid, Shop_Name AS name, Merchandising AS operator, marketplace_id,
            Amazon_Store_id AS seller_id FROM amz_shop_list WHERE sid IN :sids""").bindparams(
                bindparam("sids", expanding=True)), {"sids": sorted({str(r["sid"]) for r in rows})}).mappings()}
    return rows, shops


def people(sessions):
    from auth.models import User, UserAlias
    with sessions() as db:
        users = db.query(User.id, User.full_name, User.is_active).filter(User.is_active.is_(True)).all()
        aliases = db.query(UserAlias.user_id, UserAlias.alias).all()
    active = {r.id for r in users}
    return identity_map(users, [r for r in aliases if r.user_id in active]), active


def evaluate(snapshot, refs, rows, shops, identities, active_ids):
    from listing.services.copy_workbench import MARKETS
    from listing.services.competitor_rapidapi import site_abbr_to_rapid_country
    sites = {row[3]: row[0] for row in MARKETS}
    source_id = "uid:" + str(snapshot.get("requester_id"))
    source_known = snapshot.get("requester_id") in active_ids
    matches, pending, same = [], False, False
    for row in rows:
        if str(row.get("local_sku") or "").strip().upper() == snapshot["sku"].strip().upper():
            continue
        shop = shops.get(str(row["sid"]), {})
        site = sites.get(shop.get("marketplace_id"))
        if not site and re.fullmatch(r"A[A-Z0-9]{8,20}", str(shop.get("marketplace_id") or "")):
            country = site_abbr_to_rapid_country(str(shop.get("name") or "").rsplit("-", 1)[-1])
            site = "UK" if country == "GB" else country
        person = identities.get(name_key(shop.get("operator")))
        for ref_site, asin, seller in refs:
            if asin != str(row["asin"]).strip().upper() or ref_site and site and ref_site != site:
                continue
            if not ref_site or not site or not person or not source_known or (
                    seller and seller != str(shop.get("seller_id") or "").strip()):
                pending = True
                continue
            if person["id"] == source_id:
                same = True
                continue
            evidence = {"sid": str(row["sid"]), "sku": row.get("local_sku"), "asin": asin,
                        "site": site, "msku": row.get("seller_sku"), "owner_id": person["id"]}
            if evidence not in matches:
                matches.append(evidence)
    if matches:
        return {"status": "blocked", "reason_code": "company_product_homogeneity",
                "message": BLOCK_MESSAGE, "matches": matches}
    if pending:
        return {"status": "review_required", "reason_code": "company_reference_unverified", "message": REVIEW_MESSAGE}
    return {"status": "passed", "reason_code": "same_person" if same else "no_exact_company_reference",
            "message": "同一人员名下店铺的引用，不拦截" if same else "竞品ASIN和站点未命中其他人员的公司在售产品"}


def check(snapshot, sessions):
    refs = references(snapshot["requirements"])
    if not refs:
        return {"status": "not_applicable", "message": "未提供可核验竞品ASIN，本项无匹配依据；不代表公司没有类似产品"}
    if len(refs) > 50:
        return {"status": "review_required", "reason_code": "reference_limit", "message": "竞品引用过多，请核对后再录入"}
    try:
        rows, shops = load_matches(sorted({r[1] for r in refs}))
        if len(rows) > LIMIT:
            return {"status": "review_required", "reason_code": "match_limit", "message": "公司竞品命中较多，请管理员核对，未按截断结果放行"}
        if not rows:
            return {"status": "passed", "reason_code": "no_company_asin", "message": "竞品ASIN未命中公司当前在售产品"}
        identities, active_ids = people(sessions)
        return evaluate(snapshot, refs, rows, shops, identities, active_ids)
    except Exception as exc:
        logger.warning("supply_chain.company_reference_unavailable sku=%s error_type=%s", snapshot["sku"], type(exc).__name__)
        return {"status": "review_required", "reason_code": "source_unavailable",
                "message": "公司类似产品检查暂不可用，结果待核对，暂不录入；请稍后重试"}
