"""Read-only Listing portfolio for weekly focus, before presentation filters.

No profit API calls, side effects, or automatic weekly issuance in this module.
The caller must supply the full ACL-checked candidates for the operator.
"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text

from restock_board.listing_groups import parent_identity_map, aggregate_listing_metrics


def offer_key(row):
    return (str(row.get("sid") or "").strip(),
            str(row.get("asin") or "").strip().upper(),
            str(row.get("sellerSku") or row.get("seller_sku") or "").strip().casefold())


def query_offer_key(row):
    return (str(row.get("sid") or "").strip(), str(row.get("asin") or "").strip(),
            str(row.get("sellerSku") or row.get("seller_sku") or "").strip())


def attach_operating_grades(conn, candidates, *, today):
    """Use the grade snapshot, not listing.level; ambiguous rows remain unknown."""
    from mwkj2_api.inventory_router import PUHUO_GRADE_SNAPSHOT_TABLE
    keys = sorted({query_offer_key(row) for row in candidates if all(offer_key(row))})
    by_key = defaultdict(list)
    sids = sorted({key[0] for key in keys})
    date_params = {"today": today, **{f"s{i}": sid for i, sid in enumerate(sids)}}
    date_scope = ",".join(f":s{i}" for i in range(len(sids)))
    latest = {str(row["sid"]): row["snapshot_date"] for row in conn.execute(text(f"""
        SELECT sid,MAX(snapshot_date) AS snapshot_date FROM {PUHUO_GRADE_SNAPSHOT_TABLE}
        WHERE sid IN ({date_scope}) AND snapshot_date<=:today GROUP BY sid
    """), date_params).mappings()} if sids else {}
    keys = [key for key in keys if latest.get(key[0])]
    for offset in range(0, len(keys), 200):
        params = {}
        tuples = []
        for i, key in enumerate(keys[offset:offset + 200]):
            params.update({f"sid{i}": key[0], f"asin{i}": key[1], f"sku{i}": key[2]})
            params[f"date{i}"] = latest[key[0]]
            tuples.append(f"(:sid{i},:asin{i},:sku{i},:date{i})")
        records = conn.execute(text(f"""
            SELECT pg.sid,pg.asin,pg.seller_sku,pg.local_sku,pg.grade,pg.snapshot_date
            FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
            WHERE (pg.sid,pg.asin,pg.seller_sku,pg.snapshot_date) IN ({','.join(tuples)})
        """), params).mappings()
        for row in records:
            by_key[offer_key(row)].append(row)
    for candidate in candidates:
        matches = by_key[offer_key(candidate)]
        candidate.update(grade=None, gradeSnapshotDate=None, gradeSource="unavailable")
        if len(matches) != 1:
            continue
        match = matches[0]
        if str(match.get("local_sku") or "").strip().casefold() != str(candidate.get("localSku") or "").strip().casefold():
            continue
        candidate.update(grade=match["grade"], gradeSnapshotDate=str(match["snapshot_date"]),
                         gradeSource="puhuo_listing_grade_snapshot")


def build_listing_portfolio(candidates, listing_rows, sales, *, today):
    """Only emit candidate offers; a partly visible family is explicitly incomplete."""
    sources = list(listing_rows)
    parents = parent_identity_map(sources)
    source_by_offer = defaultdict(list)
    family_members = defaultdict(set)
    parent_rows = defaultdict(list)
    for row in sources:
        key = offer_key(row)
        parent_rows[key[:2]].append(row)
        if str(row.get("status")) != "1" or not all(key):
            continue
        source_by_offer[key].append(row)
        family = (key[0], parents.get(key[:2], key[1]))
        family_members[family].add(key)
    candidates_by_key = defaultdict(list)
    for row in candidates:
        candidates_by_key[offer_key(row)].append(row)
    groups = defaultdict(list)
    for key, entries in candidates_by_key.items():
        if not all(key) or key[0] == "0":
            continue
        family = (key[0], parents.get(key[:2], key[1]))
        source = source_by_offer.get(key, [])
        row = dict(entries[0])
        row.update(salesStart=(today - timedelta(days=29)).isoformat(),
                   salesEnd=today.isoformat(), sales30d=sales.get(key),
                   identityComplete=len(entries) == 1 and len(source) == 1)
        groups[family].append(row)
    result = []
    for (sid, asin), children in sorted(groups.items()):
        complete = (all(r["identityComplete"] for r in children)
                    and {offer_key(r) for r in children} == family_members[(sid, asin)])
        rank_sources = parent_rows.get((sid, asin), [])
        ranks = {(str(r.get("seller_rank") or "").strip(),
                  str(r.get("seller_category") or "").strip()) for r in rank_sources}
        rank = None
        if len(ranks) == 1:
            value, category = next(iter(ranks))
            if value.isdigit() and int(value) > 0 and category:
                rank = {"value": int(value), "category": category,
                        "asOf": str(max((str(r.get("synced_at") or "") for r in rank_sources), default=""))}
        metrics = aggregate_listing_metrics(children, parent_rank=rank)
        if not complete:
            metrics.update(sales30d=None, salesComplete=False)
        operators = {r.get("operator") for r in children if r.get("operator")}
        result.append(dict(sid=sid, listingAsin=asin, children=children,
                           operator=next(iter(operators)) if len(operators) == 1 else None,
                           identityComplete=complete and len(operators) == 1,
                           metrics=metrics,
                           isParent=any(str(r.get("asin")).upper() != asin for r in children)))
    return result


def fetch_listing_portfolio(conn, candidates, *, today):
    rows = list(candidates)
    sids = sorted({offer_key(r)[0] for r in rows} - {"", "0"})
    if not sids:
        return []
    params = {f"sid{i}": sid for i, sid in enumerate(sids)}
    scope = ",".join(f":{name}" for name in params)
    sources = conn.execute(text(f"""
        SELECT sid, asin, seller_sku, parent_asin, status,
               seller_rank, seller_category, synced_at
        FROM listing WHERE sid IN ({scope}) AND is_delete = '0'
        ORDER BY sid, asin, seller_sku LIMIT 50001
    """), params).mappings().all()
    if len(sources) > 50000:
        raise ValueError("Listing portfolio exceeds verified source limit")
    keys = sorted({query_offer_key(r) for r in rows if all(offer_key(r))})
    sales = {}
    for offset in range(0, len(keys), 200):
        chunk = keys[offset:offset + 200]
        params = {"start": today - timedelta(days=29), "end": today + timedelta(days=1)}
        conditions = []
        for i, key in enumerate(chunk):
            params.update({f"s{i}": key[0], f"a{i}": key[1], f"k{i}": key[2]})
            conditions.append(f"(:s{i}, :a{i}, :k{i})")
        data = conn.execute(text(f"""
            SELECT sid, ASIN AS asin, MSKU AS seller_sku,
                   CASE WHEN COUNT(*) = COUNT(Sales) THEN SUM(Sales) END AS sales
            FROM sale_all
            WHERE (sid, ASIN, MSKU) IN ({','.join(conditions)})
              AND order_time >= :start AND order_time < :end
            GROUP BY sid, ASIN, MSKU
        """), params).mappings().all()
        
        
        sales.update({(key[0], key[1].upper(), key[2].casefold()): 0 for key in chunk})
        sales.update({offer_key(row): row["sales"] for row in data})
    return build_listing_portfolio(rows, sources, sales, today=today)
