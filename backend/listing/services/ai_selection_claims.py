"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, OperationalError

TABLE = "ai_selection_claims"

_CREATE_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  item_key VARCHAR(190) NOT NULL,
  item_type VARCHAR(16) NOT NULL DEFAULT 'combo',
  source VARCHAR(24) NOT NULL DEFAULT '',
  title VARCHAR(255) NULL,
  detail TEXT NULL,
  claimed_by_uid INT NOT NULL,
  claimed_by_name VARCHAR(64) NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'claimed',
  note VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_item (item_key),
  KEY idx_status (status),
  KEY idx_uid (claimed_by_uid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_ensured = False


def _ensure(engine: Engine) -> None:
    global _ensured
    if _ensured:
        return
    with engine.begin() as conn:
        conn.execute(text(_CREATE_SQL))
    _ensured = True


def _fmt(dt: Any) -> str:
    try:
        return dt.strftime("%Y-%m-%d %H:%M") if dt else ""
    except Exception:
        return str(dt or "")


def active_claims(engine: Engine, *, item_keys: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """当前生效(status=claimed)的认领,按 item_key 返回 {uid,name,at}。
    传 item_keys 则只查这批(批量,单条 SQL);传空列表返回 {}。"""
    _ensure(engine)
    if item_keys is not None and not item_keys:
        return {}
    sql = (f"SELECT item_key, claimed_by_uid, claimed_by_name, updated_at "
           f"FROM {TABLE} WHERE status='claimed'")
    params: Dict[str, Any] = {}
    stmt = text(sql)
    if item_keys:
        keys = list(dict.fromkeys([str(k) for k in item_keys if k]))[:2000]
        stmt = text(sql + " AND item_key IN :ks").bindparams(bindparam("ks", expanding=True))
        params["ks"] = keys
    out: Dict[str, Dict[str, Any]] = {}
    with engine.connect() as conn:
        for r in conn.execute(stmt, params).mappings():
            out[r["item_key"]] = {
                "uid": r["claimed_by_uid"],
                "name": r["claimed_by_name"],
                "at": _fmt(r["updated_at"]),
            }
    return out


def active_discards(engine: Engine, *, item_keys: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """当前生效(status=discarded)的弃用,按 item_key 返回 {uid,name,reason,at}。
    传 item_keys 则只查这批(批量,单条 SQL);传空列表返回 {}。"""
    _ensure(engine)
    if item_keys is not None and not item_keys:
        return {}
    sql = (f"SELECT item_key, claimed_by_uid, claimed_by_name, note, updated_at "
           f"FROM {TABLE} WHERE status='discarded'")
    params: Dict[str, Any] = {}
    stmt = text(sql)
    if item_keys:
        keys = list(dict.fromkeys([str(k) for k in item_keys if k]))[:2000]
        stmt = text(sql + " AND item_key IN :ks").bindparams(bindparam("ks", expanding=True))
        params["ks"] = keys
    out: Dict[str, Dict[str, Any]] = {}
    with engine.connect() as conn:
        for r in conn.execute(stmt, params).mappings():
            out[r["item_key"]] = {
                "uid": r["claimed_by_uid"],
                "name": r["claimed_by_name"],
                "reason": r["note"] or "",
                "at": _fmt(r["updated_at"]),
            }
    return out


def annotate_items(
    engine: Engine,
    items: List[Dict[str, Any]],
    *,
    viewer_uid: Any,
    viewer_is_admin: bool,
    key_field: str = "itemKey",
) -> List[Dict[str, Any]]:
    """就地给 items 标注认领状态;对非 admin 隐藏「别人认领」的项,对所有人隐藏「已弃用」的项。
    items 必须已带 key_field(itemKey)。返回可见项列表(顺序不变)。"""
    _ensure(engine)
    keys = [str(it.get(key_field) or "") for it in items]
    claims = active_claims(engine, item_keys=keys)
    discards = active_discards(engine, item_keys=keys)
    vuid = str(viewer_uid) if viewer_uid is not None else ""
    visible: List[Dict[str, Any]] = []
    for it in items:
        k = str(it.get(key_field) or "")
        if k in discards:
            continue  
        c = claims.get(k)
        if c:
            mine = str(c["uid"]) == vuid
            it["claimStatus"] = "claimed"
            it["claimedByUid"] = c["uid"]
            it["claimedByMe"] = mine
            it["claimedAt"] = c["at"]
            
            it["claimedByName"] = c["name"] if (mine or viewer_is_admin) else "其他运营"
            if not viewer_is_admin and not mine:
                continue  
        else:
            it["claimStatus"] = ""
            it["claimedByMe"] = False
        visible.append(it)
    return visible


def claim_status(
    engine: Engine,
    keys: List[str],
    *,
    viewer_uid: Any,
    viewer_is_admin: bool,
) -> Dict[str, Dict[str, Any]]:
    """批量查一组 item_key 的认领/弃用态(给不走列表端点的视图,如 ABA/weekly 用)。"""
    claims = active_claims(engine, item_keys=keys)
    discards = active_discards(engine, item_keys=keys)
    vuid = str(viewer_uid) if viewer_uid is not None else ""
    out: Dict[str, Dict[str, Any]] = {}
    for k, c in claims.items():
        mine = str(c["uid"]) == vuid
        out[k] = {
            "claimed": True,
            "byMe": mine,
            "byName": (c["name"] if (mine or viewer_is_admin) else "其他运营"),
            "at": c["at"],
        }
    for k, d in discards.items():
        
        out[k] = {"discarded": True, "reason": (d["reason"] if viewer_is_admin else ""), "at": d["at"]}
    return out


def claim(
    engine: Engine,
    *,
    item_key: str,
    item_type: str,
    source: str,
    title: Optional[str],
    detail: Any,
    uid: Any,
    name: Optional[str],
) -> Dict[str, Any]:
    """认领一条选品。已被他人认领 → {ok:False, conflictName};本人重复 → 幂等 ok。"""
    _ensure(engine)
    detail_json = json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None
    
    
    
    
    
    
    
    
    upsert = text(f"""
        INSERT INTO {TABLE}
          (item_key, item_type, source, title, detail, claimed_by_uid, claimed_by_name, status)
        VALUES (:k, :it, :s, :t, :d, :u, :n, 'claimed')
        ON DUPLICATE KEY UPDATE
          claimed_by_uid  = IF(status IN ('claimed','discarded'), claimed_by_uid,  VALUES(claimed_by_uid)),
          claimed_by_name = IF(status IN ('claimed','discarded'), claimed_by_name, VALUES(claimed_by_name)),
          item_type       = IF(status IN ('claimed','discarded'), item_type,       VALUES(item_type)),
          source          = IF(status IN ('claimed','discarded'), source,          VALUES(source)),
          title           = IF(status IN ('claimed','discarded'), title,           VALUES(title)),
          detail          = IF(status IN ('claimed','discarded'), detail,          VALUES(detail)),
          status          = IF(status = 'discarded', 'discarded', 'claimed')
    """)
    params = {"k": item_key, "it": item_type, "s": source, "t": title,
              "d": detail_json, "u": uid, "n": name}
    row = None
    try:
        with engine.begin() as conn:
            try:
                conn.execute(text("SET SESSION innodb_lock_wait_timeout = 8"))
            except Exception:
                pass
            conn.execute(upsert, params)
            row = conn.execute(
                text(f"SELECT claimed_by_uid, claimed_by_name FROM {TABLE} WHERE item_key=:k"),
                {"k": item_key},
            ).mappings().first()
    except (IntegrityError, OperationalError):
        
        with engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT claimed_by_uid, claimed_by_name, status FROM {TABLE} WHERE item_key=:k"),
                {"k": item_key},
            ).mappings().first()
        if row and (str(row["claimed_by_uid"]) != str(uid) or row.get("status") != "claimed"):
            if str(row["claimed_by_uid"]) != str(uid):
                return {"ok": False, "conflictName": row["claimed_by_name"]}
        return ({"ok": True, "claim": {"itemKey": item_key, "byUid": uid, "byName": name}}
                if row and str(row["claimed_by_uid"]) == str(uid)
                else {"ok": False, "conflictName": (row or {}).get("claimed_by_name") or "其他运营"})
    if row and str(row["claimed_by_uid"]) != str(uid):
        return {"ok": False, "conflictName": row["claimed_by_name"]}
    return {"ok": True, "claim": {"itemKey": item_key, "byUid": uid, "byName": name}}


def key_refers_to_real_product(engine: Engine, item_key: str) -> bool:
    """认领写路径校验:item_key 内嵌的 ASIN/SKU 至少有一个真实存在于选品池/主数据,
    挡掉伪造/猜测的 key(否则任意运营可凭猜测的 key 占坑并对他人隐藏任意品)。
    宽松策略:任一组件命中即放行(绝不误挡合法认领),只拒纯垃圾 key。"""
    key = str(item_key or "").strip()
    if not key or ":" not in key:
        return False
    
    body = key.split(":", 2)[-1] if key.startswith("combo:") else key.split(":", 1)[-1]
    tokens = [t for t in body.replace("+", ":").split(":") if t]
    if not tokens:
        return False
    try:
        with engine.connect() as conn:
            hit = conn.execute(
                text("SELECT 1 FROM ai_product_pool WHERE asin IN :t OR parent_asin IN :t LIMIT 1")
                .bindparams(bindparam("t", expanding=True)),
                {"t": tokens},
            ).first()
            if hit:
                return True
            hit = conn.execute(
                text("SELECT 1 FROM listing_product_master WHERE sku IN :t LIMIT 1")
                .bindparams(bindparam("t", expanding=True)),
                {"t": tokens},
            ).first()
            return hit is not None
    except Exception:
        
        return True


def release(engine: Engine, *, item_key: str, uid: Any, is_admin: bool) -> Dict[str, Any]:
    """释放认领:认领人本人或 admin 可释放,置 status=released(item_key 可再认领)。"""
    _ensure(engine)
    with engine.begin() as conn:
        row = conn.execute(
            text(f"SELECT id, claimed_by_uid, status FROM {TABLE} WHERE item_key=:k FOR UPDATE"),
            {"k": item_key},
        ).mappings().first()
        if not row or row["status"] != "claimed":
            return {"ok": True, "note": "已释放"}
        if not is_admin and str(row["claimed_by_uid"]) != str(uid):
            return {"ok": False, "reason": "只有认领人或管理员可释放"}
        conn.execute(text(f"UPDATE {TABLE} SET status='released' WHERE id=:id"), {"id": row["id"]})
    return {"ok": True}


def discard(
    engine: Engine,
    *,
    item_key: str,
    item_type: str,
    source: str,
    title: Optional[str],
    detail: Any,
    reason: str,
    uid: Any,
    name: Optional[str],
    is_admin: bool = False,
) -> Dict[str, Any]:
    """弃用一条选品(全局淘汰)。已被他人认领(非本人/非 admin)→ 拒绝,不得越权弃用。
    幂等:已弃用则更新理由/弃用人。claimed_by_* 复用记「弃用人」,note 记理由。"""
    _ensure(engine)
    reason = (str(reason or "").strip())[:250]
    if not reason:
        return {"ok": False, "reason": "请填写弃用理由"}
    detail_json = json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None
    params = {
        "k": item_key, "it": item_type, "s": source, "t": title,
        "d": detail_json, "u": uid, "n": name, "r": reason,
    }
    with engine.begin() as conn:
        row = conn.execute(
            text(f"SELECT id, claimed_by_uid, status FROM {TABLE} WHERE item_key=:k FOR UPDATE"),
            {"k": item_key},
        ).mappings().first()
        if row:
            
            if row["status"] == "claimed" and str(row["claimed_by_uid"]) != str(uid) and not is_admin:
                return {"ok": False, "reason": "该品已被其他运营认领,不能弃用"}
            conn.execute(
                text(f"""UPDATE {TABLE} SET
                        status='discarded', note=:r,
                        claimed_by_uid=:u, claimed_by_name=:n,
                        item_type=:it, source=:s,
                        title=COALESCE(:t, title), detail=COALESCE(:d, detail)
                     WHERE id=:id"""),
                {**params, "id": row["id"]},
            )
        else:
            conn.execute(
                text(f"""INSERT INTO {TABLE}
                        (item_key, item_type, source, title, detail,
                         claimed_by_uid, claimed_by_name, status, note)
                     VALUES (:k, :it, :s, :t, :d, :u, :n, 'discarded', :r)"""),
                params,
            )
    return {"ok": True}


def restore(engine: Engine, *, item_key: str, uid: Any, is_admin: bool) -> Dict[str, Any]:
    """恢复弃用:弃用人本人或 admin 可恢复,置 status=released(item_key 可再认领/再弃用)。"""
    _ensure(engine)
    with engine.begin() as conn:
        row = conn.execute(
            text(f"SELECT id, claimed_by_uid, status FROM {TABLE} WHERE item_key=:k FOR UPDATE"),
            {"k": item_key},
        ).mappings().first()
        if not row or row["status"] != "discarded":
            return {"ok": True, "note": "未弃用或已恢复"}
        if not is_admin and str(row["claimed_by_uid"]) != str(uid):
            return {"ok": False, "reason": "只有弃用人或管理员可恢复"}
        conn.execute(text(f"UPDATE {TABLE} SET status='released' WHERE id=:id"), {"id": row["id"]})
    return {"ok": True}


def list_discards(engine: Engine, *, uid: Any = None, is_admin: bool = False) -> List[Dict[str, Any]]:
    """弃用总览:admin 看全部,普通运营看自己弃用的品;含理由,供复核/恢复 + 喂否决学习。"""
    _ensure(engine)
    sql = (f"SELECT item_key, item_type, source, title, detail, note, claimed_by_uid, claimed_by_name, "
           f"created_at, updated_at FROM {TABLE} WHERE status='discarded'")
    params: Dict[str, Any] = {}
    if not is_admin:
        sql += " AND claimed_by_uid=:u"
        params["u"] = uid
    sql += " ORDER BY updated_at DESC LIMIT 500"
    out: List[Dict[str, Any]] = []
    with engine.connect() as conn:
        for r in conn.execute(text(sql), params).mappings():
            try:
                d = json.loads(r["detail"]) if r["detail"] else {}
            except Exception:
                d = {}
            out.append({
                "itemKey": r["item_key"],
                "itemType": r["item_type"],
                "source": r["source"],
                "title": r["title"],
                "detail": d,
                "reason": r["note"] or "",
                "byUid": r["claimed_by_uid"],
                "byName": r["claimed_by_name"],
                "at": _fmt(r["updated_at"]),
            })
    _enrich_rows(engine, out)
    return out


def _key_tokens(item_key: str) -> List[str]:
    """从 item_key 拆出内嵌的 ASIN/SKU(与 key_refers_to_real_product 同一拆法)。"""
    key = str(item_key or "").strip()
    if not key or ":" not in key:
        return []
    body = key.split(":", 2)[-1] if key.startswith("combo:") else key.split(":", 1)[-1]
    return [t for t in body.replace("+", ":").split(":") if t]


def _enrich_rows(engine: Engine, rows: List[Dict[str, Any]]) -> None:
    """See the collaboration README for environment and data scope."""
    tokens: List[str] = []
    for r in rows:
        d = r.get("detail") or {}
        for t in _key_tokens(r.get("itemKey") or ""):
            tokens.append(t)
        for k in ("aSku", "bSku"):
            v = str(d.get(k) or "").strip()
            if v:
                tokens.append(v)
    tokens = list(dict.fromkeys(tokens))[:1000]
    if not tokens:
        return
    online: Dict[str, Dict[str, Any]] = {}
    local: Dict[str, Dict[str, Any]] = {}
    try:
        with engine.connect() as conn:
            for m in conn.execute(
                text("SELECT asin, parent_asin, title, image_url, price, units, rating "
                     "FROM ai_product_pool WHERE asin IN :t OR parent_asin IN :t")
                .bindparams(bindparam("t", expanding=True)),
                {"t": tokens},
            ).mappings():
                info = {
                    "title": m["title"], "img": m["image_url"],
                    "price": float(m["price"]) if m["price"] is not None else None,
                    "units": int(m["units"]) if m["units"] is not None else None,
                    "rating": float(m["rating"]) if m["rating"] is not None else None,
                    "asin": m["asin"],
                }
                for k in (m["asin"], m["parent_asin"]):
                    if k and k not in online:  
                        online[str(k)] = info
            for m in conn.execute(
                text("SELECT sku, product_name, main_image_url, cg_price "
                     "FROM listing_product_master WHERE sku IN :t")
                .bindparams(bindparam("t", expanding=True)),
                {"t": tokens},
            ).mappings():
                local[str(m["sku"])] = {
                    "title": m["product_name"], "img": m["main_image_url"],
                    "price": float(m["cg_price"]) if m["cg_price"] is not None else None,
                }
    except Exception:
        return  
    for r in rows:
        d = r.get("detail") or {}
        toks = _key_tokens(r.get("itemKey") or "")
        
        ids = [str(d.get("aSku") or ""), str(d.get("bSku") or "")]
        ids = [i for i in ids if i] or toks
        comps: List[Dict[str, Any]] = []
        for cid in ids[:2]:
            if cid in online:
                o = online[cid]
                comps.append({"id": cid, "isLocal": False, "url": f"https://www.amazon.co.uk/dp/{o['asin']}", **o})
            elif cid in local:
                comps.append({"id": cid, "isLocal": True, "url": "", **local[cid]})
            else:
                comps.append({"id": cid, "isLocal": False, "url": "", "title": None, "img": None,
                              "price": None, "units": None, "rating": None})
        
        if comps and not comps[0].get("img") and d.get("img"):
            comps[0]["img"] = d.get("img")
        r["comps"] = comps
        if d.get("lift") is not None:
            r["lift"] = d.get("lift")


def list_claims(engine: Engine, *, uid: Any = None, is_admin: bool = False) -> List[Dict[str, Any]]:
    """认领总览:admin 看全部,普通运营看自己;detail 反序列化 + 反查富化供前端展示。"""
    _ensure(engine)
    sql = (f"SELECT item_key, item_type, source, title, detail, claimed_by_uid, claimed_by_name, "
           f"created_at, updated_at FROM {TABLE} WHERE status='claimed'")
    params: Dict[str, Any] = {}
    if not is_admin:
        sql += " AND claimed_by_uid=:u"
        params["u"] = uid
    sql += " ORDER BY updated_at DESC LIMIT 500"
    out: List[Dict[str, Any]] = []
    with engine.connect() as conn:
        for r in conn.execute(text(sql), params).mappings():
            try:
                d = json.loads(r["detail"]) if r["detail"] else {}
            except Exception:
                d = {}
            out.append({
                "itemKey": r["item_key"],
                "itemType": r["item_type"],
                "source": r["source"],
                "title": r["title"],
                "detail": d,
                "byUid": r["claimed_by_uid"],
                "byName": r["claimed_by_name"],
                "at": _fmt(r["updated_at"]),
            })
    _enrich_rows(engine, out)
    return out
