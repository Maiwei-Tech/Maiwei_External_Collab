"""Short page transactions and durable, per-marketplace synchronization cursors."""
from contextlib import contextmanager
from datetime import timedelta
from sqlalchemy import and_, insert, select, text, update
from .normalize import normalize_order
from .schema import items, orders, runs, states

LOCK_NAME = "portal:amz_business_orders"
OVERLAP = timedelta(minutes=10)
REQUEST_INTERVAL = timedelta(seconds=180)
WINDOW_SIZE = timedelta(days=7)


def state_key(value):
    return and_(states.c.seller_id == value["seller_id"], states.c.marketplace_id == value["marketplace_id"])


@contextmanager
def job_lock(engine, name=LOCK_NAME):
    if engine.dialect.name != "mysql":
        raise RuntimeError("企业订单同步要求业务 MySQL 数据库")
    with engine.connect() as conn:
        acquired = conn.scalar(text("SELECT GET_LOCK(:name, 0)"), {"name": name}) == 1
        conn.commit()
        try:
            yield conn if acquired else None
        finally:
            if acquired:
                try:
                    if conn.in_transaction():
                        conn.rollback()
                    conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                    conn.commit()
                except Exception:
                    
                    conn.invalidate()


@contextmanager
def transaction(conn, name=LOCK_NAME):
    with conn.begin():
        if conn.dialect.name == "mysql":
            owned = conn.scalar(text("SELECT IS_USED_LOCK(:name) = CONNECTION_ID()"), {"name": name})
            if owned != 1:
                raise RuntimeError("企业订单同步数据库锁已失效")
        yield


def enqueue(conn, shops, now, lookback_days=30):
    cutoff = now - timedelta(minutes=5)
    current = {(row.seller_id, row.marketplace_id): dict(row._mapping)
               for row in conn.execute(select(states).with_for_update())}
    for shop in shops:
        previous = current.get(shop.key)
        values = dict(shop_name=shop.name, sid=shop.sid, region=shop.region, updated_at=now)
        if previous is None:
            conn.execute(insert(states).values(
                **values, seller_id=shop.seller_id, marketplace_id=shop.marketplace_id,
                history_start=cutoff - timedelta(days=lookback_days), backfill_until=cutoff,
                requested_until=cutoff, status="pending", next_attempt_at=now,
            ))
        else:
            values["requested_until"] = max(previous["requested_until"], cutoff)
            if previous["status"] in ("blocked", "paused", "idle"):
                values.update(status="pending", failures=0, token_restarts=0,
                              next_attempt_at=now, last_error_code=None)
            conn.execute(update(states).where(state_key(previous)).values(**values))
    return len(shops)


def due_states(conn, shops, now, limit=10):
    available = {shop.key for shop in shops}
    rows = [dict(row) for row in conn.execute(select(states)).mappings()]
    cooldowns = {}
    for row in rows:
        group = row["seller_id"], row["region"]
        if row["api_next_at"]:
            cooldowns[group] = max(cooldowns.get(group, row["api_next_at"]), row["api_next_at"])
        if (row["seller_id"], row["marketplace_id"]) not in available and row["status"] == "pending":
            conn.execute(update(states).where(state_key(row)).values(
                status="paused", last_error_code="authorization_ineligible", updated_at=now))
            if row["run_id"]:
                conn.execute(update(runs).where(runs.c.id == row["run_id"]).values(
                    status="paused", error_code="authorization_ineligible"))
    picked, groups = [], set()
    for row in sorted(rows, key=lambda r: (r["next_attempt_at"], r["updated_at"], r["shop_name"])):
        group = row["seller_id"], row["region"]
        if (len(picked) >= limit or row["status"] != "pending" or group in groups
                or (row["seller_id"], row["marketplace_id"]) not in available
                or row["next_attempt_at"] > now or cooldowns.get(group, now) > now):
            continue
        picked.append(row)
        groups.add(group)
    return picked


def prepare_page(conn, state, shop, now):
    """Freeze a <=7-day window; an existing run keeps its original query/token."""
    values = dict(shop_name=shop.name, sid=shop.sid, updated_at=now)
    if not state["run_id"]:
        previous = state["last_success_end"] or state["history_start"]
        if previous >= state["requested_until"]:
            conn.execute(update(states).where(state_key(state)).values(status="idle", **values))
            return None
        mode = "created" if previous < state["backfill_until"] else "updated"
        start = previous if mode == "created" else max(state["history_start"], previous - OVERLAP)
        end = min(previous + WINDOW_SIZE, state["requested_until"])
        if mode == "created":
            end = min(end, state["backfill_until"])
        run_id = conn.execute(insert(runs).values(
            seller_id=shop.seller_id, marketplace_id=shop.marketplace_id, shop_name=shop.name,
            mode=mode, window_start=start, window_end=end, status="running", created_at=now,
            started_at=now,
        )).inserted_primary_key[0]
        values.update(run_id=run_id, mode=mode, window_start=start, window_end=end,
                      next_token=None, token_restarts=0, failures=0)
    values["api_next_at"] = now + REQUEST_INTERVAL
    conn.execute(update(states).where(state_key(state)).values(**values))
    state = {**state, **values}
    conn.execute(update(runs).where(runs.c.id == state["run_id"]).values(status="running"))
    return state


def next_page_at(conn, shops):
    """Earliest eligible request, including cooldowns from idle/paused siblings."""
    available = {shop.key for shop in shops}
    rows = conn.execute(select(states)).mappings().all()
    cooldowns = {}
    for row in rows:
        group = row["seller_id"], row["region"]
        if row["api_next_at"]:
            cooldowns[group] = max(cooldowns.get(group, row["api_next_at"]), row["api_next_at"])
    ready = [max(row["next_attempt_at"], cooldowns.get(
        (row["seller_id"], row["region"]), row["next_attempt_at"]))
        for row in rows if row["status"] == "pending"
        and (row["seller_id"], row["marketplace_id"]) in available]
    return min(ready, default=None)


def save_orders(conn, raw_orders, shop, now):
    written, business_seen = 0, 0
    normalized = [normalize_order(raw, shop, now) for raw in raw_orders]
    if not normalized:
        return written, business_seen
    
    
    previous_orders = {row["amazon_order_id"]: dict(row) for row in conn.execute(
        select(orders.c.id, orders.c.amazon_order_id, orders.c.amazon_updated_at).where(
            orders.c.seller_id == shop.seller_id, orders.c.marketplace_id == shop.marketplace_id,
            orders.c.amazon_order_id.in_([order["amazon_order_id"] for order, _ in normalized]),
        )).mappings()}
    for order, children in normalized:
        business_seen += int(order["is_business_order"])
        previous = previous_orders.get(order["amazon_order_id"])
        
        if previous is None and not order["is_business_order"]:
            continue
        if previous and order["amazon_updated_at"] < previous["amazon_updated_at"]:
            continue
        if previous:
            order_id = previous["id"]
            conn.execute(update(orders).where(orders.c.id == order_id).values(**order))
        else:
            order_id = conn.execute(insert(orders).values(**order, first_synced_at=now)).inserted_primary_key[0]
        previous_orders[order["amazon_order_id"]] = {"id": order_id, "amazon_updated_at": order["amazon_updated_at"]}
        existing = {row.amazon_order_item_id: row.id for row in conn.execute(
            select(items.c.id, items.c.amazon_order_item_id).where(items.c.order_id == order_id))}
        
        conn.execute(update(items).where(items.c.order_id == order_id).values(is_deleted=True, last_synced_at=now))
        for child in children:
            child_id = existing.get(child["amazon_order_item_id"])
            if child_id is None:
                conn.execute(insert(items).values(order_id=order_id, **child))
            else:
                conn.execute(update(items).where(items.c.id == child_id).values(**child))
        written += 1
    return written, business_seen


def complete_page(conn, state, shop, payload, now, request_id=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("orders"), list):
        raise ValueError("invalid_orders_response")
    pagination = payload.get("pagination") or {}
    if not isinstance(pagination, dict):
        raise ValueError("invalid_pagination")
    token = pagination.get("nextToken")
    if token is not None and (not isinstance(token, str) or not token or token == state["next_token"]):
        raise ValueError("invalid_pagination")
    written, business_seen = save_orders(conn, payload["orders"], shop, now)
    conn.execute(update(runs).where(runs.c.id == state["run_id"]).values(
        status="running" if token else "success", pages=runs.c.pages + 1,
        orders_scanned=runs.c.orders_scanned + len(payload["orders"]),
        business_orders_seen=runs.c.business_orders_seen + business_seen,
        orders_written=runs.c.orders_written + written, error_code=None,
        request_id=request_id, finished_at=None if token else now,
    ))
    values = dict(next_token=token, failures=0, last_error_code=None, next_attempt_at=now, updated_at=now)
    if not token:
        
        requested_until = conn.scalar(select(states.c.requested_until).where(state_key(state)).with_for_update())
        values.update(last_success_end=state["window_end"], run_id=None, mode=None,
                      window_start=None, window_end=None, token_restarts=0,
                      status="pending" if state["window_end"] < requested_until else "idle")
    conn.execute(update(states).where(state_key(state)).values(**values))
    return dict(scanned=len(payload["orders"]), business_seen=business_seen, written=written)


def fail_page(conn, state, now, code, *, retryable=True, retry_after=180, restart_token=False, request_id=None):
    failures = state["failures"] + 1
    retry = retryable and failures < 8
    values = dict(failures=failures, status="pending" if retry else "blocked",
                  last_error_code=code, updated_at=now,
                  next_attempt_at=now + timedelta(seconds=max(retry_after, min(3600, 180 * 2 ** min(failures - 1, 5)))))
    if restart_token:
        values.update(next_token=None, token_restarts=state["token_restarts"] + 1)
    conn.execute(update(states).where(state_key(state)).values(**values))
    conn.execute(update(runs).where(runs.c.id == state["run_id"]).values(
        status="retry" if retry else "blocked", error_code=code, request_id=request_id))


def defer_quota(conn, state, until):
    conn.execute(update(states).where(state_key(state)).values(api_next_at=until))
