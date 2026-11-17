"""只读现役店铺目录、运营单量表和14天件数，不回写 NAS 或业务库。"""
import shutil
from datetime import timedelta
from tempfile import TemporaryDirectory

from sqlalchemy import bindparam, text

from .collector import sales_shop_clause
from .service import find_sheet_file, load_operator_folders, resolve_folder
from .writer import SHEET_NAME, looks_like_asin, read_layout
from .weekly_rules import AMAZON_MARKETS, week_closed


def directory(conn, names):
    if not names:
        return {}
    rows = conn.execute(text(
        "SELECT Shop_Name AS shop, sid, Merchandising AS person, marketplace_id, Store_status "
        "FROM amz_shop_list WHERE Shop_Name IN :names"
    ).bindparams(bindparam("names", expanding=True)), {"names": sorted(set(names))}).mappings().all()
    result = {}
    for name in names:
        shops = [x for x in rows if x["shop"] == name]
        if len(shops) != 1:
            result[name] = {"shop": name, "problem": "店铺目录未唯一匹配"}
            continue
        row = dict(shops[0])
        row["marketplace_id"] = str(row.get("marketplace_id") or "").strip()
        row["market"] = AMAZON_MARKETS.get(row["marketplace_id"])
        row["person"] = str(row.get("person") or "").strip()
        users = conn.execute(text(
            "SELECT `用户 ID` AS user_id, `账号状态` AS status FROM user_ids WHERE TRIM(`姓名`)=:person"
        ), {"person": row["person"]}).mappings().all() if row["person"] else []
        row["user_id"] = str(users[0]["user_id"] or "").strip() if len(users) == 1 and str(users[0]["status"]).strip() == "正常" else ""
        if not row["market"]:
            row["market_problem"] = "店铺站点未知，周日完整性无法确认"
        if str(row["Store_status"] or "").strip() != "正常":
            row["traffic_problem"] = "店铺授权状态异常，访客/转化暂不可校验"
        if not row["user_id"]:
            row["problem"] = "负责运营未唯一匹配有效飞书账号"
        result[name] = row
    return result


def traffic_auth(conn, shop, market_id):
    rows = conn.execute(text(
        "SELECT seller_id, marketplace_id, refresh_token FROM sp_shop_auth WHERE name=:shop AND is_active=1"
    ), {"shop": shop}).mappings().all()
    if len(rows) != 1:
        return None
    auth = {k: str(v or "").strip() for k, v in rows[0].items()}
    if (str(auth.get("marketplace_id") or "").strip() != market_id
            or not str(auth.get("seller_id") or "").strip()
            or not str(auth.get("refresh_token") or "").strip()):
        return None
    return auth


def read_members(shop, folders):
    folder, _ = resolve_folder(shop.get("folder_override"), shop["operator_name"], folders)
    if not folder:
        raise ValueError("单量表目录缺失或不唯一")
    original = find_sheet_file(folder, shop["shop_name"], shop.get("file_pattern"))
    
    with TemporaryDirectory(prefix="listing-weekly-") as temp:
        from pathlib import Path
        local = Path(temp) / original.name
        shutil.copyfile(original, local)
        layout = read_layout(local, shop.get("sheet_name") or SHEET_NAME)
        members = sorted({x.strip().upper() for x in layout.asin_rows if looks_like_asin(x)})
    if not members:
        raise ValueError("单量表没有有效 ASIN")
    return members


def sales(conn, shop, start, members, known_days, route, now):
    clause, params = sales_shop_clause(shop["shop_name"], shop["sales_scope"])
    rows = conn.execute(text(
        "SELECT /*+ MAX_EXECUTION_TIME(5000) */ ASIN, order_time, SUM(Sales) AS units "
        "FROM sale_all WHERE " + clause + " AND order_time >= :first AND order_time < :end "
        "AND ASIN IS NOT NULL AND ASIN <> '' GROUP BY ASIN, order_time"
    ), {**params, "first": start - timedelta(days=7), "end": start + timedelta(days=7)}).mappings()
    daily, present = {}, set(known_days)
    for row in rows:
        day = row["order_time"].isoformat() if hasattr(row["order_time"], "isoformat") else str(row["order_time"])[:10]
        present.add(day)
        asin = str(row["ASIN"]).strip().upper()
        if asin in members:
            if row["units"] is None:
                raise ValueError("销量件数为空")
            value = float(row["units"])
            if value < 0 or value != value or value == float("inf"):
                raise ValueError("销量包含无效件数")
            daily.setdefault(asin, {})[day] = value
    missing = []
    for i in range(-7, 7):
        day = start + timedelta(days=i)
        if day.isoformat() not in present:
            missing.append(day.isoformat())
    
    earliest = shop.get("earliest_run_at")
    if (not week_closed(now, route["market"], start)
            or (earliest and now.strftime("%H:%M") < earliest)):
        last = (start + timedelta(days=6)).isoformat()
        missing = sorted(set(missing) | {last})
    return {"members": members, "daily": daily, "missing_days": missing,
            "sales_scope": shop["sales_scope"], "source": "单量表ASIN清单 + sale_all.Sales件数"}


def known_days(db, shop, start):
    from .models import AmzDailySheetSnapshot
    rows = db.query(AmzDailySheetSnapshot.stat_date).filter(
        AmzDailySheetSnapshot.shop_name == shop,
        AmzDailySheetSnapshot.stat_date >= start - timedelta(days=7),
        AmzDailySheetSnapshot.stat_date < start + timedelta(days=7),
        AmzDailySheetSnapshot.status == "ok",
    ).all()
    return [day.isoformat() for (day,) in rows]


def load_shop(shop, route, start, now, known, *, members=None):
    from .service import get_business_engine
    if not members:
        folders = load_operator_folders([shop["operator_name"]]) if not shop.get("folder_override") else {}
        members = read_members(shop, folders)
    with get_business_engine().connect() as conn:
        return sales(conn, shop, start, members, known, route, now)
