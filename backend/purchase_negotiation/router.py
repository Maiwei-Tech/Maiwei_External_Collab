from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import Response

from portal.menu_access import require_menu_eager
from . import service
from .export import export_report
from .schemas import ReportQuery
from .images import with_images

router = APIRouter(prefix="/api/purchase-negotiation", tags=["采购议价"],
                   dependencies=[Depends(require_menu_eager("purchase_negotiation"))])

from .advice.router import router as advice_router
router.include_router(advice_router)
from .collaboration import router as collaboration_router
router.include_router(collaboration_router)


@router.get("/report")
def report(query: ReportQuery = Depends()):
    return with_images(service.report(query))


@router.get('/overview')
def overview(query: ReportQuery = Depends()):
    from .dashboard import overview as build_overview
    return with_images(build_overview(query))


@router.get("/export")
def export(query: ReportQuery = Depends()):
    result = service.report(query, paginate=False)
    name = f"采购议价{'全部数据' if query.scope == 'all' else 'Top清单'}_{result['start']}_{result['end']}.xlsx"
    return Response(export_report(result), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name), "Cache-Control": "no-store"})


@router.get('/product')
def product(sku: str = Query(min_length=1, max_length=255), currency: str = Query(max_length=20), query: ReportQuery = Depends()):
    if query.group == 'all':
        raise HTTPException(422, '请指定具体仓库查询产品关联，避免混合不同仓库的采购批次')
    data = service.report(query.model_copy(update={'keyword': sku, 'scope': 'all'}), paginate=False, skus=[sku])
    found = next((item for group in data['groups'] for item in group['items']
                  if item['sku'] == sku and item['currency'] == currency), None)
    if found is None:
        raise HTTPException(404, '筛选范围内未找到该产品')
    from .associations import links
    return with_images(dict(found, associations=links(found)))
