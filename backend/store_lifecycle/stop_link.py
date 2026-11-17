"""Select one authorized shop row from the verified native disable approval.

The native detail may contain financial figures, staff names and private files.
Only the matching store label and row position can leave this module.
"""
import hashlib
import hmac
import json
import time

from fastapi import HTTPException

from .service import _secret

APPROVAL_CODE = '00000000-0000-4000-8000-125bf202090b'
PLATFORM_ID = 'widget17624936481660001'
DETAIL_ID = 'widget17624942454670001'
SITE_ID = 'widget17689756979110001'
TOKEN_SECONDS = 600


def _hmac(secret, purpose, values):
    encoded = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hmac.new(secret, purpose.encode() + b'\0' + encoded, hashlib.sha256).hexdigest()


def _field(form, widget_id, kind):
    matches = [field for field in form if isinstance(field, dict) and field.get('id') == widget_id]
    if len(matches) != 1 or matches[0].get('type') != kind:
        raise HTTPException(409, '原审批明细结构与已核验定义不符，请核对原单')
    return matches[0]


def _form(data):
    if data.get('approval_code') != APPROVAL_CODE:
        raise HTTPException(409, '该停用审批定义尚未适配逐行核验')
    form = data.get('form')
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except (TypeError, ValueError):
            form = None
    if not isinstance(form, list):
        raise HTTPException(409, '停用原单缺少可核验的表单')
    platform = _field(form, PLATFORM_ID, 'checkboxV2')
    selected = platform.get('value')
    
    if selected != ['亚马逊']:
        raise HTTPException(409, '首期仅可关联明确为单一亚马逊平台的停用审批')
    rows = _field(form, DETAIL_ID, 'fieldList').get('value')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise HTTPException(409, '停用原单缺少支持的明细行')
    return rows


def _site_text(raw):
    if not isinstance(raw, list):
        raise HTTPException(409, '停用明细行结构无效')
    site = _field(raw, SITE_ID, 'input').get('value')
    if not isinstance(site, str) or not 1 <= len(site.strip()) <= 200:
        raise HTTPException(409, '停用明细缺少有效店铺站点')
    return site.strip()


def _source_rows(data, secret):
    sites = [_site_text(raw) for raw in _form(data)]
    
    
    fingerprint = _hmac(secret, 'disable-source-row-v1',
        [data['approval_code'], data['instance_code'], PLATFORM_ID, DETAIL_ID, SITE_ID, 'Amazon', sites])
    return sites, fingerprint


def _selection(profile, index, site, fingerprint):
    names = [profile.name, *(profile.aliases or [])]
    if not any(isinstance(name, str) and name.strip() == site for name in names):
        return None
    return {'row_number': index, 'site_text': site, 'platform': 'Amazon', 'source_fingerprint': fingerprint}


def _token(secret, user, profile, instance_code, selection, expires):
    signature = _hmac(secret, 'disable-row-selection-v1',
        [user.id, profile.id, profile.version, instance_code, selection, expires])
    return f"{selection['row_number']}.{expires}.{signature}"


def preview(profile, user, data):
    secret, expires = _secret(), int(time.time()) + TOKEN_SECONDS
    sites, fingerprint = _source_rows(data, secret)
    choices = []
    for index, site in enumerate(sites, 1):
        selected = _selection(profile, index, site, fingerprint)
        if selected:
            choices.append({'row_number': index, 'site_text': selected['site_text'],
                'selection_token': _token(secret, user, profile, data['instance_code'], selected, expires)})
    if not choices:
        raise HTTPException(409, '没有与当前档案店名或已登记别名精确匹配的行，请核对档案与原单')
    return {'instance_code': data['instance_code'], 'platform': 'Amazon', 'rows': choices, 'expires_in': TOKEN_SECONDS}


def verify(profile, user, data, token):
    if not token:
        raise HTTPException(422, '请先核对原审批并选择当前档案对应的停用行')
    secret = _secret()
    sites, fingerprint = _source_rows(data, secret)
    try:
        parts = token.split('.')
        index, expires = int(parts[0]), int(parts[1])
        valid = len(parts) == 3 and 1 <= index <= len(sites) and int(time.time()) <= expires
    except (ValueError, IndexError):
        valid = False
    if valid:
        selection = _selection(profile, index, sites[index-1], fingerprint)
        if selection and hmac.compare_digest(token, _token(secret, user, profile, data['instance_code'], selection, expires)):
            return selection
    raise HTTPException(409, '原审批明细、档案或选择令牌已变化，请重新核对并选择')


def still_matches(row, data):
    secret = _secret()
    try:
        sites, fingerprint = _source_rows(data, secret)
    except HTTPException:
        return False
    return (1 <= row.stop_row_number <= len(sites) and sites[row.stop_row_number-1] == row.stop_site_text
            and row.stop_platform == 'Amazon' and fingerprint == row.stop_source_fingerprint)
