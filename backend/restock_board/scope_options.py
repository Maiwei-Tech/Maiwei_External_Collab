"""Keep authorized shops discoverable even without current operating rows."""
from sqlalchemy import bindparam, text
from .jingpu_queue import JP_GROUPS
from .jingpu_pan_eu import european_shop, european_shop_members
from mwkj2_api.reporting_groups import reporting_filter, PRECISION_REPORTING_SHOPS


def precision_shop(shop, team):
    return team in JP_GROUPS or shop in PRECISION_REPORTING_SHOPS.values()


def resolve_pan_eu_scope(conn, shop, sid_filter, allowed_operator_names):
    """Expand a virtual shop only through the caller's authorized real shops."""
    if not str(shop or "").endswith("-欧洲"):
        return shop, sid_filter
    members = european_shop_members(shop)
    if not members or sid_filter == [] or allowed_operator_names == []:
        return "all", []
    params = {"member_shops": members, "precision_teams": JP_GROUPS}
    conditions = ["s.Shop_Name IN :member_shops", reporting_filter('jp', "s.Marketing_Team IN :precision_teams", "s.sid"),
                  "s.Store_status='正常'"]
    expanding = ["member_shops", "precision_teams"]
    for values, column, key in ((sid_filter, "s.sid", "sids"),
                               (allowed_operator_names, "s.Merchandising", "owners")):
        if values is not None:
            conditions.append(f"{column} IN :{key}")
            params[key] = [str(value) for value in values]
            expanding.append(key)
    query = text(f"""SELECT DISTINCT s.sid FROM amz_shop_list s
        WHERE {' AND '.join(conditions)} ORDER BY s.sid""").bindparams(
            *(bindparam(key, expanding=True) for key in expanding))
    return "all", [str(row["sid"]) for row in conn.execute(query, params).mappings()]


def normalize_pan_eu_options(options):
    """Group precision Europe labels, retaining authorized real shop aliases."""
    relations, aliases = {}, {}
    for relation in options.get("relations", []):
        original = relation.get("shop") or ""
        team = relation.get("team") or ""
        display = european_shop(original) if precision_shop(original, team) else original
        key = (display, relation.get("operator") or "", team)
        relations.setdefault(key, set()).add(original)
        aliases.setdefault(original, set()).add(display)
    display_members = {}
    for original in options.get("shops", []):
        for display in aliases.get(original, {original}):
            display_members.setdefault(display, set()).add(original)
    no_data = set(options.get("noDataShops", []))
    normalized_relations = []
    for (shop, operator, team), members in sorted(relations.items()):
        relation = dict(shop=shop, operator=operator, team=team)
        if shop.endswith("-欧洲") and any(precision_shop(member, team) for member in members):
            relation["memberShops"] = sorted(members)
        normalized_relations.append(relation)
    return dict(options, shops=sorted(display_members), relations=normalized_relations,
                noDataShops=sorted(shop for shop, members in display_members.items()
                                   if members <= no_data))


def expand_shop_options(conn, sid_filter, operator_names, data_relations, *, group_europe=False):
    params = {"precision_teams": JP_GROUPS}
    conditions = ["s.Shop_Name IS NOT NULL", "s.Shop_Name <> ''",
                  "(s.Store_status IS NULL OR s.Store_status <> '授权异常')"]
    for values, column, prefix in ((sid_filter, "s.sid", "sid"),
                                    (operator_names, "s.Merchandising", "op")):
        if values is None:
            continue
        if not values:
            conditions.append("1=0")
            continue
        keys = []
        for i, value in enumerate(values):
            key = f"{prefix}{i}"
            params[key] = value
            keys.append(f":{key}")
        conditions.append(f"{column} IN ({','.join(keys)})")
    
    
    shops = conn.execute(text(f"""SELECT DISTINCT s.Shop_Name AS shop,
        s.Merchandising AS operator_name,s.Marketing_Team AS team_name,
        CASE WHEN {reporting_filter('jp', 's.Marketing_Team IN :precision_teams', 's.sid')} AND EXISTS (
            SELECT 1 FROM listing l WHERE l.sid=CAST(s.sid AS CHAR)
            AND l.status='1' AND l.is_delete='0'
        ) THEN 1 ELSE 0 END AS has_precision_data
        FROM amz_shop_list s WHERE {' AND '.join(conditions)}
    """).bindparams(bindparam("precision_teams", expanding=True)), params).mappings().all()
    data_relations = list(data_relations)
    data_shops = {r.get("shop") for r in data_relations if r.get("shop")}
    data_shops.update(r['shop'] for r in shops if r['has_precision_data'])
    relations = sorted({(r.get("shop") or "", r.get("operator_name") or "",
                         r.get("team_name") or "") for r in [*data_relations, *shops]})
    options = dict(
        shops=sorted({s for s, _, _ in relations if s}),
        operators=sorted({o for _, o, _ in relations if o}),
        teams=sorted({t for _, _, t in relations if t}),
        relations=[dict(shop=s, operator=o, team=t) for s, o, t in relations],
        noDataShops=sorted({r["shop"] for r in shops} - data_shops),
    )
    return normalize_pan_eu_options(options) if group_europe else options
