"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from config import config

RECORDS_TABLE = "amazon_listing_records"

FIRST_CHECK_AFTER_MINUTES = 120     



FINAL_CHECK_AFTER_HOURS = 50
LOOKBACK_DAYS = 7                   
MAX_PER_RUN = 150                   
SLEEP_BETWEEN = 0.25                
MAX_CARD_ROWS = 20                  

def _cfg() -> Dict[str, Any]:
    return ((config.get("listing") or {}).get("submission_recheck") or {})


def _as_datetime(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def ensure_columns(engine: Engine) -> None:
    """只读检查既有列;运行时和注册期不得执行 DDL。"""
    have = {c["name"] for c in inspect(engine).get_columns(RECORDS_TABLE)}
    if not {"recheck_state", "recheck_note"} <= have:
        raise RuntimeError("Listing 回查结构不完整,请由运维补齐既有 recheck_state/recheck_note 列")


def _candidates(engine: Engine, *, limit: int, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """只跟进有真实 SUBMIT 的商品;手动 QUERY/PATCH 不使它退出跟进。

    首查优先,其余按最久未查排序。失败查询也记尝试时间,避免异常店铺长期占满队列。
    频率是最小间隔,积压由单轮硬上限分批消化,不扫全量 Amazon 在线库存。
    """
    now = now or datetime.now()
    binary = "BINARY" if engine.dialect.name == "mysql" else "BLOB"
    sql = text(f"""
        SELECT r.id, r.sku, r.shop_id, r.sid, r.shop_name, r.marketplace_id, r.seller_id,
               r.product_type, r.submitted_at, r.last_checked_at, r.updated_at,
               r.asin, r.recheck_state, r.recheck_note, r.last_operation, r.ok
        FROM {RECORDS_TABLE} r
        WHERE r.submitted_at IS NOT NULL AND r.submitted_at <= :first_due
          AND (r.last_operation = 'SUBMIT' OR EXISTS (
              SELECT 1 FROM amazon_listing_submission_events e
              WHERE e.record_id = r.id AND e.operation = 'SUBMIT'
                AND CAST(e.seller_id AS {binary}) = CAST(r.seller_id AS {binary})
                AND CAST(e.marketplace_id AS {binary}) = CAST(r.marketplace_id AS {binary})
                AND CAST(e.sku AS {binary}) = CAST(r.sku AS {binary})
          ))
          AND (
                r.last_checked_at IS NULL OR r.last_checked_at <= :daily_due
             OR (r.submitted_at >= :recent AND COALESCE(r.recheck_state, '') <> 'live'
                 AND r.last_checked_at <= :hourly_due)
          )
        ORDER BY CASE WHEN r.last_checked_at IS NULL AND r.submitted_at >= :recent THEN 0 ELSE 1 END,
                 COALESCE(r.last_checked_at, r.submitted_at), r.id
        LIMIT :lim
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {
            "first_due": now - timedelta(minutes=FIRST_CHECK_AFTER_MINUTES),
            "recent": now - timedelta(days=LOOKBACK_DAYS),
            "hourly_due": now - timedelta(hours=1), "daily_due": now - timedelta(days=1),
            "lim": max(1, min(int(limit), MAX_PER_RUN)),
        }).mappings().all()
    return [{**r, "age_hours": (now - _as_datetime(r["submitted_at"])).total_seconds() / 3600}
            for r in rows]


def _auth_for(engine: Engine, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """按店铺名取该店自己的 SP-API 授权;取不到再退按 seller_id 匹配。

    ★ 不能用「按 marketplace 取一个活跃授权」——那会拿到同站点别家店的 token,
    查出来的是别人的 listing(DEMO-228D-UK 和 DEMO-CE8B-UK 都是 UK 站)。
    """
    with engine.connect() as conn:
        if row.get("shop_name"):
            hit = conn.execute(text("""
                SELECT id, name, seller_id, marketplace_id, region, refresh_token
                FROM sp_shop_auth
                WHERE is_active = 1 AND name = :nm AND marketplace_id = :mp AND seller_id = :seller
                ORDER BY id DESC LIMIT 1
            """), {"nm": row["shop_name"], "mp": row["marketplace_id"],
                   "seller": row["seller_id"]}).mappings().first()
            if hit:
                return dict(hit)
        if row.get("seller_id"):
            hit = conn.execute(text("""
                SELECT id, name, seller_id, marketplace_id, region, refresh_token
                FROM sp_shop_auth
                WHERE is_active = 1 AND seller_id = :sid AND marketplace_id = :mp
                ORDER BY id DESC LIMIT 1
            """), {"sid": row["seller_id"], "mp": row["marketplace_id"]}).mappings().first()
            if hit:
                return dict(hit)
    return None


def _legacy_image_candidate(row: Dict[str, Any]) -> bool:
    """扩展状态跟进不得扩大现有自动补图的真实 Amazon 写入候选。"""
    if row.get("recheck_state") == "awaiting_image":
        return True
    if (row.get("last_operation") != "SUBMIT" or str(row.get("ok")) != "1"
            or float(row["age_hours"]) > LOOKBACK_DAYS * 24):
        return False
    checked = _as_datetime(row.get("last_checked_at"))
    return checked is None or (
        float(row["age_hours"]) >= FINAL_CHECK_AFTER_HOURS
        and checked < _as_datetime(row["submitted_at"]) + timedelta(hours=FINAL_CHECK_AFTER_HOURS))


def _parent_theme(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """提交的是不是变体父体?是就返回变体维度名(取不到名字就返回「变体」),不是返回 None。"""
    attrs = ((payload or {}).get("attributes") or {})

    def _first(key, field="value"):
        v = attrs.get(key)
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v[0].get(field)
        return None

    if str(_first("parentage_level") or "").lower() != "parent":
        return None
    return _first("variation_theme", "name") or _first("variation_theme") or "变体"


def _submitted_children(engine: Engine, row: Dict[str, Any]) -> Optional[List[str]]:
    """See the collaboration README for environment and data scope."""
    parent_sku = str(row.get("sku") or "")
    if not parent_sku:
        return []
    
    
    
    
    anchor = row.get("submitted_at")
    try:
        with engine.connect() as conn:
            cand = conn.execute(text(f"""
                SELECT sku, payload_json FROM {RECORDS_TABLE}
                 WHERE shop_id = :shop AND marketplace_id = :mk AND sku <> :sku
                   AND submitted_at BETWEEN DATE_SUB(:anchor, INTERVAL :days DAY)
                                        AND DATE_ADD(:anchor, INTERVAL :days DAY)
                   AND payload_json LIKE :kw
                 ORDER BY submitted_at DESC LIMIT 50
            """), {"shop": row.get("shop_id"), "mk": row.get("marketplace_id"),
                   "sku": parent_sku, "days": LOOKBACK_DAYS,
                   "anchor": anchor or datetime.now(),
                   "kw": f"%{parent_sku}%"}).mappings().all()
    except Exception as exc:  # noqa: BLE001
        
        
        print(f"[submission-recheck] {parent_sku} 查子体失败,按未知处理: {str(exc)[:120]}")
        return None

    out: List[str] = []
    for r in cand:
        try:
            raw = r["payload_json"]
            p = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:      # noqa: BLE001  单条 payload 坏了不影响其它候选
            continue
        rel = ((p or {}).get("attributes") or {}).get("child_parent_sku_relationship")
        if (isinstance(rel, list) and rel and isinstance(rel[0], dict)
                and str(rel[0].get("parent_sku") or "") == parent_sku):
            out.append(str(r["sku"]))
    return out


def _join_skus(skus: List[str], limit: int = 3) -> str:
    """列子体 SKU。说明要写进 VARCHAR(512),子体多的时候不能全铺开。"""
    head = "、".join(skus[:limit])
    return head + (f" 等 {len(skus)} 个" if len(skus) > limit else "")


def _orphan_parent_note(theme: str, *, checked: bool) -> str:
    """See the collaboration README for environment and data scope."""
    seen = ("我们这边 7 天内的提交记录里,也没有任何子体指向它"
            if checked else "(这一轮没查子体提交记录)")
    return (f"这是**变体父体**(变体维度 {theme}),{seen}。"
            f"父体是不可售空壳,正常要和子体成套建。两条路选一条:"
            f"① 这个品确实有变体 → 先单独提父体、轮询到它拿到 ASIN(通常 1-3 分钟),"
            f"再提子体(parentage_level=child + child_parent_sku_relationship 指向本父 SKU + "
            f"填 {theme} 的值);"
            f"② 这个品其实没有变体 → 别建父体,按普通商品重建(去掉 parentage_level/"
            f"variation_theme,补上报价、价格与配送)。")







REVIEW_IN_PROGRESS_CODES = {"100521"}







IMAGE_FIX_CODES = {"18320", "18027", "100581", "18644", "18625", "100586"}

BUILD_GRACE_HOURS = 48


def classify(amazon: Optional[Dict[str, Any]], *, not_found: bool,
             payload: Optional[Dict[str, Any]] = None,
             age_hours: Optional[float] = None,
             child_submissions: Optional[List[str]] = None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    if not_found:
        theme = _parent_theme(payload)
        kids = list(child_submissions or [])
        within_grace = age_hours is not None and age_hours < BUILD_GRACE_HOURS

        
        
        
        
        if within_grace:
            tail = ""
            if theme and kids:
                tail = (f" 这是变体父体({theme}),子体 {_join_skus(kids)} 也已提交,"
                        f"整族一起在建。")
            elif theme:
                tail = f" 这是变体父体({theme});有变体的话子体也要提交,到点没建成会再报一次。"
            return {"state": "pending_build", "severity": "info", "asin": None,
                    "note": (f"还查不到,但提交才 {age_hours:.0f} 小时。Amazon 建品是异步的、"
                             f"最长要 {BUILD_GRACE_HOURS} 小时,先不用管,到点还没有会再报一次。"
                             + tail)[:512]}

        if theme and kids:
            return {"state": "missing_variation_family", "severity": "error", "asin": None,
                    "note": (f"整族没建成 —— 父体和子体({_join_skus(kids)})都查不到。"
                             f"子体不是孤儿,先别拆变体。这种最常见的原因是**顺序**:"
                             f"父体还没拿到 ASIN 就提交了子体,Amazon 会走「匹配或新建 ASIN」"
                             f"那条路,报错完全误导。重建办法:先只提父体 → 轮询到父体有 ASIN"
                             f"(通常 1-3 分钟)→ 再提子体。")[:512]}
        if theme:
            return {"state": "missing_orphan_parent", "severity": "error", "asin": None,
                    "note": ("没建成 —— " + _orphan_parent_note(
                        theme, checked=child_submissions is not None))[:512]}
        return {"state": "missing", "severity": "error", "asin": None,
                "note": f"提交已满 {BUILD_GRACE_HOURS} 小时,Amazon 上仍查无此 SKU —— "
                        f"受理(ACCEPTED)只代表进了队列,没有真正建成,需要重新提交"}
    amazon = amazon or {}
    summaries = amazon.get("summaries") or []
    summary = summaries[0] if summaries else {}
    asin = summary.get("asin") or None
    statuses = summary.get("status") or []
    issues = amazon.get("issues") or []
    errors = [i for i in issues if str((i or {}).get("severity") or "").upper() == "ERROR"]

    
    reviewing = [i for i in issues if str(i.get("code") or "") in REVIEW_IN_PROGRESS_CODES]
    if reviewing and not asin:
        return {"state": "under_review", "severity": "info", "asin": None,
                "note": "Amazon 正在审核这条 listing(100521),最长 48 小时。"
                        "别重复提交,等结果;超时未过再看要补什么资料"}

    if not statuses:
        codes_set = {str((i or {}).get("code") or "?") for i in errors}
        codes = "、".join(sorted(codes_set)) or "无 issue 码"
        first = str((errors[0] or {}).get("message") or "")[:160] if errors else ""

        
        
        
        
        
        if asin and codes_set and codes_set <= IMAGE_FIX_CODES:
            return {"state": "awaiting_image", "severity": "info", "asin": asin,
                    "note": f"已建成(ASIN {asin}),等补合规主图 —— 现在前台不可见,"
                            f"补一张纯白底方图上去就自动转正({codes})"}

        return {"state": "suppressed", "severity": "error", "asin": asin,
                "note": f"已被 Amazon 压制(状态为空,前台不可见):{codes}" + (f" — {first}" if first else "")}
    if errors:
        codes = "、".join(sorted({str((i or {}).get("code") or "?") for i in errors}))
        first = str((errors[0] or {}).get("message") or "")[:160]
        return {"state": "issues", "severity": "warn", "asin": asin,
                "note": f"存在 {len(errors)} 条 ERROR 级问题({codes}):{first}"}
    if "BUYABLE" not in [str(s).upper() for s in statuses]:
        return {"state": "inactive", "severity": "info", "asin": asin,
                "note": f"已建成但不可购买(状态 {'/'.join(map(str, statuses))})—— 新品通常是还没 FBA 库存"}
    return {"state": "live", "severity": "info", "asin": asin,
            "note": f"正常在售({'/'.join(map(str, statuses))})"}


def _write_back(engine: Engine, *, row: Dict[str, Any], verdict: Dict[str, Any],
                detail: Optional[Dict[str, Any]]) -> bool:
    """回查摘要和过程节点原子落盘;保留提交口径,不覆盖请求期间的新操作。"""
    from listing.services import listing_records as lr

    record_id = int(row["id"])
    with engine.begin() as conn:
        lock = " FOR UPDATE" if engine.dialect.name == "mysql" else ""
        current = conn.execute(text(f"SELECT seller_id,marketplace_id,sku,submitted_at,"
            f"last_checked_at,updated_at FROM {RECORDS_TABLE} WHERE id=:id" + lock),
            {"id": record_id}).mappings().first()
        if not current or any(current[k] != row.get(k) for k in current):
            return False
        query_failed = verdict["state"] == "query_failed"
        conn.execute(text(f"""
            UPDATE {RECORDS_TABLE}
            SET asin = COALESCE(:asin, asin),
                product_detail_json = COALESCE(:detail, product_detail_json),
                recheck_state = CASE WHEN :query_failed = 1 THEN recheck_state ELSE :state END,
                recheck_note = CASE WHEN :query_failed = 1 THEN recheck_note ELSE :note END,
                last_checked_at = :observed_at,
                updated_at = :observed_at
            WHERE id = :id
        """), {
            "asin": verdict.get("asin"),
            "detail": json.dumps(detail, ensure_ascii=False) if detail else None,
            "state": str(verdict.get("state") or "")[:32],
            "note": str(verdict.get("note") or "")[:512],
            "id": record_id,
            "observed_at": datetime.now(), "query_failed": int(query_failed),
        })
        identity = dict(shop={"id": row.get("shop_id"), "sid": row.get("sid"),
                              "shopName": row.get("shop_name")},
                        auth={"seller_id": row["seller_id"]}, sku=row["sku"],
                        marketplace_id=row["marketplace_id"], product_type=row.get("product_type"),
                        actor_name="系统自动回查", connection=conn)
        if detail is not None:
            lr.record_listing_observation(engine, **identity, amazon_result=detail)
        else:
            stage = "unknown" if query_failed or verdict["state"] == "pending_build" else "failure"
            lr.append_listing_lifecycle_event(engine, **identity, operation="QUERY",
                status="QUERY_FAILED" if query_failed else "NOT_FOUND", stage=stage,
                label=verdict["note"], deduplicate=True,
                snapshot={"stage": stage, "state": verdict["state"]})
    return True


def recheck_submissions(engine: Engine, *, limit: int = MAX_PER_RUN,
                        sleep_between: float = SLEEP_BETWEEN,
                        notify: bool = True,
                        dry_run: bool = False) -> Dict[str, Any]:
    """跑一轮回查。返回统计 + 问题清单。

    dry_run=True:照常读 Amazon,但不写回、不发飞书。任何模式均不执行 DDL。
    """
    from listing.services.sp_api_client import SpApiError, get_listings_item

    if not dry_run:
        ensure_columns(engine)
    rows = _candidates(engine, limit=limit)
    stats = {"scanned": len(rows), "live": 0, "inactive": 0, "issues": 0,
             "suppressed": 0, "missing": 0, "skipped": 0, "query_failed": 0, "write_failed": 0}
    problems: List[Dict[str, Any]] = []

    for row in rows:
        auth = _auth_for(engine, row)
        query_error = None
        if (not auth or not auth.get("refresh_token")
                or auth.get("seller_id") != row["seller_id"]
                or auth.get("marketplace_id") != row["marketplace_id"]):
            stats["skipped"] += 1
            stats["query_failed"] += 1
            query_error = "自动回查未取得匹配的店铺授权，商品状态未更新"
        amazon: Optional[Dict[str, Any]] = None
        not_found = False
        if query_error is None:
            try:
                amazon = get_listings_item(
                    refresh_token=auth["refresh_token"], seller_id=auth["seller_id"],
                    sku=row["sku"], marketplace_id=row["marketplace_id"],
                    region=auth.get("region"),
                    included_data="summaries,issues,offers,fulfillmentAvailability",
                )
                summaries = amazon.get("summaries") if isinstance(amazon, dict) else None
                matching_summaries = [s for s in summaries or [] if isinstance(s, dict)
                                   and s.get("marketplaceId") in (None, row["marketplace_id"])]
                if not isinstance(summaries, list) or not matching_summaries or not isinstance(amazon.get("issues"), list):
                    raise ValueError("incomplete_listing_response")
                amazon = {**amazon, "summaries": matching_summaries}
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, SpApiError) and exc.status_code == 404:
                    not_found = True
                else:
                    amazon = None
                    stats["query_failed"] += 1
                    query_error = "自动回查失败，商品状态未更新，将在后续轮次重查"
                    print(f"[submission-recheck] record={row['id']} query failed ({type(exc).__name__})")

        
        
        payload = None
        if not_found:
            try:
                with engine.connect() as _c:
                    _p = _c.execute(text(f"SELECT payload_json FROM {RECORDS_TABLE} WHERE id=:i"),
                                    {"i": int(row["id"])}).scalar()
                if _p:
                    payload = json.loads(_p) if isinstance(_p, str) else _p
            except Exception:      
                payload = None

        
        
        child_subs = None
        if not_found and _parent_theme(payload):
            child_subs = _submitted_children(engine, row)

        verdict = ({"state": "query_failed", "note": query_error, "severity": "info"}
                   if query_error else classify(amazon, not_found=not_found, payload=payload,
                           age_hours=(float(row["age_hours"]) if row.get("age_hours") is not None else None),
                           child_submissions=child_subs))
        
        if not_found and float(row["age_hours"]) < FINAL_CHECK_AFTER_HOURS:
            verdict = {"state": "pending_build", "severity": "info", "asin": None,
                       "note": "Amazon 暂未查到此 Seller SKU，仍在提交后 50 小时确认期内，将自动继续查询"}
        elif not_found and row.get("asin"):
            verdict = {"state": "missing", "severity": "error", "asin": row["asin"],
                       "note": "自动回查时 Amazon 返回 404，当前未查到此 Seller SKU；请核对是否已删除或更换 SKU"}
        if verdict["state"] == "awaiting_image" and not _legacy_image_candidate(row):
            verdict = {**verdict, "state": "image_missing"}
        if not query_error:
            stats[verdict["state"]] = stats.get(verdict["state"], 0) + 1
        persisted = dry_run
        if not dry_run:
            try:
                persisted = _write_back(engine, row=row, verdict=verdict, detail=amazon)
            except Exception as exc:  # noqa: BLE001
                stats["write_failed"] += 1
                print(f"[submission-recheck] record={row['id']} write failed ({type(exc).__name__})")

        age_hours = int(row.get("age_hours") or 0)
        is_final = age_hours >= FINAL_CHECK_AFTER_HOURS
        
        
        changed = row.get("recheck_state") != verdict["state"] or row.get("recheck_note") != verdict["note"]
        crossed_final = (is_final and row.get("last_checked_at") is not None
                         and _as_datetime(row["last_checked_at"]) < _as_datetime(row["submitted_at"])
                         + timedelta(hours=FINAL_CHECK_AFTER_HOURS))
        if (persisted and verdict["severity"] == "error"
                and (verdict["state"] != "missing" or is_final)
                and (changed or (verdict["state"] == "missing" and crossed_final))):
            problems.append({
                "sku": row["sku"], "shop": row.get("shop_name") or "-",
                "product_type": row.get("product_type") or "-",
                "asin": verdict.get("asin"), "state": verdict["state"],
                "note": verdict["note"], "age_hours": age_hours,
            })
        if sleep_between:
            time.sleep(sleep_between)

    print(f"[submission-recheck] {'[DRY-RUN] ' if dry_run else ''}{stats} 问题 {len(problems)} 条")
    if notify and problems and not dry_run:
        _notify(engine, problems, stats)
    return {"stats": stats, "problems": problems, "dryRun": dry_run}


def _build_card(problems: List[Dict[str, Any]], stats: Dict[str, Any]) -> Dict[str, Any]:
    
    
    label = {"missing": "❌ 没建成", "suppressed": "🚫 被压制",
             "missing_orphan_parent": "❌ 没建成(变体父体)",
             "missing_variation_family": "❌ 整族没建成(变体)",
             "issues": "⚠️ 有问题"}
    lines = []
    for p in problems[:MAX_CARD_ROWS]:
        tag = label.get(p["state"], p["state"])
        asin = f" · {p['asin']}" if p.get("asin") else ""
        lines.append(f"**{tag}** `{p['sku']}` · {p['shop']}{asin}\n　{p['note']}")
    more = f"\n\n…共 {len(problems)} 条,只列前 {MAX_CARD_ROWS} 条" if len(problems) > MAX_CARD_ROWS else ""
    
    
    calm = []
    if stats.get("awaiting_image"):
        calm.append(f"已建成待补主图 {stats['awaiting_image']}")
    if stats.get("under_review"):
        calm.append(f"Amazon 审核中 {stats['under_review']}")
    if stats.get("pending_build"):
        calm.append(f"还在异步建 {stats['pending_build']}")
    head = (f"本轮回查 {stats.get('scanned', 0)} 条提交:"
            f"正常在售 {stats.get('live', 0)} · 待入库 {stats.get('inactive', 0)} · "
            f"有问题 {len(problems)}"
            + (("\n" + " · ".join(calm) + "(这些不用管)") if calm else ""))
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": f"🔎 Listing 提交后回查 — {len(problems)} 条需处理"},
        },
        "elements": [
            {"tag": "markdown", "content": head},
            {"tag": "hr"},
            {"tag": "markdown", "content": "\n\n".join(lines) + more},
            {"tag": "note", "elements": [{"tag": "plain_text",
                "content": "提交时 Amazon 回 ACCEPTED 只代表收到,不代表建成。"
                           "「没建成」需重新提交;「被压制」多为主图不合规,换纯白底方图即可解除。"}]},
        ],
    }


def _notify(engine: Engine, problems: List[Dict[str, Any]], stats: Dict[str, Any]) -> None:
    """复用建 listing 报错上报的那条飞书通道(同一批技术接收人)。发送失败不影响回查本身。"""
    if not _cfg().get("notify", True):
        return
    try:
        from listing.services.artwork_assign import _lookup_designer_user_id, _send_im_card
        from listing.services.error_report import _receivers
        from listing.services.feishu_listing import _get_tenant_access_token

        token = _get_tenant_access_token()
        card = _build_card(problems, stats)
        for name in _receivers():
            uid = _lookup_designer_user_id(engine, name)
            if not uid:
                print(f"[submission-recheck] 接收人 '{name}' 在 user_ids 里查不到,跳过")
                continue
            _send_im_card(token, uid, card)
    except Exception as exc:  # noqa: BLE001
        print(f"[submission-recheck] 飞书通知失败(不影响回查): {exc}")


def run_submission_recheck_job(engine: Engine) -> Dict[str, Any]:
    """定时任务入口。"""
    cfg = _cfg()
    return recheck_submissions(
        engine,
        limit=int(cfg.get("max_per_run") or MAX_PER_RUN),
        sleep_between=float(cfg.get("sleep_between") or SLEEP_BETWEEN),
        notify=bool(cfg.get("notify", True)),
    )


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「Listing 提交后回查」任务。"""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_SUBMISSION_RECHECK, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[submission-recheck] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                res = run_submission_recheck_job(get_db_engine())
                print(f"[submission-recheck] completed {res.get('stats')}")
            except Exception as exc:
                print(f"[submission-recheck] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_SUBMISSION_RECHECK),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[submission-recheck] register failed (non-fatal): {exc}")
