"""product_ops AI 套图自动扫描/生成 job。"""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime
from typing import Any, Dict, List

import database as _db
from config import config
from product_ops import queries
from product_ops.ai_service import (
    MAX_AUTO_RETRY,
    STATE_QUEUED,
    STATE_SEEN,
    STATE_SKIPPED,
    STATE_WAITING_INPUT,
    build_auto_generation_input,
    build_combo_reference_images,
    generate_image_set_from_drawdev,
    mark_generation_failed,
    mark_waiting_input,
    reap_stale_generating,
    record_seen_products,
    resolve_combo_group_reference_images,
)
from product_ops.artwork_request_intake import intake_artwork_request_states
from product_ops.generation_queue import SOURCE_AUTO, run_with_generation_queue
from product_ops.models import ProductOpsAiSkuState
from product_ops.mwkj import get_mwkj_engine


MAX_AUTO_GENERATE_PER_RUN = 2
_running = False
_request_running = False


def _requeue_eligible_waiting(
    db,
    product_map: Dict[str, Dict[str, Any]],
    combo_children: set,
    *,
    eligible_skus: set | None = None,
) -> None:
    """尺寸放开后,把"仅缺尺寸"卡在 waiting_input 的存量 SKU 翻回 queued(降级出图)。

    record_seen_products 只评新 SKU,不会回头重判存量;放开尺寸必填后,之前因缺尺寸进
    waiting_input 的存量需要这里重评。仍缺产品名/主图的留在 waiting_input。命中集合是
    post-baseline 新品的子集(不大),每轮一次批量 enrich;翻回 queued 后按 1/轮正常出图。
    """
    waiting = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.status == STATE_WAITING_INPUT)
    )
    if eligible_skus is not None:
        if not eligible_skus:
            return
        waiting = waiting.filter(ProductOpsAiSkuState.sku.in_(list(eligible_skus)))
    waiting = waiting.all()
    if not waiting:
        return
    try:
        w_inputs = queries.query_mwkj_ai_inputs(get_mwkj_engine(), [s.sku for s in waiting])
    except Exception as exc:
        print(f"[product_ops_ai] waiting re-eval enrich failed: {exc}")
        w_inputs = {}
    now = datetime.now()
    requeued = 0
    skipped = 0
    for s in waiting:
        
        if s.sku in combo_children:
            s.status = STATE_SKIPPED
            s.last_error = "组合子件,不独立出图(整组由组合父出图)"
            s.last_error_at = now
            skipped += 1
            continue
        row = _merge_nonempty(product_map.get(s.sku, {}), w_inputs.get(s.sku, {}))
        if not build_auto_generation_input(row).missing:
            s.status = STATE_QUEUED
            s.auto_queued_at = now
            s.last_error = ""
            requeued += 1
    if requeued or skipped:
        db.commit()
        print(
            f"[product_ops_ai] waiting_input re-eval: requeued={requeued} "
            f"combo_child_skipped={skipped} /{len(waiting)}"
        )


def _legacy_product_ops_options() -> Dict[str, Any]:
    section = config.get("product_ops", {}) if isinstance(config, dict) else {}
    section = section if isinstance(section, dict) else {}
    return {
        "auto_ai_generate_enabled": bool(section.get("auto_ai_generate_enabled", False)),
        "request_trigger_since": str(section.get("request_trigger_since", "") or "").strip(),
    }


def _product_ops_scan_options(db=None, job_id: str | None = None) -> Dict[str, Any]:
    try:
        from scheduler_admin.service import resolve_product_ops_scan_options

        if job_id is None:
            return resolve_product_ops_scan_options(db)
        return resolve_product_ops_scan_options(db, job_id)
    except Exception:
        return _legacy_product_ops_options()


def _request_trigger_since(db=None, job_id: str | None = None) -> str:
    """Cutoff for artwork-request-triggered AI. Empty keeps the trigger disabled."""
    return str(_product_ops_scan_options(db, job_id).get("request_trigger_since", "") or "").strip()


def _auto_ai_generate_enabled(db=None, job_id: str | None = None) -> bool:
    """Whether scheduler may call draw-dev automatically for queued SKU."""
    return bool(_product_ops_scan_options(db, job_id).get("auto_ai_generate_enabled", False))


def _queue_artwork_requested(
    db,
    product_map: Dict[str, Dict[str, Any]],
    combo_children: set,
    *,
    job_id: str | None = None,
    requested_skus: List[str] | None = None,
) -> int:
    """Queue SKUs with newly submitted artwork requests after the configured cutoff."""
    if requested_skus is None:
        since = _request_trigger_since(db, job_id)
        if not since:
            return 0
        try:
            requested = queries.query_artwork_request_skus(get_mwkj_engine(), since)
        except Exception as exc:
            print(f"[product_ops_ai] artwork-request scan failed(ignored): {exc}")
            return 0
    else:
        requested = list(requested_skus)
    if not requested:
        return 0

    result = intake_artwork_request_states(
        db,
        requested,
        eligible_skus=set(product_map),
        excluded_skus=set(combo_children),
    )
    if result.queued:
        print(f"[product_ops_ai] artwork-request queued {result.queued} sku(s)")
    return result.queued


def _merge_nonempty(*rows: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for row in rows:
        for key, value in (row or {}).items():
            if value not in (None, ""):
                merged[key] = value
    return merged


def _image_payload_from_url(url: str, sku: str) -> Dict[str, str]:
    from listing.services.image_proxy import load_public_image_for_download

    content_type, buf = load_public_image_for_download(url)
    ext = "jpg"
    base_type = (content_type or "").split(";", 1)[0].lower()
    if base_type.endswith("png"):
        ext = "png"
    elif base_type.endswith("webp"):
        ext = "webp"
    return {
        "base64": base64.b64encode(buf).decode("ascii"),
        "filename": f"{sku}_main.{ext}",
        "slot": "primary",
        "hint": "",
    }


def _requested_artwork_skus(db, job_id: str | None = None) -> List[str]:
    since = _request_trigger_since(db, job_id)
    if not since:
        return []
    try:
        return queries.query_artwork_request_skus(get_mwkj_engine(), since)
    except Exception as exc:
        print(f"[product_ops_ai] artwork-request scan failed(ignored): {exc}")
        return []


def _select_auto_generation_candidates(
    db,
    *,
    requested_skus: set | None = None,
    limit: int = MAX_AUTO_GENERATE_PER_RUN,
) -> List[ProductOpsAiSkuState]:
    if requested_skus is not None and not requested_skus:
        return []
    query = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.status == STATE_QUEUED)
        
        
        .filter(ProductOpsAiSkuState.generation_attempts < MAX_AUTO_RETRY)
    )
    if requested_skus is not None:
        query = query.filter(ProductOpsAiSkuState.sku.in_(list(requested_skus)))
    return (
        query.order_by(ProductOpsAiSkuState.auto_queued_at.asc(), ProductOpsAiSkuState.id.asc())
        .limit(limit)
        .all()
    )


def _all_listing_products() -> List[Dict[str, Any]]:
    eng = get_mwkj_engine()
    with eng.connect() as conn:
        return queries.query_ai_scan_products(conn)


async def _generate_for_queued_states(
    db,
    product_map: Dict[str, Dict[str, Any]],
    queued: List[ProductOpsAiSkuState],
) -> int:
    if not queued:
        return 0

    skus = [s.sku for s in queued]
    try:
        mwkj_inputs = queries.query_mwkj_ai_inputs(get_mwkj_engine(), skus)
    except Exception as exc:
        print(f"[product_ops_ai] queued enrich failed: {exc}")
        mwkj_inputs = {}

    generated = 0
    for state in queued:
        sku = state.sku
        source_row = _merge_nonempty(product_map.get(sku, {}), mwkj_inputs.get(sku, {}))
        built = build_auto_generation_input(source_row)
        if built.missing:
            mark_waiting_input(db, sku, built.missing)
            continue
        try:
            image = _image_payload_from_url(built.main_image_url, sku)
            images = [image]
            
            
            
            from listing.db import get_db_engine

            _row = product_map.get(sku) or {}
            _gid = None
            with get_mwkj_engine().connect() as _cc:
                _gid, _group_ref_images = resolve_combo_group_reference_images(
                    get_db_engine(), _cc, sku, lambda u: _image_payload_from_url(u, sku)
                )
            if _gid:
                images.extend(_group_ref_images)
            elif int(_row.get("is_combo") or 0) == 1:
                
                from listing.queries import parse_combo_sku_list

                _children = [
                    {"sku": cs, "picUrl": (product_map.get(cs) or {}).get("pic_url") or ""}
                    for cs in parse_combo_sku_list(_row.get("sku_list"))
                ]
                images.extend(
                    build_combo_reference_images(
                        _children, lambda u: _image_payload_from_url(u, sku)
                    )
                )

            async def _execute_auto_generate(execution):
                return await generate_image_set_from_drawdev(
                    db,
                    sku=sku,
                    source=SOURCE_AUTO,
                    payload={
                        "product_name": built.product_name,
                        "dimensions": built.dimensions,
                        "competitor_url": built.competitor_url,
                        "images": images,
                    },
                    uploader_id=0,
                    uploader_name="system",
                    group_id=_gid,
                    execution=execution,
                )

            await run_with_generation_queue(
                _db.SessionLocal,
                sku=sku,
                source=SOURCE_AUTO,
                requested_by_id=None,
                requested_by_name="system",
                execute=_execute_auto_generate,
                group_id=_gid,
            )
            generated += 1
            print(f"[product_ops_ai] generated sku={sku}")
        except Exception as exc:
            mark_generation_failed(db, sku, str(exc)[:500] or "自动生成失败")
            print(f"[product_ops_ai] generate failed sku={sku}: {exc}")
    return generated


def run_product_ops_ai_scan_job() -> None:
    """Scheduler entrypoint; keep sync so APScheduler runs it off the event loop."""
    asyncio.run(_run_product_ops_ai_scan_job_async())


def run_product_ops_artwork_request_scan_job() -> Dict[str, int]:
    """Request-driven scheduler entrypoint for newly confirmed artwork requests."""
    return asyncio.run(_run_product_ops_artwork_request_scan_job_async())


async def _run_product_ops_ai_scan_job_async() -> None:
    """扫描新增 SKU 并单线程处理少量 queued 自动生成任务。"""
    global _running
    if _running:
        print("[product_ops_ai] previous run still active, skip")
        return
    if _db.SessionLocal is None:
        print("[product_ops_ai] database not initialized, skip")
        return

    _running = True
    db = _db.SessionLocal()
    try:
        products = _all_listing_products()
        product_map = {p["sku"]: p for p in products if p.get("sku")}
        
        combo_children = queries.collect_combo_children(products)
        existing_skus = {
            sku
            for (sku,) in db.query(ProductOpsAiSkuState.sku).all()
        }
        if not existing_skus:
            result = record_seen_products(db, products, combo_children=combo_children)
            print(f"[product_ops_ai] baseline created: {result.get('baselined', 0)}")
            return

        new_rows = [p for p in products if p.get("sku") not in existing_skus]
        if new_rows:
            skus = [p["sku"] for p in new_rows if p.get("sku")]
            try:
                mwkj_inputs = queries.query_mwkj_ai_inputs(get_mwkj_engine(), skus)
            except Exception as exc:
                print(f"[product_ops_ai] mwkj input enrich failed: {exc}")
                mwkj_inputs = {}
            enriched = [_merge_nonempty(row, mwkj_inputs.get(row["sku"], {})) for row in new_rows]
            result = record_seen_products(
                db,
                enriched,
                combo_children=combo_children,
                queue_new=False,
            )
            print(
                "[product_ops_ai] scan "
                f"new={len(new_rows)} queued={result.get('queued', 0)} "
                f"waiting={result.get('waiting_input', 0)}"
            )

        
        
        _requeue_eligible_waiting(db, product_map, combo_children)

        
        
        reaped = reap_stale_generating(db)
        if reaped:
            print(f"[product_ops_ai] reaped {reaped} stale generating -> failed")

        
        
        
        if not _auto_ai_generate_enabled(db):
            return

        queued = (
            db.query(ProductOpsAiSkuState)
            .filter(ProductOpsAiSkuState.status == STATE_QUEUED)
            
            
            .filter(ProductOpsAiSkuState.generation_attempts < MAX_AUTO_RETRY)
            .order_by(ProductOpsAiSkuState.auto_queued_at.asc(), ProductOpsAiSkuState.id.asc())
            .limit(MAX_AUTO_GENERATE_PER_RUN)
            .all()
        )
        if not queued:
            return

        skus = [s.sku for s in queued]
        try:
            mwkj_inputs = queries.query_mwkj_ai_inputs(get_mwkj_engine(), skus)
        except Exception as exc:
            print(f"[product_ops_ai] queued enrich failed: {exc}")
            mwkj_inputs = {}

        for state in queued:
            sku = state.sku
            source_row = _merge_nonempty(product_map.get(sku, {}), mwkj_inputs.get(sku, {}))
            built = build_auto_generation_input(source_row)
            if built.missing:
                mark_waiting_input(db, sku, built.missing)
                continue
            try:
                image = _image_payload_from_url(built.main_image_url, sku)
                images = [image]
                
                
                
                from listing.db import get_db_engine

                _row = product_map.get(sku) or {}
                _gid = None
                with get_mwkj_engine().connect() as _cc:
                    _gid, _group_ref_images = resolve_combo_group_reference_images(
                        get_db_engine(), _cc, sku, lambda u: _image_payload_from_url(u, sku)
                    )
                if _gid:
                    images.extend(_group_ref_images)
                elif int(_row.get("is_combo") or 0) == 1:
                    
                    from listing.queries import parse_combo_sku_list
                    _children = [
                        {"sku": cs, "picUrl": (product_map.get(cs) or {}).get("pic_url") or ""}
                        for cs in parse_combo_sku_list(_row.get("sku_list"))
                    ]
                    images.extend(
                        build_combo_reference_images(
                            _children, lambda u: _image_payload_from_url(u, sku)
                        )
                    )
                async def _execute_auto_generate(execution):
                    return await generate_image_set_from_drawdev(
                        db,
                        sku=sku,
                        source=SOURCE_AUTO,
                        payload={
                            "product_name": built.product_name,
                            "dimensions": built.dimensions,
                            "competitor_url": built.competitor_url,
                            "images": images,
                        },
                        uploader_id=0,
                        uploader_name="system",
                        group_id=_gid,
                        execution=execution,
                    )

                await run_with_generation_queue(
                    _db.SessionLocal,
                    sku=sku,
                    source=SOURCE_AUTO,
                    requested_by_id=None,
                    requested_by_name="system",
                    execute=_execute_auto_generate,
                    group_id=_gid,
                )
                print(f"[product_ops_ai] generated sku={sku}")
            except Exception as exc:
                mark_generation_failed(db, sku, str(exc)[:500] or "自动生成失败")
                print(f"[product_ops_ai] generate failed sku={sku}: {exc}")
    except Exception as exc:
        print(f"[product_ops_ai] job failed: {exc}")
    finally:
        db.close()
        _running = False


async def _run_product_ops_artwork_request_scan_job_async() -> Dict[str, int]:
    """Scan only newly confirmed artwork requests and optionally generate them."""
    from scheduler_admin.registry import JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN

    global _request_running
    if _request_running:
        print("[product_ops_request_ai] previous run still active, skip")
        return {"requested": 0, "queued": 0, "generated": 0, "skipped": 1}
    if _db.SessionLocal is None:
        print("[product_ops_request_ai] database not initialized, skip")
        return {"requested": 0, "queued": 0, "generated": 0, "skipped": 1}

    _request_running = True
    db = _db.SessionLocal()
    try:
        products = _all_listing_products()
        product_map = {p["sku"]: p for p in products if p.get("sku")}
        combo_children = queries.collect_combo_children(products)
        requested = _requested_artwork_skus(
            db,
            JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN,
        )
        requested_skus = {sku for sku in requested if sku}
        if not requested_skus:
            return {"requested": 0, "queued": 0, "generated": 0}

        queued = _queue_artwork_requested(
            db,
            product_map,
            combo_children,
            job_id=JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN,
            requested_skus=requested,
        )

        generated = 0
        if _auto_ai_generate_enabled(db, JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN):
            candidates = _select_auto_generation_candidates(
                db,
                requested_skus=requested_skus,
            )
            generated = await _generate_for_queued_states(db, product_map, candidates)

        return {"requested": len(requested_skus), "queued": queued, "generated": generated}
    except Exception as exc:
        print(f"[product_ops_request_ai] job failed: {exc}")
        raise
    finally:
        db.close()
        _request_running = False
