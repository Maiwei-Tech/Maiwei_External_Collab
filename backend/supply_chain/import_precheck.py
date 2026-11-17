"""Read-only direct-import readiness and exact submitted-value preview."""
from copy import deepcopy
import hashlib
import json

from fastapi import HTTPException

from supply_chain import direct_import, import_components, import_edit
from supply_chain.models import Asset
from supply_chain.registration_gateway import groups
from supply_chain.workbook_fields import REFERENCE_COLUMNS
from supply_chain.sku import sku_key


def fingerprint(batch):
    
    return hashlib.sha256(json.dumps({"batch": batch.id, "status": batch.status, "rows": batch.rows},
        sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def report(batch, rows, user, statuses, valid_assets, checked_fingerprint, *, reference_errors=None):
    result = []
    for row in rows:
        errors = list(row.get("errors", []))
        state = row.get("_result", {}).get("status")
        reference = import_components.reference(row)
        if not state and reference:
            errors = import_components.identity_errors(row)
        elif not state:
            if any(aid not in valid_assets for aid in row.get("image_asset_ids", [])):
                errors.append("商品图片缺失或归属不匹配，请核对原工作簿，未通过图片预检")
            errors += import_edit.validation_errors(row, user)
            if row.get("duplicate"):
                errors.append("SKU已有内网任务，请查看原任务，不能重复录入")
            if statuses.get(row["sku"], "unknown") == "uploaded":
                errors.append("SKU已在领星镜像中存在，不重复创建")
            elif statuses.get(row["sku"], "unknown") == "unknown":
                errors.append("领星镜像暂不可核验，请稍后重新预检；未知不代表未录入")
            if reference_errors and row["row_number"] in reference_errors:
                errors.append(reference_errors[row["row_number"]])
        errors = list(dict.fromkeys(errors))
        fields = ["SKU", "产品名称", "供应商名称", "供应商链接1", "供应商起订量", "产品成本（¥）", "采购物流费",
                  "长(cm)", "宽(cm)", "高(cm)", "实重(kg)", "所属品类", "country", "sale_price", "组合明细"]
        issues = [{"message": message, "fields": [f for f in fields if f in message]} for message in errors]
        for issue in issues:
            if "SKU" in issue["fields"] and row["sku"]:
                issue["fields"] = [f for f in issue["fields"] if f != "SKU"]
        snapshot = None
        if not errors and not state and not reference:
            snapshot = direct_import.snapshot(row["sku"], row["product_name"], row["requirements"],
                row.get("image_asset_ids", []), user, context=row["source_data"].get("_direct_import"))
        c = snapshot["candidate"] if snapshot else {}
        planned = {"sku": row["sku"], "product_name": row["product_name"], "developer": user.full_name or user.username,
                   "category": row["requirements"].get("所属品类"),
                   "supplier_name": c.get("supplier_name"), "supplier_url": c.get("url"), "moq": c.get("moq"),
                   "product_price_cny": c.get("product_price"), "purchase_freight_cny": c.get("purchase_freight"),
                   "purchase_cost_cny": c.get("price"), "length_cm": c.get("product_length_cm"),
                   "width_cm": c.get("product_width_cm"), "height_cm": c.get("product_height_cm"),
                   "net_weight_g": c.get("net_weight_g"), "image_asset_ids": row.get("image_asset_ids", []),
                   "purchase_remark": row["requirements"].get("采购注意事项", ""),
                   "components": [{**child, "source": "existing" if child["sku"] in row.get("_component_references", {}) else "new"}
                                  for child in groups(snapshot)] if snapshot else [],
                   "role": row.get("source_data", {}).get("_direct_import", {}).get("role", "single")}
        result.append({"row_number": row["row_number"], "sku": row["sku"], "issues": issues,
                       "status": "processed" if state else "blocked" if errors else "referenced" if reference else "ready", "preview": planned})
    return {"batch_id": batch.id, "fingerprint": checked_fingerprint, "rows": result,
            "ready": sum(r["status"] == "ready" for r in result),
            "blocked": sum(r["status"] == "blocked" for r in result),
            "referenced": sum(r["status"] == "referenced" for r in result),
            "note": "本次为已保存资料及领星镜像预检，未上传图片、创建供应商或商品。确认后由服务器执行实时防重、风险检查及读回；预检通过不代表领星录入成功。"}


def merge_identical(batch, row_number, version, user, db):
    """Operator explicitly chooses one equivalent source row; keep all original evidence."""
    rows = deepcopy(batch.rows)
    target = next((r for r in rows if r["row_number"] == row_number), None)
    if not target or batch.status not in {"preview", "partial"} or target.get("_result"):
        raise HTTPException(409, "该行已处理或不可合并，请刷新批次")
    if target.get("workflow_version") != 3 or target.get("_edit_version", 1) != version:
        raise HTTPException(409, "资料已变更，请刷新后核对")
    matches = [r for r in rows if sku_key(r["sku"]) == sku_key(target["sku"]) and not r.get("_result")]
    if len(matches) < 2:
        raise HTTPException(409, "没有需要合并的重复行")

    def evidence(row):
        images = []
        for aid in row.get("image_asset_ids", []):
            asset = db.get(Asset, aid)
            if not asset or asset.batch_id != batch.id or asset.uploaded_by != user.id or asset.kind != "product":
                raise HTTPException(409, "商品图片归属无法核验，未合并")
            images.append(hashlib.sha256(asset.content).hexdigest())
        return {"name": row["product_name"], "images": images,
                "requirements": {k: v for k, v in row["requirements"].items() if k not in REFERENCE_COLUMNS}}

    expected = evidence(target)
    if any(evidence(row) != expected for row in matches):
        raise HTTPException(409, "同SKU的资料或图片存在差异，不能自动合并；请逐行核对并修正")
    for row in matches:
        row["errors"] = [e for e in row.get("errors", []) if e != "Duplicate SKU in workbook"]
        if row is not target:
            row["_result"] = {"status": "skipped", "reason": f"相同重复行已合并至第{target.get('excel_row_number', row_number)}行，未重复创建商品"}
    batch.rows = rows
    from supply_chain.schemas import ImportRowEdit
    import_edit.update(batch, row_number, ImportRowEdit(version=version, product_name=target["product_name"], requirements={}), user, db)
    return batch.rows
