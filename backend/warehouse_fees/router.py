from decimal import Decimal
from uuid import UUID
from urllib.parse import quote
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from auth.data_scope import get_data_scope
from warehouse_fees import parser, service

router = APIRouter(prefix='/api/warehouse-fees', tags=['月度仓库打包费用'])
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def attachment(content, name):
    return Response(content, media_type=XLSX, headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name), 'Cache-Control': 'no-store'})


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=1)
    acknowledge: bool = False


class AdjustInput(ConfirmInput):
    amount: Decimal = Field(max_digits=20, decimal_places=2, allow_inf_nan=False)
    quantity: Decimal | None = Field(default=None, max_digits=20, decimal_places=2, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=1000)


@router.get('/permissions')
def permissions(user=Depends(get_current_active_user), access=Depends(get_data_scope)):
    return {'canManage': is_admin(user), 'types': parser.TYPES, 'scope':access.kind, 'scopeLabel':access.label}


@router.post('/imports', status_code=201)
async def upload(month: str = Form(...), project: str = Form(...), file: UploadFile = File(...), user=Depends(require_admin)):
    if not (file.filename or '').lower().endswith('.xlsx'): raise HTTPException(422, '请上传xlsx文件')
    content = await file.read(30 * 1024 * 1024 + 1)
    if len(content) > 30 * 1024 * 1024: raise HTTPException(413, '文件不能超过30MB')
    return await run_in_threadpool(service.upload, user.id, user.full_name or user.username, month, project, file.filename, content)


@router.get('/imports')
def imports(user=Depends(require_admin)): return {'items': service.batch_list()}


@router.get('/imports/{identity}')
def detail(identity: UUID, user=Depends(require_admin)): return service.detail(str(identity))


@router.post('/imports/{identity}/confirm')
def confirm(identity: UUID, data: ConfirmInput, user=Depends(require_admin)):
    return service.confirm(str(identity), user.id, data.version, data.acknowledge)


@router.put('/imports/{identity}/lines/{line_id}')
def adjust(identity: UUID, line_id: int, data: AdjustInput, user=Depends(require_admin)):
    if not data.reason.strip(): raise HTTPException(422, '请填写调整原因')
    return service.adjust(str(identity), line_id, data.version, user.id, data.amount, data.quantity, data.reason.strip())


@router.get('/imports/{identity}/adjustments')
def adjustments(identity: UUID, user=Depends(require_admin)):
    from warehouse_fees.models import FeeAdjustment
    service.detail(str(identity))
    with service.session() as db:
        return {'items': [{'lineId': r.line_id, 'actorId': r.actor_id, 'createdAt': r.created_at.isoformat(),
                           'before': r.before, 'after': r.after, 'reason': r.reason}
                          for r in db.query(FeeAdjustment).filter_by(batch_id=str(identity)).order_by(FeeAdjustment.id)]}


@router.get('/imports/{identity}/source')
def source(identity: UUID, user=Depends(require_admin)):
    data = service.detail(str(identity)); path = service.path(str(identity))
    import hashlib
    from warehouse_fees.models import FeeBatch
    with service.session() as db: digest = db.get(FeeBatch, str(identity)).sha256
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest: raise HTTPException(409, '原文件缺失或校验失败')
    return FileResponse(path, media_type=XLSX, filename=data['filename'], headers={'Cache-Control': 'no-store'})


@router.get('/template')
def template(user=Depends(require_admin)): return attachment(service.template(), '月度仓库打包费用导入模板.xlsx')


@router.get('/dashboard')
def dashboard(month: str = '', project: str = '', batch_id: str = '', user=Depends(get_current_active_user), access=Depends(get_data_scope)):
    return service.dashboard(month, project, batch_id, is_admin(user), access=access)


def filters(month: str = '', project: str = '', batch_id: str = '', grain: str = 'sku', q: str = Query('', max_length=20000),
            fee_type: str = '', group: str = '', warehouse: str = '', owner: str = '', user=Depends(get_current_active_user), access=Depends(get_data_scope)):
    return {'month': month, 'project': project, 'batch_id': batch_id, 'grain': grain, 'q': q,
            'fee_type': fee_type, 'group': group, 'warehouse': warehouse, 'owner': owner, 'admin': is_admin(user), 'access':access}


@router.get('/lines')
def lines(page: int = Query(1, ge=1), params=Depends(filters)): return service.listing(page, **params)


@router.get('/lines/{line_id}/source')
def line_source(line_id: int, user=Depends(get_current_active_user), access=Depends(get_data_scope)):
    if not access.unrestricted:
        from warehouse_fees.scoped_read import line_source as scoped_source
        return scoped_source(line_id,access)
    from warehouse_fees.models import FeeLine, FeeBatch, FeePeriod
    with service.session() as db:
        service.ready(db)
        row = db.get(FeeLine, line_id)
        if not row: raise HTTPException(404, '费用明细不存在')
        batch = db.get(FeeBatch, row.batch_id); period = db.get(FeePeriod, batch.period_id)
        if not is_admin(user) and (batch.status != 'confirmed' or period.active_batch != batch.id):
            raise HTTPException(403, '只能查看已确认有效费用')
        return {**service.row_json(row, period.month, period.project), 'source': row.payload}


@router.get('/export')
def export(params=Depends(filters)):
    return attachment(service.workbook_export(**params), '月度仓库打包费用明细.xlsx')


@router.get('/source-rows')
def source_rows(section: str = '汇总', page: int = Query(1, ge=1), params=Depends(filters)):
    return service.source_listing(section, page, **params)


@router.get('/source-export')
def source_export(section: str = '汇总', params=Depends(filters)):
    return attachment(service.source_export(section, **params), section + '.xlsx')


@router.get('/field-descriptions')
def field_descriptions(user=Depends(get_current_active_user)):
    from warehouse_fees.fields import columns
    return {'storage': 'Portal PostgreSQL / warehouse_fee_lines.payload.values（列号从0开始）；公式位于payload.formulas（列号从1开始）',
            'sheets': {s: columns(s) for s in ('汇总', '附件一', '按sku打包费')}}


@router.get('/activities')
def activities(page: int = Query(1, ge=1), prices: bool = True, issue_only: bool = False,
               source_sheet: str = '', new_product: str = '', grade: str = '', product_type: str = '',
               exact_conditions: bool = False, group_match: bool = False, sku_exact: bool = False, params=Depends(filters)):
    from warehouse_fees import analysis
    return analysis.activities(page, prices, issue_only, source_sheet=source_sheet, new_product=new_product,
                               grade=grade, product_type=product_type, exact_conditions=exact_conditions, group_match=group_match, sku_exact=sku_exact, **params)


@router.get('/activities-export')
def activities_export(prices: bool = True, issue_only: bool = False, source_sheet: str = '', new_product: str = '',
                      grade: str = '', product_type: str = '', exact_conditions: bool = False, group_match: bool = False, sku_exact: bool = False, params=Depends(filters)):
    from warehouse_fees import analysis
    return attachment(analysis.export(prices=prices, issue_only=issue_only, source_sheet=source_sheet,
                      new_product=new_product, grade=grade, product_type=product_type,
                      exact_conditions=exact_conditions, group_match=group_match, sku_exact=sku_exact, **params), '仓库费用作业及采购成本明细.xlsx')


@router.get('/insights')
def insights(month: str = '', project: str = '', batch_id: str = '', fee_type: str = 'qc', condition: str = '',
             user=Depends(get_current_active_user), access=Depends(get_data_scope)):
    from warehouse_fees.insights import overview
    return overview(month, project, batch_id, is_admin(user), fee_type, condition, access=access)
