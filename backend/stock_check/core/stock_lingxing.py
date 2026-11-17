"""领星只读查询：沿用固定代理、出口检查、签名与库存口径。"""

from stock_check.timing import observe, observed, timed
from stock_check.stock_limits import LimitTimeout, LimitUnavailable, coordinated_request
from stock_check.token_cache import TokenCache, cache_key

import base64
import hashlib
import json
import re
import time
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from os.path import commonprefix

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_DOMAIN = 'https://openapi.lingxing.com'
EGRESS_PROBE_URL = 'https://toolbox.lingxing.com/api/getIp'
TOKEN_PATH = '/api/auth-server/oauth/access-token'
INVENTORY_DETAILS = '/erp/sc/routing/data/local_inventory/inventoryDetails'
WAREHOUSE_LIST = '/erp/sc/data/local_inventory/warehouse'
SELLER_LIST = '/erp/sc/data/seller/lists'
PRODUCT_INFO = '/erp/sc/routing/data/local_inventory/productInfo'
BATCH_PRODUCT_INFO = '/erp/sc/routing/data/local_inventory/batchGetProductInfo'
PROCESS_PLAN_LIST = '/basicOpen/openapi/workOrder/processPlanList'
SHIPMENT_LIST = '/erp/sc/routing/storage/shipment/getInboundShipmentList'
SHIPMENT_DETAILS = '/erp/sc/routing/storage/shipment/getInboundShipmentListMwsDetailList'
PAGE = 800          
BULK_THRESHOLD = 40  
GROUP_PREFIX_LENGTH = 6
GROUP_MIN_SKUS = 3
GROUP_MAX_PAGES = 3
COMMON_SELLER = '0'



RATE_LIMITED_CODES = ('3001008',)

TOKEN_INVALID_CODES = ('2001003', '2001005')
_TOKEN_CACHE = TokenCache()
RATE_LIMIT_WAITS = (1, 2, 3, 5, 8, 10, 15, 20, 25, 30, 30, 30)  
RATE_LIMIT_WAIT_BUDGET = 180.0  
DEFAULT_TIMEOUT = (5, 60)
PROCESSING_WAIT_BUDGET = 20.0  
COMBO_SUPPLY_WAIT_BUDGET = 120.0  
READ_RETRY = Retry(total=3, connect=3, read=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
                   allowed_methods=None, raise_on_status=False)
_IP_RE = re.compile(r'\b(\d{1,3}(?:\.\d{1,3}){3})\b')


class LingxingError(Exception):
    """隧道、出口或接口出错；可以直接打日志。按可重试处理。"""


class InventoryGroupTooWide(LingxingError):
    """前缀命中范围超过试读预算；丢弃本组数据，改用完整的逐 SKU 查询。"""


class LingxingApiError(LingxingError):
    def __init__(self, code, msg, *, endpoint=None):
        super().__init__('领星错误 code=%s msg=%s' % (code, msg))
        self.code, self.msg = code, msg
        self.endpoint = endpoint


def is_rate_limited(error):
    """只识别明确的频率错误；其他 103 仍是普通业务错误。"""
    return isinstance(error, LingxingApiError) and (
        str(error.code) in RATE_LIMITED_CODES or
        str(error.code) == '103' and str(error.msg or '').startswith('请求过于频繁'))




def _stringify(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return str(value)


def build_sign_payload(params):
    parts = []
    for key in sorted(params):
        rendered = _stringify(params[key])
        if rendered != '':
            parts.append('%s=%s' % (key, rendered))
    return '&'.join(parts)


def generate_sign(params, app_id):
    """MD5 转大写 → AES-ECB（key = appId）→ base64；requests 负责 URL 编码一次。"""
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad

    digest = hashlib.md5(build_sign_payload(params).encode()).hexdigest().upper()
    key = app_id.encode()
    key = key[:32] if len(key) >= 32 else key[:24] if len(key) >= 24 else key[:16]
    encrypted = AES.new(key, AES.MODE_ECB).encrypt(pad(digest.encode(), AES.block_size, style='pkcs7'))
    return base64.b64encode(encrypted).decode()


def _request_label(path):
    
    return {TOKEN_PATH: 'token', INVENTORY_DETAILS: 'inventory_details',
            SELLER_LIST: 'sellers', PRODUCT_INFO: 'product_info',
            BATCH_PRODUCT_INFO: 'batch_products', WAREHOUSE_LIST: 'warehouses',
            PROCESS_PLAN_LIST: 'processing_plans', SHIPMENT_LIST: 'shipment_orders',
            SHIPMENT_DETAILS: 'shipment_details'}.get(path, 'other')


def _response_counts(response):
    status = getattr(response, 'status_code', None)
    history = getattr(getattr(getattr(response, 'raw', None), 'retries', None), 'history', ())
    values = {'http_error': int(isinstance(status, int) and status >= 400),
              'http_retries': len(history) if isinstance(history, (list, tuple)) else 0}
    content = getattr(response, 'content', None)
    if isinstance(content, bytes):
        values['response_bytes'] = len(content)
    return values




class _TimeoutSession(requests.Session):
    """requests 默认没有超时；隧道一断就会永远挂着。"""

    def request(self, method, url, **kwargs):
        if kwargs.get('timeout') is None:
            kwargs['timeout'] = DEFAULT_TIMEOUT
        return super().request(method, url, **kwargs)

    def send(self, request, **kwargs):
        if kwargs.get('timeout') is None:
            kwargs['timeout'] = DEFAULT_TIMEOUT
        return super().send(request, **kwargs)


def build_session(proxy):
    """只走隧道的会话：不读系统代理、不直连。socks5h 让域名在云服务器上解析（lxgw 的 permitopen 要求）。"""
    if not str(proxy or '').startswith(('socks5h://', 'socks5://')):
        raise LingxingError('领星代理地址不对（应为 socks5h://127.0.0.1:1080 这种）。')
    session = _TimeoutSession()
    session.trust_env = False
    session.proxies = {'http': proxy, 'https': proxy}
    adapter = HTTPAdapter(max_retries=READ_RETRY, pool_connections=4, pool_maxsize=8)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    return session


def parse_egress_ip(payload):
    """真实返回：{"code":1,"data":"真实的Ip是: 192.0.2.1","success":true}。"""
    match = _IP_RE.search(str(payload.get('data', '')) if isinstance(payload, dict) else '')
    if not match:
        raise LingxingError('出口检查没有返回 IP。')
    return match.group(1)


@observed('lingxing_http', 'egress_probe')
def assert_egress(session, expected):
    try:
        response = session.get(EGRESS_PROBE_URL)
        response.raise_for_status()
        actual = parse_egress_ip(response.json())
    except requests.RequestException as exc:
        raise LingxingError('出口检查请求失败（%s），领星隧道可能不通：systemctl status lx-tunnel' % type(exc).__name__) from None
    except ValueError:
        raise LingxingError('出口检查返回的内容无法识别。') from None
    if actual != expected:
        raise LingxingError('出口 IP 不对：领星看到 %s，应该是 %s。1080 端口可能被别的代理占了。' % (actual, expected))
    return actual




class Lingxing:
    """一个走隧道、查过出口、拿到令牌的会话；每个任务新建一个，用完 close()。"""

    @timed('inventory')
    def __init__(self, app_id, app_secret, proxy, expected_egress='192.0.2.1', *, limit_directory=None):
        if not app_id or not app_secret:
            raise LingxingError('没有配置领星 AppID / AppSecret（网站库存私有环境）。')
        if limit_directory is not None and not str(limit_directory).strip():
            raise LingxingError('领星共享限流目录不能为空。')
        self._limit_directory = limit_directory
        self.throttled = 0   
        self._rate_budget_active = False
        self._rate_wait_spent = 0.0
        self._rate_wait_exhausted = False
        self._last_rate_error = None
        self._rate_delay = None
        self.session = build_session(proxy)
        try:
            if expected_egress:
                assert_egress(self.session, expected_egress)
            self.app_id = app_id
            self._app_secret = app_secret
            self._token_key = cache_key(app_id, app_secret, proxy, expected_egress)
            self.token = self._get_token()
        except BaseException:
            self.session.close()
            raise

    def close(self):
        self.session.close()
        for name in ('_processing_session', '_shipment_session', '_combo_supply_session'):
            optional = getattr(self, name, None)
            if optional is not None:
                optional.close()

    def _json(self, response):
        try:
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            raise LingxingError('领星请求失败（%s）。' % type(exc).__name__) from None
        except ValueError:
            raise LingxingError('领星返回的内容不是 JSON。') from None

    def _fetch_token(self, app_secret):
        try:
            with ExitStack() as stack:
                self._enter_request(stack, TOKEN_PATH)
                return self._fetch_token_unlocked(app_secret)
        except LimitTimeout as exc:
            self._raise_limit_timeout(exc)
        except LimitUnavailable as exc:
            raise LingxingError(str(exc)) from None

    def _remaining_rate_budget(self):
        if getattr(self, '_rate_wait_exhausted', False):
            return 0.0
        return max(0.0, RATE_LIMIT_WAIT_BUDGET - getattr(self, '_rate_wait_spent', 0.0))

    def _enter_request(self, stack, path):
        active = getattr(self, '_rate_budget_active', False)
        options = {'timeout': self._remaining_rate_budget()} if active else {}
        directory = getattr(self, '_limit_directory', None)
        if directory is not None:
            options['directory'] = directory
        with observe('lingxing_limit', _request_label(path)):
            permit = stack.enter_context(coordinated_request(self.app_id, path, **options))
        
        if active:
            self._rate_wait_spent = getattr(self, '_rate_wait_spent', 0.0) + getattr(permit, 'waited', 0.0)
        return permit

    def _raise_limit_timeout(self, error):
        previous = getattr(self, '_last_rate_error', None)
        if previous is not None:
            
            self._rate_wait_exhausted = True
            raise previous from None
        raise LingxingError(str(error)) from None

    def _get_token(self, rejected_token=None):
        return _TOKEN_CACHE.get(self._token_key, lambda: self._fetch_token(self._app_secret),
                                rejected_token=rejected_token)

    def _fetch_token_unlocked(self, app_secret):
        with observe('lingxing_http', 'token') as metric:
            try:
                response = self.session.post(API_DOMAIN + TOKEN_PATH, data={'appId': self.app_id, 'appSecret': app_secret})
                metric.update(_response_counts(response))
                body = self._json(response)
            except requests.RequestException as exc:
                raise LingxingError('领星取令牌失败（%s）。' % type(exc).__name__) from None
        data = body.get('data') or body if isinstance(body, dict) else {}
        if not isinstance(data, dict) or not data.get('access_token'):
            raise LingxingApiError(body.get('code') if isinstance(body, dict) else None,
                                   (body.get('msg') or body.get('message')) if isinstance(body, dict) else None,
                                   endpoint='token')
        return data['access_token'], data.get('expires_in')

    def _call_once(self, path, biz, method='POST'):
        try:
            with ExitStack() as stack:
                permit = self._enter_request(stack, path)
                try:
                    return self._call_unlocked(path, biz, method)
                except LingxingApiError as exc:
                    delay = getattr(self, '_rate_delay', None)
                    if is_rate_limited(exc) and permit is not None:
                        
                        
                        permit.defer(delay if delay is not None else RATE_LIMIT_WAITS[-1])
                    raise
        except LimitTimeout as exc:
            self._raise_limit_timeout(exc)
        except LimitUnavailable as exc:
            raise LingxingError(str(exc)) from None

    def _call_unlocked(self, path, biz, method='POST', *, session=None, timeout=None):
        public = {'access_token': self.token, 'app_key': self.app_id, 'timestamp': int(time.time())}
        query = {**public, 'sign': generate_sign({**public, **biz}, self.app_id)}
        session = session if session is not None else self.session
        options = {'timeout': timeout} if timeout is not None else {}
        with observe('lingxing_http', _request_label(path),
                     sku_count=len(biz.get('skus') or []) + int(bool(biz.get('sku')))) as metric:
            try:
                if method == 'GET':
                    response = session.get(API_DOMAIN + path, params={**query, **biz}, **options)
                else:
                    response = session.post(API_DOMAIN + path, params=query, json=biz,
                                            headers={'Content-Type': 'application/json'}, **options)
                metric.update(_response_counts(response))
                with observe('lingxing_parse', _request_label(path)):
                    body = self._json(response)
                if isinstance(body, dict):
                    metric['business_error'] = int(body.get('code') not in (0, '0', None))
                if isinstance(body, dict) and isinstance(body.get('data'), list):
                    metric['rows'] = len(body['data'])
            except requests.RequestException as exc:
                metric.update(connect_timeout=int(isinstance(exc, requests.ConnectTimeout)),
                              read_timeout=int(isinstance(exc, requests.ReadTimeout)),
                              connection_error=int(isinstance(exc, requests.ConnectionError)))
                raise LingxingError('领星请求失败（%s）。' % type(exc).__name__) from None
        if not isinstance(body, dict):
            raise LingxingError('领星返回的内容无法识别。')
        if body.get('code') not in (0, '0', None):
            raise LingxingApiError(body.get('code'), body.get('msg') or body.get('message'),
                                   endpoint=_request_label(path))
        return body

    @timed('inventory')
    def call(self, path, method='POST', *, _combo_supply=False, **biz):
        if path == PROCESS_PLAN_LIST:
            if _combo_supply:
                return self._call_optional(path, biz, 'combo_supply')
            return self._call_processing(biz)
        if path in (SHIPMENT_LIST, SHIPMENT_DETAILS):
            return self._call_optional(path, biz, 'shipment')
        
        rate_errors, other_errors = 0, 0
        token_refreshed = False
        for attempt in range(len(RATE_LIMIT_WAITS) + 1):
            self._rate_delay = RATE_LIMIT_WAITS[rate_errors] if rate_errors < len(RATE_LIMIT_WAITS) else None
            rejected_token = getattr(self, 'token', None)
            try:
                return self._call_once(path, biz, method)
            except LingxingApiError as exc:
                if exc.endpoint is None:
                    exc.endpoint = _request_label(path)
                last_attempt = attempt == len(RATE_LIMIT_WAITS)
                if str(exc.code) in TOKEN_INVALID_CODES:
                    if token_refreshed or last_attempt:
                        _TOKEN_CACHE.discard(self._token_key, rejected_token)
                        raise
                    self.token = self._get_token(rejected_token=rejected_token)
                    token_refreshed = True
                    continue
                if is_rate_limited(exc):
                    self._last_rate_error = exc
                    self._rate_budget_active = True
                    wait = self._rate_delay
                    if (getattr(self, '_rate_wait_exhausted', False) or last_attempt or
                            wait is None or wait > self._remaining_rate_budget()):
                        raise
                    self.throttled = getattr(self, 'throttled', 0) + 1
                    rate_errors += 1
                    print('[STOCK] 领星接口繁忙，%d 秒后重试' % wait)
                    with observe('lingxing_backoff', _request_label(path), rate_limit=1,
                                 wait_seconds=wait):
                        started = time.monotonic()
                        time.sleep(wait)
                        
                        self._rate_wait_spent = getattr(self, '_rate_wait_spent', 0.0) + max(
                            wait, time.monotonic() - started)
                    continue
                other_errors += 1
                if other_errors >= 3 or last_attempt:
                    raise
                with observe('lingxing_backoff', _request_label(path), business_error=1):
                    time.sleep(other_errors)

    def _call_processing(self, biz):
        """可选的加工提示独立有界；复用令牌/共享互斥，不占用主库存恢复预算。"""
        return self._call_optional(PROCESS_PLAN_LIST, biz, 'processing')

    def _call_optional(self, path, biz, kind):
        """组合归属完整分页用独立120秒；加工提示/发货追溯各20秒，均不自动重试HTTP。"""
        deadline_key, session_key = '_' + kind + '_deadline', '_' + kind + '_session'
        if not hasattr(self, deadline_key):
            budget = COMBO_SUPPLY_WAIT_BUDGET if kind == 'combo_supply' else PROCESSING_WAIT_BUDGET
            setattr(self, deadline_key, time.monotonic() + budget)
        if not hasattr(self, session_key):
            session = _TimeoutSession()
            session.trust_env = False
            session.proxies = dict(self.session.proxies)
            session.mount('https://', HTTPAdapter(max_retries=0))
            setattr(self, session_key, session)
        deadline, session = getattr(self, deadline_key), getattr(self, session_key)
        label = _request_label(path)
        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LingxingError('可选明细核验暂未完成。')
            options = {'timeout': remaining}
            if getattr(self, '_limit_directory', None) is not None:
                options['directory'] = self._limit_directory
            try:
                with ExitStack() as stack:
                    with observe('lingxing_limit', label):
                        permit = stack.enter_context(coordinated_request(self.app_id, path, **options))
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LingxingError('可选明细核验暂未完成。')
                    try:
                        return self._call_unlocked(path, biz,
                            session=session,
                            timeout=(min(3.0, remaining / 2), min(8.0, remaining / 2)))
                    except LingxingApiError as error:
                        if is_rate_limited(error):
                            permit.defer(1.0)
                        raise
            except (LimitTimeout, LimitUnavailable):
                raise LingxingError('可选明细接口繁忙，暂未完成核验。') from None
            except LingxingApiError as error:
                
                if not is_rate_limited(error) or attempt or deadline - time.monotonic() < 1:
                    raise
                with observe('lingxing_backoff', label, rate_limit=1, wait_seconds=1):
                    time.sleep(1)

    def shipment_orders(self, skus, *, max_records=600):
        """只读未发货单，按SKU精确批查；实际总数在data.total，不采用顶层total=0。"""
        wanted, orders = list(dict.fromkeys(skus)), {}
        for start in range(0, len(wanted), 100):
            search = [{'search_field': 'sku', 'search_value': wanted[start:start + 100]}]
            for status in (-1, 0):
                offset, total, seen = 0, None, set()
                while True:
                    body = self.call(SHIPMENT_LIST, senior_search_list=search, status=status,
                                     is_delete=0, offset=offset, length=200)
                    data = body.get('data')
                    page, count = (data.get('list'), data.get('total')) if isinstance(data, dict) else (None, None)
                    if (not isinstance(page, list) or isinstance(count, bool)
                            or not re.fullmatch(r'[0-9]+', str(count))):
                        raise LingxingError('发货单分页格式不完整。')
                    count = int(count)
                    if count > max_records or total is not None and total != count:
                        raise LingxingError('发货单范围过大或读取期间发生变化。')
                    total = count
                    if len(page) != min(200, total - offset):
                        raise LingxingError('发货单分页未完整返回。')
                    for order in page:
                        key = order.get('shipment_sn') if isinstance(order, dict) else None
                        if not isinstance(key, str) or not key.strip() or key in seen:
                            raise LingxingError('发货单分页记录重复或不完整。')
                        seen.add(key)
                        orders[key] = order
                    if len(orders) > max_records:
                        raise LingxingError('发货单追溯数量超限。')
                    offset += len(page)
                    if offset == total:
                        break
        details = []
        names = list(orders)
        for start in range(0, len(names), 50):
            group = names[start:start + 50]
            page = self.call(SHIPMENT_DETAILS, shipment_sn_arr=group).get('data')
            if (not isinstance(page, list) or len(page) != len(group)
                    or {row.get('shipment_sn') for row in page if isinstance(row, dict)} != set(group)):
                raise LingxingError('发货单详情未查全。')
            details.extend(page)
        return details

    def inventory_rows(self, **biz):
        """inventoryDetails 全部分页。"""
        rows, offset, highest_total = [], 0, 0
        while True:
            body = self.call(INVENTORY_DETAILS, offset=offset, length=PAGE, **biz)
            page, raw_total = body.get('data'), body.get('total')
            if (not isinstance(page, list) or any(not isinstance(row, dict) for row in page)
                    or isinstance(raw_total, bool)
                    or not re.fullmatch(r'[0-9]+', str(raw_total))):
                raise LingxingError('库存查询返回格式不完整，已停止。')
            highest_total = max(highest_total, int(raw_total))
            if len(page) != min(PAGE, max(0, highest_total - offset)):
                raise LingxingError('库存分页没有完整返回，已停止。')
            rows.extend(page)
            offset += PAGE
            if offset >= highest_total:
                return rows
            if offset > 200_000:
                raise LingxingError('库存明细超过 20 万行仍未翻完，已停止。')

    def inventory_rows_prefix(self, wid, prefix, max_pages):
        """有界、完整的模糊前缀读取；不能把半组数据当成实时库存。"""
        rows, offset, highest_total = [], 0, 0
        for _ in range(max_pages):
            with observe('inventory_prefix', 'page') as metric:
                body = self.call(INVENTORY_DETAILS, wid=wid, sku=prefix, offset=offset, length=PAGE)
                page, raw_total = body.get('data'), body.get('total')
                if (not isinstance(page, list) or any(not isinstance(row, dict) for row in page)
                        or isinstance(raw_total, bool)
                        or not re.fullmatch(r'[0-9]+', str(raw_total))):
                    raise LingxingError('库存前缀查询返回格式不完整，已停止。')
                total = int(raw_total)
                highest_total = max(highest_total, total)
                metric['rows'] = len(page)
                if offset == 0:
                    metric['declared_rows'] = total
                if highest_total > max_pages * PAGE:
                    raise InventoryGroupTooWide('库存前缀范围较大，改用逐 SKU 查询。')
                if len(page) != min(PAGE, max(0, highest_total - offset)):
                    raise LingxingError('库存前缀分页没有完整返回，已停止。')
                rows.extend(page)
                offset += PAGE
                if offset >= highest_total:
                    return rows
        raise InventoryGroupTooWide('库存前缀页数较多，改用逐 SKU 查询。')

    def inventory_rows_grouped(self, requested):
        """显式 SKU 范围按安全共同前缀合并；仍只计各 SKU 原本需要的仓库。"""
        rows = {wid: [] for wid in requested}
        by_sku, buckets = _inventory_groups(requested)

        def accept(values, members):
            for row in values:
                sku, wid = row.get('sku'), str(row.get('wid'))
                if sku in members and wid in by_sku[sku]:
                    rows[wid].append(row)

        def exact(skus):
            for sku in skus:
                accept(self.inventory_rows(wid=','.join(by_sku[sku]), sku=sku), {sku})

        for (safe, _), skus in buckets.items():
            if not safe or len(skus) < GROUP_MIN_SKUS:
                exact(skus)
                continue
            
            prefix = re.match(r'[A-Za-z0-9]+', commonprefix(skus)).group()
            wids = list(dict.fromkeys(wid for sku in skus for wid in by_sku[sku]))
            with observe('inventory_group', 'fetch', target_skus=len(skus), warehouses=len(wids)) as metric:
                try:
                    values = self.inventory_rows_prefix(','.join(wids), prefix,
                                                        min(GROUP_MAX_PAGES, len(skus) - 1))
                except InventoryGroupTooWide:
                    metric['fallback'] = 1
                    exact(skus)
                else:
                    metric['success'] = 1
                    accept(values, set(skus))
        return rows

    def sellers(self):
        """店铺列表（sid、name…）；GET 接口，参数放 query。"""
        return self.call(SELLER_LIST, method='GET').get('data') or []

    def processing_plans(self, *, ptp_sns=None, skus=None, created_from=None, created_to=None, max_records=2000):
        """只读、有界完整分页；官方仅提供创建日期，不能假称更新时间增量。"""
        biz = {}
        if ptp_sns is not None:
            if not ptp_sns:
                return []
            biz['senior_search_list'] = [{'search_field': 'ptp_sn', 'search_value': list(ptp_sns)}]
        if skus is not None:
            if not skus:
                return []
            if ptp_sns is not None:
                raise ValueError('加工计划编号和组合 SKU 不能同时筛选')
            biz['senior_search_list'] = [{'search_field': 'sku', 'search_value': list(skus)}]
        if created_from is not None:
            biz.update(search_time_key='gmt_create', search_time_start=created_from,
                       search_time_end=created_to)
        rows, total, seen = [], None, set()
        
        options = {'_combo_supply': True} if skus is not None else {}
        while True:
            body = self.call(PROCESS_PLAN_LIST, offset=len(rows), length=200, **options, **biz)
            page, count = body.get('data'), body.get('total')
            if (not isinstance(page, list) or isinstance(count, bool)
                    or not re.fullmatch(r'[0-9]+', str(count))):
                raise LingxingError('加工计划分页格式不完整。')
            count = int(count)
            if count > max_records or total is not None and total != count:
                raise LingxingError('加工计划范围过大或读取期间发生变化。')
            total = count
            if len(page) != min(200, total - len(rows)):
                raise LingxingError('加工计划分页未完整返回。')
            for plan in page:
                key = plan.get('ptp_sn') if isinstance(plan, dict) else None
                if not isinstance(key, str) or not key or key in seen:
                    raise LingxingError('加工计划分页记录重复或不完整。')
                seen.add(key)
            rows.extend(page)
            if len(rows) == total:
                return rows

    def combo_parts(self, sku):
        """See the collaboration README for environment and data scope."""
        data = self.call(PRODUCT_INFO, sku=sku).get('data') or {}
        if str(data.get('is_combo')) != '1':
            return []
        parts = []
        for item in data.get('combo_product_list') or []:
            child = str(item.get('sku') or '').strip()
            if child:
                parts.append((child, max(1, _num(item.get('quantity')) or 1)))
        return parts

    def batch_products(self, skus):
        """按官方接口每批最多 100 个 SKU 查产品，供整店查询缓存组合配方。"""
        wanted = list(dict.fromkeys(skus))
        products, wanted_set = {}, set(wanted)
        for start in range(0, len(wanted), 100):
            page = self.call(BATCH_PRODUCT_INFO, skus=wanted[start:start + 100]).get('data') or []
            if not isinstance(page, list):
                raise LingxingError('批量产品资料返回格式不对。')
            for product in page:
                if isinstance(product, dict) and product.get('sku') in wanted_set:
                    products[product['sku']] = product
        return products

    def warehouses(self, kind=1):
        """仓库列表（kind：1 本地仓、3 海外仓、4 亚马逊平台仓、6 AWD）。"""
        return self.call(WAREHOUSE_LIST, type=kind, offset=0, length=1000).get('data') or []


def inventory_rows_for(lingxing, wid, skus, *, force_targeted=False):
    """小列表逐 SKU，多则整仓；数据库选出的整店候选强制逐 SKU 核实。"""
    wanted = list(dict.fromkeys(skus))   
    if len(wanted) > BULK_THRESHOLD and not force_targeted:
        return lingxing.inventory_rows(wid=str(wid))
    rows = []
    for sku in wanted:
        
        rows += [row for row in lingxing.inventory_rows(wid=str(wid), sku=sku) if row.get('sku') == sku]
    return rows


def _inventory_groups(requested):
    by_sku, buckets = defaultdict(list), defaultdict(list)
    for wid, skus in requested.items():
        for sku in skus:
            by_sku[sku].append(wid)
    for sku in by_sku:
        prefix = sku[:GROUP_PREFIX_LENGTH]
        safe = (len(prefix) == GROUP_PREFIX_LENGTH and prefix.isascii()
                and prefix.isalnum() and any(char.isalpha() for char in prefix))
        buckets[(safe, prefix if safe else sku)].append(sku)
    return by_sku, buckets


def inventory_rows_by_warehouse(lingxing, requested, *, force_targeted=False, prefer_grouped=False):
    """同 SKU 跨所需仓一次查全分页；按真实 wid 分回快照，不混入其他仓。"""
    wanted = {str(wid): list(dict.fromkeys(skus)) for wid, skus in requested.items()}
    grouped = getattr(lingxing, 'inventory_rows_grouped', None)
    if prefer_grouped and not force_targeted:
        _, buckets = _inventory_groups(wanted)
        ungrouped = {sku for (safe, _), skus in buckets.items() for sku in skus
                     if not safe or len(skus) < GROUP_MIN_SKUS}
        
        prefer_grouped = not any(sum(sku in ungrouped for sku in skus) > BULK_THRESHOLD
                                 for skus in wanted.values())
    if (force_targeted or prefer_grouped) and callable(grouped):
        return grouped(wanted)
    rows = {wid: [] for wid in wanted}
    by_sku = defaultdict(list)
    for wid, skus in wanted.items():
        if len(skus) > BULK_THRESHOLD and not force_targeted:
            
            rows[wid] = [row for row in inventory_rows_for(lingxing, wid, skus)
                         if str(row.get('wid')) == wid]
        else:
            for sku in skus:
                by_sku[sku].append(wid)
    for sku, wids in by_sku.items():
        for row in lingxing.inventory_rows(wid=','.join(wids), sku=sku):
            wid = str(row.get('wid'))
            if row.get('sku') == sku and wid in wids:
                rows[wid].append(row)
    return rows




@dataclass(frozen=True)
class Stock:
    available: int
    transit: int
    known: bool   
    locked: int = 0   


def _num(value):
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def seller_scope(sid):
    """单店或多店归属集合；公共量由调用者加入一次。"""
    values = sid if isinstance(sid, (list, tuple, set, frozenset)) else [sid]
    return {str(value).strip() for value in values if value is not None and str(value).strip()}


def stock_for(rows, wid, sid, skus):
    """所选店铺＋公共：同一公共库存行只处理一次；空范围只算公共。"""
    wid = str(wid)
    wanted = {COMMON_SELLER} | seller_scope(sid)
    available, transit, locked, seen = defaultdict(int), defaultdict(int), defaultdict(int), set()
    for row in rows:
        if str(row.get('wid')) != wid:
            continue
        sku = row.get('sku')
        seen.add(sku)
        if str(row.get('seller_id')) not in wanted:
            continue   
        available[sku] += _num(row.get('product_valid_num'))
        transit[sku] += _num(row.get('quantity_receive'))
        locked[sku] += _num(row.get('product_lock_num'))
    return {sku: Stock(available[sku], transit[sku], sku in seen, locked[sku]) for sku in skus}


def inventory_sources_for(rows, wid, sid, skus):
    """复用库存行稀疏保留归属；缺失店铺的零量仅在最终门户回包时补齐。"""
    owners = {COMMON_SELLER} | seller_scope(sid)
    result = {sku: {} for sku in skus}
    for row in rows:
        sku, owner = row.get('sku'), str(row.get('seller_id'))
        if str(row.get('wid')) != str(wid) or sku not in result or owner not in owners:
            continue
        source = result[sku].setdefault(owner, {'seller_id': owner, 'available': 0, 'transit': 0})
        source['available'] += _num(row.get('product_valid_num'))
        source['transit'] += _num(row.get('quantity_receive'))
    return {sku: list(sources.values()) for sku, sources in result.items()}
