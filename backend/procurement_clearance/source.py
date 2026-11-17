"""Bounded read-only lookups; never creates tables or modifies business data."""
import re
import unicodedata
from collections import defaultdict

from sqlalchemy import bindparam, text

from listing.db import get_db_engine
from procurement_clearance.service import ConversionError, WAREHOUSES


def remark_people(*remarks):
    """Parse explicit parenthesized/labeled names, never choose a first name.

    Unknown names are retained so a known name cannot hide an unmapped coworker.
    Free prose without explicit name formatting stays unresolved.
    """
    people = set()
    for raw in remarks:
        value = unicodedata.normalize("NFKC", str(raw or "")).strip()
        if not value:
            continue
        blocks = re.findall(r"[\(\[【]([^\)\]】]+)[\)\]】]", value)
        blocks += re.findall(r"(?:负责人|运营|申请人|创建人|姓名)\s*[:：]\s*([^。\n]+)", value)
        if not blocks:
            blocks = [value]
        for block in blocks:
            tokens = [p.strip() for p in re.split(r"[,，、;；/\s]+", block) if p.strip()]
            if tokens and all(re.fullmatch(r"[\u4e00-\u9fffA-Za-z·]{2,30}", p) for p in tokens):
                people.update(p for p in tokens if p != "超级管理员")
    return sorted(people)


def resolve_identities(skus, supplemental=None, *, cached_only=False, include_parents=True):
    from procurement_clearance import native_plans, records
    wanted = {s.casefold() for s in skus}
    parents = defaultdict(set)
    plans = defaultdict(dict)
    if supplemental is not None:
        meta = {"status": "uploaded", "source": "上传采购计划表", "queriedAt": records.now().isoformat()}
        for (sku, warehouse), plan in supplemental.items(): plans[sku][warehouse] = dict(plan)
    else:
        try:
            latest, meta = native_plans.cached(wanted) if cached_only else native_plans.latest()
            for (sku, warehouse), plan in latest.items():
                if sku in wanted:
                    p = dict(plan)
                    creator = str(p.get("creator_real_name") or "").strip()
                    p["group_people"] = remark_people(p.get("plan_remark"), p.get("remark")) if creator == "超级管理员" else ([creator] if creator else [])
                    p["group_basis"] = "领星采购计划备注" if creator == "超级管理员" else "领星采购计划创建人"
                    plans[sku][warehouse] = p
        except Exception:
            import logging
            logging.getLogger(__name__).warning("event=clearance.native_plans.unavailable")
            meta = {"status": "failed", "source": "领星采购计划接口", "queriedAt": records.now().isoformat(),
                    "error": "领星采购计划未完整读取，请稍后重新取数或上传采购计划补充表；未使用数据库旧计划"}
            if cached_only:
                meta["error"] = "暂无可用采购计划快照，请上传采购计划补充表或人工指定填写人；本次未请求领星"
    for pp in plans.values():
        for p in pp.values():
            p["plan_source"] = meta["source"]
            p["queried_at"] = meta["queriedAt"]
    from procurement_clearance import owner_routing
    try:
        heads = owner_routing.load_heads()
    except Exception:
        import logging
        logging.getLogger(__name__).warning('event=clearance.owner_heads.unavailable')
        heads = {}
    context = defaultdict(lambda: {'shops': [], 'structure': [], 'departments': [], 'statuses': []})
    with get_db_engine().connect() as conn:
        combos = conn.execute(text(
            "SELECT sku, sku_list FROM productList WHERE is_combo=1 AND sku_list IS NOT NULL LIMIT 100001"
        )).mappings().all() if include_parents else []
        if len(combos) > 100000:
            raise ConversionError("组合资料超出查询上限，请联系管理员")
        for row in combos:
            for child in re.split(r"[,，;；\s]+", row["sku_list"] or ""):
                if child.casefold() in wanted:
                    parents[child.casefold()].add(row["sku"])
        names = sorted({name for pp in plans.values() for p in pp.values()
                        for row in [p, *owner_routing.history(p)] for name in owner_routing.people(row)}
                       | set(owner_routing.FIXED.values()) | owner_routing.ALLOWED
                       | {n for ns in heads.values() for n in ns})
        shop_teams, staff_teams, dept_teams = defaultdict(set), defaultdict(set), defaultdict(set)
        for start in range(0, len(names), 400):
            params = {"names": names[start:start + 400]}
            q = text("SELECT DISTINCT Merchandising AS person, Marketing_Team AS team FROM amz_shop_list "
                     "WHERE Merchandising IN :names AND Marketing_Team IS NOT NULL").bindparams(bindparam("names", expanding=True))
            for r in conn.execute(q, params).mappings():
                if str(r["team"] or "").strip():
                    shop_teams[r["person"].strip()].add(r["team"].strip())
            q = text("SELECT shop_staff AS person, group_name AS team FROM team_staff_structure "
                     "WHERE shop_staff IN :names AND group_name IS NOT NULL").bindparams(bindparam("names", expanding=True))
            for r in conn.execute(q, params).mappings():
                if str(r["team"] or "").strip():
                    staff_teams[r["person"].strip()].add(r["team"].strip())
            q = text("SELECT `姓名` AS person, `部门` AS departments, `账号状态` AS employment_status FROM user_ids WHERE `姓名` IN :names").bindparams(bindparam("names", expanding=True))
            for r in conn.execute(q, params).mappings():
                context[r["person"].strip()]["statuses"].append(str(r["employment_status"] or "").strip())
                for path in re.split(r"[,，;；]", r["departments"] or ""):
                    leaf = path.strip().replace("\\", "/").split("/")[-1]
                    if leaf:
                        dept_teams[r["person"].strip()].add(leaf)
    for name in names:
        context[name].update(shops=sorted(shop_teams[name]), structure=sorted(staff_teams[name]),
                             departments=sorted(dept_teams[name]))
    result = {}
    for sku in wanted:
        for p in plans[sku].values():
            resolved, evidence = set(), set()
            complete = bool(p["group_people"])
            for name in p["group_people"]:
                
                
                candidates = shop_teams[name] or staff_teams[name] or dept_teams[name]
                evidence.update(candidates)
                if len(candidates) != 1:
                    complete = False
                else:
                    resolved.update(candidates)
            p["teams"] = sorted(evidence)
            p["team"] = next(iter(resolved)) if complete and len(resolved) == 1 else ""
        info = {"parents": sorted(parents[sku]), "plans": plans[sku], "planLookup": dict(meta)}
        info['ownerRouting'] = {warehouse: owner_routing.resolve(sku, warehouse, info, context, heads)
                                for warehouse in WAREHOUSES}
        result[sku] = info
    return result
