"""网站后端直接调用库存计算模块；不经过内部 HTTP 或启动库存服务进程。

同步路由由 FastAPI 线程池执行。Linux 文件槽位允许最多两次取数，库存物流阶段仍单独串行；
门户会先释放鉴权/店铺授权所用数据库连接。审批计算仍留在 feishu-app1。
输入问题返回 422；配置、排队和上游异常返回安全的 503。
"""
from __future__ import annotations

import base64
from contextlib import nullcontext
from datetime import datetime
import logging
import re
import time
from typing import Any, Dict
from uuid import uuid4

from config import config
from stock_check import query_lock as _query_lock
from stock_check import settings as _settings
from stock_check.check_config import preflight
from stock_check.core import stock_engine as core
from stock_check.core import stock_weights
from stock_check.core.stock_lingxing import LingxingApiError, TOKEN_INVALID_CODES, is_rate_limited
from stock_check.core.stock_store_workbook import build_clean_workbook, download_filename
from stock_check.timing import operation_snapshot, request_timings

logger = logging.getLogger(__name__)

UNAVAILABLE = '库存查询暂时出错了，过几分钟再试；一直不行请联系数字化部。'
RATE_LIMITED = '领星库存接口持续繁忙，自动重试后仍未取到结果，请稍后再查。'


class EngineError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _configuration() -> dict:
    if not (config.get('stock_check') or {}).get('enabled'):
        raise EngineError(503, '查库存服务还没启用，请联系数字化部。')
    try:
        preflight()
        return _settings.load_config(portal_config=config)
    except (_settings.SettingsError, ImportError, OSError, ValueError) as exc:
        logger.error("event=stock_check.config.invalid error_type=%s", type(exc).__name__)
        raise EngineError(503, '查库存服务还没配置好，请联系数字化部。') from None


def configured() -> bool:
    try:
        _configuration()
    except EngineError:
        return False
    return True


def meta() -> Dict[str, Any]:
    """配置中的仓库规则和数量限制；不访问上游或采购数据库。"""
    return core.meta_payload(_configuration())


def _run(operation, call, requested_by, *, serialize=True) -> Dict[str, Any]:
    cfg = _configuration()
    request_id = uuid4().hex
    with request_timings(request_id) as record:
        try:
            with _query_lock.query_lock(cfg['data_dir']) if serialize else nullcontext():
                started = time.monotonic()
                body = call(cfg)
                if operation == 'plan':
                    
                    body = dict(body, items=[dict(item, image_url=None) for item in body.get('items') or []])
                body['seconds'] = round(time.monotonic() - started, 1)
        except core.sc.StockProblem as exc:
            raise EngineError(422, str(exc)) from None
        except _query_lock.QueryBusy:
            raise EngineError(503, '前面排队的查询太多，过几分钟再查。') from None
        except LingxingApiError as exc:
            code = str(exc.code) if type(exc.code) in (int, str) and re.fullmatch(r'[0-9]{1,10}', str(exc.code)) else 'unknown'
            endpoint = exc.endpoint if exc.endpoint in (
                'token', 'inventory_details', 'sellers', 'product_info', 'batch_products', 'warehouses') else 'other'
            limited = is_rate_limited(exc)
            category = 'rate_limited' if limited else 'token_invalid' if code in TOKEN_INVALID_CODES else 'business_error'
            logger.error("event=stock_check.query.failed request_id=%s operation=%s error_type=%s endpoint=%s code=%s category=%s",
                         request_id, operation, type(exc).__name__, endpoint, code, category)
            raise EngineError(503, RATE_LIMITED if limited else UNAVAILABLE) from None
        except Exception as exc:
            logger.error("event=stock_check.query.failed request_id=%s operation=%s error_type=%s",
                         request_id, operation, type(exc).__name__)
            raise EngineError(503, UNAVAILABLE) from None
        finally:
            logger.info("event=stock_check.query.timings request_id=%s operation=%s requested_by=%s stages=%s",
                        request_id, operation, core.sc._tag(requested_by),
                        {stage: round(seconds, 3) for stage, seconds in record['seconds'].items()})
            logger.info("event=stock_check.query.performance request_id=%s operation=%s measurements=%s",
                        request_id, operation, operation_snapshot(record))
    body['performance'] = operation_snapshot(record)
    body['request_id'] = request_id
    body['timings'] = {stage: round(seconds, 3) for stage, seconds in record['seconds'].items()}
    return body


def query(payload: Dict[str, Any], *, requested_by: str = '') -> Dict[str, Any]:
    """SKU 清单与整店查询共用计算，仅 SKU 来源不同。"""
    return _run('query', lambda cfg: core.stock_store.run_selection(payload, cfg,
        tracer_factory=lambda: _open_tracer(cfg), listing_fallback=True), requested_by)


def _open_tracer(cfg):
    
    from logistics_query.stock import PortalTracer
    return PortalTracer(cfg['apispace_token'], cfg['cache_path'], cfg['trace_phone'],
                        mapping_path=cfg.get('carrier_map') or None)


def query_links(payload: Dict[str, Any], *, requested_by: str = '') -> Dict[str, Any]:
    """Explicit approval lookup, with the existing egress, token and shared request limits."""
    from stock_check.core.stock_links import query as read_links
    return _run('links', lambda cfg: read_links(payload, cfg), requested_by)


def check_plan(content: bytes, file_name: str, *, requested_by: str = '',
               include_purchase_plans: bool = False) -> Dict[str, Any]:
    """检查上传的计划表，并返回补充库存列的 Excel。"""
    def run(cfg):
        from stock_check.core.stock_purchase_plans import PurchasePlanSnapshot, disabled_metadata, read_purchase_plans

        result = core.sc.check_plan(content, file_name, cfg, tracer_factory=lambda: _open_tracer(cfg),
                                    include_processing_reservations=True)
        body = core.plan_payload(result, cfg, include_signed=True)
        body['purchase_plans'] = disabled_metadata()
        if include_purchase_plans:
            sids = result.sid if isinstance(result.sid, list) else [result.sid] if result.sid else []
            skus = list(dict.fromkeys([item['sku'] for item in body['items']] +
                                     [part['sku'] for item in body['items'] for part in item.get('parts') or []]))
            try:
                snapshot = read_purchase_plans(core.sc.open_purchase_data(cfg), sids, list(result.wids), skus=skus)
            except Exception as error:
                
                logger.warning('event=stock_check.purchase_plans.unavailable error_type=%s', type(error).__name__)
                snapshot = PurchasePlanSnapshot(status='unavailable')
            snapshot.attach(body['items'])
            body['purchase_plans'] = snapshot.metadata()
        return body

    return _run('plan', run, requested_by)


def query_store(payload: Dict[str, Any], *, requested_by: str = '') -> Dict[str, Any]:
    """按授权店铺自动选择 SKU，返回可筛选和填写数量的同一结果。"""
    return _run('store', lambda cfg: core.stock_store.run_selection(payload, cfg,
        tracer_factory=lambda: _open_tracer(cfg)), requested_by)


def query_weights(payload: Dict[str, Any], *, requested_by: str = '') -> Dict[str, Any]:
    """毛重和包装尺寸只读同步产品库，不占库存查询槽位或调用领星。"""
    return _run('weights', lambda cfg: stock_weights.run_weights(payload, cfg), requested_by, serialize=False)


def export_plan(payload: Dict[str, Any], *, requested_by: str = '') -> Dict[str, Any]:
    """从编辑结果生成干净计划表；缺码时仅查编码，不重查库存或物流。"""
    if not (config.get('stock_check') or {}).get('enabled'):
        raise EngineError(503, '查库存服务还没启用，请联系数字化部。')
    try:
        preflight()
        items = payload['items']
        if any(row['planned'] > 0 and not all((row.get(key) or '').strip() for key in ('msku', 'fnsku'))
               for row in items):
            try:
                data = core.sc.open_purchase_data(_configuration())
                items = core.stock_store.export_listing_codes(data, payload['store'], items)
            except Exception as exc:
                
                logger.warning('event=stock_check.export.listing_unavailable error_type=%s', type(exc).__name__)
        content = build_clean_workbook(payload['store'], payload['shipper'], items)
    except core.sc.StockProblem as exc:
        raise EngineError(422, str(exc)) from None
    except Exception as exc:
        logger.error("event=stock_check.export.failed error_type=%s", type(exc).__name__)
        raise EngineError(503, UNAVAILABLE) from None
    logger.info("event=stock_check.export requested_by=%s rows=%d",
                core.sc._tag(requested_by), len(payload['items']))
    return {'file_name': download_filename(payload['store'], datetime.now(core.stock_store.CST).isoformat()),
            'file_b64': base64.b64encode(content).decode('ascii')}
