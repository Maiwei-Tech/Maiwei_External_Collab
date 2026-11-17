
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import config

MAIN_ATTR = "main_product_image_locator"
OTHER_ATTR = "other_product_image_locator_{}"
MAX_OTHER = 8                      
MAX_IMAGES = MAX_OTHER + 1

RECORDS_TABLE = "amazon_listing_records"
IMAGES_TABLE = "listing_product_images"



_CANDIDATE_SQL = f"""
SELECT /*+ MAX_EXECUTION_TIME(8000) */
       r.id AS record_id, r.sku AS seller_sku, r.shop_id, r.shop_name,
       r.marketplace_id, r.seller_id, r.asin, r.product_type, l.local_sku
FROM {RECORDS_TABLE} r
JOIN listing l ON l.seller_sku = r.sku
WHERE r.recheck_state = 'awaiting_image'
  AND r.asin IS NOT NULL AND r.asin <> ''
  AND EXISTS (SELECT 1 FROM {IMAGES_TABLE} i
              WHERE i.sku = l.local_sku
                AND i.image_type = 'artwork'
                AND i.image_url LIKE 'http%')
ORDER BY r.updated_at DESC
LIMIT :lim
"""


def find_candidates(engine: Engine, *, limit: int = 200) -> List[Dict[str, Any]]:
    """缺主图 + 美工已出图的 listing。"""
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(_CANDIDATE_SQL), {"lim": int(limit)}).mappings()]


def artwork_urls(engine: Engine, source_sku: str) -> List[str]:
    """美工图,**按上传顺序**。与 bulk_build.builder 同一口径,别各写各的。"""
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(text(f"""
            SELECT image_url FROM {IMAGES_TABLE}
            WHERE sku = :s AND image_type = 'artwork' AND image_url LIKE 'http%'
            ORDER BY sort_order, id LIMIT :n"""), {"s": source_sku, "n": MAX_IMAGES})]


def build_image_patches(urls: List[str], marketplace_id: str) -> List[Dict[str, Any]]:
    """[第1张→主图, 其余→副图1..8]。没有图就返回空,调用方须跳过。"""
    urls = [u for u in (urls or []) if u]
    if not urls:
        return []
    out = [{"op": "add", "path": f"/attributes/{MAIN_ATTR}",
            "value": [{"media_location": urls[0], "marketplace_id": marketplace_id}]}]
    for i, u in enumerate(urls[1:MAX_IMAGES], 1):
        out.append({"op": "add", "path": f"/attributes/{OTHER_ATTR.format(i)}",
                    "value": [{"media_location": u, "marketplace_id": marketplace_id}]})
    return out


def catalog_variants(spa, auth: Dict[str, Any], asin: str, marketplace_id: str) -> List[str]:
    r = spa.sp_api_request(
        refresh_token=auth["refresh_token"], marketplace_id=marketplace_id,
        region=auth.get("region"), method="GET",
        path=f"/catalog/2022-04-01/items/{asin}",
        query={"marketplaceIds": marketplace_id, "includedData": "images"})
    return sorted({x.get("variant") for im in (r.get("images") or [])
                   for x in (im.get("images") or []) if x.get("variant")})


def has_main_image(spa, auth: Dict[str, Any], asin: str, marketplace_id: str) -> bool:
    """有没有主图 —— **唯一可信判据**,见模块头教训 1。查不到就当没有,
    交给后面的 VALIDATION_PREVIEW 兜底,不会因为一次查询抖动就漏掉该补的品。"""
    try:
        return "MAIN" in catalog_variants(spa, auth, asin, marketplace_id)
    except Exception:  # noqa: BLE001
        return False


def backfill_one(engine: Engine, row: Dict[str, Any], *, spa, sc,
                 dry_run: bool = True, log=print) -> Dict[str, Any]:
    sku = row["seller_sku"]
    src = row.get("local_sku") or sku
    out: Dict[str, Any] = {"sku": sku, "sourceSku": src, "shop": row.get("shop_name"),
                           "asin": row.get("asin"), "status": "skipped"}

    urls = artwork_urls(engine, src)
    out["imageCount"] = len(urls)
    if not urls:
        out["note"] = "没有美工图"
        return out

    auth = sc.get_auth_for_shop(engine, row.get("shop_id")) if row.get("shop_id") else None
    if not auth:
        out["status"] = "failed"; out["note"] = "取不到该店铺的 SP-API 授权"
        return out
    
    if row.get("seller_id") and auth.get("seller_id") != row["seller_id"]:
        out["status"] = "failed"
        out["note"] = f"授权 seller_id 对不上(记录 {row['seller_id']} / 授权 {auth.get('seller_id')})"
        return out

    mk = row["marketplace_id"]
    if has_main_image(spa, auth, row["asin"], mk):
        out["note"] = "主图已存在,不重复推"
        return out

    pt = (row.get("product_type") or "").strip()
    if not pt:
        out["status"] = "failed"; out["note"] = "记录里没有 productType"
        return out

    patches = build_image_patches(urls, mk)
    body = {"productType": pt, "patches": patches}
    path = f"/listings/2021-08-01/items/{auth['seller_id']}/{sku}"

    try:
        pv = spa.sp_api_request(
            refresh_token=auth["refresh_token"], marketplace_id=mk, region=auth.get("region"),
            method="PATCH", path=path,
            query={"marketplaceIds": mk, "mode": "VALIDATION_PREVIEW", "issueLocale": "en_GB"},
            body=body)
    except Exception as e:  # noqa: BLE001
        out["status"] = "failed"; out["note"] = f"预检报错:{str(e)[:180]}"
        return out
    if pv.get("status") != "VALID":
        out["status"] = "blocked"
        out["note"] = "预检不过:" + "; ".join(
            f"[{i.get('code')}]{str(i.get('message'))[:70]}" for i in (pv.get("issues") or [])[:3])
        return out

    if dry_run:
        out["status"] = "would_patch"
        out["note"] = f"预检 VALID,{len(patches)} 条 patch(dry-run 未推)"
        return out

    try:
        res = spa.patch_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"], sku=sku,
            marketplace_id=mk, region=auth.get("region"), body=body)
    except Exception as e:  # noqa: BLE001
        out["status"] = "failed"; out["note"] = f"提交报错:{str(e)[:180]}"
        return out

    out["status"] = "submitted"
    out["submissionId"] = res.get("submissionId")
    out["note"] = f"已提交 {len(patches)} 张(主图 1 + 副图 {len(patches) - 1})"
    log(f"  [{sku}] {out['note']} submissionId={out['submissionId']}")
    return out


def run(engine: Engine, *, dry_run: bool = True, limit: int = 50,
        shops: Optional[List[str]] = None, log=print) -> Dict[str, Any]:
    from listing.services import schema_cache as sc
    from listing.services import sp_api_client as spa

    rows = find_candidates(engine, limit=max(int(limit) * 3, 60))
    if shops:
        want = {str(s).strip() for s in shops if str(s).strip()}
        rows = [r for r in rows if (r.get("shop_name") or "") in want]
    rows = rows[: int(limit)]
    log(f"[artwork-autofill] {'[DRY-RUN] ' if dry_run else ''}候选 {len(rows)} 条")

    results: List[Dict[str, Any]] = []
    stats: Dict[str, int] = {}
    for r in rows:
        try:
            one = backfill_one(engine, r, spa=spa, sc=sc, dry_run=dry_run, log=log)
        except Exception as e:  # noqa: BLE001 单条炸不能带崩整轮
            one = {"sku": r.get("seller_sku"), "status": "failed",
                   "note": f"未捕获异常:{str(e)[:150]}"}
        results.append(one)
        stats[one["status"]] = stats.get(one["status"], 0) + 1
    log(f"[artwork-autofill] 完成 {stats}")
    return {"dryRun": dry_run, "scanned": len(rows), "stats": stats, "results": results}



def _cfg() -> Dict[str, Any]:
    return ((config.get("listing") or {}).get("artwork_autofill") or {})


def run_scheduled(engine: Engine) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    c = _cfg()
    return run(engine,
               dry_run=not bool(c.get("submit", False)),
               limit=int(c.get("limit", 30) or 30),
               shops=c.get("shops") or None)


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_ARTWORK_AUTOFILL, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[artwork-autofill] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                res = run_scheduled(get_db_engine())
                print(f"[artwork-autofill] completed dryRun={res.get('dryRun')} {res.get('stats')}")
            except Exception as exc:
                print(f"[artwork-autofill] failed: {exc}")
                raise

        register_managed_job(scheduler, get_job_definition(JOB_ID_LISTING_ARTWORK_AUTOFILL),
                             _managed_job, startup=startup, quiet=quiet)
    except Exception as exc:  # noqa: BLE001 注册失败不能拖垮整个 scheduler
        print(f"[artwork-autofill] register failed: {exc}")
