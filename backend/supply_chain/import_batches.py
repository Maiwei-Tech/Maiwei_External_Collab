"""Import receipts live with their rows and commit atomically with created tasks."""
from copy import deepcopy

from supply_chain.models import RegistrationJob, Task
from supply_chain.archive import public as public_archive
from supply_chain.requirements import normalize_requirements, validate_requirements
from supply_chain.service import public_source


def stored_rows(batch, db):
    from supply_chain.import_components import reference
    rows = deepcopy(batch.rows)
    
    if batch.status == "confirmed" and not any(r.get("_result") for r in rows):
        tasks = dict(db.query(Task.row_number, Task.id).filter(Task.batch_id == batch.id).all())
        for row in rows:
            tid = tasks.get(row["row_number"])
            row["_result"] = ({"status": "created", "task_id": tid} if tid else
                              {"status": "skipped", "reason": "旧批次未导入，请以现有任务为准"})
    for row in rows:
        if not row.get("_result") and not reference(row):
            try:
                row["requirements"] = validate_requirements(row["product_name"], row["requirements"],
                    entry_mode="direct" if row.get("workflow_version") == 3 else "sourcing")
            except ValueError as exc:
                if str(exc) not in row["errors"]:
                    row["errors"].append(str(exc))
    return rows


def receipt(batch, rows, db=None):
    from supply_chain.import_notifications import for_rows
    from supply_chain.import_components import reference, reference_skus
    results = [{"row_number": r["row_number"], "sku": r["sku"],
                "sheet_name": r.get("sheet_name"), "excel_row_number": r.get("excel_row_number", r["row_number"]),
                **{k: v for k, v in r.get("_result", {"status": "pending"}).items()
                   if k != "notification_event_id"}} for r in rows]
    ids = [r["task_id"] for r in results if r["status"] == "created"]
    return {"entry_mode": "direct" if rows and all(r.get("workflow_version") == 3 for r in rows) else "sourcing",
            **({'direct_mode':'jingpu'} if rows and all(r.get('jingpu_api_direct') == 1 for r in rows) else {}),
            "status": batch.status, "created": len(ids), "task_ids": ids, "archive": public_archive(batch),
            "uploaded_at": batch.created_at, "confirmed_at": batch.confirmed_at,
            "notifications": for_rows(db, rows),
            "skipped": sum(r["status"] == "skipped" for r in results),
            **({"referenced": len(reference_skus(rows))} if rows and all(r.get("workflow_version") == 3 for r in rows) else {}),
            "pending": sum(not r.get("_result") and not r.get("errors") and not r.get("duplicate") and not reference(r) for r in rows),
            "results": results}


def public_batch(batch, rows, db=None):
    from supply_chain.registration import public_progress
    from supply_chain.import_components import reference, reference_skus
    public = [{**{k: v for k, v in r.items() if not k.startswith("_")},
               "result": r.get("_result"),
               "edit_version": r.get("_edit_version", 1),
               "can_edit": batch.status in {"preview", "partial"} and not r.get("_result") and r.get("workflow_version") == 3 and not reference(r),
               "reference": reference(r),
               "parent_skus": r.get("source_data", {}).get("_direct_import", {}).get("parent_skus", []),
               "component_references": list(r.get("_component_references", {}).values()),
               "requirements": normalize_requirements(r["requirements"],
                   entry_mode="direct" if r.get("workflow_version") == 3 else "sourcing"),
               "source_data": public_source(r["source_data"])} for r in rows]
    task_ids = [r["_result"]["task_id"] for r in rows if r.get("_result", {}).get("task_id")]
    jobs = {}
    if db is not None and task_ids:
        for job in db.query(RegistrationJob).join(Task, Task.id == RegistrationJob.task_id).filter(
                Task.id.in_(task_ids), Task.batch_id == batch.id, Task.requester_id == batch.requester_id).order_by(RegistrationJob.id.desc()):
            jobs.setdefault(job.task_id, {"status": job.status, "message": job.message,
                                          "reference_review": (job.progress or {}).get("reference_review"),
                                          "next_attempt_at": job.next_attempt_at,
                                          "product_id": (job.progress or {}).get("product_id"),
                                          "verified": bool((job.progress or {}).get("product_id") and
                                              (job.progress or {}).get("checks", {}).get("product", {}).get("status") == "passed"),
                                          "verified_at": job.updated_at,
                                          "steps": public_progress(job)})
    for row in public:
        row["registration"] = jobs.get((row.get("result") or {}).get("task_id"))
        if row["registration"] and row["registration"]["status"] == "completed" and row["registration"]["verified"]:
            row["source_data"]["lingxing_status"] = "uploaded"
            row["source_data"]["lingxing_status_source"] = "registration_readback"
    from supply_chain.registration_risk import ALLOWED_CATEGORIES
    return {"id": batch.id, "filename": batch.filename, "status": batch.status, "rows": public,
            "category_options": sorted(ALLOWED_CATEGORIES),
            "receipt": receipt(batch, rows, db),
            "counts": {"total": len(rows),
                       "valid": sum(not r.get("errors") and not r.get("duplicate") and not r.get("_result") and not reference(r) for r in rows),
                       **({"referenced": len(reference_skus(rows))} if rows and all(r.get("workflow_version") == 3 for r in rows) else {}),
                       "invalid": sum(bool(r.get("errors")) for r in rows),
                       "duplicate": sum(bool(r.get("duplicate")) for r in rows)}}
