"""Native read-only SP history adapters with persistent page and association cursors.

These POSTs are the vendors' history query endpoints, never ad mutation calls.
Tokens live only in request memory; upstream exception messages are not propagated.
"""
from datetime import datetime, time, timedelta, timezone
import time as clock

import requests
from restock_board import ad_history, amazon_ads
from restock_board.sp_storage import sp_mapping_table
from . import acl
from .event_sources import _read, _when
from .sources import resolve_shop


def _context(conn, profile, cursor, size):
    shop = resolve_shop(conn, profile)
    auth = _read(conn, '''SELECT ads_profile_id,ads_refresh_token,region AS ads_region
        FROM ads_shop_auth WHERE name=:shop AND marketplace_id=:market AND is_active=1 LIMIT 2''',
        {'shop': shop['Shop_Name'], 'market': profile.marketplace_id})
    if len(auth) != 1 or not auth[0]['ads_profile_id']:
        raise ValueError('ADS_PROFILE_AMBIGUOUS')
    duplicates = _read(conn, '''SELECT name,marketplace_id FROM ads_shop_auth
        WHERE ads_profile_id=:profile AND is_active=1 LIMIT 2''', {'profile': auth[0]['ads_profile_id']})
    if len(duplicates) != 1:
        raise ValueError('ADS_PROFILE_AMBIGUOUS')
    current = dict(cursor)
    if not current.get('pairs'):
        after = current.get('pair_after', ['', ''])
        rows = _read(conn, f'''SELECT /*+ MAX_EXECUTION_TIME(5000) */ DISTINCT campaign_id,
            COALESCE(ad_group_id,'') AS ad_group_id FROM {sp_mapping_table()}
            WHERE shop_name=:shop AND entity_level='商品广告' AND campaign_id IS NOT NULL
            AND campaign_id<>'' AND (campaign_id>:campaign OR
                (campaign_id=:campaign AND COALESCE(ad_group_id,'')>:group_id))
            ORDER BY campaign_id,COALESCE(ad_group_id,'') LIMIT :limit''',
            {'shop': shop['Shop_Name'], 'campaign': after[0], 'group_id': after[1], 'limit': size+1})
        current.update(pairs=[[str(row['campaign_id']), str(row['ad_group_id'])] for row in rows[:size]],
                       chunk_more=len(rows)>size, page=0, kind=0)
    return auth[0], current


def _advance(cursor, more, *, erp=False):
    result = dict(cursor)
    if more:
        result['page'] = cursor.get('page',0)+1
        return result, True
    if erp and not cursor.get('kind'):
        result.update(kind=1, page=0)
        return result, True
    if cursor.get('chunk_more'):
        return {'pair_after': cursor['pairs'][-1]}, True
    return result, False


def _amazon_page(auth, pairs, first, last, cursor, size):
    token, client, ads_profile = amazon_ads._access_token(auth)
    start = datetime.combine(first, time.min, timezone.utc)
    end = min(datetime.combine(last+timedelta(days=1), time.min, timezone.utc), datetime.now(timezone.utc))
    ids = sorted({pair[0] for pair in pairs})
    response = amazon_ads._session().post(amazon_ads._endpoint(auth)+'/history',
        headers={'Authorization': 'Bearer '+token, 'Amazon-Advertising-API-ClientId': client,
                 'Amazon-Advertising-API-Scope': ads_profile, 'Content-Type': 'application/json',
                 'Accept': 'application/vnd.historyresponse.v1.1+json'}, timeout=8,
        json={'fromDate': int(start.timestamp()*1000), 'toDate': int(end.timestamp()*1000),
              'count': size, 'pageOffset': cursor.get('page',0), 'sort': {'key':'DATE','direction':'DESC'},
              'eventTypes': {'CAMPAIGN': {'parents':[{'useProfileIdAdvertiser':True}], 'eventTypeIds':ids},
                             'AD_GROUP': {'parents':[{'campaignId':cid} for cid in ids]}}})
    if not response.ok:
        raise ValueError('ADS_HISTORY_UNAVAILABLE')
    body = response.json()
    if not isinstance(body,dict) or not isinstance(body.get('events'),list) or 'totalRecords' not in body:
        raise ValueError('ADS_HISTORY_RESPONSE_INVALID')
    more = (cursor.get('page',0)+1)*size < int(body['totalRecords'])
    if more and not body['events']:
        raise ValueError('ADS_HISTORY_PAGE_EMPTY')
    return [event for raw in body['events'] if (event:=ad_history.amazon_event(raw,pairs))], more


def _erp_page(auth, profile, pairs, first, last, cursor, size):
    from mwkj2_api.ads_overview_router import (
        _lingxing_openapi_credentials, _get_lingxing_access_token, _generate_lingxing_sign)
    credentials = _lingxing_openapi_credentials()
    if not credentials:
        raise ValueError('ADS_HISTORY_NOT_CONFIGURED')
    app_id, secret = credentials
    token = _get_lingxing_access_token(app_id,secret)
    if not token:
        raise ValueError('ADS_HISTORY_NOT_CONFIGURED')
    body = {'sid':int(profile.sid),'log_source':'erp','sponsored_type':'sp',
            'operate_type': 'adGroups' if cursor.get('kind') else 'campaigns',
            'start_date':first.isoformat(),'end_date':last.isoformat(),
            'offset':cursor.get('page',0)*size,'length':size}
    public = {'access_token':token,'app_key':app_id,'timestamp':str(int(clock.time()))}
    response = requests.post('https://openapi.lingxing.com/pb/openapi/newad/apiLogStandard',
        params={**public,'sign':_generate_lingxing_sign({**public,**body},app_id)}, json=body,
        headers={'X-API-VERSION':'2','Content-Type':'application/json'},timeout=8)
    if not response.ok:
        raise ValueError('ADS_HISTORY_UNAVAILABLE')
    data = response.json()
    if not isinstance(data,dict) or data.get('code') not in (0,'0') or not isinstance(data.get('data'),list) or 'total' not in data:
        raise ValueError('ADS_HISTORY_RESPONSE_INVALID')
    more = (cursor.get('page',0)+1)*size < int(data['total'])
    if more and not data['data']:
        raise ValueError('ADS_HISTORY_PAGE_EMPTY')
    return [event for raw in data['data'] if (event:=ad_history.lingxing_event(raw,pairs,str(auth['ads_profile_id'])))], more


def read_history_page(conn, profile, domain, first, last, cursor, size):
    if acl.settings().get('event_history_enabled') is not True:
        raise ValueError('ADS_HISTORY_NOT_CONFIGURED')
    auth, current = _context(conn,profile,cursor,size)
    pairs = {tuple(pair) for pair in current['pairs']}
    if not pairs:
        raise ValueError('ADS_ASSOCIATIONS_UNAVAILABLE')
    try:
        events, more = (_amazon_page(auth,pairs,first,last,current,size) if domain=='ads_amazon'
                        else _erp_page(auth,profile,pairs,first,last,current,size))
    except (requests.RequestException, amazon_ads.AmazonAdsReadError, ValueError, TypeError, KeyError):
        raise ValueError('ADS_HISTORY_UNAVAILABLE') from None
    next_cursor, remaining = _advance(current,more,erp=domain=='ads_erp')
    items = []
    for event in events:
        zone = 'UTC' if domain=='ads_amazon' else profile.timezone
        when = _when(event['date'],zone)
        
        
        items.append({'key':event['id'],'type':'AD_CHANGED',
            'evidence_status':'VERIFIED' if domain=='ads_amazon' and when['occurred_at'] else 'PENDING',
            **when, 'payload':{'ad_type':'SP','campaign_id':event['campaignId'],
                'ad_group_id':event['adGroupId'],'fields':event['fields'],
                'execution_confirmed':domain=='ads_amazon','scope': 'CAMPAIGN_AD_GROUP',
                'coverage_note':'SP_ONLY_CURRENT_ASSOCIATIONS;NO_KEYWORD_OR_TARGET_HISTORY'}})
    return {'items':items,'cursor':next_cursor,'remaining':remaining}
