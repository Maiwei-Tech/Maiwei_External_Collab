"""External service key and Portal administrator credentials are separate."""
import hmac
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from auth.dependencies import require_admin
from database import get_db
from restock_board import purchase_actions
from restock_board.purchase_action_models import PurchaseTraceCache
from restock_board.purchase_tracking import query_trace, trace_failure
from . import clients, service
from .legacy import cached_trace
from .models import LogisticsAdminEvent, LogisticsCall, LogisticsClient
from .schemas import CacheInput, CacheInvalidate, ClientCreate, ClientUpdate, RotateKey, TraceInput, TraceResult

log = logging.getLogger(__name__)


class LogisticsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def safe(request):
            try:
                response = await handler(request)
            except RequestValidationError:
                
                raise HTTPException(422, '请求参数不完整或格式不正确') from None
            except SQLAlchemyError as error:
                log.warning('event=logistics_query.storage.unavailable error_type=%s', type(error).__name__)
                raise HTTPException(503, '物流查询存储暂不可用，请稍后核查已保存结果') from None
            response.headers['Cache-Control'] = 'no-store'
            return response
        return safe


router = APIRouter(prefix='/api/logistics-query', tags=['统一物流查询'], route_class=LogisticsRoute)
key_header = APIKeyHeader(name='X-Logistics-Service-Key', scheme_name='LogisticsServiceKey', auto_error=False)


def authenticate(key: str | None = Depends(key_header), db: Session = Depends(get_db)):
    return clients.authenticate(db, key)


def normalized(carrier, tracking):
    _, _, configured = purchase_actions.trace_config()
    code = purchase_actions.trace_carrier(carrier, configured)
    if not code:
        raise HTTPException(422, '承运商代码或别名未配置，不自动识别或增加请求次数')
    return code, tracking.strip().upper()


@router.post('/trace', response_model=TraceResult, response_model_exclude_unset=True,
             responses={202: {'model': TraceResult, 'description': '同一运单正在由其他请求查询'}})
def trace(body: TraceInput, response: Response, principal=Depends(authenticate), db: Session = Depends(get_db)):
    carrier, tracking = normalized(body.carrier, body.tracking)
    call_id = clients.begin_call(db, principal, carrier, tracking)
    def fetch():
        token, limit, _ = purchase_actions.trace_config()
        if not token or not limit:
            raise HTTPException(503, '请先配置物流查询Token和全站每日请求上限')
        service.charge(db, limit, client_id=principal.id, key_hash=principal.key_hash, call_id=call_id)
        phone = (body.receiver_tel.get_secret_value() if body.receiver_tel is not None else
                 os.getenv('PURCHASE_EXPRESS_RECEIVER_TEL') or os.getenv('EXPRESS_RECEIVER_TEL'))
        return query_trace(tracking=tracking, carrier=carrier, token=token, tel=phone)
    try:
        result = service.lookup(db, carrier, tracking, fetch, wait_seconds=0,
                                seed=lambda: cached_trace(tracking, carrier))
    except HTTPException as error:
        db.rollback()
        clients.finish_call(db, call_id, http_status=error.status_code)
        raise
    except Exception:
        db.rollback()
        clients.finish_call(db, call_id, trace_failure('internal'), http_status=503)
        raise HTTPException(503, '物流查询暂不可用，本次请求结果请稍后核查') from None
    status = 202 if result['status'] == 'running' else 200
    clients.finish_call(db, call_id, result, status)
    response.status_code = status
    if status == 202:
        response.headers['Retry-After'] = '2'
    return {**result, 'request_id': call_id, 'carrier': carrier, 'tracking': tracking}


@router.post('/clients', status_code=201)
def create_client(body: ClientCreate, user=Depends(require_admin), db: Session = Depends(get_db)):
    return clients.create_client(db, body, user.id)


@router.get('/clients')
def list_clients(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                 user=Depends(require_admin), db: Session = Depends(get_db)):
    query = db.query(LogisticsClient)
    return {'total': query.count(), 'items': [clients.client_view(row) for row in
        query.order_by(LogisticsClient.created_at.desc(), LogisticsClient.id).offset(offset).limit(limit)]}


@router.patch('/clients/{client_id}')
def update_client(client_id: str, body: ClientUpdate, user=Depends(require_admin), db: Session = Depends(get_db)):
    return clients.update_client(db, client_id, body, user.id)


@router.post('/clients/{client_id}/rotate-key')
def rotate_key(client_id: str, body: RotateKey, user=Depends(require_admin), db: Session = Depends(get_db)):
    return clients.rotate_key(db, client_id, body.version, user.id)


@router.get('/clients/{client_id}/calls')
def list_calls(client_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
               user=Depends(require_admin), db: Session = Depends(get_db)):
    if db.get(LogisticsClient, client_id) is None:
        raise HTTPException(404, '物流调用方不存在')
    query = db.query(LogisticsCall).filter_by(client_id=client_id)
    fields = ('id', 'carrier', 'tracking', 'status', 'source', 'provider_calls', 'http_status',
              'error_kind', 'queried_at', 'started_at', 'finished_at')
    return {'total': query.count(), 'items': [{k: getattr(row, k) for k in fields} for row in query.order_by(
        LogisticsCall.started_at.desc(), LogisticsCall.id).offset(offset).limit(limit)]}


def cache_version(cache):
    return clients.fingerprint([cache.key, cache.status, cache.queried_at.isoformat(),
                                cache.lease_id, cache.result, cache.last_error])


@router.post('/cache/inspect')
def inspect_cache(body: CacheInput, user=Depends(require_admin), db: Session = Depends(get_db)):
    carrier, tracking = normalized(body.carrier, body.tracking)
    key = service.identity(carrier, tracking)[0]
    cache = db.get(PurchaseTraceCache, key)
    if cache is None:
        raise HTTPException(404, '尚无该运单缓存')
    events = db.query(LogisticsAdminEvent).filter_by(cache_key=key).order_by(
        LogisticsAdminEvent.recorded_at.desc()).limit(20)
    return {'carrier': carrier, 'tracking': tracking, 'result': service.cached_result(cache),
            'version': cache_version(cache), 'events': [{'actor_id': e.actor_id, 'action': e.action,
                'recorded_at': e.recorded_at, 'payload': e.payload} for e in events]}


@router.post('/cache/invalidate')
def invalidate_cache(body: CacheInvalidate, user=Depends(require_admin), db: Session = Depends(get_db)):
    carrier, tracking = normalized(body.carrier, body.tracking)
    key = service.identity(carrier, tracking)[0]
    service.guard(db)
    cache = db.get(PurchaseTraceCache, key, populate_existing=True)
    if cache is None:
        raise HTTPException(404, '尚无该运单缓存')
    if not hmac.compare_digest(cache_version(cache), body.version):
        raise HTTPException(409, '物流结果已变化，请重新核对后更正')
    at = service.now(db)
    if cache.status == 'running' and service.reusable(cache, at):
        raise HTTPException(409, '该运单正在查询，请先读取完成结果')
    clients.event(db, user.id, 'cache_invalidated', cache_key=key, payload={'before': service.cached_result(cache)})
    cache.status, cache.signed_at = 'unavailable', None
    cache.last_error = {**trace_failure('admin_recheck'), 'queried_at': at.isoformat(sep=' ')}
    cache.retry_after, cache.lease_id, cache.lease_until = at, None, None
    db.commit()
    return {'status': 'unavailable', 'permanent': False, 'message': '已保留原记录，待下次查询重新核验'}
