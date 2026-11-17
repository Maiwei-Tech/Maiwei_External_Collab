"""One profit/revenue contract: https://apidoc.lingxing.com/#/docs/Finance/OrderProfitListMSKU"""
from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic, sleep

from purchase_warehouse.lingxing_openapi import _request

_CACHE = OrderedDict()
_LOCK = Lock()
_LAST_CALL = 0.0


def _read_profit(sid, asin, seller_sku, start, end, *, response=None):
    result = dict(available=False, source='lingxing.OrderProfit.gross_profit',
                  currency='CNY', periodStart=str(start), periodEnd=str(end),
                  dataThrough=None, profitCny=None, revenueCny=None, units=None,
                  unitProfitCny=None, margin=None)
    try:
        response = response if response is not None else _request('/basicOpen/finance/mreport/OrderProfit', dict(
            offset=0, length=20, sids=[int(sid)],
            searchField='seller_sku', searchValue=[seller_sku],
            startDate=str(start), endDate=str(end), currencyCode='CNY'))
        if response.get('code') not in (0, '0'):
            raise ValueError('upstream rejected')
        rows = response.get('data') or []
        matches = [r for r in rows if
                   any(str(a.get('sid')) == str(sid) and a.get('asin') == asin
                       and a.get('seller_sku') == seller_sku
                       for a in r.get('price_list') or []) and
                   {(str(p.get('sid')), p.get('seller_sku')) for p in r.get('price_list') or []}
                   == {(str(sid), seller_sku)}]
        if len(matches) != 1:
            result['note'] = '领星未返回唯一匹配的商品利润；不使用估算利润替代。'
            return result
        row = matches[0]
        if row.get('currency_code') != 'CNY' or row.get('gross_profit') is None:
            raise ValueError('missing order profit or currency mismatch')
        profit = float(row['gross_profit'])
        units = float(row['volume']) if row.get('volume') is not None else None
        result.update(available=True, profitCny=profit, units=units,
                      revenueCny=float(row['amount']) if row.get('amount') is not None else None,
                      unitProfitCny=round(profit / units, 2) if units and units > 0 else None,
                      margin=float(row['gross_margin']) if row.get('gross_margin') is not None else None,
                      dataThrough=datetime.now().isoformat(timespec='seconds'),
                      note='领星订单利润接口，近30天含今天；销售额(amount)、毛利润、毛利率和销量均来自同一响应，人民币由领星直接返回。销售额不混用含税销售额(tax_amount)或产品表现销售额；毛利率直接取接口，不重复扣广告或自行折汇；单件利润为期间利润÷销量。')
    except Exception:
        result['note'] = '领星近30天订单利润暂未获取成功；不回退到备货估算或其他利润口径。'
    return result


def fetch_profit_evidence(conn, sid, asin, seller_sku):
    """conn retained for compatibility; no SQL fallback or business DB writes."""
    global _LAST_CALL
    end = date.today()
    start = end - timedelta(days=29)
    key = (str(sid), asin, seller_sku, end)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and monotonic() - cached[0] < 600:
            return dict(cached[1])
        
        sleep(max(0, 1 - (monotonic() - _LAST_CALL)))
        result = _read_profit(sid, asin, seller_sku, start, end)
        _LAST_CALL = monotonic()
        if result['available']:
            _CACHE[key] = (monotonic(), dict(result))
            _CACHE.move_to_end(key)
            while len(_CACHE) > 128:
                _CACHE.popitem(last=False)
        return result


def fetch_profit_evidence_batch(conn, offers):
    """Current-page reads share the detail cache; never query the entire queue.

    One multi-SKU request per shop preserves the single-offer response contract.
    Ambiguous/aggregated rows are rejected by the same parser as detail reads.
    """
    global _LAST_CALL
    end = date.today()
    start = end - timedelta(days=29)
    results, missing = {}, {}
    with _LOCK:
        for sid, asin, sku in dict.fromkeys(offers):
            identity = (str(sid), asin, sku)
            key = (*identity, end)
            cached = _CACHE.get(key)
            if cached and monotonic() - cached[0] < 600:
                results[identity] = dict(cached[1])
            else:
                missing.setdefault(str(sid), []).append(identity)
        for sid, identities in missing.items():
            sleep(max(0, 1 - (monotonic() - _LAST_CALL)))
            try:
                response = _request('/basicOpen/finance/mreport/OrderProfit', dict(
                    offset=0, length=1000, sids=[int(sid)],
                    searchField='seller_sku', searchValue=sorted({i[2] for i in identities}),
                    startDate=str(start), endDate=str(end), currencyCode='CNY'))
                
                if len(response.get('data') or []) >= 1000:
                    response = {'code': 'incomplete'}
            except Exception:
                response = {'code': 'unavailable'}
            _LAST_CALL = monotonic()
            for identity in identities:
                result = _read_profit(*identity, start, end, response=response)
                results[identity] = result
                if result['available']:
                    key = (*identity, end)
                    _CACHE[key] = (monotonic(), dict(result))
                    _CACHE.move_to_end(key)
        while len(_CACHE) > 128:
            _CACHE.popitem(last=False)
    return results
