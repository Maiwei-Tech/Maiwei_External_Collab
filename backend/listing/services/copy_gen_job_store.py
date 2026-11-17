"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from listing.db import get_db_engine

TABLE = "listing_copy_gen_job"


MAX_RUNNING = 2

STALE_MINUTES = 90


def _row_to_dict(r: Any) -> Dict[str, Any]:
    d = dict(r)
    raw = d.get("result_json")
    if isinstance(raw, str) and raw.strip():
        try:
            d["result_json"] = json.loads(raw)
        except Exception:                                      # noqa: BLE001
            pass
    for k in ("started_at", "finished_at", "created_at", "updated_at"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    return d


def reap_stale_jobs() -> int:
    """把卡死的 running 作业回收成 failed。返回回收条数。

    判据全用**库端**时间:`updated_at < DATE_SUB(NOW(), INTERVAL n MINUTE)`。
    在提交端点里顺手调一次即可,不需要常驻 reaper —— web 进程(PORTAL_PROCESS_ROLE=web)
    本来就不注册 APScheduler。
    """
    sql = text(f"""
        UPDATE {TABLE}
           SET status = 'failed',
               error_message = COALESCE(error_message,
                   '任务中断(通常是后端重启/发版),未写入数据库,可直接重试'),
               finished_at = NOW()
         WHERE status = 'running'
           AND updated_at < DATE_SUB(NOW(), INTERVAL :m MINUTE)
    """)
    with get_db_engine().begin() as conn:
        return int(conn.execute(sql, {"m": STALE_MINUTES}).rowcount or 0)


def running_count() -> int:
    with get_db_engine().connect() as conn:
        return int(conn.execute(text(
            f"SELECT COUNT(*) FROM {TABLE} WHERE status IN ('queued','running')"
        )).scalar() or 0)


def find_active_by_sku(sku: str) -> Optional[Dict[str, Any]]:
    """同一 SKU 已有排队/在跑的作业则返回它 —— 避免运营连点几次开出多个任务。"""
    with get_db_engine().connect() as conn:
        r = conn.execute(text(
            f"SELECT * FROM {TABLE} WHERE sku = :sku AND status IN ('queued','running') "
            f"ORDER BY id DESC LIMIT 1"
        ), {"sku": (sku or "").strip()}).mappings().first()
    return _row_to_dict(r) if r else None


def create_job(
    *, sku: str, requested_by: Optional[str], requested_by_name: Optional[str],
    competitor_links: str = "", extra_prompt: str = "", dry_run: bool = False,
) -> int:
    with get_db_engine().begin() as conn:
        res = conn.execute(text(f"""
            INSERT INTO {TABLE}
                (sku, requested_by, requested_by_name, competitor_links, extra_prompt,
                 dry_run, status, phase, phase_detail)
            VALUES
                (:sku, :by, :by_name, :links, :prompt, :dry, 'queued', 'queued', '排队中')
        """), {
            "sku": (sku or "").strip(),
            "by": requested_by, "by_name": requested_by_name,
            "links": (competitor_links or "").strip() or None,
            "prompt": (extra_prompt or "").strip() or None,
            "dry": 1 if dry_run else 0,
        })
        return int(res.lastrowid)


def claim_job(job_id: int) -> bool:
    """把作业从 queued 抢成 running。**rowcount 是唯一凭据** —— 并发下只有一个能抢到。"""
    with get_db_engine().begin() as conn:
        n = conn.execute(text(f"""
            UPDATE {TABLE}
               SET status = 'running', started_at = NOW(), phase = 'starting',
                   phase_detail = '开始执行'
             WHERE id = :id AND status = 'queued'
        """), {"id": int(job_id)}).rowcount
    return bool(n)


def update_phase(job_id: int, phase: str, detail: str = "") -> None:
    """更新进度。**顺带刷新 updated_at**,这样长任务不会被僵尸回收误杀。"""
    try:
        with get_db_engine().begin() as conn:
            conn.execute(text(
                f"UPDATE {TABLE} SET phase = :p, phase_detail = :d WHERE id = :id"
            ), {"p": (phase or "")[:32], "d": (detail or "")[:255], "id": int(job_id)})
    except Exception:                                          # noqa: BLE001
        pass                                                   


def finish_job(job_id: int, *, ok: bool, result: Any = None, error: str = "") -> None:
    with get_db_engine().begin() as conn:
        conn.execute(text(f"""
            UPDATE {TABLE}
               SET status = :st, finished_at = NOW(),
                   phase = :ph, phase_detail = :pd,
                   result_json = :res, error_message = :err
             WHERE id = :id
        """), {
            "st": "succeeded" if ok else "failed",
            "ph": "done" if ok else "failed",
            "pd": "已完成" if ok else "失败",
            "res": json.dumps(result, ensure_ascii=False, default=str) if result is not None else None,
            "err": (error or "")[:2000] or None,
            "id": int(job_id),
        })


def get_job(job_id: int) -> Optional[Dict[str, Any]]:
    with get_db_engine().connect() as conn:
        r = conn.execute(text(f"SELECT * FROM {TABLE} WHERE id = :id"),
                         {"id": int(job_id)}).mappings().first()
    return _row_to_dict(r) if r else None


def list_jobs_by_sku(sku: str, limit: int = 10) -> List[Dict[str, Any]]:
    with get_db_engine().connect() as conn:
        rows = conn.execute(text(
            f"SELECT * FROM {TABLE} WHERE sku = :sku ORDER BY id DESC LIMIT :lim"
        ), {"sku": (sku or "").strip(), "lim": int(limit)}).mappings().all()
    return [_row_to_dict(r) for r in rows]
