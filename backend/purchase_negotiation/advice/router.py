from urllib.parse import quote
from typing import Literal
from fastapi import APIRouter,Depends,Query
from fastapi.responses import Response
from auth.dependencies import get_current_user,require_admin
from . import service,storage
from .schemas import RunRequest,SettingsInput,FeedbackInput
from ..images import with_images

router=APIRouter(prefix='/advice',tags=['采购议价方案'])


def actor(user):return {'id':user.id,'name':getattr(user,'real_name',None) or user.username}


@router.get('/settings')
def settings():return service.settings()


@router.put('/settings')
def save_settings(body:SettingsInput,user=Depends(require_admin)):
    storage.save_settings(body.model_dump());return service.settings()


@router.post('/runs')
def create(body:RunRequest,user=Depends(get_current_user)):
    return service.create(body,actor(user))


@router.get('/runs')
def runs(page:int=Query(1,ge=1)):return service.runs(page)


@router.get('/preview')
def preview(query:RunRequest=Depends()):return with_images(service.preview(query))


@router.get('/runs/{identity}')
def run(identity:str):return service.public_run(storage.manifest(identity))


@router.post('/runs/{identity}/resume')
def resume(identity:str):return service.resume(identity)


@router.get('/runs/{identity}/items')
def items(identity:str,keyword:str=Query('',max_length=100),strategy:str=Query('',max_length=60),page:int=Query(1,ge=1),size:int=Query(50,ge=10,le=100),sort:Literal['priority','top_asc','top_desc','volume_delta','volume_growth']='priority',group:Literal['all','jingpu','puhuo','australia','shein']='all'):
    return with_images(service.report(identity,keyword,strategy,page,size,sort,group))


@router.get('/runs/{identity}/items/{item_id}')
def detail(identity:str,item_id:str):
    return with_images(service.detail(identity,item_id))


@router.post('/runs/{identity}/items/{item_id}/feedback')
def feedback(identity:str,item_id:str,body:FeedbackInput,user=Depends(get_current_user)):
    return service.feedback(identity,item_id,body,actor(user))


@router.get('/runs/{identity}/export')
def export(identity:str,sort:Literal['priority','top_asc','top_desc','volume_delta','volume_growth']='priority',group:Literal['all','jingpu','puhuo','australia','shein']='all'):
    return Response(service.export(identity,sort,group),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('采购议价方案_'+group+'_'+identity[:8]+'.xlsx'),'Cache-Control':'no-store'})
