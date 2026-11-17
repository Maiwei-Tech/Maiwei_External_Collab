"""负责人看板的显式店铺选择；只收窄现有 ACL，空选绝不回退全量。"""
import json
from contextvars import ContextVar

from fastapi import HTTPException, Request
from sqlalchemy import bindparam, text

from perf_cache import endpoint_cache_scope

dashboard_shops = ContextVar("dashboard_shops", default=None)


async def bind_dashboard_shops(request: Request):
    raw = request.query_params.get("dashboard_shops")
    if raw is None or request.method != "GET":
        yield
        return
    try:
        values = json.loads(raw)
        if not isinstance(values, list) or len(values) > 500:
            raise ValueError()
        if any(not isinstance(v, str) or not v.strip() or len(v) > 120 for v in values):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="店铺选择无效")
    selection = (tuple(sorted(set(v.strip() for v in values))), request.query_params.get("dashboard_person", ""))
    token = dashboard_shops.set(selection)
    cache_token = endpoint_cache_scope.set(json.dumps([endpoint_cache_scope.get(), "dashboard-shops-v1", selection], ensure_ascii=False))
    try:
        yield
    finally:
        endpoint_cache_scope.reset(cache_token)
        dashboard_shops.reset(token)


def narrow_dashboard_sids(conn, allowed):
    selection = dashboard_shops.get()
    if selection is None:
        return allowed
    shops, person = selection
    if not shops or allowed == []:
        return []
    query = text("""
        SELECT DISTINCT sid FROM amz_shop_list
        WHERE Shop_Name IN :shops AND sid IS NOT NULL
          AND (:person = '' OR :person = 'all' OR TRIM(person_in_charge) = :person)
    """).bindparams(bindparam("shops", expanding=True))
    selected = {str(row[0]) for row in conn.execute(query, {"shops": list(shops), "person": person})}
    return sorted(selected if allowed is None else selected.intersection(str(s) for s in allowed))
