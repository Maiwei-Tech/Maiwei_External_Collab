"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import config
from restock_board.first_available_archive import load_first_available_archive

TABLE = "restock_alert_push_log"


DEFAULT_OPERATORS = ["演示人员036"]
NEW_REMIND_DAYS = 14        
NEW_ELIMINATE_DAYS = 45     
OLD_DELIST_DAYS = 14        
REESCALATE_DAYS = 7         
FIRST_PUSH_CAP = 200        

ALERT_LABELS = {
    "grade_low": "等级下滑到 C/D(需处理)",
    "new_14": "新品未出单(满14天)",
    "new_45": "新品未出单(满45天)·建议淘汰",
    "old_delist": "老品处理满14天未升级·建议下架",
}

_GRADE_RANK = {"S": 6, "A": 5, "B": 4, "C": 2, "D": 1}
_ABOVE_C_RANK = _GRADE_RANK["C"]  

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  alert_type VARCHAR(40) NOT NULL DEFAULT '',
  operator_name VARCHAR(80) NOT NULL DEFAULT '',
  shop_name VARCHAR(80) NOT NULL DEFAULT '',
  asin VARCHAR(40) NOT NULL DEFAULT '',
  local_sku VARCHAR(80) NOT NULL DEFAULT '',
  product_name VARCHAR(255) NOT NULL DEFAULT '',
  grade VARCHAR(20) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'open',
  push_count INT NOT NULL DEFAULT 0,
  first_pushed_at DATETIME NULL,
  last_pushed_at DATETIME NULL,
  escalated TINYINT NOT NULL DEFAULT 0,
  escalated_at DATETIME NULL,
  handled_at DATETIME NULL,
  last_message_id VARCHAR(64) NULL,
  detail JSON NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_alert (alert_type, asin, shop_name),
  INDEX idx_op_status (operator_name, status),
  INDEX idx_rescan (status, escalated, last_pushed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False



def _cfg() -> dict:
    try:
        node = config.get("restock_alert")
    except Exception:
        node = None
    return node if isinstance(node, dict) else {}


def _cfg_int(key: str, default: int) -> int:
    try:
        return int(_cfg().get(key))
    except (TypeError, ValueError):
        return default


def _operators() -> List[str]:
    ops = _cfg().get("operators")
    if isinstance(ops, list) and ops:
        return [str(o).strip() for o in ops if str(o).strip()]
    return list(DEFAULT_OPERATORS)


def _urgent_kinds() -> List[str]:
    kinds = _cfg().get("urgent_kinds")
    if isinstance(kinds, list) and kinds:
        return [str(k).strip() for k in kinds if str(k).strip() in ("app", "sms", "phone")]
    return ["app", "sms"]  


def _send_enabled() -> bool:
    return bool(_cfg().get("send_enabled", False))


def ensure_table(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True


def _grade_rank(g: Optional[str]) -> int:
    s = (g or "").strip()
    if not s:
        return 0
    if s.startswith("新"):
        return 3  
    return _GRADE_RANK.get(s.upper(), 0)


def _is_low_grade(g: Optional[str]) -> bool:
    return (g or "").strip().upper() in ("C", "D")



def _fetch_grade_low(conn, op: str) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    latest = conn.execute(text(
        "SELECT MAX(snapshot_date) AS d FROM puhuo_listing_grade_snapshot WHERE merchandising = :op"
    ), {"op": op}).mappings().first()
    d = latest["d"] if latest else None
    if not d:
        return []
    cur_rows = conn.execute(text(
        """
        SELECT shop_name, asin,
               COALESCE(NULLIF(local_sku,''), seller_sku, '') AS local_sku,
               COALESCE(NULLIF(local_name,''), item_name, '') AS name,
               grade, shelf_date, current_price
        FROM puhuo_listing_grade_snapshot
        WHERE snapshot_date = :d AND merchandising = :op
          AND UPPER(TRIM(grade)) IN ('C', 'D')
        """
    ), {"d": d, "op": op}).mappings().all()
    if not cur_rows:
        return []

    
    
    asins = sorted({r["asin"] for r in cur_rows if r["asin"]})
    ap = ", ".join(f":a{i}" for i in range(len(asins)))
    params: Dict[str, Any] = {"op": op}
    for i, a in enumerate(asins):
        params[f"a{i}"] = a
    hist_rows = conn.execute(text(
        f"""
        SELECT asin, shop_name, snapshot_date, grade
        FROM puhuo_listing_grade_snapshot
        WHERE merchandising = :op AND asin IN ({ap})
        ORDER BY asin, shop_name, snapshot_date
        """
    ), params).mappings().all()
    
    seqs: Dict[Tuple[str, str], List[Tuple[Any, str]]] = {}
    for h in hist_rows:
        key = (h["asin"], h["shop_name"])
        g = (h["grade"] or "").strip()
        seq = seqs.setdefault(key, [])
        if not seq or seq[-1][1] != g:
            seq.append((h["snapshot_date"], g))

    out = []
    for r in cur_rows:
        seq = seqs.get((r["asin"], r["shop_name"])) or []
        from_grade = None
        entry_date = None
        
        for i in range(1, len(seq)):
            if _grade_rank(seq[i - 1][1]) > _ABOVE_C_RANK and _is_low_grade(seq[i][1]):
                from_grade = seq[i - 1][1]
                entry_date = seq[i][0]
        if not from_grade:
            continue  
        out.append({
            "alert_type": "grade_low",
            "shop_name": r["shop_name"] or "",
            "asin": r["asin"] or "",
            "local_sku": r["local_sku"] or "",
            "name": r["name"] or "",
            "grade": (r["grade"] or "").strip(),
            "extra": {
                "fromGrade": from_grade,
                "downgradeDate": _fdate(entry_date),
                "price": _num(r["current_price"]),
                "shelf": _fdate(r["shelf_date"]),
            },
        })
    return out


def _fetch_new_products(conn, op: str) -> List[Dict[str, Any]]:
    """新品宇宙:new_arrival 里该运营名下的 SKU(带累计销量 na_units 兜底判出单)。
    首次可售日不用 new_arrival(其 ETL 起点会把早于自己的品压成同一天),改由 fba_history 求。"""
    rows = conn.execute(text(
        """
        SELECT asin,
               COALESCE(NULLIF(sku,''), '') AS local_sku,
               MAX(sid) AS sid,
               MAX(shop_name) AS shop_name,
               MAX(product_name) AS name,
               GREATEST(
                 MAX(COALESCE(CAST(NULLIF(TRIM(sales_7d),'')  AS SIGNED),0)),
                 MAX(COALESCE(CAST(NULLIF(TRIM(sales_14d),'') AS SIGNED),0)),
                 MAX(COALESCE(CAST(NULLIF(TRIM(sales_21d),'') AS SIGNED),0)),
                 MAX(COALESCE(CAST(NULLIF(TRIM(sales_30d),'') AS SIGNED),0))
               ) AS na_units
        FROM new_arrival_monitoring_history
        WHERE merchandising = :op
        GROUP BY asin, sku
        """
    ), {"op": op}).mappings().all()
    return [dict(r) for r in rows]


def _fetch_fba_first_avail(conn, pairs: List[Tuple[str, str]]) -> Dict[Tuple[str, str], date]:
    """See the collaboration README for environment and data scope."""
    clean = [(str(s), str(a)) for s, a in pairs if s and a]
    if not clean:
        return {}
    sids = sorted({s for s, _ in clean})
    asins = sorted({a for _, a in clean})
    sp = ", ".join(f":s{i}" for i in range(len(sids)))
    ap = ", ".join(f":a{i}" for i in range(len(asins)))
    params: Dict[str, Any] = {}
    for i, s in enumerate(sids):
        params[f"s{i}"] = s
    for i, a in enumerate(asins):
        params[f"a{i}"] = a
    rows = conn.execute(text(
        f"""
        SELECT sid, asin, MIN(DATE(`time`)) AS first_avail
        FROM fba_history
        WHERE sid IN ({sp}) AND asin IN ({ap})
          AND COALESCE(CAST(NULLIF(TRIM(fba_available),'') AS SIGNED), 0) > 0
        GROUP BY sid, asin
        """
    ), params).mappings().all()
    data = {(str(r["sid"]), str(r["asin"])): _as_date(r["first_avail"]) for r in rows}
    for row in load_first_available_archive(conn, offers=clean):
        key = (str(row.get("requested_sid", row["sid"])),
               str(row.get("requested_asin", row["asin"])))
        stamp = _as_date(row["first_available_at"])
        if stamp is not None and (data.get(key) is None or stamp < data[key]):
            data[key] = stamp
    return data


def _fetch_sold_asins(conn, asins: List[str], since: date) -> set:
    """这些 ASIN 中,自 since 起有过订单(Order_volume>0)的集合。"""
    if not asins:
        return set()
    placeholders = ", ".join(f":a{i}" for i in range(len(asins)))
    params: Dict[str, Any] = {"since": since.strftime("%Y-%m-%d")}
    for i, a in enumerate(asins):
        params[f"a{i}"] = a
    rows = conn.execute(text(
        f"""
        SELECT ASIN,
               COALESCE(SUM(CAST(NULLIF(TRIM(Order_volume),'') AS SIGNED)), 0) AS units
        FROM sale_all
        WHERE order_time >= :since AND ASIN IN ({placeholders})
        GROUP BY ASIN
        HAVING units > 0
        """
    ), params).mappings().all()
    return {r["ASIN"] for r in rows}


def _fetch_old_first_actions(conn, op: str) -> List[Dict[str, Any]]:
    """老品:该运营对每个 (asin, shop) 的首个动作日 + 当时等级。"""
    rows = conn.execute(text(
        """
        SELECT t.asin,
               COALESCE(NULLIF(t.local_sku,''), '') AS local_sku,
               t.shop_name,
               t.grade AS grade_at_action,
               t.created_at AS first_action
        FROM restock_stage_action_log t
        JOIN (
            SELECT asin, shop_name, MIN(created_at) AS mc
            FROM restock_stage_action_log
            WHERE operator_name = :op
            GROUP BY asin, shop_name
        ) m ON t.asin = m.asin AND t.shop_name = m.shop_name AND t.created_at = m.mc
        WHERE t.operator_name = :op
        """
    ), {"op": op}).mappings().all()
    
    seen: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        seen.setdefault((r["asin"], r["shop_name"]), dict(r))
    return list(seen.values())


def _fetch_current_grades(conn, op: str) -> Dict[Tuple[str, str], str]:
    """(asin, shop_name) → 当前等级(最新等级快照)。老品升级判定用。"""
    latest = conn.execute(text(
        "SELECT MAX(snapshot_date) AS d FROM puhuo_listing_grade_snapshot WHERE merchandising = :op"
    ), {"op": op}).mappings().first()
    d = latest["d"] if latest else None
    if not d:
        return {}
    rows = conn.execute(text(
        """
        SELECT shop_name, asin, grade
        FROM puhuo_listing_grade_snapshot
        WHERE snapshot_date = :d AND merchandising = :op
        """
    ), {"d": d, "op": op}).mappings().all()
    return {(r["asin"], r["shop_name"]): (r["grade"] or "").strip() for r in rows}


def _fetch_last_actions(conn, op: str) -> Dict[Tuple[str, str], datetime]:
    """(asin, shop_name) → 该运营最近一次动作时间(判定「首推后是否又做了动作」)。"""
    rows = conn.execute(text(
        """
        SELECT asin, shop_name, MAX(created_at) AS last_action
        FROM restock_stage_action_log
        WHERE operator_name = :op
        GROUP BY asin, shop_name
        """
    ), {"op": op}).mappings().all()
    return {(r["asin"], r["shop_name"]): r["last_action"] for r in rows}


def _gather_candidates(conn, op: str, today: date) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """把三类信号汇成候选字典,key=(alert_type, asin, shop_name)。"""
    cands: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    
    for c in _fetch_grade_low(conn, op):
        cands[(c["alert_type"], c["asin"], c["shop_name"])] = c

    
    news = _fetch_new_products(conn, op)
    if news:
        fh_first = _fetch_fba_first_avail(
            conn, [(n.get("sid"), n["asin"]) for n in news if n.get("asin")]
        )
        asins = sorted({n["asin"] for n in news if n["asin"]})
        floor_d = min([d for d in fh_first.values() if d], default=today)
        sold = _fetch_sold_asins(conn, asins, floor_d)
        remind_days = _cfg_int("new_remind_days", NEW_REMIND_DAYS)
        elim_days = _cfg_int("new_eliminate_days", NEW_ELIMINATE_DAYS)
        for n in news:
            fa = fh_first.get((str(n.get("sid")), str(n["asin"])))
            if not fa:
                continue  
            days = (today - fa).days
            if n["asin"] in sold or int(n.get("na_units") or 0) > 0:
                continue  
            base = {
                "shop_name": n["shop_name"] or "",
                "asin": n["asin"] or "",
                "local_sku": n["local_sku"] or "",
                "name": n["name"] or "",
                "grade": "",
                "extra": {"firstAvail": fa.strftime("%Y-%m-%d"), "days": days},
            }
            if days >= elim_days:
                cands[("new_45", n["asin"], base["shop_name"])] = {**base, "alert_type": "new_45"}
            elif days >= remind_days:
                cands[("new_14", n["asin"], base["shop_name"])] = {**base, "alert_type": "new_14"}

    
    old_delist_days = _cfg_int("old_delist_days", OLD_DELIST_DAYS)
    cur_grades = _fetch_current_grades(conn, op)
    for a in _fetch_old_first_actions(conn, op):
        fa = _as_date(a["first_action"])
        if not fa:
            continue
        days = (today - fa).days
        if days < old_delist_days:
            continue
        g0 = a.get("grade_at_action") or ""
        g_now = cur_grades.get((a["asin"], a["shop_name"]), g0)
        if _grade_rank(g_now) > _grade_rank(g0):
            continue  
        cands[("old_delist", a["asin"], a["shop_name"])] = {
            "alert_type": "old_delist",
            "shop_name": a["shop_name"] or "",
            "asin": a["asin"] or "",
            "local_sku": a["local_sku"] or "",
            "name": "",
            "grade": g_now,
            "extra": {
                "firstAction": fa.strftime("%Y-%m-%d"), "days": days,
                "gradeAtAction": g0, "gradeNow": g_now,
            },
        }
    return cands


def _load_open_rows(conn, op: str) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    rows = conn.execute(text(
        f"""
        SELECT alert_type, asin, shop_name, status, escalated,
               first_pushed_at, last_pushed_at
        FROM {TABLE}
        WHERE operator_name = :op
        """
    ), {"op": op}).mappings().all()
    return {(r["alert_type"], r["asin"], r["shop_name"]): dict(r) for r in rows}



def _decide(
    cands: Dict[Tuple[str, str, str], Dict[str, Any]],
    existing: Dict[Tuple[str, str, str], Dict[str, Any]],
    last_actions: Dict[Tuple[str, str], datetime],
    now: datetime,
) -> Dict[str, List[Dict[str, Any]]]:
    """产出四组决策:first_push / escalate / close(handled/resolved)。"""
    reesc_days = _cfg_int("reescalate_days", REESCALATE_DAYS)
    first_push: List[Dict[str, Any]] = []
    escalate: List[Dict[str, Any]] = []
    closes: List[Dict[str, Any]] = []

    def acted_after(asin: str, shop: str, since: Optional[datetime]) -> bool:
        if since is None:
            return False
        la = last_actions.get((asin, shop))
        return bool(la and la > since)

    
    for key, cand in cands.items():
        _, asin, shop = key
        row = existing.get(key)
        if row is None:
            first_push.append(cand)
            continue
        status = (row.get("status") or "").strip()
        if status == "resolved":
            
            first_push.append(cand)
            continue
        if status != "open":
            continue  
        first_pushed = row.get("first_pushed_at")
        last_pushed = row.get("last_pushed_at") or first_pushed
        if acted_after(asin, shop, first_pushed):
            closes.append({**cand, "_close": "handled"})
            continue
        if not int(row.get("escalated") or 0) and last_pushed is not None:
            if (now - last_pushed).days >= reesc_days:
                escalate.append(cand)
        

    
    for key, row in existing.items():
        if key in cands:
            continue
        if (row.get("status") or "").strip() != "open":
            continue
        _, asin, shop = key
        reason = "handled" if acted_after(asin, shop, row.get("first_pushed_at")) else "resolved"
        closes.append({
            "alert_type": key[0], "asin": asin, "shop_name": shop,
            "local_sku": "", "name": "", "grade": "", "extra": {}, "_close": reason,
        })

    
    cap = _cfg_int("first_push_cap", FIRST_PUSH_CAP)
    deferred = 0
    if len(first_push) > cap:
        deferred = len(first_push) - cap
        first_push = first_push[:cap]
    return {"first_push": first_push, "escalate": escalate, "closes": closes, "deferred": deferred}



def _cand_line(c: Dict[str, Any]) -> str:
    sku = c.get("local_sku") or c.get("asin") or "-"
    name = c.get("name") or ""
    at = c.get("alert_type")
    ex = c.get("extra") or {}
    tail = ""
    if at == "grade_low":
        price = ex.get("price")
        frm = ex.get("fromGrade") or "-"
        dd = ex.get("downgradeDate") or ""
        tail = f" · **{frm} → {c.get('grade') or '-'}**" + (f"(降级日 {dd})" if dd else "") \
               + (f" · 售价 {price}" if price else "")
    elif at in ("new_14", "new_45"):
        tail = f" · 首次可售 {ex.get('firstAvail','-')}(已 {ex.get('days','?')} 天) · 至今 0 单"
    elif at == "old_delist":
        tail = (f" · 首个动作 {ex.get('firstAction','-')}(已 {ex.get('days','?')} 天)"
                f" · {ex.get('gradeAtAction') or '-'}→{ex.get('gradeNow') or '-'} 未升级")
    head = f"- **{sku}**"
    if name:
        head += f" · {name}"
    return head + tail


_ADVICE = {
    "grade_low": "C/D 品:先调广告/价格/主图/关键词做起来,调整一个月内到不了 B 就清货或弃置。",
    "new_14": "新品上架两周还没破单:检查广告是否在跑、价格是否有竞争力、主图与关键词是否精准,尽快抢首单。",
    "new_45": "新品 45 天仍 0 单,已过成长窗口:按规则建议清货 / 淘汰,不再补货。",
    "old_delist": "处理满两周等级仍未升:该品大概率盘不动,建议下架 / 清货,把精力挪给能起量的品。",
}


def _build_digest(op: str, groups: Dict[str, List[Dict[str, Any]]], *, urgent: bool, day: str) -> Dict[str, Any]:
    """把按 alert_type 分组的候选拼成一张飞书 post 富文本卡。"""
    total = sum(len(v) for v in groups.values())
    if urgent:
        title = f"🚨 加急 · 备货预警 {total} 个 SKU 已 7 天未处理 · {day}"
    else:
        title = f"⚠️ 备货预警 · {op} · {day}"
    content: List[List[dict]] = []
    order = ["grade_low", "old_delist", "new_45", "new_14"]
    first = True
    for at in order:
        items = groups.get(at) or []
        if not items:
            continue
        if not first:
            content.append([{"tag": "hr"}])
        first = False
        content.append([{"tag": "md", "text": f"**{ALERT_LABELS[at]}({len(items)})**"}])
        content.append([{"tag": "md", "text": "\n".join(_cand_line(c) for c in items[:30])}])
        if len(items) > 30:
            content.append([{"tag": "md", "text": f"*…另有 {len(items) - 30} 个,详见运营产品看板*"}])
        content.append([{"tag": "md", "text": f"*建议:{_ADVICE[at]}*"}])
    if first:
        content.append([{"tag": "md", "text": "*(无命中)*"}])
    content.append([{"tag": "hr"}])
    tip = "请到运营产品看板处理;处理后本提醒不再重复。" if not urgent else \
          "这些 SKU 已提醒满 7 天仍未处理,请尽快到运营产品看板处理。"
    content.append([{"tag": "md", "text": f"*{tip}*"}])
    return {"title": title, "content": content}


def _group_by_type(items: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for c in items:
        out.setdefault(c["alert_type"], []).append(c)
    return out



def _upsert_pushed(conn, op: str, cand: Dict[str, Any], *, message_id: str, escalate: bool) -> None:
    params = {
        "type": cand["alert_type"], "op": op, "shop": cand.get("shop_name") or "",
        "asin": cand.get("asin") or "", "sku": cand.get("local_sku") or "",
        "name": (cand.get("name") or "")[:255], "grade": (cand.get("grade") or "")[:20],
        "mid": (message_id or "")[:64],
        "detail": json.dumps(cand.get("extra") or {}, ensure_ascii=False),
    }
    if escalate:
        conn.execute(text(
            f"""
            UPDATE {TABLE}
            SET push_count = push_count + 1, last_pushed_at = NOW(),
                escalated = 1, escalated_at = NOW(), last_message_id = :mid,
                grade = :grade, detail = CAST(:detail AS JSON)
            WHERE alert_type = :type AND asin = :asin AND shop_name = :shop
            """
        ), params)
    else:
        
        conn.execute(text(
            f"""
            INSERT INTO {TABLE}
              (alert_type, operator_name, shop_name, asin, local_sku, product_name, grade,
               status, push_count, first_pushed_at, last_pushed_at, escalated, last_message_id, detail)
            VALUES
              (:type, :op, :shop, :asin, :sku, :name, :grade,
               'open', 1, NOW(), NOW(), 0, :mid, CAST(:detail AS JSON))
            ON DUPLICATE KEY UPDATE
              status='open', push_count = push_count + 1,
              first_pushed_at = NOW(), last_pushed_at = NOW(),
              escalated = 0, escalated_at = NULL, handled_at = NULL,
              operator_name = :op, local_sku = :sku, product_name = :name,
              grade = :grade, last_message_id = :mid, detail = CAST(:detail AS JSON)
            """
        ), params)


def _close_row(conn, op: str, cand: Dict[str, Any]) -> None:
    conn.execute(text(
        f"""
        UPDATE {TABLE}
        SET status = :st, handled_at = NOW()
        WHERE alert_type = :type AND asin = :asin AND shop_name = :shop AND status = 'open'
        """
    ), {
        "st": cand.get("_close") or "resolved", "type": cand["alert_type"],
        "asin": cand.get("asin") or "", "shop": cand.get("shop_name") or "",
    })



def run_restock_alert_job(
    engine: Engine,
    *,
    dry_run: Optional[bool] = None,
    operators: Optional[List[str]] = None,
    target_uid: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from feishu.service import send_post, send_urgent
    from listing.services.artwork_assign import _lookup_designer_user_id

    if dry_run is None:
        dry_run = not _send_enabled()
    ensure_table(engine)
    ops = operators or _operators()
    now = datetime.now()
    today = now.date()
    day = today.strftime("%Y-%m-%d")
    urgent_kinds = _urgent_kinds()

    summary: Dict[str, Any] = {"dryRun": dry_run, "operators": [], "runAt": now.strftime("%Y-%m-%d %H:%M:%S")}

    for op in ops:
        op_res: Dict[str, Any] = {"operator": op}
        
        try:
            uid = target_uid or _lookup_designer_user_id(engine, op)
        except Exception as exc:  # noqa: BLE001
            uid = None
            op_res["uidError"] = str(exc)[:150]
        op_res["feishuUid"] = uid

        with engine.connect() as conn:
            cands = _gather_candidates(conn, op, today)
            existing = {} if force else _load_open_rows(conn, op)
            last_actions = _fetch_last_actions(conn, op)

        plan = _decide(cands, existing, last_actions, now)
        first_push, escalate, closes = plan["first_push"], plan["escalate"], plan["closes"]

        op_res["candidates"] = {k: v for k, v in _count_by_type(cands).items()}
        op_res["planned"] = {
            "firstPush": len(first_push), "escalate": len(escalate),
            "close": len(closes), "deferred": plan["deferred"],
        }

        first_card = _build_digest(op, _group_by_type(first_push), urgent=False, day=day) if first_push else None
        esc_card = _build_digest(op, _group_by_type(escalate), urgent=True, day=day) if escalate else None

        if dry_run:
            op_res["preview"] = {"firstPushCard": first_card, "escalateCard": esc_card}
            op_res["firstPushSkus"] = [_thumb(c) for c in first_push]
            op_res["escalateSkus"] = [_thumb(c) for c in escalate]
            op_res["closeSkus"] = [_thumb(c) for c in closes]
            summary["operators"].append(op_res)
            continue

        if not uid:
            op_res["skipped"] = "no_feishu_uid"
            
            if closes:
                with engine.begin() as conn:
                    for c in closes:
                        _close_row(conn, op, c)
            summary["operators"].append(op_res)
            continue

        
        sent: Dict[str, Any] = {}
        if first_card:
            res = send_post(uid, first_card, receive_id_type="user_id")
            sent["firstPush"] = {"ok": res.get("ok"), "error": res.get("error")}
            if res.get("ok"):
                mid = res.get("message_id") or ""
                with engine.begin() as conn:
                    for c in first_push:
                        _upsert_pushed(conn, op, c, message_id=mid, escalate=False)
        if esc_card:
            res = send_post(uid, esc_card, receive_id_type="user_id")
            sent["escalate"] = {"ok": res.get("ok"), "error": res.get("error")}
            if res.get("ok"):
                mid = res.get("message_id") or ""
                
                with engine.begin() as conn:
                    for c in escalate:
                        _upsert_pushed(conn, op, c, message_id=mid, escalate=True)
                urgent_results = []
                for kind in urgent_kinds:
                    ur = send_urgent(mid, [uid], kind=kind, user_id_type="user_id")
                    urgent_results.append({"kind": kind, "ok": ur.get("ok"), "error": ur.get("error")})
                sent["urgent"] = urgent_results
        if closes:
            with engine.begin() as conn:
                for c in closes:
                    _close_row(conn, op, c)
        op_res["sent"] = sent
        summary["operators"].append(op_res)

    
    n_ops = len(summary["operators"])
    n_first = sum(o.get("planned", {}).get("firstPush", 0) for o in summary["operators"])
    n_esc = sum(o.get("planned", {}).get("escalate", 0) for o in summary["operators"])
    print(f"[restock-alert] ops={n_ops} firstPush={n_first} escalate={n_esc} dry_run={dry_run}")
    return summary


def fetch_alert_state(engine: Engine, *, operator: Optional[str] = None, limit: int = 500) -> Dict[str, Any]:
    """给 GET 端点:状态表当前快照(计数 + 明细)。"""
    ensure_table(engine)
    params: Dict[str, Any] = {"limit": max(1, min(2000, int(limit)))}
    where = ""
    if operator:
        where = "WHERE operator_name = :op"
        params["op"] = operator
    with engine.connect() as conn:
        counts = conn.execute(text(
            f"SELECT alert_type, status, COUNT(*) AS n FROM {TABLE} {where} GROUP BY alert_type, status"
        ), params).mappings().all()
        rows = conn.execute(text(
            f"""
            SELECT alert_type, operator_name, shop_name, asin, local_sku, product_name, grade,
                   status, push_count, escalated, first_pushed_at, last_pushed_at, handled_at, detail
            FROM {TABLE} {where}
            ORDER BY (status='open') DESC, last_pushed_at DESC, id DESC
            LIMIT :limit
            """
        ), params).mappings().all()
    return {
        "counts": [dict(c) for c in counts],
        "rows": [_state_row(r) for r in rows],
    }



def _num(v) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return s if s and s not in ("0", "0.0", "0.00") else ""


def _fdate(v) -> str:
    d = _as_date(v)
    return d.strftime("%Y-%m-%d") if d else ""


def _as_date(v) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _count_by_type(cands: Dict[Tuple[str, str, str], Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for c in cands.values():
        out[c["alert_type"]] = out.get(c["alert_type"], 0) + 1
    return out


def _thumb(c: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "alertType": c.get("alert_type"), "asin": c.get("asin"),
        "sku": c.get("local_sku") or c.get("asin"), "shop": c.get("shop_name"),
        "name": c.get("name"), "grade": c.get("grade"), "extra": c.get("extra") or {},
        "close": c.get("_close"),
    }


def _state_row(r) -> Dict[str, Any]:
    detail = r.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except Exception:
            detail = {}
    return {
        "alertType": r.get("alert_type"), "operator": r.get("operator_name"),
        "shop": r.get("shop_name"), "asin": r.get("asin"), "sku": r.get("local_sku"),
        "name": r.get("product_name"), "grade": r.get("grade"), "status": r.get("status"),
        "pushCount": r.get("push_count"), "escalated": int(r.get("escalated") or 0),
        "firstPushedAt": _fmt_dt(r.get("first_pushed_at")),
        "lastPushedAt": _fmt_dt(r.get("last_pushed_at")),
        "handledAt": _fmt_dt(r.get("handled_at")),
        "detail": detail or {},
    }


def _fmt_dt(v) -> Optional[str]:
    if v is None:
        return None
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)



def run_restock_alert_scan() -> Dict[str, Any]:
    """定时任务入口:用业务库 engine 跑一轮(真发与否由 config.send_enabled 决定)。"""
    from listing.db import get_db_engine
    return run_restock_alert_job(get_db_engine())


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「备货预警推送」每日任务。"""
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_RESTOCK_ALERT_PUSH, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[restock-alert] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_restock_alert_scan()
                print(f"[restock-alert] completed dry_run={summary.get('dryRun')}")
            except Exception as exc:  # noqa: BLE001
                print(f"[restock-alert] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_RESTOCK_ALERT_PUSH),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[restock-alert] register failed (non-fatal): {exc}")
