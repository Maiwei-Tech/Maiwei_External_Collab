
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

BATCH_TABLE = "listing_bulk_batch"
ROW_TABLE = "listing_bulk_row"

_owner = ContextVar('listing_bulk_run_owner', default=None)


class LeaseLost(BaseException):
    """Cooperative cancellation, not a row error; broad repair handlers must not swallow it."""


@contextmanager
def run_owner(batch_id, token):
    current = _owner.set((batch_id, token))
    try:
        yield
    finally:
        _owner.reset(current)


def db_now(conn):
    value = conn.execute(text('SELECT CURRENT_TIMESTAMP')).scalar()
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def lock_batch(conn, batch_id):
    suffix = '' if conn.dialect.name == 'sqlite' else ' FOR UPDATE'
    row = conn.execute(text(f'SELECT * FROM {BATCH_TABLE} WHERE id=:b{suffix}'),
                       {'b': batch_id}).mappings().first()
    return dict(row) if row else None


def _assert_owner(conn, batch_id=None):
    owner = _owner.get()
    if owner is None:
        return
    bid, token = owner
    batch = lock_batch(conn, bid)
    expires = (batch or {}).get('lease_expires_at')
    if isinstance(expires, str):
        expires = datetime.fromisoformat(expires)
    if (batch_id is not None and bid != batch_id) or not batch or \
            batch.get('run_token') != token or not expires or expires <= db_now(conn):
        raise LeaseLost('批量任务租约已失效，停止旧进程')


def assert_run_owner(engine):
    if _owner.get() is not None:
        with engine.begin() as conn:
            _assert_owner(conn)


def effective_status(row):
    result = row.get('result') or _load(row.get('result_json'), {})
    if row.get('status') in ('done', 'need_image', 'previewed') and \
            row.get('stage') == 'preview' and result.get('submitted') is False:
        return 'previewed'
    return row.get('status')


STAGES = ("pending", "copy", "keywords", "description", "images",
          "attributes", "preview", "submit", "done")

DDL_BATCH = f"""
CREATE TABLE IF NOT EXISTS {BATCH_TABLE} (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  file_name     VARCHAR(255)     NULL COMMENT '运营上传的原始文件名',
  uploader      VARCHAR(80)      NULL COMMENT '上传人姓名',
  uploader_uid  VARCHAR(64)      NULL,
  status        VARCHAR(24)  NOT NULL DEFAULT 'draft'
                COMMENT 'draft=已解析待确认 / running / paused / done / failed',
  total_rows    INT          NOT NULL DEFAULT 0,
  ok_rows       INT          NOT NULL DEFAULT 0 COMMENT '校验通过、可建的行数',
  done_rows     INT          NOT NULL DEFAULT 0 COMMENT '已提交成功的行数',
  failed_rows   INT          NOT NULL DEFAULT 0,
  note          TEXT             NULL,
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_status_created (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批量建 Listing 批次'
"""

DDL_ROW = f"""
CREATE TABLE IF NOT EXISTS {ROW_TABLE} (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  batch_id        BIGINT UNSIGNED NOT NULL,
  excel_row       INT          NOT NULL COMMENT '表格里的真实行号,报错要指得回去',
  source_sku      VARCHAR(128)     NULL,
  shop_name       VARCHAR(64)      NULL,
  shop_id         BIGINT           NULL,
  marketplace_id  VARCHAR(32)      NULL,
  site            VARCHAR(8)       NULL,
  currency        VARCHAR(8)       NULL,
  price           DECIMAL(12,2)    NULL COMMENT '★ 运营填多少就是多少,任何环节不得改写',
  msku            VARCHAR(128)     NULL COMMENT '空=待系统按店铺习惯生成',
  msku_source     VARCHAR(16)      NULL COMMENT 'operator / generated / source_sku',
  fulfillment     VARCHAR(8)   NOT NULL DEFAULT 'FBA',
  variation_group VARCHAR(64)      NULL,
  variation_theme VARCHAR(32)      NULL,
  variation_value VARCHAR(64)      NULL,
  variation_note  VARCHAR(512)     NULL COMMENT '运营用人话写的变体关系,解析成 variation_group',
  copy_title      VARCHAR(512)     NULL COMMENT '★ 运营自定义文案:填了就用他的,系统不改一个字',
  copy_highlights VARCHAR(512)     NULL,
  copy_bullets    TEXT             NULL COMMENT '一行一条,或用 | 分隔',
  copy_description TEXT            NULL,
  copy_keywords   VARCHAR(512)     NULL,
  parentage       VARCHAR(8)       NULL COMMENT 'parent / child / NULL=独立品',
  parent_msku     VARCHAR(128)     NULL,
  product_type    VARCHAR(128)     NULL,
  asin            VARCHAR(32)      NULL,
  stage           VARCHAR(24)  NOT NULL DEFAULT 'pending',
  status          VARCHAR(24)  NOT NULL DEFAULT 'pending'
                  COMMENT 'pending / running / blocked / done / failed / skipped',
  errors_json     TEXT             NULL COMMENT '校验期 error(必须运营改表)',
  warns_json      TEXT             NULL,
  issues_json     TEXT             NULL COMMENT 'Amazon 预检/提交返回的 issues',
  payload_json    LONGTEXT         NULL COMMENT '最终发出去的 payload,出问题要能回看',
  result_json     TEXT             NULL,
  note            TEXT             NULL,
  created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_batch (batch_id, excel_row),
  KEY idx_batch_status (batch_id, status),
  KEY idx_sku_shop (source_sku, shop_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批量建 Listing 行'
"""


def ensure_schema(engine) -> None:
    """★ 只在显式初始化时调,**绝不放进请求路径**(见模块头注释的事故)。"""
    with engine.begin() as conn:
        conn.execute(text(DDL_BATCH))
        conn.execute(text(DDL_ROW))


def _dump(v: Any) -> Optional[str]:
    if v in (None, [], {}):
        return None
    return json.dumps(v, ensure_ascii=False)


def _load(v: Any, default):
    if not v:
        return default
    try:
        return json.loads(v)
    except Exception:
        return default


def create_batch(engine, *, file_name: str, uploader: str, uploader_uid: str,
                 rows: List[Any]) -> int:
    """落一批。rows 是 parser.Row 列表(已 validate 过)。"""
    ok = sum(1 for r in rows if r.ok)
    with engine.begin() as conn:
        res = conn.execute(text(f"""
            INSERT INTO {BATCH_TABLE} (file_name, uploader, uploader_uid, status,
                                       total_rows, ok_rows)
            VALUES (:f, :u, :uid, 'draft', :t, :o)
        """), {"f": file_name[:255], "u": (uploader or "")[:80],
               "uid": (uploader_uid or "")[:64], "t": len(rows), "o": ok})
        batch_id = int(res.lastrowid)
        if rows:
            conn.execute(text(f"""
                INSERT INTO {ROW_TABLE}
                  (batch_id, excel_row, source_sku, shop_name, shop_id, marketplace_id,
                   site, currency, price, msku, msku_source, fulfillment,
                   variation_group, variation_theme, variation_value, variation_note,
                   copy_title, copy_highlights, copy_bullets, copy_description, copy_keywords,
                   package_length, package_width, package_height, gross_weight,
                   stage, status, errors_json, warns_json)
                VALUES
                  (:b, :er, :sku, :shop, :shop_id, :mk, :site, :cur, :price, :msku,
                   :msrc, :ff, :vg, :vt, :vv, :vn,
                   :ct, :ch, :cb, :cd, :ck,
                   :pl, :pw, :ph, :gw, 'pending', :st, :errs, :warns)
            """), [{
                "b": batch_id, "er": r.excel_row, "sku": r.source_sku or None,
                "shop": r.shop or None, "shop_id": r.shop_id, "mk": r.marketplace_id or None,
                "site": r.site or None, "cur": r.currency or None,
                "price": r.price, "msku": r.msku or None,
                "msrc": "operator" if r.msku else None,
                "ff": r.fulfillment, "vg": r.variation_group or None,
                "vt": r.variation_theme or None, "vv": r.variation_value or None,
                "vn": getattr(r, "variation_note", "") or None,
                "ct": getattr(r, "copy_title", "") or None,
                "ch": getattr(r, "copy_highlights", "") or None,
                "cb": getattr(r, "copy_bullets", "") or None,
                "cd": getattr(r, "copy_description", "") or None,
                "ck": getattr(r, "copy_keywords", "") or None,
                
                "pl": getattr(r, "package_length", None),
                "pw": getattr(r, "package_width", None),
                "ph": getattr(r, "package_height", None),
                "gw": getattr(r, "gross_weight", None),
                
                
                "st": "pending" if r.ok else "blocked",
                "errs": _dump(r.errors), "warns": _dump(r.warns),
            } for r in rows])
    return batch_id


def get_batch(engine, batch_id: int) -> Optional[Dict[str, Any]]:
    with engine.connect() as c:
        r = c.execute(text(f"SELECT * FROM {BATCH_TABLE} WHERE id=:i"),
                      {"i": batch_id}).mappings().first()
        return dict(r) if r else None


def list_batches(engine, limit: int = 30, *, page: int = 1,
                 uploader_uid: str, view_all: bool = False) -> Dict[str, Any]:
    if not uploader_uid:
        raise ValueError('Missing batch owner')
    limit = max(1, min(int(limit), 100))
    with engine.connect() as c:
        params = {} if view_all else {"uid": uploader_uid}
        where = "" if view_all else " WHERE uploader_uid=:uid"
        total = c.execute(text(f"SELECT COUNT(*) FROM {BATCH_TABLE}{where}"),
                          params).scalar_one()
        page = max(1, min(int(page), max(1, (total + limit - 1) // limit)))
        batches = [dict(r) for r in c.execute(text(
            f"SELECT * FROM {BATCH_TABLE}{where} "
            "ORDER BY id DESC LIMIT :n OFFSET :offset"),
            {**params, "n": limit, "offset": (page - 1) * limit}).mappings()]
    return {"batches": batches, "total": total, "page": page, "limit": limit}


def list_rows(engine, batch_id: int, status: Optional[str] = None) -> List[Dict[str, Any]]:
    from .retry_policy import classify

    sql = f"SELECT * FROM {ROW_TABLE} WHERE batch_id=:b"
    p: Dict[str, Any] = {"b": batch_id}
    if status:
        sql += " AND status=:s"
        p["s"] = status
    sql += " ORDER BY excel_row"
    with engine.connect() as c:
        out = []
        for r in c.execute(text(sql), p).mappings():
            d = dict(r)
            d["errors"] = _load(d.pop("errors_json", None), [])
            d["warns"] = _load(d.pop("warns_json", None), [])
            d["issues"] = _load(d.pop("issues_json", None), [])
            d.pop("payload_json", None)      
            d["result"] = _load(d.pop("result_json", None), {})
            d["status"] = effective_status(d)
            d["retry"] = classify(d)
            out.append(d)
        return out


def claim_next_row(engine, batch_id: int, *, max_tries: int = 20) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    for _ in range(max(1, max_tries)):
        with engine.begin() as conn:
            _assert_owner(conn, batch_id)
            rid = conn.execute(text(f"""
                SELECT id FROM {ROW_TABLE}
                WHERE batch_id=:b AND status='pending'
                ORDER BY excel_row LIMIT 1
            """), {"b": batch_id}).scalar()
            if rid is None:
                return None
            
            got = conn.execute(text(f"""
                UPDATE {ROW_TABLE} SET status='running', updated_at=NOW()
                WHERE id=:i AND status='pending'
            """), {"i": rid}).rowcount
            if not got:
                continue                      
            if _owner.get() is not None:
                conn.execute(text(f'UPDATE {BATCH_TABLE} SET run_row_id=:i WHERE id=:b'),
                             {'i': rid, 'b': batch_id})
            r = conn.execute(text(f"SELECT * FROM {ROW_TABLE} WHERE id=:i"),
                             {"i": rid}).mappings().first()
        if r:
            return dict(r)
    return None


def revive_stale_running(engine, batch_id: int, *, stale_minutes: int = 15) -> int:
    """See the collaboration README for environment and data scope."""
    with engine.begin() as conn:
        n = conn.execute(text(f"""
            UPDATE {ROW_TABLE}
               SET status='pending', stage='pending',
                   note=CONCAT('上一轮跑批中断,已自动回收重跑', IFNULL(CONCAT(' | ', note), ''))
             WHERE batch_id=:b AND status='running'
               AND updated_at < DATE_SUB(NOW(), INTERVAL :m MINUTE)
        """), {"b": batch_id, "m": int(stale_minutes)}).rowcount
    return int(n or 0)


def minutes_since_row_progress(engine, batch_id: int) -> Optional[int]:
    """See the collaboration README for environment and data scope."""
    with engine.connect() as conn:
        v = conn.execute(text(
            f"SELECT TIMESTAMPDIFF(MINUTE, MAX(updated_at), NOW()) "
            f"FROM {ROW_TABLE} WHERE batch_id=:b AND status='running'"),
            {"b": batch_id}).scalar()
    return None if v is None else int(v)


def update_row(engine, row_id: int, **fields) -> None:
    """按字段名更新。json 类字段传 Python 对象,这里自动 dump。"""
    JSONF = {"errors_json", "warns_json", "issues_json", "payload_json", "result_json"}
    sets, params = [], {"i": row_id}
    for k, v in fields.items():
        params[k] = _dump(v) if k in JSONF and not isinstance(v, str) else v
        sets.append(f"{k}=:{k}")
    if not sets:
        return
    with engine.begin() as conn:
        _assert_owner(conn)
        scope = ''
        if _owner.get() is not None:
            params['owner_batch'] = _owner.get()[0]
            scope = ' AND batch_id=:owner_batch'
        if "result_json" in fields:
            
            lock = '' if conn.dialect.name == 'sqlite' else ' FOR UPDATE'
            previous = conn.execute(text(
                f"SELECT result_json FROM {ROW_TABLE} WHERE id=:i{scope}{lock}"), params).scalar()
            history = _load(previous, {}).get("retryHistory")
            if history:
                from .retry_policy import RESULT_MAX_BYTES, receipt_summary

                value = fields["result_json"]
                result = _load(value, {}) if isinstance(value, str) else dict(value or {})
                result["retryHistory"] = history
                params["result_json"] = _dump(result)
                if len(params["result_json"].encode("utf-8")) > RESULT_MAX_BYTES:
                    
                    
                    result = {**receipt_summary(result), "retryHistory": history,
                              "resultDetailsOmitted": True}
                    params["result_json"] = _dump(result)
        changed = conn.execute(text(f"UPDATE {ROW_TABLE} SET {', '.join(sets)}, updated_at=NOW() "
                          f"WHERE id=:i{scope}"), params).rowcount
        if _owner.get() is not None and not changed:
            raise LeaseLost('行不属于当前批次或已删除')


def refresh_batch_counters(engine, batch_id: int) -> Dict[str, int]:
    with engine.begin() as conn:
        _assert_owner(conn, batch_id)
        
        
        
        
        
        rows = conn.execute(text(f"SELECT status,stage,result_json FROM {ROW_TABLE} WHERE batch_id=:b"),
                            {'b': batch_id}).mappings().all()
        statuses = [effective_status(r) for r in rows]
        d = {'total': len(rows), 'done_rows': sum(s in ('done', 'need_image') for s in statuses),
             'failed_rows': statuses.count('failed'), 'ok_rows': sum(s != 'blocked' for s in statuses)}
        conn.execute(text(f"""
            UPDATE {BATCH_TABLE}
               SET done_rows=:d, failed_rows=:f, ok_rows=:o, updated_at=NOW()
             WHERE id=:b
        """), {"d": d["done_rows"], "f": d["failed_rows"], "o": d["ok_rows"], "b": batch_id})
    return d


def set_batch_status(engine, batch_id: int, status: str, note: str = "") -> None:
    with engine.begin() as conn:
        _assert_owner(conn, batch_id)
        conn.execute(text(f"UPDATE {BATCH_TABLE} SET status=:s, note=:n, updated_at=NOW() "
                          f"WHERE id=:i"), {"s": status, "n": note or None, "i": batch_id})
