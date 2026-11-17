"""Approved registration materials for the existing operations material store.

Only missing fields are filled. Copy, artwork and queue state are never written.
The caller owns the business-DB transaction after authoritative ERP readback.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import json

from sqlalchemy import text

from supply_chain.requirements import quantity_value, requirement_note


CANDIDATE_FIELDS = (
    "supplier_name", "platform", "url", "sku_spec", "price", "product_price",
    "purchase_freight", "currency", "moq", "lead_days", "product_length_cm",
    "product_width_cm", "product_height_cm", "net_weight_g", "package_length_cm",
    "package_width_cm", "package_height_cm", "gross_weight_g", "measure_source", "notes", "components",
)
FINANCIAL_FIELDS = {
    "尾程": "last_mile_fee", "佣金": "commission_fee", "数字服务费": "digital_service_fee",
    "VAT": "vat_fee", "产品成本（¥）": "product_cost", "采购物流费": "purchase_logistics_fee",
    "体积重(kg)": "volume_weight", "计费重(kg)": "chargeable_weight", "头程（¥）": "head_shipping_fee",
    "打包费（¥）": "packing_fee", "总成本（¥）": "total_cost", "利润（¥）": "profit",
    "毛利率%": "gross_margin_rate", "投资回报率%": "roi_rate",
}


def _number(value, *, max_value=Decimal("99999999999999.9999")):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and abs(result) <= max_value else None
    except InvalidOperation:
        return None


def _missing(value):
    return value is None or (isinstance(value, str) and not value.strip())


def approved_materials(job_id, snapshot):
    """Keep original requirements (including uncomputed spreadsheet formulas)."""
    materials = {
        "registration_job_id": job_id,
        "entry_mode": snapshot.get("entry_mode", "sourcing"),
        "product_name": snapshot["product_name"],
        "developer": snapshot["developer"],
        "purchaser": snapshot.get("purchaser"),
        "approved_at": snapshot.get("approved_at"),
        "requirements": deepcopy(snapshot.get("requirements") or {}),
        "candidate": {key: deepcopy(snapshot["candidate"].get(key)) for key in CANDIDATE_FIELDS},
    }
    if snapshot.get("entry_mode") == "direct" and snapshot.get("confirmed_at"):
        materials["confirmed_at"] = snapshot["confirmed_at"]
    for key in ("supplier_moq_default", "purchase_freight_default"):
        if snapshot.get(key):
            materials[key] = deepcopy(snapshot[key])
    return materials


def material_values(snapshot, image_urls=None):
    requirements = snapshot.get("requirements") or {}
    candidate = snapshot["candidate"]
    notes = requirement_note(requirements)
    if candidate.get("notes") and candidate["notes"].strip() != notes:
        notes = "\n".join(filter(None, (notes, "供应商备注：" + candidate["notes"].strip())))
    values = {
        "product_name": snapshot["product_name"], "developer": snapshot["developer"],
        "category_name": requirements.get("所属品类"),
        "supplier_name": candidate.get("supplier_name"),
        "purchase_url": candidate.get("url"), "supplier_url1": candidate.get("url"),
        "purchase_notes": notes,
        "unit_price": _number(candidate.get("product_price")),
        "purchase_cost": _number(candidate.get("price")),
        "suggested_price": _number(requirements.get("sale_price")),
        **{f"amazon_ref{n}": requirements.get(f"Amazon参考链接{n}") for n in (1, 2, 3)},
    }
    quantity = quantity_value(requirements.get("预计首批采购量", requirements.get("first_quantity")))
    values["purchase_qty"] = quantity if quantity is not None and quantity <= 2**31 - 1 else None
    if image_urls:
        values["image_link"] = image_urls[0]
        values["main_images"] = json.dumps(list(image_urls), ensure_ascii=False)
    for label, column in FINANCIAL_FIELDS.items():
        limit = Decimal("999999.999999") if column.endswith("_rate") else Decimal("99999999999999.9999")
        values[column] = _number(requirements.get(label), max_value=limit)
    return {key: value for key, value in values.items() if not _missing(value)}


def _object(value):
    result = json.loads(value) if isinstance(value, str) and value.strip() else value
    if result is None:
        return {}
    if not isinstance(result, dict):
        raise ValueError("Operations source metadata is not an object")
    return deepcopy(result)


def sync_materials(conn, job_id, snapshot, image_urls=None):
    """Atomic, replay-safe fill; callers must provide a verified registration."""
    sku = snapshot["sku"]
    lock = " FOR UPDATE" if conn.dialect.name != "sqlite" else ""
    master = conn.execute(text(
        "SELECT id, source_json FROM listing_product_master WHERE sku = :sku" + lock
    ), {"sku": sku}).mappings().one()
    materials = approved_materials(job_id, snapshot)
    source = _object(master["source_json"])
    old_materials = source.get("sourcing_materials")
    upgraded = False
    if (isinstance(old_materials, dict) and "confirmed_at" in materials
            and old_materials.get("confirmed_at") is None):
        previous = {key: value for key, value in old_materials.items() if key != "confirmed_at"}
        upgraded = previous == {key: value for key, value in materials.items() if key != "confirmed_at"}
    if old_materials is not None and old_materials != materials and not upgraded:
        raise ValueError("Operations sourcing materials belong to a different registration snapshot")
    metadata_changed = old_materials is None or upgraded
    if metadata_changed:
        source["sourcing_materials"] = materials
        conn.execute(text("UPDATE listing_product_master SET source_json = :source WHERE id = :id"),
                     {"source": json.dumps(source, ensure_ascii=False, allow_nan=False), "id": master["id"]})

    
    rows = conn.execute(text("SELECT * FROM fs_data WHERE sku = :sku" + lock), {"sku": sku}).mappings().all()
    if len(rows) > 1:
        raise ValueError("Operations materials contain ambiguous SKU records")
    values = {key: str(value) if isinstance(value, Decimal) else value
              for key, value in material_values(snapshot, image_urls).items()}
    changed = {key: value for key, value in values.items() if not rows or _missing(rows[0].get(key))}
    if not rows:
        columns = ["record_id", "sku", *changed]
        conn.execute(text(
            f"INSERT INTO fs_data ({', '.join(columns)}) VALUES ({', '.join(':' + key for key in columns)})"
        ), {"record_id": f"sourcing:{job_id}", "sku": sku, **changed})
    elif changed:
        conn.execute(text(f"UPDATE fs_data SET {', '.join(key + ' = :' + key for key in changed)} WHERE id = :id"),
                     {"id": rows[0]["id"], **changed})

    
    references = {key: rows[0][key] if rows and key not in changed else value
                  for key, value in values.items() if key in ("amazon_ref1", "amazon_ref2", "amazon_ref3")}
    if references:
        saved = conn.execute(text("SELECT amazon_ref1, amazon_ref2, amazon_ref3 FROM fs_data WHERE sku = :sku"),
                             {"sku": sku}).mappings().all()
        failed = [key for key, value in references.items() if len(saved) != 1 or saved[0][key] != value]
        if failed:
            raise ValueError("竞品链接保存后核验失败：" + ", ".join(failed))
    if metadata_changed or changed:
        key = f"sourcing-materials:{job_id}"
        exists = conn.execute(text("SELECT id FROM listing_product_events "
                                   "WHERE event_type = 'SOURCING_MATERIALS_SYNC' AND source_key = :key"),
                              {"key": key}).first()
        if not exists:
            conn.execute(text("INSERT INTO listing_product_events "
                              "(sku,event_type,source_key,actor,event_title,event_detail,occurred_at) "
                              "VALUES (:sku,'SOURCING_MATERIALS_SYNC',:key,:actor,:title,:detail,CURRENT_TIMESTAMP)"),
                         {"sku": sku, "key": key, "actor": snapshot["developer"],
                          "title": "已核验录入资料补齐运营工作台",
                          "detail": json.dumps({"registration_job_id": job_id, "filled_fields": sorted(changed),
                                                "verified_reference_fields": sorted(references),
                                                "internal_material_source": f"sourcing:{job_id}"}, ensure_ascii=False)})
    return {"sku": sku, "metadata_changed": metadata_changed, "created": not rows, "fields": sorted(changed)}
