"""Maiwei procurement logistics: carrier-first queries with bounded recognition fallback."""
from stock_check.timing import observe, observed, timed
from stock_check.query_lock import batch_traces, trace_query_lock, trace_request_memo

from copy import deepcopy
import hashlib
import json
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent

BASE_URL = 'https://eolink.o.apispace.com/wlgj1/paidtobuy_api/'
CST = timezone(timedelta(hours=8))
SIGNED, SHIPPING, UNAVAILABLE = 'signed', 'shipping', 'unavailable'

NON_PARCEL_NUMBERS = ('', '不需要物流', '无需物流', '无物流')


def parcel_number(value):
    number = str(value or '').strip()
    return number if number not in NON_PARCEL_NUMBERS else None



CARRIER_GROUPS = {
    'STO': ('申通', '申通快递'), 'YTO': ('圆通', '圆通速递', '圆通快递'), 'ZTO': ('中通', '中通快递'),
    'YUNDA': ('韵达', '韵达快递', '韵达速递'), 'JT': ('极兔', '极兔速递', '极兔快递'), 'UC': ('优速', '优速快递', '优速达'),
    'ANE56': ('安能', '安能物流'), 'YMDD': ('壹米滴答', '壹米滴答快运'), 'ZTOKY': ('中通快运',), 'KYE': ('跨越速运',),
    'BESTQJT': ('百世', '百世物流', '百世快运'), 'EMS': ('邮政国内小包', '邮政电商标快'), 'YDKY': ('韵达快运',),
    'SF': ('顺丰速运', '顺丰快运'), 'JYM': ('加运美', '加运美快递', '加运美速递'), 'PADTF': ('平安达腾飞', '平安达腾飞快递'),
    'DBKD': ('德邦', '德邦快递'), 'JD': ('京东快递',), 'CP471906': ('顺心捷达',), 'SUTENG': ('速腾快递',),
    'CP449455': ('京广速递', '京广快递', '京广'),
}
_CODE_IN_NAME = re.compile(r'\(([A-Z][A-Z0-9]{1,23})\)\s*$', re.I)
_CODE = re.compile(r'[A-Z][A-Z0-9]{1,23}\Z')
CACHE_SECONDS = {SHIPPING: 3600, UNAVAILABLE: 600}
MAX_EVENTS = 50
MAX_TRACE_CODES = 3  
RESOLUTION_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS trace_cache (
    number TEXT PRIMARY KEY,
    carrier TEXT,
    status TEXT NOT NULL,
    signed_at TEXT,
    detail TEXT,
    queried_at REAL NOT NULL,
    events TEXT,
    request_key TEXT,
    resolution_version INTEGER NOT NULL DEFAULT 0
);
"""


def company_key(company):
    """Normalize spacing/case/full-width characters, preserving distinct company names."""
    return ''.join(unicodedata.normalize('NFKC', str(company or '')).split()).upper()


_BY_NAME = {company_key(name): code for code, names in CARRIER_GROUPS.items() for name in names}


def carrier_name(code):
    names = CARRIER_GROUPS.get(code or '')
    return max(names, key=len) if names else (code or '')


def carrier_code(company, overrides=None):
    name = company_key(company)
    match = _CODE_IN_NAME.search(name)
    bare = name[:match.start()] if match else name
    configured = overrides or {}
    chosen = configured.get(name) or configured.get(bare)
    if chosen:
        return chosen
    if match:
        return match.group(1).upper()
    if name in CARRIER_GROUPS or re.fullmatch(r'CP\d{4,12}', name):
        return name
    return _BY_NAME.get(name) or _BY_NAME.get(bare)


def _stamp(value=None):
    try:
        return datetime.fromtimestamp(time.time() if value is None else float(value), CST).isoformat(timespec='seconds')
    except (ValueError, TypeError, OverflowError, OSError):
        return ''


def _service_detail(payload):
    fields = []
    code = payload.get('code')
    if isinstance(code, (str, int)) and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', str(code)):
        fields.append('错误码 ' + str(code))
    message = payload.get('msg') or payload.get('message')
    if isinstance(message, str) and message.strip():
        fields.append('接口说明 ' + ' '.join(message.split())[:180])
    return ('；' + '；'.join(fields)) if fields else ''


def parse_trace(payload, now=None):
    now = now or datetime.now(CST)
    if not isinstance(payload, dict):
        return UNAVAILABLE, None, '返回格式不对'
    if payload.get('success') is not True:
        if str(payload.get('code')) == '602':
            return UNAVAILABLE, None, '要收件手机号'
        return UNAVAILABLE, None, '物流服务查询失败' + _service_detail(payload)
    trace = payload.get('logisticsTrace') or {}
    if not isinstance(trace, dict) or not trace.get('logisticsStatus'):
        return UNAVAILABLE, None, '没有轨迹状态' + _service_detail(payload)
    if trace.get('logisticsStatus') != 'SIGN':
        return SHIPPING, None, None
    times = []
    for event in trace.get('logisticsTraceDetailList') or []:
        if isinstance(event, dict) and event.get('logisticsStatus') == 'SIGN':
            try:
                at = datetime.fromtimestamp(float(event['time']) / 1000, CST)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if at <= now:
                times.append(at)
    return SIGNED, (min(times).isoformat() if times else None), None


def _failed(why):
    return {'status': UNAVAILABLE, 'signed_at': None, 'detail': why,
            'carrier': '', 'events': [], 'queried_at': _stamp()}


def parse_events(payload, now=None):
    now = now or datetime.now(CST)
    trace = payload.get('logisticsTrace') if isinstance(payload, dict) and payload.get('success') is True else None
    events = trace.get('logisticsTraceDetailList') if isinstance(trace, dict) else None
    result = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        desc = event.get('desc')
        if not isinstance(desc, str) or not desc.strip():
            continue
        at = ''
        try:
            value = datetime.fromtimestamp(float(event['time']) / 1000, CST)
            if value <= now:
                at = value.isoformat()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
        result.append({'time': at, 'desc': desc.strip()})
    result.sort(key=lambda e: e['time'], reverse=True)
    return result[:MAX_EVENTS]


class Tracer:
    """Paid queries are cached by number with validation of the carrier/phone context."""
    def __init__(self, token, cache_path, phone='', session=None, mapping_path=None):
        self._configure_provider(token, phone, session, mapping_path)
        self.path = Path(cache_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._open_cache()

    def _configure_provider(self, token, phone, session, mapping_path):
        self.token = token or ''
        self.phone = str(phone or '').strip()
        self.session = session or requests.Session()
        self.session.trust_env = False
        self.overrides, self.mapping_error = {}, ''
        self.mapping_path = Path(mapping_path) if mapping_path else ROOT / 'stock-trace-carriers.json'
        if self.mapping_path.is_file():
            try:
                values = json.loads(self.mapping_path.read_text(encoding='utf-8-sig'))
                if not isinstance(values, dict) or len(values) > 5000:
                    raise ValueError()
                for name, code in values.items():
                    if (not isinstance(name, str) or not name.strip() or len(name) > 120
                            or not isinstance(code, str) or not _CODE.fullmatch(code.strip().upper())):
                        raise ValueError()
                    key, code = company_key(name), code.strip().upper()
                    if key in self.overrides and self.overrides[key] != code:
                        raise ValueError()
                    self.overrides[key] = code
            except (OSError, UnicodeError, ValueError):
                self.mapping_error = '快递编码配置格式不正确，请检查 stock-trace-carriers.json'
    def _open_cache(self):
        memo = trace_request_memo()
        self._memo, self._pending = memo if memo is not None else {}, {}
        self._batching = batch_traces()
        self._phase = trace_query_lock(self.path.parent)
        self._phase_entered = False
        self._connection, self._closed = None, False
        try:
            with observe('trace_cache', 'connect'):
                self._connection = self._connect()
            self._connection.executescript(SCHEMA)
            self._connection.execute('BEGIN IMMEDIATE')
            try:
                columns = {row[1] for row in self._connection.execute('PRAGMA table_info(trace_cache)')}
                for name, declaration in (('events', 'TEXT'), ('request_key', 'TEXT'),
                                          ('resolution_version', 'INTEGER NOT NULL DEFAULT 0')):
                    if name not in columns:
                        self._connection.execute('ALTER TABLE trace_cache ADD COLUMN ' + name + ' ' + declaration)
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        except BaseException:
            if self._connection is not None:
                self._connection.close()
            self.session.close()
            raise
        self.calls = 0

    def _connect(self):
        return sqlite3.connect(self.path, timeout=30, isolation_level=None)

    @observed('trace_cache', 'read')
    def _cached(self, number):
        pending = self._pending.get(number)
        row = ((pending[2], pending[3], pending[4], pending[5], pending[1], pending[6], pending[7], pending[8])
               if pending else self._connection.execute(
                   'SELECT status,signed_at,detail,queried_at,carrier,events,request_key,resolution_version '
                   'FROM trace_cache WHERE number=?', (number,)).fetchone())
        if row is None:
            with observe('trace_cache', 'miss'):
                pass
            return None
        status, signed_at, detail, queried_at, carrier, events, request_key, version = row
        if status != SIGNED and time.time() - queried_at > CACHE_SECONDS.get(status, 0):
            with observe('trace_cache', 'expired'):
                pass
            return None
        refill = status == SIGNED and events is None
        try:
            events = json.loads(events) if events else []
        except ValueError:
            events = []
        return {'status': status, 'signed_at': signed_at, 'detail': detail, 'carrier': carrier or '',
                'events': events if isinstance(events, list) else [], 'refill': refill,
                'queried_at': _stamp(queried_at), '_request_key': request_key, '_version': version}

    @observed('trace_cache', 'write')
    def _store(self, number, carrier, result, request_key):
        events = (json.dumps(result['events'], ensure_ascii=False)
                  if result['status'] != UNAVAILABLE or result['events'] else None)
        self._pending[number] = (number, carrier, result['status'], result['signed_at'], result['detail'], time.time(),
                                 events, request_key, RESOLUTION_VERSION)
        if not self._batching:
            self.flush()

    def flush(self):
        """Only hold a write transaction while flushing; never during an HTTP request."""
        if not self._pending:
            return
        rows = list(self._pending.values())
        try:
            with observe('trace_cache', 'flush', rows=len(rows)):
                self._connection.execute('BEGIN IMMEDIATE')
                self._connection.executemany('INSERT OR REPLACE INTO trace_cache '
                    '(number,carrier,status,signed_at,detail,queried_at,events,request_key,resolution_version) '
                    'VALUES (?,?,?,?,?,?,?,?,?)', rows)
                self._connection.commit()
        except sqlite3.Error:
            
            try:
                self._connection.rollback()
            except sqlite3.Error:
                pass
        finally:
            self._pending.clear()

    def _post(self, endpoint, body):
        label = endpoint if endpoint in ('trace_search', 'mail_discern') else 'other'
        with observe('trace_http', label) as metric:
            response = self.session.post(BASE_URL + endpoint, json=body, timeout=15,
                                         headers={'X-APISpace-Token': self.token, 'Content-Type': 'application/json'})
            status = getattr(response, 'status_code', None)
            metric['http_error'] = int(isinstance(status, int) and status >= 400)
            response.raise_for_status()
            return response.json()

    def _identify(self, number):
        try:
            data = self._post('mail_discern', {'mailNo': number})
        except (requests.RequestException, ValueError):
            return [], '快递公司识别服务暂时不可用'
        companies = data.get('expressCompanyList') if isinstance(data, dict) and data.get('success') else None
        found, seen = [], set()
        for item in companies if isinstance(companies, list) else []:
            if not isinstance(item, dict):
                continue
            code = str(item.get('cpCode') or '').strip().upper()
            if not _CODE.fullmatch(code) or code in seen:
                continue
            name = str(item.get('companyName') or '').strip()[:120]
            found.append({'code': code, 'name': name})
            seen.add(code)
        return found, '' if found else '认不出快递公司'

    def _query(self, number, carrier):
        body = {'cpCode': carrier, 'mailNo': number}
        if self.phone:
            body['tel'] = self.phone
        try:
            self.calls += 1
            payload = self._post('trace_search', body)
            state, signed_at, detail = parse_trace(payload)
            if detail:
                for private in (self.token, self.phone):
                    if private:
                        detail = detail.replace(private, '[已隐藏]')
            return {'status': state, 'signed_at': signed_at, 'detail': detail,
                    'carrier': carrier, 'events': parse_events(payload), 'queried_at': _stamp()}
        except requests.Timeout:
            return _failed('物流服务超时') | {'carrier': carrier}
        except (requests.RequestException, ValueError):
            return _failed('物流服务出错') | {'carrier': carrier}

    def _matches_company(self, company, candidate):
        if not company:
            return True
        desired = carrier_code(company, self.overrides)
        if desired and desired == candidate['code']:
            return True
        name = company_key(company)
        suffix = _CODE_IN_NAME.search(name)
        bare = name[:suffix.start()] if suffix else name
        names = [candidate['name'], *CARRIER_GROUPS.get(candidate['code'], ())]
        return any(bare == company_key(other) for other in names if other)

    @timed('logistics')
    def lookup(self, number, company=''):
        if self._closed:
            raise RuntimeError('物流查询已关闭')
        number, company = parcel_number(number), str(company or '').strip()
        if not number:
            return _failed('没有快递单号')
        if self.mapping_error:
            return _failed(self.mapping_error)
        
        if not self._phase_entered:
            self._phase.__enter__()
            self._phase_entered = True
        desired = carrier_code(company, self.overrides)
        request_key = hashlib.sha256(json.dumps(
            [desired or company_key(company), desired or '', self.phone], ensure_ascii=False).encode()).hexdigest()
        key = (number, request_key, RESOLUTION_VERSION)
        with observe('trace_lookup', 'request'):
            pass
        memo = self._memo.get(key)
        if memo and (memo[1]['status'] == SIGNED or time.time() - memo[0] <= CACHE_SECONDS.get(memo[1]['status'], 0)):
            with observe('trace_lookup', 'memory_hit'), observe('trace_cache', 'hit'):
                return deepcopy(memo[1])
        with observe('trace_lookup', 'unique'):
            found = self._lookup(number, company, desired, request_key)
        
        queried_at = datetime.fromisoformat(found['queried_at']).timestamp() if found['queried_at'] else time.time()
        self._memo[key] = (queried_at, deepcopy(found))
        return found

    def _lookup(self, number, company, desired, request_key):
        cached = self._cached(number)
        if cached:
            same_context = cached['_version'] == RESOLUTION_VERSION and cached['_request_key'] == request_key
            legacy_ok = (cached['_version'] != RESOLUTION_VERSION and cached['status'] != UNAVAILABLE
                         and ((desired and cached['carrier'] == desired) or not company))
            if not same_context and not legacy_ok:
                with observe('trace_cache', 'context_miss'):
                    pass
                cached = None
        refill = cached.pop('refill') if cached else False
        if cached:
            with observe('trace_cache', 'refill' if refill else 'hit'):
                pass
        if cached:
            cached.pop('_request_key', None)
            cached.pop('_version', None)
        if cached and not refill:
            return cached
        if not self.token:
            return cached or _failed('没配物流查询令牌')
        primary = desired or (cached or {}).get('carrier')
        attempted, reasons = set(), []
        result = None
        if primary:
            attempted.add(primary)
            result = self._query(number, primary)
            if result['status'] != UNAVAILABLE:
                self._store(number, primary, result, request_key)
                return result
            if cached and cached['status'] == SIGNED:
                
                return cached
            reasons.append(primary + '：' + str(result['detail'] or '未取得有效状态'))
        candidates, identify_error = self._identify(number)
        if identify_error:
            reasons.append(identify_error)
        valid, conflicts = [], []
        for candidate in candidates:
            code = candidate['code']
            if code in attempted:
                continue
            if len(attempted) >= MAX_TRACE_CODES:
                reasons.append('识别候选较多，本次最多查询三个承运商编码，请核对快递公司')
                break
            attempted.add(code)
            found = self._query(number, code)
            if found['status'] == UNAVAILABLE:
                result = found
                reasons.append((candidate['name'] or code) + '(' + code + ')：'
                               + str(found['detail'] or '未取得有效状态'))
                continue
            if self._matches_company(company, candidate):
                valid.append(found)
                if company or len(candidates) == 1:
                    found['detail'] = '单号识别兜底，采用 ' + (candidate['name'] or code) + '(' + code + ')'
                    if reasons:
                        found['detail'] += '；原查询：' + '；'.join(reasons)
                    self._store(number, code, found, request_key)
                    return found
            else:
                conflicts.append((candidate, found))
        if not company and len(valid) == 1 and len(attempted) == len({c['code'] for c in candidates}):
            result = valid[0]
            result['detail'] = '多个识别候选中仅此承运商返回有效轨迹，采用 ' + result['carrier']
        elif not company and len(valid) > 1:
            result = _failed('单号在多个承运商返回有效轨迹，无法确定：'
                             + '、'.join(found['carrier'] for found in valid))
        elif conflicts:
            candidate, found = conflicts[0]
            state = '已签收' if found['status'] == SIGNED else '运输中/未签收'
            result = _failed('承运商不一致：采购填写 ' + company + '；识别为 '
                             + (candidate['name'] or candidate['code']) + '(' + candidate['code'] + ')'
                             + '，候选返回' + state + '，待核对；' + '；'.join(reasons))
            result.update(carrier=candidate['code'], events=found['events'])
        else:
            result = (result or _failed('未取得有效物流轨迹')).copy()
            result['detail'] = ('采购填写 ' + company + '；' if company else '') + '；'.join(reasons)
            if candidates:
                result['detail'] += '；识别候选：' + '、'.join(
                    (candidate['name'] or candidate['code']) + '(' + candidate['code'] + ')'
                    for candidate in candidates[:MAX_TRACE_CODES])
            result['detail'] = result['detail'] or '未取得有效物流轨迹'
        self._store(number, result.get('carrier') or '', result, request_key)
        return result

    def status(self, number, company=''):
        found = self.lookup(number, company)
        return found['status'], found['signed_at'], found['detail']

    def close(self):
        if self._closed:
            return
        try:
            self.flush()
        finally:
            self._closed = True
            try:
                self._connection.close()
            finally:
                try:
                    if self._phase_entered:
                        self._phase.__exit__(None, None, None)
                finally:
                    self.session.close()
