"""Adapt the inventory carrier-recognition flow to the shared Portal DB cache."""
from pathlib import Path

from restock_board.purchase_tracking import query_trace, trace_failure
from stock_check.core.stock_trace import Tracer, carrier_code, parcel_number, _failed
from stock_check.query_lock import trace_query_lock
from . import service
from .legacy import cached_trace


class PortalTracer(Tracer):
    def __init__(self, token, cache_path, phone='', session=None, mapping_path=None, *, session_factory=None):
        self._configure_provider(token, phone, session, mapping_path)
        self.path = Path(cache_path)
        self._phase, self._phase_entered = trace_query_lock(self.path.parent), False
        self._closed, self.calls = False, 0
        if session_factory is None:
            from database import SessionLocal
            session_factory = SessionLocal
        self._sessions = session_factory
        self._db = None

    def _cached(self, number):
        return None  

    def _store(self, number, carrier, result, request_key):
        pass

    def flush(self):
        pass  

    def _query(self, number, carrier):
        from restock_board.purchase_actions import trace_config
        _, limit, _ = trace_config()
        service.charge(self._db, limit)
        self.calls += 1
        result = query_trace(tracking=number, carrier=carrier, token=self.token,
                             tel=self.phone or None, session=self.session)
        return {**result, 'status': 'shipping' if result['status'] == 'not_confirmed' else result['status'],
                'detail': result.get('error_message'), 'carrier': carrier,
                'events': [{'time': e.get('time') or '', 'desc': e.get('description', '')}
                           for e in result.get('history', [])]}

    def lookup(self, number, company=''):
        if self._closed:
            raise RuntimeError('物流查询已关闭')
        number = parcel_number(number)
        if not number:
            return _failed('没有快递单号')
        number = number.upper()
        if self.mapping_error:
            return _failed(self.mapping_error)
        if self._sessions is None:
            return _failed('物流查询数据库未初始化')
        if not self._phase_entered:
            self._phase.__enter__()
            self._phase_entered = True
        desired = carrier_code(company, self.overrides)

        def fetch():
            found = self._lookup(number, company, desired, '')
            if (desired and found.get('carrier') and found['carrier'] != desired
                    and found['status'] != 'unavailable'):
                
                return trace_failure('identity_mismatch')
            status = {'shipping': 'not_confirmed'}.get(found['status'], found['status'])
            result = {'status': status, 'signed_at': found.get('signed_at'),
                      'sign_verified': found.get('sign_verified') is True,
                      'carrier': found.get('carrier'), 'detail': found.get('detail'),
                      'history': [{'time': e.get('time'), 'description': e.get('desc', '')}
                                  for e in found.get('events', [])]}
            if found.get('signed_detail'):
                result['signed_detail'] = found['signed_detail']
            if status == 'unavailable':
                kind = found.get('error_kind') or ('phone_verification' if '收件手机号' in str(found.get('detail')) else 'provider_error')
                result.update(trace_failure(kind))
            return result

        with self._sessions() as db:
            self._db = db
            try:
                result = service.lookup(db, desired or company, number, fetch,
                    seed=lambda: cached_trace(number.upper(), desired, self.path))
            finally:
                self._db = None
        status = {'not_confirmed': 'shipping', 'running': 'unavailable'}.get(result['status'], result['status'])
        return {'status': status, 'signed_at': result.get('signed_at'),
                'detail': result.get('detail') or result.get('error_message') or
                          ('该运单正在查询，请稍后读取结果' if result['status'] == 'running' else None),
                'carrier': result.get('carrier') or desired or '',
                'queried_at': result.get('queried_at'),
                'events': [{'time': e.get('time') or '', 'desc': e.get('description', '')}
                           for e in result.get('history', [])]}

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                if self._phase_entered:
                    self._phase.__exit__(None, None, None)
            finally:
                self.session.close()
