"""Convert, review files, assign operation plans and download. No approval/ERP writes."""
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, Request, Response, BackgroundTasks
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from auth.dependencies import get_current_user
from auth.dependencies import oauth2_scheme
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from portal.menu_access import require_menu_eager
from procurement_clearance import service, source, storage, records, workflow

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/procurement-clearance", tags=["采购清仓管理"])
access = require_menu_eager("procurement_clearance")
LIMIT = 30 * 1024 * 1024
PRICE_LIMIT = 100 * 1024 * 1024


def inventory_read_access(user=Depends(get_current_user)):
    from procurement_clearance import daily_plans, ledger
    if daily_plans.procurement_access(user):
        return user
    with records.SessionLocal() as db:
        if ledger.warehouse_access(user, db):
            return user
    raise HTTPException(403, "无采购或仓库库存查询权限，请使用运营工作台查看本人范围")


@router.get('/upload-templates/{kind}')
def upload_template(kind: str, user=Depends(get_current_user)):
    from urllib.parse import quote
    from procurement_clearance import upload_templates
    content=upload_templates.generate(kind)
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(upload_templates.NAMES[kind]),'Cache-Control':'no-store'})


def ledger_actor(token: str = Depends(oauth2_scheme)):
    
    with records.SessionLocal() as db:
        user = get_current_user(token=token, db=db)
        list(user.departments)
        db.expunge(user)
        return user


class RetentionPlanInput(BaseModel):
    version: int = Field(ge=0)
    text: str = Field(max_length=2000)
    deadline: str = Field(default="", max_length=10)


class ProductContextInput(BaseModel):
    identity: str = Field(default='', max_length=64)
    taskId: str = Field(default='', max_length=64)
    runId: str = Field(default='', max_length=64)
    fileKey: str = Field(default='', max_length=30)
    rowId: str = Field(default='', max_length=150)


class OwnerTransferInput(BaseModel):
    context: ProductContextInput
    version: int = Field(ge=0)
    contextVersion: int = Field(ge=0)
    targetId: int = Field(gt=0, strict=True)


@router.post('/product-context')
def product_context_info(body: ProductContextInput, user=Depends(get_current_user)):
    from procurement_clearance.product_context import describe
    from procurement_clearance.images import enrich
    return enrich(describe(user, body.model_dump()))


@router.post('/product-context/assignees')
def product_transfer_candidates(body: ProductContextInput, q: str = Query('', max_length=80), user=Depends(get_current_user)):
    from procurement_clearance.product_context import candidates
    return candidates(user, body.model_dump(), q)


@router.post('/product-context/transfer')
def product_owner_transfer(body: OwnerTransferInput, user=Depends(get_current_user)):
    from procurement_clearance.product_context import transfer
    return transfer(user, body.context.model_dump(), body.version, body.contextVersion, body.targetId)


@router.post('/product-context/plans')
def product_purchase_plans(body: ProductContextInput, page: int = Query(1, ge=1), user=Depends(get_current_user)):
    from procurement_clearance.product_context import purchase_plans
    from procurement_clearance.images import product_images
    result = purchase_plans(user, body.model_dump(), page)
    result['imageUrl'] = product_images([result['sku']]).get(result['sku'])
    return result


@router.get('/daily-resources')
def daily_resources_status(user=Depends(access)):
    from procurement_clearance.daily_resources import status
    return status()


@router.post('/daily-resources/prices/{scope}')
async def daily_price_upload(scope: str, file: UploadFile, version: str = Form(''), user=Depends(access)):
    from procurement_clearance.daily_resources import upload
    content = await file.read(PRICE_LIMIT + 1)
    if len(content) > PRICE_LIMIT: raise HTTPException(413, '均价文件不能超过100MB')
    try: return await run_in_threadpool(upload, user.id, scope, file.filename or '均价.xlsx', content, version)
    except service.ConversionError as exc: raise HTTPException(422, str(exc)) from None


@router.get('/daily-resources/prices/{scope}')
def daily_price_download(scope: str, user=Depends(access)):
    from procurement_clearance.daily_resources import download
    from urllib.parse import quote
    content, name = download(scope)
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Cache-Control': 'no-store', 'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name)})


@router.get('/daily-resources/reminders')
def daily_reminder_preview(user=Depends(access)):
    from procurement_clearance.daily_reminders import preview
    return preview()


class DailyReminderTarget(BaseModel):
    id: int = Field(gt=0)
    fingerprint: str = Field(pattern='^[a-f0-9]{64}$')


class DailyReminderInput(BaseModel):
    requestId: UUID
    items: list[DailyReminderTarget] = Field(min_length=1, max_length=100)


@router.post('/daily-resources/reminders')
def queue_daily_reminders(body: DailyReminderInput, background: BackgroundTasks, user=Depends(access)):
    from procurement_clearance.daily_reminders import queue, deliver
    result = queue(user.id, str(body.requestId), [i.model_dump() for i in body.items])
    background.add_task(deliver, result['requestId'])
    return result


@router.get('/daily-resources/reminders/{request_id}')
def daily_reminder_status(request_id: UUID, user=Depends(access)):
    from procurement_clearance.daily_reminders import status
    return status(str(request_id))


@router.get("/daily-inventory")
def daily_inventory(owner_id: int | None = None, kind: str = "", q: str = Query("", max_length=500),
                    page: int = Query(1, ge=1), plan_state: str = '', user=Depends(get_current_user)):
    from procurement_clearance import daily_plans
    from procurement_clearance.images import enrich
    return enrich(daily_plans.listing(user, owner_id, kind, q.strip(), page, plan_state))


@router.get('/cost-overview')
def cost_overview(role: str = 'owner', owner_id: int | None = None, warehouse: str = '', month: str = '',
                  q: str = Query('', max_length=500), user=Depends(get_current_user)):
    from procurement_clearance import cost_overview as costs
    return costs.overview(user, role, owner_id, warehouse, month, q.strip())


@router.get('/daily-inventory/export-all')
def daily_inventory_export_all(scope: str = Query('all', pattern='^(all|aged120)$'),
                               target: str = Query('all', pattern='^(all|multi|australia|amazon|distribution)$'), user=Depends(access)):
    from procurement_clearance.daily_plans import export_all
    from urllib.parse import quote
    name = '每日超120天库存分析.zip' if scope == 'aged120' else '每日完整库存分析.zip'
    if target != 'all':
        label = '清仓文件' if scope == 'aged120' else '总库存文件'
        name = service.LABELS[target] + label + '.xlsx'
    media = 'application/zip' if target == 'all' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return Response(export_all(scope, target), media_type=media, headers={
        'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name),
        'Cache-Control': 'no-store'})


@router.put("/daily-inventory/{identity}/plan")
def daily_inventory_plan(identity: str, body: RetentionPlanInput, user=Depends(get_current_user)):
    from procurement_clearance import daily_plans
    from procurement_clearance.plan_options import parse
    parse(body.text, body.deadline, strict=True)
    return daily_plans.save(user, identity, body.version, body.text, body.deadline)


@router.post("/plan-tasks/{task_id}/pull-ledger")
def pull_retention_task(task_id: str, user=Depends(get_current_user)):
    from procurement_clearance.retention import pull_task
    return pull_task(user.id, task_id)


@router.post("/conversions/{run_id}/pull-ledger")
def pull_retention_batch(run_id: str, user=Depends(access)):
    from procurement_clearance.retention import pull_batch
    return pull_batch(user.id, run_id)


@router.get("/retention/items")
def retention_items(warehouse: str = "", q: str = Query("", max_length=12000), unfilled: bool = False,
                    page: int = Query(1, ge=1), exceptions_only: bool = False, filled: bool = False, exceptions_all: bool = False,
                    work_state: str = Query('', pattern='^(new|changed|)$'), user=Depends(inventory_read_access)):
    from procurement_clearance import retention
    from procurement_clearance.images import enrich
    return enrich(retention.listing(warehouse, q, unfilled, page, exceptions_only, filled, exceptions_all, work_state))


@router.get('/monthly-comparison')
def monthly_comparison(month: str = Query('', pattern='^(20[0-9]{2}-(0[1-9]|1[0-2])|)$'),
                       q: str = Query('', max_length=200), page: int = Query(1, ge=1), user=Depends(access)):
    from procurement_clearance.approval_cycles import report
    from procurement_clearance.images import enrich
    return enrich(report(month, q.strip(), page, user=user))


@router.get('/monthly-comparison/export')
def monthly_comparison_export(month: str = Query('', pattern='^(20[0-9]{2}-(0[1-9]|1[0-2])|)$'),
                              q: str = Query('', max_length=200), user=Depends(access)):
    from procurement_clearance.approval_cycles import export_report
    from urllib.parse import quote
    return Response(export_report(month, q.strip(), user=user), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'no-store', 'Content-Disposition': "attachment; filename*=UTF-8''" + quote((month or '最近月份') + '审批库存对比.xlsx')})


@router.get('/excluded-products')
def excluded_products(page: int = Query(1, ge=1), user=Depends(access)):
    from procurement_clearance.daily_products import excluded
    from procurement_clearance.images import enrich
    return enrich(excluded(page))


@router.put("/retention/items/{identity}")
def retention_save(identity: str, body: RetentionPlanInput, user=Depends(access)):
    from procurement_clearance import retention
    from procurement_clearance.plan_options import parse
    parse(body.text, body.deadline, strict=True)
    return retention.save(user.id, identity, body.version, body.text, body.deadline)


class ProductCorrectionInput(BaseModel):
    version: int = Field(ge=0)
    fields: dict = Field(default_factory=dict)
    note: str = Field(min_length=1, max_length=1000)
    clear: bool = False
    complete_exception: bool = False


class ExceptionResolutionInput(BaseModel):
    version: int = Field(ge=0)
    note: str = Field(default="", max_length=1000)


class DailyDeleteInput(BaseModel):
    version: int = Field(ge=0)


@router.delete('/daily-products/{identity}')
def delete_daily_product(identity: str, body: DailyDeleteInput, user=Depends(access)):
    from procurement_clearance import daily_products
    return daily_products.remove(user.id, identity, body.version)


@router.post('/daily-products/{identity}/restore')
def restore_daily_product(identity: str, body: DailyDeleteInput, user=Depends(access)):
    from procurement_clearance.daily_products import restore
    return restore(user.id, identity, body.version)


class DailyAcknowledgeInput(DailyDeleteInput):
    sourceAt: str = Field(min_length=1, max_length=60)


@router.post('/daily-products/{identity}/acknowledge')
def acknowledge_daily_product(identity: str, body: DailyAcknowledgeInput, user=Depends(access)):
    from procurement_clearance.daily_products import acknowledge
    return acknowledge(user.id, identity, body.version, body.sourceAt)


@router.put('/daily-products/{identity}')
def correct_product(identity: str, body: ProductCorrectionInput, user=Depends(access)):
    from procurement_clearance import daily_products
    return daily_products.edit(user.id, identity, body.version, body.fields, body.note,
                               clear=body.clear, complete_exception=body.complete_exception)


@router.get('/daily-products/{identity}')
def daily_product(identity: str, user=Depends(access)):
    from procurement_clearance.models import ClearanceLiveItem, ClearancePlanRevision
    from procurement_clearance import retention
    with records.SessionLocal() as db:
        item = db.get(ClearanceLiveItem, identity)
        if not item: raise HTTPException(404, '当前日常库存中未找到商品')
        history = db.query(ClearancePlanRevision).filter_by(item_id=identity).order_by(ClearancePlanRevision.version.desc()).limit(20).all()
        output = retention.display_rows([retention.output(item)])[0]
        from procurement_clearance.images import enrich
        return enrich({**output, 'rawInventory': item.inventory,
                'history': [{'version': r.version, 'at': r.created_at.isoformat(), 'payload': r.payload} for r in history]})


@router.get('/product-exceptions')
def product_exceptions(status: str = Query('open', pattern='^(open|resolved|)$'), page: int = Query(1, ge=1), user=Depends(access)):
    from procurement_clearance import daily_products
    return daily_products.exceptions(status, page)


@router.post('/product-exceptions/{identity}/resolve')
def resolve_product_exception(identity: str, body: ExceptionResolutionInput, user=Depends(access)):
    from procurement_clearance import daily_products
    return daily_products.resolve(user.id, identity, body.version, body.note)


@router.get("/retention/export")
def retention_export(warehouse: str = "", q: str = Query("", max_length=12000), unfilled: bool = False, exceptions_only: bool = False, filled: bool = False, exceptions_all: bool = False,
                     work_state: str = Query('', pattern='^(new|changed|)$'), user=Depends(inventory_read_access)):
    from urllib.parse import quote
    from procurement_clearance import fee_export, retention
    content = fee_export.export(warehouse, q, unfilled, exceptions_only, filled, exceptions_all, work_state)
    name = f"{warehouse or '全部仓库'}_费用清单_{retention.today().strftime('%Y%m%d')}.xlsx"
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name)})


@router.post("/retention/refresh", status_code=202)
def retention_refresh(background: BackgroundTasks, user=Depends(ledger_actor)):
    from procurement_clearance import retention
    token = retention.claim()
    if token: background.add_task(retention.refresh, token)
    return {"status": "running"}


@router.post("/retention/refresh-batches", status_code=202)
def retention_refresh_batches(background: BackgroundTasks, user=Depends(ledger_actor)):
    from procurement_clearance import retention, batch_costs
    token = retention.claim()
    if token: background.add_task(batch_costs.refresh_current, token)
    return {"status": "running"}


@router.post("/retention/import-preview")
async def retention_import_preview(file: UploadFile, reference: str = Form(...), user=Depends(get_current_user)):
    from datetime import date
    from procurement_clearance import retention
    try: day = date.fromisoformat(reference)
    except ValueError: raise HTTPException(422, "请选择原文件所属月份内的参考日期") from None
    content = await read(file)
    try: return await run_in_threadpool(retention.import_preview, content, day)
    except service.ConversionError as exc: raise HTTPException(422, str(exc)) from None


class RetentionImportRow(RetentionPlanInput):
    id: str = Field(min_length=64, max_length=64)


class RetentionImportInput(BaseModel):
    items: list[RetentionImportRow] = Field(min_length=1, max_length=5000)


@router.post("/retention/import")
def retention_import(body: RetentionImportInput, user=Depends(access)):
    from procurement_clearance import retention
    return retention.save_many(user.id, body.items, "历史方案文件导入")


@router.post("/retention/batch-plans")
def retention_batch_plans(body: RetentionImportInput, user=Depends(access)):
    from procurement_clearance import retention
    if any(not row.text.strip() for row in body.items): raise HTTPException(422, "请填写批量运营方案")
    from procurement_clearance.plan_options import parse
    for row in body.items: parse(row.text, row.deadline, strict=True)
    return retention.save_many(user.id, body.items, "实时台账批量填写")


@router.get("/meta")
def meta(user=Depends(access)):
    return {"warehouses": [{"warehouse": w, "file": service.LABELS[g], "platform": p}
                           for w, (g, p) in service.WAREHOUSES.items()],
            "requiredColumns": service.REQUIRED, "maxUploadBytes": LIMIT, "maxPriceUploadBytes": PRICE_LIMIT,
            "confirmedGroups": {}, "groupRule": "latest_purchase_plan_creator_remark_v2"}


async def read(file, *, price=False):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, "仅支持.xlsx文件")
    limit = PRICE_LIMIT if price else LIMIT
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, "SKU均价表最多100MB" if price else "每个文件最多30MB")
    return content


def build(uid, inventory, prices, overrides, run_id=None, extra_summary=None, raw_snapshot=None, *, cached_only=False):
    from procurement_clearance.daily_resources import batch_defaults
    defaults, source_files = {}, {}
    if not prices:
        prices, defaults, source_files = batch_defaults()
    rows, removed, total = service.read_inventory(inventory)
    price_map = service.read_prices(prices) if prices else {}
    identities = (source.resolve_identities({r["SKU"] for r in rows}, cached_only=True) if cached_only else
                  source.resolve_identities({r["SKU"] for r in rows})) if rows else {}
    groups, issues = service.convert(rows, price_map, identities, overrides)
    
    from procurement_clearance.daily_products import apply_sheets, current_patches, plan_patches
    frozen = (extra_summary or {}).get('dailyPlans')
    corrections = plan_patches(frozen) if frozen is not None else current_patches()
    if corrections:
        groups = {key: apply_sheets(sheets, corrections, current_stock=bool((extra_summary or {}).get('liveInventory')))
                  for key, sheets in groups.items()}
    analysis_groups = groups
    groups = {key: {name: [r for r in values if r['120天以上库存'] > 0] for name, values in sheets.items()}
              for key, sheets in groups.items()}
    effective_rows = [r for sheets in analysis_groups.values() for values in sheets.values() for r in values]
    aged_rows = [r for r in effective_rows if r['120天以上库存'] > 0]
    aged_keys = {(r['仓库'], r['SKU'], r['sourceRow']) for r in aged_rows}
    issues = [i for i in issues if (i['warehouse'], i['sku'], i['sourceRow']) in aged_keys]
    from collections import Counter
    for wh, count in Counter(r['仓库'] for r in effective_rows if r['120天以上库存'] <= 0).items():
        removed[wh] = removed.get(wh, 0) + count
    summary = {"groupRule": "latest_purchase_plan_creator_remark_v2", "filterRule": "aged120_positive_v1", "analysisRows": len(rows), "inputRows": total, "retainedRows": len(aged_rows), "removedRows": sum(removed.values()),
               "removedByWarehouse": removed,
               "childRows": sum(r["isChild"] for ss in groups.values() for rs in ss.values() for r in rs),
               "missingPriceRows": sum("缺少均价" in " ".join(i["messages"]) for i in issues),
               "unresolvedGroupRows": sum("组别待确认" in " ".join(i["messages"]) for i in issues)}
    from procurement_clearance.owner_routing import VERSION
    if identities and all(v.get('ownerRouting') for v in identities.values()):
        summary['assignmentRule'] = VERSION
    summary.update(defaults)
    summary.update(extra_summary or {})
    summary["purchasePlanLookup"] = next((v["planLookup"] for v in identities.values() if v.get("planLookup")), {})
    data = storage.save(uid, groups, issues, summary, run_id, inventory, prices, raw_snapshot,
                        analysis_groups=analysis_groups, source_files=source_files)
    import hashlib
    data["inventorySha256"] = hashlib.sha256(inventory).hexdigest()
    return records.finish(uid, run_id, data) if run_id else storage.public_result(data)


@router.post("/conversions", status_code=201)
async def create(inventory: Annotated[UploadFile, File()], prices: Annotated[UploadFile | None, File()] = None,
                 group_overrides: Annotated[str, Form()] = "{}", user=Depends(access)):
    try:
        overrides = json.loads(group_overrides)
        if not isinstance(overrides, dict) or len(overrides) > 1000 or any(
            not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip()
            or len(k) > 128 or len(v) > 100 for k, v in overrides.items()
        ):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, "组别修正需为SKU到组别的JSON对象，最多1000项") from None
    inv = await read(inventory)
    price_data = (await read(prices, price=True) if prices else b"")
    run_id = await run_in_threadpool(records.create, user.id, inventory.filename or "inventory.xlsx",
                                     (prices.filename or "prices.xlsx") if prices else "", inv, price_data, overrides)
    try:
        return await run_in_threadpool(build, user.id, inv, price_data, overrides, run_id)
    except service.ConversionError as exc:
        await run_in_threadpool(records.finish, user.id, run_id, None, str(exc))
        raise HTTPException(422, str(exc)) from None
    except Exception:
        log.exception("procurement clearance conversion failed")
        await run_in_threadpool(records.finish, user.id, run_id, None, "转换失败，请检查数据库及文件存储后重试")
        raise HTTPException(503, "转换失败，请检查数据库及文件存储后重试") from None


@router.get("/conversions")
def history(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), user=Depends(access)):
    from procurement_clearance.visibility import can_view_all
    return records.history(user.id, page, page_size, view_all=can_view_all(user))


@router.get("/workspace")
def workspace(user=Depends(get_current_user)):
    from auth.utils import is_admin
    from portal.router import get_user_visible_menu_keys
    with records.SessionLocal() as db:
        can_manage = is_admin(user) or "procurement_clearance" in get_user_visible_menu_keys(user, db)
        from procurement_clearance.ledger import warehouse_access
        can_warehouse = warehouse_access(user, db)
    return {"canManage": can_manage, "canWarehouse": can_warehouse, "remindersEnabled": workflow.REMINDERS_ENABLED}


@router.get("/my-records")
def my_records(page: int = Query(1, ge=1), user=Depends(access)):
    return records.history(user.id, page, 10, pending=True)


@router.post("/drafts", status_code=201)
def new_draft(user=Depends(access)):
    rid = records.create(user.id, "", "", b"", b"", {}, draft=True)
    return records.get(user.id, rid)


@router.post("/conversions/{run_id}/upload", status_code=201)
async def upload_draft(run_id: str, inventory: Annotated[UploadFile, File()], prices: Annotated[UploadFile | None, File()] = None, user=Depends(access)):
    inv, price_data = await read(inventory), (await read(prices, price=True) if prices else b"")
    await run_in_threadpool(records.begin_upload, user.id, run_id, inventory.filename or "inventory.xlsx",
                           (prices.filename or "prices.xlsx") if prices else "", inv, price_data, {})
    try:
        return await run_in_threadpool(build, user.id, inv, price_data, {}, run_id)
    except service.ConversionError as exc:
        await run_in_threadpool(records.finish, user.id, run_id, None, str(exc))
        raise HTTPException(422, str(exc)) from None
    except Exception:
        log.exception("clearance draft upload failed")
        await run_in_threadpool(records.finish, user.id, run_id, None, "转换失败，请检查文件和数据源后重试")
        raise HTTPException(503, "转换失败，请检查文件和数据源后重试") from None


@router.post("/conversions/{run_id}/save")
def save_checkpoint(run_id: str, user=Depends(access)):
    return records.save_exit(user.id, run_id)


@router.post("/conversions/{run_id}/fetch-inventory", status_code=202)
async def fetch_inventory(run_id: str, month: Annotated[str, Form()], background: BackgroundTasks,
                          prices: Annotated[UploadFile | None, File()] = None, user=Depends(access)):
    from procurement_clearance import live_inventory
    price_bytes = (await read(prices, price=True) if prices else b"")
    try:
        if price_bytes: service.read_prices(price_bytes)
        import re
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise service.ConversionError("处理月份格式应为YYYY-MM")
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None
    filename = f"{month}领星五仓库存快照.xlsx"
    records.begin_upload(user.id, run_id, filename, (prices.filename or "均价.xlsx") if prices else "", b"", price_bytes, {})
    background.add_task(fetch_inventory_job, user.id, run_id, month, price_bytes)
    return records.get(user.id, run_id)


@router.get("/ledger-source")
def ledger_source(user=Depends(access)):
    from procurement_clearance import ledger_intake
    return ledger_intake.info()


@router.post("/conversions/{run_id}/from-ledger", status_code=201)
async def build_from_ledger(run_id: str, month: Annotated[str, Form()],
                           prices: Annotated[UploadFile | None, File()] = None, user=Depends(access)):
    from procurement_clearance import ledger_intake
    content = (await read(prices, price=True) if prices else b"")
    try:
        return await run_in_threadpool(ledger_intake.generate, user.id, run_id, month, (prices.filename or '均价.xlsx') if prices else '', content)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


def fetch_inventory_job(uid, run_id, month, price_bytes):
    from procurement_clearance import live_inventory
    try:
        inventory, raw, meta = live_inventory.fetch_snapshot(month)
        build(uid, inventory, price_bytes, {}, run_id, {"liveInventory": meta}, raw)
    except Exception as exc:
        message = str(exc) if isinstance(exc, service.ConversionError) else "领星取数失败，请重试；未生成可用的新快照"
        if isinstance(exc, HTTPException):
            message = str(exc.detail)
        records.finish(uid, run_id, None, message)
        log.warning("event=clearance.live_intake.failed conversion_id=%s", run_id)


@router.post("/conversions/{run_id}/advance")
def advance_step(run_id: str, user=Depends(access)):
    return workflow.advance(user.id, run_id)


@router.post('/conversions/{run_id}/rematch-owners')
def rematch_owners(run_id: str, user=Depends(access)):
    from procurement_clearance.rematch import repair
    try:
        return repair(user.id, run_id)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/conversions/{run_id}/prices")
async def upload_prices(run_id: str, file: Annotated[UploadFile, File()], user=Depends(access)):
    from procurement_clearance import pricing
    content = await read(file, price=True)
    try:
        return await run_in_threadpool(pricing.upload, user.id, run_id, file.filename or "均价.xlsx", content)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post('/conversions/{run_id}/prices/{scope}')
async def upload_scoped_prices(run_id: str, scope: str, file: Annotated[UploadFile, File()], user=Depends(access)):
    from procurement_clearance import pricing
    content = await read(file, price=True)
    try:
        return await run_in_threadpool(pricing.upload, user.id, run_id, file.filename or '均价.xlsx', content, scope)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/conversions/{run_id}/supplier-return")
async def supplier_return(run_id: str, file: Annotated[UploadFile, File()], user=Depends(access)):
    from procurement_clearance import disposal
    content = await read(file)
    try:
        return await run_in_threadpool(disposal.upload_return, user.id, run_id, file.filename or "退供表.xlsx", content)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


class DisposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    withoutReturn: bool = False


@router.post("/conversions/{run_id}/disposal")
def prepare_disposal(run_id: str, body: DisposalInput, user=Depends(access)):
    from procurement_clearance import disposal
    return disposal.finalize(user.id, run_id, body.withoutReturn)


@router.post("/conversions/{run_id}/return-to-plans")
def return_to_plans(run_id: str, user=Depends(access)):
    from procurement_clearance import disposal
    return disposal.return_to_plans(user.id, run_id)


class ApprovalFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=1000)
    reason: str = Field(max_length=1000)
    group: str = Field(default="", max_length=1000)
    date: str = Field(max_length=10)


class ApprovalSubmit(ApprovalFields):
    fingerprint: str = Field(min_length=64, max_length=64)


@router.post("/conversions/{run_id}/approvals/{kind}/preview")
def approval_preview(run_id: str, kind: str, body: ApprovalFields, user=Depends(access)):
    from procurement_clearance import approvals
    return approvals.preview(user.id, run_id, kind, body.model_dump())


@router.post("/conversions/{run_id}/approvals/{kind}/submit")
def approval_submit(run_id: str, kind: str, body: ApprovalSubmit, user=Depends(access)):
    from procurement_clearance import approvals
    return approvals.submit(user.id, run_id, kind, body.model_dump(exclude={"fingerprint"}), body.fingerprint)


@router.post("/conversions/{run_id}/approvals/{kind}/refresh")
def approval_refresh(run_id: str, kind: str, user=Depends(access)):
    from procurement_clearance import approvals
    return approvals.sync(records.reader_owner(user.id, run_id), run_id, kind)


@router.get("/conversions/{run_id}")
def detail(run_id: str, user=Depends(access)):
    return records.visible_detail(user.id, run_id)


@router.delete("/conversions/{run_id}")
def cancel_conversion(run_id: str, user=Depends(access)):
    return records.cancel(user.id, run_id)


@router.get("/conversions/{run_id}/issues")
def issues(run_id: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), user=Depends(access)):
    items = storage.load(records.reader_owner(user.id, run_id), run_id)["issues"]
    return {"total": len(items), "items": items[(page - 1) * page_size:page * page_size]}


@router.get("/conversions/{run_id}/preview")
def preview(run_id: str, file: str, sheet: str, page: int = Query(1, ge=1),
            page_size: int = Query(50, ge=1, le=100), user=Depends(access)):
    sheets = storage.load(records.reader_owner(user.id, run_id), run_id)["groups"].get(file, {})
    if sheet not in sheets:
        raise HTTPException(404, "工作表不存在")
    rows = sheets[sheet]
    return {"headers": service.CHILD_HEADERS if sheet.endswith("子体") else service.HEADERS,
            "total": len(rows), "items": rows[(page - 1) * page_size:page * page_size]}


@router.get("/conversions/{run_id}/files/{key}")
def download(run_id: str, key: str, user=Depends(access)):
    return attachment_response(records.reader_owner(user.id, run_id), run_id, key)


def analysis_target(key):
    targets = {'analysis_all': 'all', 'analysis_multi': 'multi', 'analysis_australia': 'australia',
               'analysis_amazon': 'amazon', 'analysis_dist': 'distribution'}
    if key not in targets: raise HTTPException(404, '库存分析文件不存在')
    return targets[key]


def attachment_response(uid, run_id, key):
    if key in {'source_prices_multi', 'source_prices_amazon'}:
        data = records.get(uid, run_id)
        path = storage.attachment(uid, run_id, key)
        name = data['summary']['priceFiles'][key.removeprefix('source_prices_')]['name']
        return FileResponse(path, filename=name, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Cache-Control': 'no-store'})
    if key.startswith("analysis_"):
        from urllib.parse import quote
        target = analysis_target(key)
        content = storage.analysis_export(uid, run_id, target)
        name = '全部正库存分析.zip' if target == 'all' else service.LABELS[target] + '库存分析（全部正库存）.xlsx'
        return Response(content, media_type="application/zip" if target == 'all' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})
    if key in {"source_inventory", "source_prices", "source_return"}:
        data = records.get(uid, run_id)
        path = storage.attachment(uid, run_id, key)
        name = (data["inventoryName"] if key == "source_inventory" else data["pricesName"]
                if key == "source_prices" else data["summary"]["returnSupply"]["name"])
        return FileResponse(path, filename=name or "原始文件.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Cache-Control": "no-store"})
    if key.startswith("transfer_"):
        from procurement_clearance import execution
        from urllib.parse import quote
        target = key.removeprefix("transfer_")
        target = "distribution" if target == "dist" else target
        content = execution.attachment(uid, run_id, target)
        name = "弃置调拨导入五仓.zip" if target == "all" else execution.WAREHOUSES[target][0] + "_弃置调拨导入.xlsx"
        return Response(content, media_type="application/zip" if target == "all" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})
    if key.startswith("disposal_"):
        from procurement_clearance import disposal
        from urllib.parse import quote
        target = key.removeprefix("disposal_")
        content = disposal.attachment(uid, run_id, target)
        content = service.creator_after_group(content)
        name = "采购清仓处置文件.zip" if target == "all" else disposal.NAMES[target]
        return Response(content, media_type="application/zip" if target == "all" else
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})
    if key.startswith("review_"):
        from urllib.parse import quote
        target = key.removeprefix("review_")
        content = workflow.export(uid, run_id, target)
        name = "采购清仓运营方案.zip" if target == "all" else service.LABELS[target] + "库存分析.xlsx"
        return Response(content, media_type="application/zip" if target == "all" else
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
                            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})
    content = storage.attachment(uid, run_id, key)
    if key == "all":
        from urllib.parse import quote
        name = quote("采购清仓文件-" + run_id[:8] + ".zip")
        return Response(service.creator_after_group(content), media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "no-store"})
    from urllib.parse import quote
    return Response(service.creator_after_group(content.read_bytes()),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename*=UTF-8''" + quote(f"{service.LABELS[key]}库存分析.xlsx")})


@router.post("/conversions/{run_id}/download-ticket")
def download_ticket(run_id: str, request: Request, response: Response, key: str = Query(...), user=Depends(access)):
    owner = records.reader_owner(user.id, run_id)
    if key.startswith("analysis_"):
        storage.validate_analysis(owner, run_id, analysis_target(key))
    elif key.startswith("transfer_"):
        from procurement_clearance import execution
        execution.attachment(owner, run_id, key.removeprefix("transfer_"))
    elif key.startswith("disposal_"):
        from procurement_clearance import disposal
        disposal.attachment(owner, run_id, key.removeprefix("disposal_"))
    elif key.startswith("review_"):
        workflow.export(owner, run_id, key.removeprefix("review_"))
    else:
        storage.attachment(owner, run_id, key)
    token = records.issue_ticket(user.id, run_id, key)
    
    cookie_path = f"/api/procurement-clearance/downloads/{run_id}/{key}"
    response.set_cookie("clearance_download", token, max_age=120, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path=cookie_path)
    response.headers["Cache-Control"] = "no-store"
    return {"url": cookie_path}


@router.get("/downloads/{run_id}/{key}")
def native_download(run_id: str, key: str, request: Request):
    uid = records.validate_ticket(request.cookies.get("clearance_download"), run_id, key)
    return attachment_response(uid, run_id, key)


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)


class ReminderTaskInput(VersionInput):
    id: UUID


class ReminderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requestId: UUID
    tasks: list[ReminderTaskInput] = Field(min_length=1, max_length=1000)


@router.get("/conversions/{run_id}/reminders")
def reminder_preview(run_id: str, user=Depends(access)):
    from procurement_clearance.notifications import preview
    return preview(user.id, run_id)


@router.post("/conversions/{run_id}/reminders")
def send_reminders(run_id: str, body: ReminderInput, background: BackgroundTasks, user=Depends(access)):
    from procurement_clearance import notifications
    result = notifications.queue(user.id, run_id, str(body.requestId), [{"id": str(t.id), "version": t.version} for t in body.tasks])
    if result["taskIds"]:
        background.add_task(notifications.deliver_many, result["taskIds"])
    return result


class PlansInput(VersionInput):
    plans: dict[str, str] = Field(max_length=150000)
    submit: bool = False


class FeedbackInput(VersionInput):
    rowIds: list[str] = Field(min_length=1, max_length=150000)
    reason: str = Field(min_length=1, max_length=1000)
    suggestion: str = Field(default="", max_length=100)


class ResolveFeedbackInput(VersionInput):
    action: str = Field(pattern="^(keep|reassign)$")
    targetId: int | None = Field(default=None, gt=0)
    note: str = Field(min_length=1, max_length=1000)


@router.post("/plan-tasks/{task_id}/feedback")
def report_assignment(task_id: str, body: FeedbackInput, user=Depends(get_current_user)):
    from procurement_clearance.feedback import report
    return report(user.id, task_id, body.version, body.rowIds, body.reason, body.suggestion)


@router.post("/conversions/{run_id}/review/{key}/feedback/{feedback_id}")
def resolve_assignment(run_id: str, key: str, feedback_id: str, body: ResolveFeedbackInput, user=Depends(access)):
    from procurement_clearance.feedback import resolve
    return resolve(user.id, run_id, key, body.version, feedback_id, body.action, body.targetId, body.note)


@router.get("/assignees")
def assignees(q: str = Query("", max_length=100), user=Depends(access)):
    from auth.models import User
    from sqlalchemy.orm import selectinload
    with records.SessionLocal() as db:
        query = db.query(User).options(selectinload(User.departments)).filter(User.is_active.is_(True))
        if q.strip():
            query = query.filter(User.full_name.contains(q.strip(), autoescape=True))
        return {"items": [{"id": p.id, "name": p.full_name,
                           "group": "、".join(d.name for d in p.departments) or "部门待核对"}
                          for p in query.order_by(User.full_name, User.id).limit(100)]}


class ReviewRowInput(VersionInput):
    rowId: str = Field(min_length=1, max_length=150)
    group: str = Field(max_length=100)
    price: float | None = Field(default=None, ge=0, le=10**12, allow_inf_nan=False)
    plan: str = Field(default="", max_length=2000)


class OwnerPlanInput(VersionInput):
    rowId: str = Field(min_length=1, max_length=150)
    plan: str = Field(max_length=2000)
    note: str = Field(default="", max_length=1000)


class ReopenInput(VersionInput):
    note: str = Field(min_length=1, max_length=1000)


class ReviewProductInput(VersionInput):
    rowId: str = Field(min_length=1, max_length=150)


@router.post('/conversions/{run_id}/review/{key}/product')
def bind_review_product(run_id: str, key: str, body: ReviewProductInput, user=Depends(access)):
    from procurement_clearance import daily_products
    return daily_products.bind_review(user.id, run_id, key, body.version, body.rowId)


@router.put("/conversions/{run_id}/review/{key}/owner-plan")
def owner_plan(run_id: str, key: str, body: OwnerPlanInput, user=Depends(access)):
    return workflow.owner_save_plan(user.id, run_id, key, body.version, body.rowId, body.plan, body.note, strict=True)


@router.post("/plan-tasks/{task_id}/owner-complete")
def complete_owner_plan(task_id: str, body: VersionInput, user=Depends(access)):
    return workflow.owner_complete(user.id, task_id, body.version)


@router.put("/conversions/{run_id}/review/{key}/row")
def edit_review_row(run_id: str, key: str, body: ReviewRowInput, user=Depends(access)):
    return workflow.edit_row(user.id, run_id, key, body.version, body.rowId, body.group, body.price, body.plan, strict=True)


@router.get("/conversions/{run_id}/workflow")
def workflow_state(run_id: str, user=Depends(access)):
    return workflow.state(records.reader_owner(user.id, run_id), run_id)


@router.get('/conversions/{run_id}/daily-changes')
def batch_daily_changes(run_id: str, page: int = Query(1, ge=1), user=Depends(access)):
    from procurement_clearance.batch_changes import compare
    from procurement_clearance.images import enrich
    return enrich(compare(user.id, run_id, page))


class MissingRecipientInput(VersionInput):
    group: str = Field(min_length=1, max_length=100)
    targetId: int = Field(gt=0)
    rowId: str | None = Field(default=None, min_length=1, max_length=200)


@router.put("/conversions/{run_id}/review/{key}/missing-recipient")
def missing_recipient(run_id: str, key: str, body: MissingRecipientInput, user=Depends(access)):
    return workflow.select_missing_recipient(user.id, run_id, key, body.version, body.group, body.targetId, body.rowId)


@router.post("/conversions/{run_id}/workflow")
def initialize_workflow(run_id: str, user=Depends(access)):
    return workflow.initialize(user.id, run_id)


@router.get("/conversions/{run_id}/review/{key}/preview")
def review_preview(run_id: str, key: str, page: int = Query(1, ge=1), exceptions_only: bool = False, user=Depends(access)):
    owner = records.reader_owner(user.id, run_id)
    with records.SessionLocal() as db:
        from procurement_clearance.models import ClearanceReview
        row = db.get(ClearanceReview, (run_id, key))
        sheets = row.payload["sheets"] if row else storage.load(owner, run_id)["groups"].get(key)
        if sheets is None:
            raise HTTPException(404, "文件不存在")
        rows = [dict(item, sheet=sheet, displayCreator=service.display_creator(item)) for sheet, values in sheets.items() for item in values]
        from procurement_clearance.plan_options import is_open_exception
        exceptional = [r for r in rows if is_open_exception(r.get("运营方案"), r.get("planException"))]
        if exceptions_only: rows = exceptional
        from procurement_clearance.images import enrich
        return enrich({"total": len(rows), "exceptions": len(exceptional), "items": rows[(page-1)*20:page*20]})


@router.post("/conversions/{run_id}/review/{key}/supplement")
def mark_supplement(run_id: str, key: str, body: VersionInput, user=Depends(access)):
    return workflow.mark_supplement(user.id, run_id, key, body.version)


@router.post("/conversions/{run_id}/review/{key}/cancel-supplement")
def cancel_supplement(run_id: str, key: str, body: VersionInput, user=Depends(access)):
    return workflow.cancel_supplement(user.id, run_id, key, body.version)


@router.post("/conversions/{run_id}/review/{key}/upload")
async def supplement_upload(run_id: str, key: str, file: Annotated[UploadFile, File()],
                            version: Annotated[int, Form()], user=Depends(access)):
    content = await read(file)
    try:
        return await run_in_threadpool(workflow.upload, user.id, run_id, key, version, file.filename or "补充.xlsx", content)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/conversions/{run_id}/review/{key}/confirm")
def confirm_file(run_id: str, key: str, body: VersionInput, user=Depends(access)):
    return workflow.confirm_review(user.id, run_id, key, body.version)


@router.post("/conversions/{run_id}/review/{key}/withdraw")
def withdraw_file(run_id: str, key: str, body: VersionInput, user=Depends(access)):
    return workflow.withdraw(user.id, run_id, key, body.version)


@router.get("/plan-tasks")
def assigned_tasks(user=Depends(get_current_user)):
    return workflow.my_tasks(user.id)


@router.get('/owner-workspace')
def owner_workspace(owner_id: int | None = None, state: str = '', q: str = Query('', max_length=200),
                    page: int = Query(1, ge=1), user=Depends(get_current_user)):
    from procurement_clearance import owner_workspace as workspace
    return workspace.workspace(user, owner_id, state, q.strip(), page)


@router.get('/owner-workspace/{task_id}')
def owner_workspace_detail(task_id: str, user=Depends(get_current_user)):
    from procurement_clearance import owner_workspace as workspace
    return workspace.detail(user, task_id)


class WorkspacePlanInput(RetentionPlanInput):
    rowId: str = Field(max_length=100)
    planVersion: int = Field(ge=0)


@router.put('/owner-workspace/{task_id}/plan')
def workspace_save_plan(task_id: str, body: WorkspacePlanInput, user=Depends(get_current_user)):
    from procurement_clearance import owner_workspace as workspace
    from procurement_clearance.plan_options import parse
    parse(body.text, body.deadline, strict=True)
    return workspace.save_row(user, task_id, body.version, body.rowId, body.planVersion, body.text, body.deadline)


@router.get('/owner-inventory-risks')
def owner_inventory_risks(owner_id: int | None = None, kind: str = '', q: str = Query('', max_length=200),
                          page: int = Query(1, ge=1), user=Depends(get_current_user)):
    from procurement_clearance import owner_risks
    from procurement_clearance.images import enrich
    return enrich(owner_risks.listing(user, owner_id, kind, q.strip(), page))


@router.get("/plan-tasks/{task_id}")
def assigned_detail(task_id: str, user=Depends(get_current_user)):
    return workflow.task_detail(user.id, task_id)


@router.put("/plan-tasks/{task_id}")
def save_task(task_id: str, body: PlansInput, user=Depends(get_current_user)):
    if any(len(k) > 100 or len(v) > 2000 for k, v in body.plans.items()):
        raise HTTPException(422, "运营方案最多2000字")
    return workflow.save_plans(user.id, task_id, body.version, body.plans, body.submit, strict=True)


@router.post("/plan-tasks/{task_id}/reopen")
def reopen_task(task_id: str, body: ReopenInput | None = None, user=Depends(access)):
    if body is not None and not body.note.strip():
        raise HTTPException(422, "请填写退回原因")
    workflow.reopen(user.id, task_id, body.note if body else "", body.version if body else None)
    return {"ok": True}


@router.post("/plan-tasks/{task_id}/retry-notification")
def retry_task_notification(task_id: str, user=Depends(access)):
    raise HTTPException(409, "请使用批次右上角提醒填写，预览收件人后发送雅典娜卡片")


@router.post("/conversions/{run_id}/return-to-review")
def return_to_review(run_id: str, user=Depends(access)):
    return workflow.return_to_review(user.id, run_id)


@router.post("/conversions/{run_id}/purchase-plans")
async def upload_purchase_plans(run_id: str, file: Annotated[UploadFile, File()], user=Depends(access)):
    from procurement_clearance import plan_import
    content = await read(file)
    try:
        return await run_in_threadpool(plan_import.apply, user.id, run_id, file.filename or "采购计划.xlsx", content)
    except service.ConversionError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/conversions/{run_id}/transfer/refresh")
def refresh_transfer(run_id: str, user=Depends(access)):
    from procurement_clearance import execution
    return execution.refresh(user.id, run_id)


@router.get("/ledger/batches")
def ledger_batches(page: int = Query(1, ge=1), approved_only: bool = False, user=Depends(get_current_user)):
    from procurement_clearance import ledger
    return ledger.batches(user, page, approved_only=approved_only)


@router.get("/ledger/{run_id}")
def ledger_rows(run_id: str, warehouse: str = "", outcome: str = "", page: int = Query(1, ge=1), approved_only: bool = False, attention: str = '', user=Depends(get_current_user)):
    from procurement_clearance import ledger
    return ledger.rows(user, run_id, warehouse, outcome, page, approved_only=approved_only, attention=attention)


@router.get("/ledger/{run_id}/export")
def ledger_export(run_id: str, warehouse: str = "", outcome: str = "", approved_only: bool = False, attention: str = '', user=Depends(get_current_user)):
    from procurement_clearance import ledger
    from urllib.parse import quote
    content = ledger.export(user, run_id, warehouse, outcome, approved_only=approved_only, attention=attention)
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename*=UTF-8''" + quote("库存处理台账.xlsx")})


class LedgerLiveInput(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)


@router.post("/ledger/{run_id}/live")
def ledger_live(run_id: str, body: LedgerLiveInput, user=Depends(ledger_actor)):
    from procurement_clearance import ledger
    try:
        return ledger.live(user, run_id, body.ids)
    except service.ConversionError as exc:
        raise HTTPException(503, str(exc)) from None


class ExtensionPeriodInput(BaseModel):
    defaultDate: str = Field(max_length=10)
    overrides: dict[str, str] = Field(default_factory=dict, max_length=150000)
    generation: UUID


@router.put("/conversions/{run_id}/extension-period")
def save_extension_period(run_id: str, body: ExtensionPeriodInput, user=Depends(access)):
    from procurement_clearance.extension_period import save
    return save(user.id, run_id, body.defaultDate, body.overrides, str(body.generation))


@router.post("/ledger/{run_id}/refresh-approvals")
def ledger_refresh_approvals(run_id: str, user=Depends(ledger_actor)):
    from procurement_clearance import ledger, approvals
    ledger.rows(user, run_id)
    with records.SessionLocal() as db:
        from procurement_clearance.models import ClearanceConversion
        run = db.get(ClearanceConversion, run_id)
        owner = run.user_id
        kinds = [kind for kind, state in run.summary.get("approvals", {}).items() if state.get("instanceCode")]
    for kind in kinds:
        approvals.sync(owner, run_id, kind)
    return {"ok": True}
