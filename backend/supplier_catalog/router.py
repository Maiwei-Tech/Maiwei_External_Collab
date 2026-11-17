from fastapi import APIRouter,Depends,Query,BackgroundTasks
from fastapi.responses import Response
from portal.menu_access import require_menu_eager
from auth.dependencies import require_admin
from . import service,store
from urllib.parse import quote

router=APIRouter(prefix='/api/supplier-catalog',tags=['供应商分类库'],dependencies=[Depends(require_menu_eager('supplier_catalog'))])


def filters(keyword:str=Query('',max_length=255),category:str=Query('',max_length=100),
            purchase_state:str=Query('',max_length=100),activity:str=Query('',max_length=100),
            focus:str=Query('',max_length=100),confidence:str=Query('',max_length=20),
            abc:str=Query('',pattern='^[ABC]?$'),flag:str=Query('',max_length=100),erp_state:str=Query('',max_length=50)):
    return dict(keyword=keyword,category=category,purchase_state=purchase_state,activity=activity,
                focus=focus,confidence=confidence,abc=abc,flag=flag,erp_state=erp_state)


@router.get('/report')
def report(page:int=Query(1,ge=1),page_size:int=Query(50,ge=10,le=200),query:dict=Depends(filters)):
    return service.report(query,page,page_size)


@router.get('/summary')
def summary(query:dict=Depends(filters)):
    return service.summary(query)


@router.get('/status')
def status():
    from purchase_supplier_refresh.state import status as refresh_status
    return dict(store.status(),has_snapshot=store.db_path().exists(),auto_refresh=refresh_status('supplier_catalog'))


@router.get('/management')
def management(code:str=Query('',max_length=50),keyword:str=Query('',max_length=255),category:str=Query('',max_length=100),page:int=Query(1,ge=1)):
    from .management_read import report
    result=report(code,keyword,category,page)
    from purchase_negotiation.images import with_images
    result['items']=with_images({'items':result['items']})['items']
    return result


@router.get('/network')
def network(sku:str=Query(min_length=1,max_length=255),currency:str=Query('',max_length=20)):
    from .management_read import network as read_network
    result=read_network(sku,currency)
    from purchase_negotiation.images import with_images
    result['networks']=with_images({'items':result['networks']})['items']
    return result


@router.get('/management/export')
def management_export(code:str=Query('',max_length=50),keyword:str=Query('',max_length=255),category:str=Query('',max_length=100)):
    from .management_read import export as export_management
    return Response(export_management(code,keyword,category),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('供应商管理准备与关联依据.xlsx'),'Cache-Control':'no-store'})


@router.post('/refresh',dependencies=[Depends(require_admin)])
def refresh(tasks:BackgroundTasks):
    lock=store.acquire()
    tasks.add_task(store.rebuild,lock=lock)
    return store.status()


@router.get('/export')
def export(query:dict=Depends(filters)):
    return Response(service.export(query),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('供应商分类与依据.xlsx'),'Cache-Control':'no-store'})


@router.get('/database')
def database():
    with store.read_db():pass
    return Response(store.db_path().read_bytes(),media_type='application/vnd.sqlite3',
                    headers={'Content-Disposition':'attachment; filename=supplier_catalog.sqlite','Cache-Control':'no-store'})


@router.get('/supplier/{identity}')
def detail(identity:str,page:int=Query(1,ge=1),page_size:int=Query(20,ge=10,le=100),
           view:str=Query('all',pattern='^(all|products|purchases|quotes|exceptions)$'),keyword:str=Query('',max_length=255)):
    result=service.detail(identity,page,page_size,view=view,keyword=keyword)
    if view!='all':
        from purchase_negotiation.images import with_images
        result[view]=with_images({'items':result[view]})['items']
    return result
