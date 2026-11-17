"""Bounded shop-wide trace scope; current Listing identity and existing ACL only."""
from fastapi import HTTPException
from sqlalchemy import bindparam, text
from mwkj2_api.inventory_router import _resolve_restock_operator_scope

MAX_TARGETS = 1000


def shops(conn, db, user, shop, operator, allowed_sids, team="all"):
    owners = _resolve_restock_operator_scope(user, db)
    if allowed_sids == [] or owners == []:
        raise HTTPException(403, '无权查询该店铺采购物流')
    clauses = ["s.Store_status='正常'"]
    if shop != "all":
        clauses.append("s.Shop_Name=:shop")
    params = {'shop': shop, 'limit': MAX_TARGETS + 1}
    expanding = []
    for field, values, key in [('s.sid', allowed_sids, 'sids'), ('s.Merchandising', owners, 'owners')]:
        if values is not None:
            clauses.append(field + ' IN :' + key)
            params[key] = [str(v) for v in values]
            expanding.append(key)
    if operator != 'all':
        clauses.append('s.Merchandising=:operator')
        params['operator'] = operator
    if team != 'all':
        clauses.append('s.Marketing_Team=:team')
        params['team'] = team
    query = text('SELECT s.sid,s.Shop_Name,s.Merchandising FROM amz_shop_list s WHERE ' + ' AND '.join(clauses))
    query = query.bindparams(*(bindparam(k, expanding=True) for k in expanding))
    result = conn.execute(query, params).mappings().all()
    if not result:
        raise HTTPException(403, '当前筛选范围没有可查询的店铺')
    if len(result) > 500:
        raise HTTPException(422, '本次店铺超过500个，请缩小运营或小组范围')
    return [dict(sid=str(row['sid']), shop=row['Shop_Name']) for row in result]


def targets(conn, db, user, shop, operator, allowed_sids, team="all", confirmed_shop_sids=None):
    selected = shops(conn, db, user, shop, operator, allowed_sids, team)
    sids = [row['sid'] for row in selected]
    if shop == 'all':
        if confirmed_shop_sids is None or set(confirmed_shop_sids) != set(sids):
            raise HTTPException(409, '店铺范围已变化，请重新确认本次查询的店铺数量')
    elif len(selected) != 1:
        raise HTTPException(409, '店铺名称不唯一，请核实资料')
    query = text('''SELECT DISTINCT sid,asin,seller_sku,local_sku
        FROM listing WHERE sid IN :sids AND is_delete='0' AND status IN ('0','1')
        AND TRIM(COALESCE(asin,''))<>'' AND TRIM(COALESCE(seller_sku,''))<>''
        AND TRIM(COALESCE(local_sku,''))<>''
        ORDER BY sid,asin,seller_sku LIMIT :limit''').bindparams(bindparam('sids', expanding=True))
    rows = conn.execute(query, {'sids':sids, 'limit':MAX_TARGETS + 1}).mappings().all()
    if len(rows) > MAX_TARGETS:
        raise HTTPException(422, '所选店铺合计超过1000个链接，请使用勾选商品入口分批核查；未截取部分商品查询')
    found = {}
    for row in rows:
        item = dict(sid=str(row['sid']), asin=row['asin'], seller_sku=row['seller_sku'], local_sku=row['local_sku'])
        key = (item['sid'], item['asin'].casefold(), item['seller_sku'].casefold())
        if key in found and found[key]['local_sku'] != item['local_sku']:
            raise HTTPException(409, '本店链接与本地SKU映射冲突，请先核实资料')
        found[key] = item
    return dict(shop=selected[0]['shop'] if len(selected) == 1 else f'{len(selected)} 个店铺', targets=list(found.values()))
