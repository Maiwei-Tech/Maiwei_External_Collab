"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import config
from listing.services.product_identity import visible_sql

AUTOQUEUE_NOTE = "auto queued by artwork_autoqueue (lingxing upload detected)"


def _confirm_gate_since() -> str:
    """运营确认闸门生效日(YYYY-MM-DD)。空串 = 闸门关闭,保持旧默认入队行为。"""
    listing_cfg = config.get("listing") or {}
    aq_cfg = listing_cfg.get("artwork_autoqueue") or {}
    return str(aq_cfg.get("confirm_gate_since") or "").strip()


def enqueue_missing_artwork_tasks(engine: Engine) -> int:
    """把「有领星上传事件、无作图任务」的 SKU 补进 listing_artwork_tasks。

    幂等:LEFT JOIN 排除已有任务 + INSERT IGNORE 兜底并发竞态。
    闸门后的新上传只建 'unconfirmed' 占位行(不进待分配,等运营确认);
    闸门前 / 闸门关闭时保持旧默认(unassigned / 要作图 / 1 套)。
    返回本次新插入条数。
    """
    gate = _confirm_gate_since() or "9999-12-31"
    with engine.begin() as conn:
        result = conn.execute(text(f"""
            INSERT IGNORE INTO listing_artwork_tasks
                (sku, task_status, developer, designer, artwork_required, required_sets,
                 completed_sets, source_record_id, note, source_json)
            SELECT m.sku,
                   CASE WHEN m.created_at >= :gate THEN 'unconfirmed' ELSE 'unassigned' END,
                   m.developer, NULL,
                   CASE WHEN m.created_at >= :gate THEN NULL ELSE 1 END,
                   CASE WHEN m.created_at >= :gate THEN NULL ELSE 1 END,
                   0, CONCAT('db:', m.sku),
                   :note,
                   JSON_OBJECT('source', 'artwork_autoqueue', 'sku', m.sku,
                               'default_rule',
                               CASE WHEN m.created_at >= :gate
                                    THEN 'operator_confirm_gate'
                                    ELSE 'one_set_per_sku_combo_one_set' END)
            FROM listing_product_master m
            JOIN (
                SELECT DISTINCT sku FROM listing_product_events
                WHERE event_type = 'LINGXING_UPLOAD'
            ) ev ON ev.sku = m.sku
            LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
            WHERE t.id IS NULL AND {visible_sql()}
        """), {"note": AUTOQUEUE_NOTE, "gate": gate})
        inserted = result.rowcount or 0
        if inserted:
            
            
            conn.execute(text("""
                UPDATE listing_product_master m
                JOIN listing_artwork_tasks t ON t.sku = m.sku
                SET m.artwork_status = 'unassigned',
                    m.artwork_required = COALESCE(m.artwork_required, 1),
                    m.artwork_required_sets = COALESCE(m.artwork_required_sets, 1)
                WHERE t.note = :note
                  AND t.task_status = 'unassigned'
                  AND JSON_EXTRACT(t.source_json, '$.artwork_estimate') IS NULL
                  AND (m.artwork_status IS NULL
                       OR m.artwork_status NOT IN ('assigned', 'done', 'not_required'))
            """), {"note": AUTOQUEUE_NOTE})
    return inserted


def demote_unconfirmed_uploads(engine: Engine) -> int:
    """闸门后新上传、却被旧链路直插成 'unassigned' 的任务降回 'unconfirmed'。

    针对影刀侧旧版上传脚本(仍按 unassigned/required=1/1套 入队)未换版的过渡期,
    每轮把这类行从「待分配」摘出来等运营确认。判别依据:运营确认链路
    (artwork_dashboard.set_artwork_required)必写 confirmed_at,影刀/autoqueue
    从不写;已分配美工 / 已出图 / 已完成的行一律不动。幂等。
    """
    gate = _confirm_gate_since()
    if not gate:
        return 0
    with engine.begin() as conn:
        n = conn.execute(text("""
            UPDATE listing_artwork_tasks t
            JOIN listing_product_master m ON m.sku = t.sku
            SET t.task_status = 'unconfirmed',
                t.artwork_required = NULL,
                t.required_sets = NULL,
                m.artwork_status = 'unconfirmed',
                m.artwork_required = NULL,
                m.artwork_required_sets = NULL
            WHERE t.task_status = 'unassigned'
              AND JSON_EXTRACT(t.source_json, '$.artwork_estimate') IS NULL
              AND m.created_at >= :gate
              AND t.confirmed_at IS NULL
              AND t.assigned_at IS NULL
              AND t.image_uploaded_at IS NULL
              AND t.completed_at IS NULL
              AND (t.designer IS NULL OR TRIM(t.designer) = ''
                   OR t.designer IN ('未分配', '待分配'))
        """), {"gate": gate}).rowcount or 0
    if n:
        print(f"[artwork-autoqueue] demoted {n} post-gate task(s) to unconfirmed (await operator confirm)")
    return n


def clean_dispimg_junk(engine: Engine) -> int:
    """See the collaboration README for environment and data scope."""
    with engine.begin() as conn:
        n1 = conn.execute(text(
            "UPDATE listing_product_master SET main_image_url = NULL "
            "WHERE main_image_url LIKE '=DISPIMG%'"
        )).rowcount
        n2 = conn.execute(text(
            "DELETE FROM listing_product_images WHERE image_url LIKE '=DISPIMG%'"
        )).rowcount
    total = (n1 or 0) + (n2 or 0)
    if total:
        print(f"[artwork-autoqueue] cleaned DISPIMG junk: master={n1}, images={n2}")
    return total


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """See the collaboration README for environment and data scope."""
    
    from config import config as _cfg
    if not bool(((_cfg.get("listing") or {}).get("artwork_autoqueue") or {}).get("enabled", True)):
        if not quiet:
            print("[artwork-autoqueue] disabled by config (listing.artwork_autoqueue.enabled=false), skip register")
        return
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_ARTWORK_AUTOQUEUE, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[artwork-autoqueue] scheduler not started, skip registration")
            return

        def _managed_job():
            changed = 0
            
            try:
                n = enqueue_missing_artwork_tasks(get_db_engine())
                changed += n
                if n:
                    print(f"[artwork-autoqueue] queued {n} new SKU(s) into listing_artwork_tasks")
            except Exception as e:
                print(f"[artwork-autoqueue] failed: {e}")
            try:
                changed += demote_unconfirmed_uploads(get_db_engine())
            except Exception as e:
                print(f"[artwork-autoqueue] demote failed: {e}")
            try:
                clean_dispimg_junk(get_db_engine())
            except Exception as e:
                print(f"[artwork-autoqueue] dispimg clean failed: {e}")
            if changed:
                try:
                    from listing.services.artwork_dashboard import clear_artwork_caches
                    clear_artwork_caches()
                except Exception as e:
                    print(f"[artwork-autoqueue] cache clear failed: {e}")

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_ARTWORK_AUTOQUEUE),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[artwork-autoqueue] register failed (non-fatal): {e}")
    return
