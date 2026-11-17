"""两个 FBA 页面共用的记录分页，先按归属过滤再搜索、计数。"""
from sqlalchemy import text


def list_history(engine, scope, *, table, columns, page=1, page_size=10, keyword=""):
    if table not in {"fba_shipment_run", "fba_invoice_run"}:
        raise ValueError("unsupported history table")
    page_size = max(1, min(int(page_size), 100))
    page = max(1, int(page))
    where = scope.where()
    params = scope.params()
    keyword = keyword.strip()
    if keyword:
        
        escaped = keyword.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params["keyword"] = "%" + escaped + "%"
        where += " AND (serial_number LIKE :keyword ESCAPE '!' OR shop_name LIKE :keyword ESCAPE '!')"
    with engine.connect() as conn:
        total = conn.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {where}"), params).scalar_one()
        page = min(page, max(1, (total + page_size - 1) // page_size))
        rows = conn.execute(text(
            f"SELECT {columns} FROM {table} WHERE {where}"
            " ORDER BY updated_at DESC, id DESC LIMIT :limit OFFSET :offset"
        ), {**params, "limit": page_size, "offset": (page - 1) * page_size}).mappings().all()
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "pageSize": page_size}
