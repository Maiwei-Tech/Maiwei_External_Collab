
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text

from product_lifecycle.services.lifecycle_collect import KIND_LABELS
from product_lifecycle.services.lifecycle_materialize import STAGE_LABELS, STAGE_ORDER
from product_lifecycle.services.clearance_evidence import fetch_clearance_evidence

CONF_LABELS = {1: "实测", 2: "推算", 3: "代理", 4: "数据边界"}


DOMAIN_LABELS = {"copy": "文案", "artwork": "美工", "ad": "广告", "listing": "刊登",
                 "price": "价格", "purchase": "采购", "product": "产品", "event": "操作"}


EVENT_LABELS = {
    "ARTWORK_UPLOAD": "美工上传图片", "ARTWORK_ASSIGN": "分配美工",
    "ARTWORK_RETURNED": "打回运营", "ARTWORK_REVISION": "美工返修",
    "ARTWORK_SETS_EDIT": "改套数", "ARTWORK_UNASSIGN": "取消分配",
    "ARTWORK_STATUS_IMPORT": "作图状态导入", "ARTWORK_NOT_REQUIRED": "标记不作图",
    "OPS_ARTWORK_REQUIRED": "运营确认作图", "OPS_ARTWORK_REQUIRED_BATCH": "运营批量确认作图",
    "OPS_COPY_EDIT": "运营改文案", "OPS_CLICK": "运营操作",
    "AI_GENERATE": "AI 生成文案", "LINGXING_UPLOAD": "领星回传",
    "FS_DATA_SYNC": "飞书同步", "LISTING_SUBMIT": "提交上架",
    "LISTING_PATCH": "修改线上 listing", "MAIN_IMAGE_REPLACED": "更换主图",
    "GROUP_CREATE": "建作图组", "GROUP_UPDATE": "改作图组", "GROUP_DELETE": "删作图组",
    "PRODUCT_DEVELOPER_TRANSFER": "开发人转移", "INFO_UPDATE": "资料更新",
    "AI_SELECT_CLAIM": "AI 选品认领", "AI_SELECT_RELEASE": "AI 选品释放",
}


_BEFORE_KEYS = ("old_designer", "previous_designer", "before", "old_value",
                "old", "from", "before_value", "prev")
_AFTER_KEYS = ("new_designer", "designer", "after", "new_value", "new",
               "to", "after_value")


def _dt(v: Any) -> Optional[str]:
    return v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else (str(v) if v else None)


def _loads(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        return json.loads(v) if v else {}
    except Exception:                                           # noqa: BLE001
        return {}


def _need_ship_skus(engine) -> set:
    """「新品需发货」的 SKU 集合(有库存的那批)。

    ★ 整段包 try —— 这只是给卡片打个小标,判据涉及 caigoudan / cangku 两张外部表。
      哪天它们改了列名,该塌的是这个小标,**不能**把整个产品列表一起拖下水。
      拿不到就当没有,页面少个标记,别的照常。
    """
    try:
        from product_lifecycle.services import new_arrival as _na
        return _na.candidate_skus(engine)
    except Exception:                                           # noqa: BLE001
        return set()


def get_timeline(
    engine, sku: str, *, offer: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """单品完整时间轴:十个锚点 + 置信度 + 里程碑溯源 + 活动流。"""
    sku = (sku or "").strip()
    if not sku:
        return None
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM plc_timeline WHERE sku = :s"),
                           {"s": sku}).mappings().first()
        if not row:
            return None
        ms = conn.execute(text(
            "SELECT kind, occurred_at, confidence, ref_table, ref_id, payload_json "
            "FROM plc_milestone WHERE sku = :s ORDER BY occurred_at"
        ), {"s": sku}).mappings().all()
        old_clearance = next((m for m in ms if m["kind"] == "clearance"), {})
        try:
            clearance = fetch_clearance_evidence(
                conn, sku, offer=offer, materialized_ref=old_clearance.get("ref_id"),
            )
        except Exception:                                      # noqa: BLE001
            
            clearance = {"status": "unknown", "scope": "offer" if offer else "local_sku",
                         "at": None, "refId": None, "candidateCount": 0}

    row = dict(row)
    row["clearance_at"] = clearance["at"]
    stage_field, stage_code, _ = next(
        ((field, code, label) for field, code, label in STAGE_ORDER if row.get(field)),
        ("opened_at", "opened", "已开品"),
    )
    row.update(stage=stage_code, stage_since=row.get(stage_field))

    conf = _loads(row.get("conf_json"))
    nodes = []
    for field, code, _label in reversed(STAGE_ORDER):          
        kind = {"opened_at": "opened", "po_created_at": "po_created",
                "po_arrived_at": "po_arrived", "copy_done_at": "copy_done",
                "artwork_done_at": "artwork_done", "listed_at": "listed",
                "shipped_at": "shipped", "fba_in_at": "fba_in",
                "ad_on_at": "ad_on", "first_order_at": "first_order",
                "restock_at": "restock", "clearance_at": "clearance"}[field]
        m = next((x for x in ms if x["kind"] == kind), None)
        c = int(conf.get(kind) or 0) or None
        if kind == "clearance":
            c = 1 if clearance["status"] == "confirmed" else None
            m = {"ref_table": "clearance_item", "ref_id": clearance["refId"]}
        base_node = {
            "kind": kind, "label": KIND_LABELS[kind],
            "at": _dt(row.get(field)),
            "confidence": c, "confidenceLabel": CONF_LABELS.get(c or 0),
            "refTable": (m or {}).get("ref_table"),
            "refId": (m or {}).get("ref_id"),
        }
        if kind == "restock" and m:
            payload = _loads(m.get("payload_json"))
            events = [value for value in str(payload.get("events") or "").split(",") if value]
            dated_refs = [event.split("|", 1) for event in events]
            if not dated_refs:
                dates = [value for value in str(payload.get("dates") or "").split(",") if value]
                dated_refs = [[value, ""] for value in dates]
            rounds = int(payload.get("rounds") or row.get("restock_rounds") or 0)
            if not dated_refs and base_node["at"]:
                dated_refs = [[str(base_node["at"])[:10], str(base_node["refId"] or "")]]
                last_at = str(payload.get("lastAt") or "")[:10]
                if rounds > 1 and last_at and last_at != dated_refs[0][0]:
                    dated_refs.append([last_at, ""])
            if dated_refs:
                for index, (occurred_at, ref_id) in enumerate(dated_refs, 1):
                    is_summary_tail = rounds > len(dated_refs) and index == len(dated_refs)
                    label = f"最近补货（共 {rounds} 轮）" if is_summary_tail else f"补货第 {index} 轮"
                    nodes.append({**base_node, "kind": f"restock-{index}",
                                  "label": label, "at": occurred_at,
                                  "refId": ref_id or base_node["refId"]})
                continue
        nodes.append(base_node)

    return {
        "sku": row["sku"],
        "needShip": row["sku"] in _need_ship_skus(engine) if offer is None else False,
        "productName": row.get("product_name") or "",
        "developer": row.get("developer") or "",
        "supplierName": row.get("supplier_name") or "",
        "mainImage": row.get("main_image_url") or "",
        "stage": row.get("stage"),
        "stageLabel": STAGE_LABELS.get(row.get("stage"), row.get("stage")),
        "stageSince": _dt(row.get("stage_since")),
        "milestoneCount": sum(node["at"] is not None for node in nodes),
        "clearanceEvidence": {**clearance, "at": _dt(clearance["at"])},
        "nodes": nodes,
        "durations": {
            "开品→采购": row.get("days_open_to_po"),
            "采购→到货": row.get("days_po_to_arrive"),
            "到货→发货": row.get("days_arrive_to_ship"),
            "发货→FBA": row.get("days_ship_to_fba"),
            "FBA→开广告": row.get("days_fba_to_ad"),
            "FBA→首单": row.get("days_fba_to_first"),
            "开品→首单": row.get("days_open_to_first"),
            "首单→补货": row.get("days_first_to_restock"),
            
            
        },
        
        "restockRounds": (int(row["restock_rounds"])
                          if row.get("restock_rounds") is not None else None),
        "computedAt": _dt(row.get("computed_at")),
        
        
        
        "dataAsOf": _data_as_of(engine),
    }


def get_activity(engine, sku: str, *, limit: int = 200) -> Dict[str, Any]:
    """活动流 = 统一变更表 + 历史事件表。

    ★ 两个源都读:plc_change_log 是新写入的规范来源(带改前/改后/操作人),
      listing_product_events 是 13.6 万条历史。历史里只有 13.4% 能扒出改前值,
      扒不出的就如实标「无改前记录」—— 不猜、不留空让人误会。
    """
    sku = (sku or "").strip()
    if not sku:
        return {"items": [], "total": 0}
    out: List[Dict[str, Any]] = []
    with engine.connect() as conn:
        for r in conn.execute(text(
            "SELECT domain, field, before_value, after_value, actor_name, actor_uid, "
            "source, reason, occurred_at FROM plc_change_log "
            "WHERE sku = :s ORDER BY occurred_at DESC LIMIT :n"
        ), {"s": sku, "n": limit}).mappings():
            out.append({
                "at": _dt(r["occurred_at"]), "domain": r["domain"],
                "title": f"{DOMAIN_LABELS.get(r['domain'], r['domain'])} · {r['field']}",
                "before": r["before_value"], "after": r["after_value"],
                "actor": r["actor_name"] or "", "source": r["source"],
                "reason": r["reason"] or "", "hasDiff": True,
            })
        for r in conn.execute(text(
            "SELECT event_type, event_title, CAST(event_detail AS CHAR) d, actor, "
            "actor_uid, occurred_at FROM listing_product_events "
            "WHERE sku = :s ORDER BY occurred_at DESC LIMIT :n"
        ), {"s": sku, "n": limit}).mappings():
            d = _loads(r["d"])
            before = next((str(d[k]) for k in _BEFORE_KEYS if d.get(k) not in (None, "")), None)
            after = next((str(d[k]) for k in _AFTER_KEYS if d.get(k) not in (None, "")), None)
            out.append({
                "at": _dt(r["occurred_at"]),
                "domain": "event",
                "title": EVENT_LABELS.get(r["event_type"], r["event_type"]),
                "before": before, "after": after,
                "actor": r["actor"] or "", "source": d.get("source") or "",
                "reason": r["event_title"] or "",
                "hasDiff": bool(before or after),
                "detail": {k: v for k, v in d.items() if k not in ("source",)},
            })
    out.sort(key=lambda x: x["at"] or "", reverse=True)
    return {"items": out[:limit], "total": len(out)}



_NODE_COLS = [("opened_at", "opened"), ("po_created_at", "po_created"),
              ("po_arrived_at", "po_arrived"), ("copy_done_at", "copy_done"),
              ("artwork_done_at", "artwork_done"), ("listed_at", "listed"),
              ("shipped_at", "shipped"), ("fba_in_at", "fba_in"),
              ("ad_on_at", "ad_on"), ("first_order_at", "first_order"),
              ("restock_at", "restock"), ("clearance_at", "clearance")]

_SORTS = {
    
    
    
    "developer": "developer = '' OR developer IS NULL, developer ASC, "
                 "COALESCE(stage_since, opened_at) DESC",
    "recent":   "COALESCE(stage_since, opened_at) DESC",
    "stuck":    "stage_since ASC",            
    "complete": "milestone_count DESC, COALESCE(stage_since, opened_at) DESC",
    "opened":   "opened_at DESC",
    "fastest":  "days_open_to_first ASC",
}


def list_timelines(engine, *, stage: str = "", search: str = "", developer: str = "",
                   sort: str = "developer", page: int = 1,
                   page_size: int = 40) -> Dict[str, Any]:
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 40)))
    where, params = ["1=1"], {"lim": page_size, "off": (page - 1) * page_size}
    if stage.strip():
        where.append("stage = :st")
        params["st"] = stage.strip()
    if developer.strip():
        where.append("developer = :dev")
        params["dev"] = developer.strip()
    if search.strip():
        where.append("(sku LIKE :kw OR product_name LIKE :kw OR supplier_name LIKE :kw)")
        params["kw"] = f"%{search.strip()}%"
    
    if sort == "fastest":
        where.append("days_open_to_first IS NOT NULL AND days_open_to_first >= 0")
    if sort == "stuck":
        where.append("stage_since IS NOT NULL")
    order = _SORTS.get(sort, _SORTS["developer"])
    w = " AND ".join(where)
    cols = ", ".join(c for c, _k in _NODE_COLS)
    with engine.connect() as conn:
        total = int(conn.execute(text(f"SELECT COUNT(*) FROM plc_timeline WHERE {w}"),
                                 params).scalar() or 0)
        rows = conn.execute(text(
            f"SELECT sku, product_name, developer, supplier_name, main_image_url, stage, "
            f"stage_since, milestone_count, days_open_to_first, conf_json, {cols} "
            f"FROM plc_timeline WHERE {w} ORDER BY {order} LIMIT :lim OFFSET :off"
        ), params).mappings().all()

    need_ship = _need_ship_skus(engine)
    items = []
    for r in rows:
        conf = _loads(r.get("conf_json"))
        items.append({
            
            
            "needShip": r["sku"] in need_ship,
            "sku": r["sku"], "productName": r["product_name"] or "",
            "developer": r["developer"] or "", "supplierName": r["supplier_name"] or "",
            "mainImage": r["main_image_url"] or "",
            "stage": r["stage"], "stageLabel": STAGE_LABELS.get(r["stage"], r["stage"]),
            "stageSince": _dt(r["stage_since"]),
            "milestoneCount": int(r["milestone_count"] or 0),
            "openedAt": _dt(r["opened_at"]), "firstOrderAt": _dt(r["first_order_at"]),
            "daysOpenToFirst": r["days_open_to_first"],
            
            "nodes": [(int(conf.get(k) or 1) if r[c] else 0) for c, k in _NODE_COLS],
        })
    return {"total": total, "page": page, "pageSize": page_size,
            "totalPages": max(1, (total + page_size - 1) // page_size), "items": items}









_NODE_DOMAINS = {
    "copy_done": ["copy"], "artwork_done": ["artwork"], "ad_on": ["ad"],
}
_NODE_EVENTS = {
    "opened": ["LINGXING_IMPORT", "LINGXING_UPLOAD", "PRODUCT_DEVELOPER_TRANSFER"],
    "copy_done": ["AI_GENERATE", "OPS_COPY_EDIT", "FS_DATA_SYNC"],
    "artwork_done": ["ARTWORK_ASSIGN", "ARTWORK_UPLOAD", "ARTWORK_REVISION",
                     "ARTWORK_RETURNED", "ARTWORK_SETS_EDIT", "OPS_ARTWORK_REQUIRED",
                     "ARTWORK_ASSIGN_REVERT", "MAIN_IMAGE_REPLACED"],
    "listed": ["LISTING_SUBMIT", "LISTING_PATCH"],
}


_NODE_DETAIL_SQL = {
    "po_created": ("采购单", """
        SELECT order_sn AS 采购单号, supplier_name AS 供应商, quantity_plan AS 计划数,
               quantity_receive AS 已收, status_shipped_text AS 到货状态,
               create_time AS 建单时间, update_time AS 最后变更
        FROM caigoudan WHERE sku = :s ORDER BY create_time DESC LIMIT 20"""),
    "po_arrived": ("采购到货", """
        SELECT order_sn AS 采购单号, supplier_name AS 供应商, quantity_receive AS 收货数,
               quantity_entry AS 入库数, status_shipped_text AS 到货状态,
               -- 别名别带括号:不加反引号的括号别名 MySQL 直接 1064
               update_time AS `到货时间·取最后变更`
        FROM caigoudan WHERE sku = :s AND status_shipped_text = '全部到货'
        ORDER BY update_time DESC LIMIT 20"""),
    "shipped": ("头程发货", """
        SELECT serial_number AS 发货单, delivery_store AS 店铺, transport_channel AS 渠道,
               plan_quantity AS 计划数, actual_quantity AS 实发, delivery_date AS 发货日,
               initiator AS 发起人
        FROM sku_details WHERE sku_code = :s ORDER BY delivery_date DESC LIMIT 20"""),
    "listed": ("已上架店铺", """
        SELECT seller_sku AS 店铺SKU, asin AS ASIN, marketplace AS 站点,
               listing_date AS 上架日, first_order_time AS 首单, status AS 状态
        FROM listing WHERE local_sku = :s ORDER BY listing_date LIMIT 20"""),
    "artwork_done": ("作图任务", """
        SELECT designer AS 美工, task_status AS 状态, required_sets AS 需要套数,
               completed_sets AS 已完成, assigned_at AS 派图时间,
               image_uploaded_at AS 出图时间, revised_at AS 返修时间
        FROM listing_artwork_tasks WHERE sku = :s LIMIT 5"""),
    "copy_done": ("文案版本", """
        SELECT version_no AS 版本, source_type AS 来源, created_by AS 作者,
               is_current AS 当前版, CHAR_LENGTH(COALESCE(title,'')) AS 标题字数,
               CHAR_LENGTH(COALESCE(bullets,'')) AS 五点字数, created_at AS 时间
        FROM listing_copy_versions WHERE sku = :s ORDER BY version_no LIMIT 20"""),
    "fba_in": ("FBA 首次到货", """
        SELECT time AS 日期, warehouse AS 仓库, msku AS MSKU,
               fba_available AS 可售量, in_transit_actual AS 在途
        FROM fba_history WHERE sku = :s AND fba_available > 0 AND time >= :since
        ORDER BY time LIMIT 10"""),
    "first_order": ("最早的出单日", """
        SELECT order_date AS 日期, shop_name AS 店铺, msku AS MSKU, asin AS ASIN,
               sales_quantity AS 件数, sales_amount AS 金额
        FROM product_daily_sales WHERE sku = :s AND sales_quantity > 0
        ORDER BY order_date LIMIT 10"""),
    "restock": ("首单后的补货批次", """
        SELECT d.serial_number AS 发货单, d.delivery_store AS 店铺,
               d.transport_channel AS 渠道, d.plan_quantity AS 计划数,
               d.actual_quantity AS 实发, d.delivery_date AS 发货日, d.initiator AS 发起人
        FROM sku_details d
        JOIN plc_milestone fo ON fo.sku = d.sku_code COLLATE utf8mb4_0900_ai_ci
                             AND fo.kind = 'first_order'
        WHERE d.sku_code = :s AND d.delivery_date > DATE(fo.occurred_at)
        ORDER BY d.delivery_date DESC LIMIT 20"""),
    "clearance": ("清仓池", """
        SELECT shop AS 店铺, seller_sku AS 店铺SKU, entered_at AS 进池时间,
               entry_reason AS 进池原因, stage AS 当前状态, entry_stock AS 进池库存,
               current_stock AS 当前库存, entry_price AS 进池价, current_price AS 现价,
               floor_price AS 底线价
        FROM clearance_item WHERE local_sku = :s ORDER BY entered_at DESC LIMIT 20"""),
    "opened": ("产品档案", """
        SELECT sku AS SKU, product_name AS 品名, product_developer AS 开发人,
               supplier_name AS 供应商, cg_price AS 采购价,
               FROM_UNIXTIME(create_time) AS 开品时间, status_text AS 状态
        FROM productList WHERE sku = :s LIMIT 1"""),
}




_EMPTY_HINTS = {
    "ad_on": {
        "changes": "还没有广告调整记录。广告台账从 2026-07-16 才开始记,更早的调整没有留存。",
        "events": "广告调整由 ad_ops 自动化跑,不写产品事件表 —— 这一段本来就不会有内容,"
                  "改动都在上面「变更」里。",
    },
    "opened": {"changes": "开品这一步只是建档,没有「改前改后」可言。"},
    "po_created": {"changes": "采购单的字段变更目前没有采集,只有单据本身。",
                   "events": "采购动作发生在领星,不写产品事件表。"},
    "po_arrived": {"changes": "到货没有字段级变更记录。",
                   "events": "收货动作发生在领星/仓库,不写产品事件表。"},
    "shipped": {"changes": "发货单的字段变更没有采集。",
                "events": "发货流程走的是审批系统,不写产品事件表。"},
    "fba_in": {"changes": "FBA 入仓是亚马逊那边的事实,没有我们这边的改动。",
               "events": "同上,不会有我们的操作事件。"},
    "first_order": {"changes": "出单是结果不是操作,没有改前改后。",
                    "events": "同上。"},
    "listed": {"changes": "刊登字段的变更目前只在文案那一环记录。"},
    "restock": {
        "changes": "补货批次没有字段级变更记录。",
        "events": "补货发货走的是发货流程,不写产品事件表。",
        
        "detail": "首单之后还没有再发过货。实测已出单的品里只有 32.6% 有补货记录 ——"
                  "多数品卖了首单就没再补,这是事实不是漏采。",
    },
    "clearance": {
        "changes": "清仓池没有字段级变更记录,降价动作在 clearance_action 里。",
        "events": "清仓决策发生在清仓看板,不写产品事件表。",
        "detail": "这个品不在清仓池里。★ 注意清仓不是「首单之后」的环节 ——"
                  "实测在池的 1,088 个品里只有 13% 是出单后才进的,"
                  "44% 从没出过单。它是终态标记,不表示走完了前面的流程。",
    },
}


def _fba_in_detail_since(conn, milestone) -> Any:
    """See the collaboration README for environment and data scope."""
    if milestone and milestone["occurred_at"]:
        return milestone["occurred_at"]
    mark = conn.execute(text(
        "SELECT MAX(computed_at) FROM plc_milestone WHERE kind = 'fba_in'")).scalar()
    if not mark:
        return "1970-01-01 00:00:00"
    if isinstance(mark, str):
        mark = datetime.fromisoformat(mark)
    return (mark - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")


def node_detail(engine, sku: str, kind: str) -> Dict[str, Any]:
    """一个节点的全部细节:里程碑 + 业务明细 + 该环节的操作与变更。"""
    sku, kind = (sku or "").strip(), (kind or "").strip()
    if not sku or not kind:
        return {}
    out: Dict[str, Any] = {"sku": sku, "kind": kind,
                           "label": KIND_LABELS.get(kind, kind)}
    with engine.connect() as conn:
        m = conn.execute(text(
            "SELECT occurred_at, confidence, ref_table, ref_id FROM plc_milestone "
            "WHERE sku = :s AND kind = :k ORDER BY occurred_at LIMIT 1"
        ), {"s": sku, "k": kind}).mappings().first()
        out["milestone"] = ({
            "at": _dt(m["occurred_at"]), "confidence": m["confidence"],
            "confidenceLabel": CONF_LABELS.get(m["confidence"]),
            "refTable": m["ref_table"], "refId": m["ref_id"],
        } if m else None)

        
        title, sql = _NODE_DETAIL_SQL.get(kind, (None, None))
        out["detailTitle"], out["columns"], out["rows"], out["detailError"] = title, [], [], None
        if sql:
            try:
                params = {"s": sku}
                if kind == "fba_in":
                    params["since"] = _fba_in_detail_since(conn, m)
                res = conn.execute(text(sql), params).mappings().all()
                out["columns"] = list(res[0].keys()) if res else []
                out["rows"] = [[_dt(v) if hasattr(v, "strftime") else
                                ("" if v is None else str(v)) for v in r.values()]
                               for r in res]
            except Exception as exc:                            # noqa: BLE001
                out["detailError"] = f"{type(exc).__name__}: {exc}"[:200]

        
        doms = _NODE_DOMAINS.get(kind)
        out["changes"] = []
        if doms:
            for r in conn.execute(text(
                "SELECT field, before_value, after_value, actor_name, source, reason, "
                "occurred_at FROM plc_change_log WHERE sku = :s AND domain IN :d "
                "ORDER BY occurred_at DESC LIMIT 60"
            ).bindparams(bindparam("d", expanding=True)),
                    {"s": sku, "d": doms}).mappings():
                out["changes"].append({
                    "field": r["field"], "before": r["before_value"],
                    "after": r["after_value"], "actor": r["actor_name"] or "",
                    "source": r["source"], "reason": r["reason"] or "",
                    "at": _dt(r["occurred_at"])})

        
        evs = _NODE_EVENTS.get(kind)
        out["events"] = []
        if evs:
            for r in conn.execute(text(
                "SELECT event_type, event_title, actor, occurred_at, "
                "CAST(event_detail AS CHAR) d FROM listing_product_events "
                "WHERE sku = :s AND event_type IN :e ORDER BY occurred_at DESC LIMIT 60"
            ).bindparams(bindparam("e", expanding=True)),
                    {"s": sku, "e": evs}).mappings():
                out["events"].append({
                    "type": r["event_type"],
                    "label": EVENT_LABELS.get(r["event_type"], r["event_type"]),
                    "title": r["event_title"] or "", "actor": r["actor"] or "",
                    "at": _dt(r["occurred_at"]),
                    "detail": _loads(r["d"])})
    
    
    
    
    
    
    
    
    
    out["pendingRebuild"] = bool(out.get("milestone") is None and out.get("rows"))
    out["dataAsOf"] = _data_as_of(engine)
    out["emptyHints"] = _EMPTY_HINTS.get(kind, {})
    return out


_AS_OF_CACHE: Dict[str, Any] = {"at": None, "exp": 0.0}


def _data_as_of(engine) -> Optional[str]:
    """跑批把数据算到了哪一天 —— 用于告诉用户「更新的还没进来」。

    ★ 取 plc_timeline 的 MAX(computed_at):物化是最后一步,它到哪天,
      整条链就到哪天。用 plc_milestone 会偏乐观(采集成功但物化失败时它更新)。
    ★ 60 秒内存缓存:详情抽屉每点一次就要问一遍,这是个全表 MAX,
      不缓存等于给热路径加一次扫描。
    """
    import time as _t

    now = _t.time()
    if _AS_OF_CACHE["exp"] > now:
        return _AS_OF_CACHE["at"]
    try:
        with engine.connect() as conn:
            v = conn.execute(text("SELECT MAX(computed_at) FROM plc_timeline")).scalar()
        at = _dt(v)
    except Exception:                                           # noqa: BLE001
        at = None                                               
    _AS_OF_CACHE.update({"at": at, "exp": now + 60})
    return at


def filters(engine) -> Dict[str, Any]:
    """筛选条要的东西一次给全 —— 别让前端为了画一排筛选按钮调三次接口。"""
    with engine.connect() as conn:
        stage_n = {r["stage"]: int(r["n"]) for r in conn.execute(text(
            "SELECT stage, COUNT(*) n FROM plc_timeline GROUP BY stage")).mappings()}
        devs = [{"name": r["developer"], "count": int(r["n"])} for r in conn.execute(text(
            "SELECT developer, COUNT(*) n FROM plc_timeline "
            "WHERE developer IS NOT NULL AND developer <> '' "
            "GROUP BY developer ORDER BY n DESC LIMIT 60")).mappings()]
        total = int(conn.execute(text("SELECT COUNT(*) FROM plc_timeline")).scalar() or 0)
    return {
        "total": total,
        
        "stages": [{"stage": code, "label": label, "count": stage_n.get(code, 0)}
                   for _f, code, label in reversed(STAGE_ORDER)],
        "developers": devs,
        "nodeLabels": [KIND_LABELS[k] for _c, k in _NODE_COLS],
        "sorts": [{"key": "developer", "label": "按开发人"},
                  {"key": "recent", "label": "最近有动作"},
                  {"key": "stuck", "label": "卡最久"},
                  {"key": "complete", "label": "节点最全"},
                  {"key": "opened", "label": "最新开品"},
                  {"key": "fastest", "label": "最快出单"}],
    }


def funnel(engine) -> Dict[str, Any]:
    """阶段漏斗 + 每段滞留中位数。回答的是「谁卡在哪一环」。"""
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT stage, COUNT(*) n, "
            "AVG(DATEDIFF(NOW(), stage_since)) avg_stuck, "
            "MAX(DATEDIFF(NOW(), stage_since)) max_stuck "
            "FROM plc_timeline GROUP BY stage"
        )).mappings().all()
    by = {r["stage"]: r for r in rows}
    return {"stages": [{
        "stage": code, "label": label,
        "count": int((by.get(code) or {}).get("n") or 0),
        "avgStuckDays": round(float((by.get(code) or {}).get("avg_stuck") or 0), 1),
        "maxStuckDays": int((by.get(code) or {}).get("max_stuck") or 0),
    } for _f, code, label in STAGE_ORDER]}





_DUR_FIELDS = [
    ("days_open_to_po", "开品→采购", ""),
    ("days_po_to_arrive", "采购→到货", "到货时间取领星「全部到货」的更新时刻,是代理值"),
    ("days_arrive_to_ship", "到货→发货",
     "负数=这票发的是之前的库存,不是这批采购的货(多批次,不是数据错)"),
    ("days_ship_to_fba", "发货→FBA", "负数多为老品:FBA 数据只回溯到 2026-01"),
    ("days_fba_to_ad", "FBA→开广告", "开广告时间是代理值(首个有曝光日)"),
    ("days_fba_to_first", "FBA→首单", "负数多为老品:上架早于 FBA 数据起点"),
    ("days_open_to_first", "开品→首单", ""),
    
    
    ("days_first_to_restock", "首单→补货",
     "只统计首单**之后**的发货批次,所以恒为正;算不出=这个品卖了首单就没再补过"),
]


def cycle_stats(engine) -> Dict[str, Any]:
    """各段耗时分布。★ 只统计 >= 0 的:负天数是锚点矛盾,是数据问题不是时长,
    混进中位数会把结论带偏 —— 但单独把条数报出来,好排查。"""
    out = []
    with engine.connect() as conn:
        for f, label, note in _DUR_FIELDS:
            r = conn.execute(text(
                f"SELECT COUNT(*) n, AVG({f}) avg_d, MIN({f}) min_d, MAX({f}) max_d "
                f"FROM plc_timeline WHERE {f} >= 0"
            )).mappings().first() or {}
            bad = conn.execute(text(
                f"SELECT COUNT(*) FROM plc_timeline WHERE {f} < 0")).scalar()
            n = int(r.get("n") or 0)
            med = None
            if n:
                med = conn.execute(text(
                    f"SELECT {f} FROM plc_timeline WHERE {f} >= 0 "
                    f"ORDER BY {f} LIMIT 1 OFFSET :o"), {"o": n // 2}).scalar()
            out.append({"field": f, "label": label, "note": note, "count": n,
                        "median": int(med) if med is not None else None,
                        "avg": round(float(r.get("avg_d") or 0), 1),
                        "min": int(r.get("min_d") or 0) if n else None,
                        "max": int(r.get("max_d") or 0) if n else None,
                        "negative": int(bad or 0)})
    return {"segments": out}


def coverage(engine) -> Dict[str, Any]:
    """锚点覆盖率 —— 页面顶部要显示,让人一眼知道哪些节点是有数据的。"""
    from product_lifecycle.services import lifecycle_materialize as lm
    s = lm.summary(engine)
    cov, total = s["coverage"], max(1, s["coverage"].get("total", 0))
    return {"total": total, "negativeDurations": s["negative_durations"],
            "nodes": [{"kind": k, "label": KIND_LABELS[k], "count": cov.get(k, 0),
                       "pct": round(100.0 * cov.get(k, 0) / total, 1)}
                      for k in ("opened", "po_created", "po_arrived", "copy_done",
                                "artwork_done", "listed", "shipped", "fba_in",
                                "ad_on", "first_order")]}
