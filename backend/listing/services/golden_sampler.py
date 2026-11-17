"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

AU = "A39IBJ37TRP1C6"
UK = "A1F83G8C2ARO7P"
DE = "A1PA6795UKMFR9"
ALL_MARKETPLACES = (AU, UK, DE)   
SLEEP_BETWEEN = 0.25            
DEFAULT_SAMPLES_PER_PT = 6      
INCLUDED = "summaries,attributes,offers,fulfillmentAvailability"


def _shops_for_marketplace(engine: Engine, marketplace_id: str) -> List[Dict[str, Any]]:
    """该站点已授权、且能映射到领星 sid 的店铺(seller_id/refresh_token/region/sid)。"""
    with engine.connect() as conn:
        rows = conn.execute(text(
            """
            SELECT a.seller_id, a.refresh_token, a.region, a.name, s.sid
            FROM sp_shop_auth a
            JOIN amz_shop_list s ON s.Amazon_Store_id = a.seller_id
            WHERE a.is_active=1 AND a.marketplace_id=:mp
            """
        ), {"mp": marketplace_id}).mappings().all()
    return [dict(r) for r in rows]


def _shop_skus(engine: Engine, sid: Any, *, limit: int, fba_first: bool = True) -> List[str]:
    """See the collaboration README for environment and data scope."""
    order = "l.fulfillment_channel_type='FBA' DESC, " if fba_first else ""
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"""
            SELECT l.seller_sku FROM listing l
            WHERE l.sid=:sid AND l.status='1'
              AND (l.is_delete IS NULL OR l.is_delete IN ('0',''))
              AND l.seller_sku IS NOT NULL AND l.seller_sku<>''
              AND l.asin IS NOT NULL AND l.asin<>''
              AND (
                CAST(NULLIF(l.afn_fulfillable_quantity,'') AS UNSIGNED) > 0
                OR CAST(NULLIF(l.thirty_volume,'') AS UNSIGNED) > 0
              )
            ORDER BY {order} l.seller_sku
            LIMIT :lim
            """
        ), {"sid": str(sid), "lim": int(limit)}).all()
    return [str(r[0]) for r in rows]


def _fetch_listing_item(shop: Dict[str, Any], sku: str, marketplace_id: str) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from listing.services import sp_api_client as spa
    try:
        res = spa.get_listings_item(
            refresh_token=shop["refresh_token"], seller_id=shop["seller_id"], sku=sku,
            marketplace_id=marketplace_id, region=shop.get("region"), included_data=INCLUDED,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[golden] get_listings_item {sku} failed: {str(exc)[:100]}")
        return None
    summaries = res.get("summaries") or []
    pt = ""
    if summaries and isinstance(summaries[0], dict):
        pt = str(summaries[0].get("productType") or "")
    attrs = res.get("attributes") or {}
    if not pt or not isinstance(attrs, dict) or not attrs:
        return None
    fa = attrs.get("fulfillment_availability")
    fcc = ""
    if isinstance(fa, list) and fa and isinstance(fa[0], dict):
        fcc = str(fa[0].get("fulfillment_channel_code") or "")
    return {"pt": pt, "attributes": attrs, "fulfillment_channel_code": fcc}


def sample_marketplace(
    engine: Engine,
    marketplace_id: str,
    *,
    max_shops: int = 0,
    skus_per_shop: int = 40,
    samples_per_pt: int = DEFAULT_SAMPLES_PER_PT,
    max_calls: int = 2000,
    sleep_between: float = SLEEP_BETWEEN,
    aggregate: bool = True,
) -> Dict[str, Any]:
    """采一个站点:遍历店铺 → 在售 SKU → 拉属性 → 入样本 →(可选)聚合模板。

    每个 (PT×站点) 采满 samples_per_pt 就不再采该 PT(控额度);max_calls 硬上限防跑飞。
    """
    from listing.services import accepted_patterns as ap

    shops = _shops_for_marketplace(engine, marketplace_id)
    if max_shops:
        shops = shops[:max_shops]
    pt_count: Dict[str, int] = {}
    calls = recorded = 0
    seen_pts: set = set()
    for shop in shops:
        if calls >= max_calls:
            break
        for sku in _shop_skus(engine, shop["sid"], limit=skus_per_shop):
            if calls >= max_calls:
                break
            calls += 1
            item = _fetch_listing_item(shop, sku, marketplace_id)
            if sleep_between:
                time.sleep(sleep_between)
            if not item:
                continue
            pt = item["pt"]
            if pt_count.get(pt, 0) >= samples_per_pt:
                continue  
            ap.record_live_sample(engine, marketplace_id=marketplace_id,
                                  product_type=pt, sku=sku, attributes=item["attributes"])
            pt_count[pt] = pt_count.get(pt, 0) + 1
            seen_pts.add(pt)
            recorded += 1
    aggregated = 0
    if aggregate:
        for pt in sorted(seen_pts):
            try:
                ap.refresh_patterns(engine, marketplace_id=marketplace_id, product_type=pt)
                aggregated += 1
            except Exception as exc:  # noqa: BLE001
                print(f"[golden] refresh {pt}/{marketplace_id} failed: {str(exc)[:80]}")
    summary = {
        "marketplace": marketplace_id, "shops": len(shops), "calls": calls,
        "recorded": recorded, "pts": len(seen_pts), "aggregated": aggregated,
        "perPt": pt_count,
    }
    print(f"[golden] {marketplace_id}: shops={len(shops)} calls={calls} recorded={recorded} "
          f"pts={len(seen_pts)} aggregated={aggregated}")
    return summary


def run_golden_sampler_job(engine: Engine) -> Dict[str, Any]:
    """定时任务入口:AU/UK/DE 三站增量采样。每 (PT×站点) 采满 samples_per_pt 即停,
    所以已铺满的 PT 几乎零新增调用,只补新 PT / 样本不足的;max_calls 护栏防跑飞。"""
    out: Dict[str, Any] = {}
    for mp in ALL_MARKETPLACES:
        try:
            out[mp] = sample_marketplace(
                engine, mp,
                skus_per_shop=60, samples_per_pt=DEFAULT_SAMPLES_PER_PT,
                max_calls=500, sleep_between=SLEEP_BETWEEN, aggregate=True,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[golden] {mp} sample failed: {str(exc)[:100]}")
            out[mp] = {"error": str(exc)[:200]}
    return out


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「黄金模板采集」每周增量任务。只读 SP-API GET,走调度器单 leader。"""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_GOLDEN_SAMPLER, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[golden] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_golden_sampler_job(get_db_engine())
                print(f"[golden] completed {summary}")
            except Exception as exc:
                print(f"[golden] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_GOLDEN_SAMPLER),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:
        print(f"[golden] register failed (non-fatal): {exc}")


def run_pilot(engine: Engine, *, marketplace_id: str = AU, n_skus: int = 8) -> Dict[str, Any]:
    """小样试跑:一个店铺采 n_skus 条,证明管线通 + 看真实黄金结构(FBA码/价格键)。"""
    from listing.services import accepted_patterns as ap

    shops = _shops_for_marketplace(engine, marketplace_id)
    if not shops:
        return {"ok": False, "error": "无可映射店铺"}
    shop = shops[0]
    skus = _shop_skus(engine, shop["sid"], limit=n_skus)
    print(f"[golden-pilot] shop={shop['name']} sid={shop['sid']} skus={len(skus)}")
    samples: List[Dict[str, Any]] = []
    for sku in skus:
        item = _fetch_listing_item(shop, sku, marketplace_id)
        time.sleep(SLEEP_BETWEEN)
        if not item:
            continue
        ap.record_live_sample(engine, marketplace_id=marketplace_id,
                              product_type=item["pt"], sku=sku, attributes=item["attributes"])
        samples.append({
            "sku": sku, "pt": item["pt"],
            "fcc": item["fulfillment_channel_code"],
            "attr_keys": sorted(list(item["attributes"].keys()))[:20],
            "has_offer": "purchasable_offer" in item["attributes"],
        })
    
    pts = sorted({s["pt"] for s in samples})
    patterns_preview = {}
    for pt in pts:
        r = ap.refresh_patterns(engine, marketplace_id=marketplace_id, product_type=pt)
        patterns_preview[pt] = {"sampleCount": r["sampleCount"],
                                "leaves": list((r["patterns"] or {}).keys())[:12]}
    return {"ok": True, "shop": shop["name"], "samples": samples,
            "aggregated_pts": patterns_preview}
