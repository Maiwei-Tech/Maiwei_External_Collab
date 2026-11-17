"""Replay-safe local master/images/events insertion after authoritative readback."""
from datetime import datetime
import hashlib
import json

from sqlalchemy import text

from supply_chain.source import get_db_engine
from supply_chain.registration_materials import sync_materials


def sync(job_id, snapshot, product, urls):
    sku = snapshot["sku"]
    now = datetime.now()
    
    with get_db_engine().begin() as conn:
        conn.execute(text("""
            INSERT INTO listing_product_master
              (sku, lingxing_product_id, product_name, category_name, developer, main_image_url,
               supplier_name, supplier_quote_json, purchase_cost, cg_price, package_length,
               package_width, package_height, gross_weight, is_combo, listing_status,
               artwork_status, source_json, created_at)
            VALUES (:sku, :pid, :name, :category, :developer, :image,
                    :supplier, :quotes, :price, :price, :length, :width, :height, :weight,
                    :combo, 'draft', 'unconfirmed', :source, :created)
            ON DUPLICATE KEY UPDATE sku = sku
        """), {
            "sku": sku, "pid": product["id"], "name": product["product_name"],
            "category": product.get("category_name"), "developer": product["product_developer"],
            "image": urls[0] if urls else '', "supplier": snapshot["candidate"]["supplier_name"],
            "quotes": json.dumps(product.get("supplier_quote", []), ensure_ascii=False),
            "price": product.get("cg_price"), "length": product.get("cg_package_length"),
            "width": product.get("cg_package_width"), "height": product.get("cg_package_height"),
            "weight": product.get("cg_product_gross_weight"), "combo": product.get("is_combo", 0),
            "source": json.dumps({"source": "operations_direct" if snapshot.get("entry_mode") == "direct" else "supply_chain", "registration_job_id": job_id}),
            "created": datetime.fromtimestamp(int(product["create_time"])) if product.get("create_time") else now,
        })
        sync_materials(conn, job_id, snapshot, urls)
        for index, url in enumerate(urls):
            conn.execute(text("""
                INSERT INTO listing_product_images
                  (sku, image_type, image_url_hash, image_url, source_url, provider, status,
                   sort_order, is_primary, source_table, source_id, uploaded_by, uploaded_at)
                VALUES (:sku, 'main', :hash, :url, :url, 'lingxing', 'success',
                        :position, :primary, 'supply_chain_registration_jobs', :source, :actor, :at)
                ON DUPLICATE KEY UPDATE image_url_hash = image_url_hash
            """), {"sku": sku, "hash": hashlib.md5(url.encode()).hexdigest(), "url": url,
                   "position": index, "primary": int(index == 0), "source": str(job_id),
                   "actor": snapshot["developer"], "at": now})
        conn.execute(text("""
            INSERT INTO listing_product_events
              (sku, event_type, source_key, actor, event_title, event_detail, occurred_at)
            VALUES (:sku, 'LINGXING_UPLOAD', :key, :actor, :title, :detail, :at)
            ON DUPLICATE KEY UPDATE source_key = source_key
        """), {"sku": sku, "key": f"supply-chain-registration:{job_id}", "actor": snapshot["developer"],
               "title": "ERP运营直接录入领星（已读回核验）" if snapshot.get("entry_mode") == "direct" else "ERP寻源审核后录入领星（已读回核验）",
               "detail": json.dumps({"registration_job_id": job_id, "product_id": product["id"]}), "at": now})
