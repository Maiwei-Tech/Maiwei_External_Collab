"""Project a native payment request onto the business lines owned by one formal shop."""
import hmac
import json
import re
import time
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from sqlalchemy import func

from stores.models import Store
from .identity_reconciliation import AMAZON_PLATFORMS
from .service import _secret
from .stop_link import TOKEN_SECONDS, _field, _hmac


APPROVAL_CODE = '00000000-0000-4000-8000-d6904a3f8a16'
OPS_APPROVAL_CODE = '00000000-0000-4000-8000-16acb6f3af53'
APPROVAL_CODES = (APPROVAL_CODE, OPS_APPROVAL_CODE)
DETAIL_ID = 'widget17937613940960001'
OWNER_ID, OWNER_TYPE = 'widget17937616425880001', 'input'
PURPOSE_ID, PURPOSE_TYPE = 'widget17937616175400001', 'input'
AMOUNT_ID = 'widget17937622035320001'


def own_submission(db, user, instance_code):
    from .form_models import FormSubmission
    return db.query(FormSubmission).filter_by(owner_id=user.id, flow='PAYMENT', instance_code=instance_code).first()


def official_site(db, profile):
    shop = db.get(Store, profile.portal_store_id) if profile.portal_store_id else None
    if shop is None or (shop.platform or '').strip().lower() not in AMAZON_PLATFORMS:
        raise HTTPException(409, '请先关联正式亚马逊店铺，再核对付款申请')
    name = (shop.name or '').strip()
    duplicate = db.query(Store.id).filter(Store.id != shop.id, func.lower(func.trim(Store.name)) == name.lower()).first()
    if duplicate or not re.fullmatch(r'[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-[A-Za-z]{2}', name):
        raise HTTPException(409, '正式店铺名称未能唯一识别店铺站点，请核对店铺主档')
    return name


def _form_rows(data):
    if data.get('approval_code') not in APPROVAL_CODES:
        raise HTTPException(409, '该付款流程尚未适配明细核验')
    form = data.get('form')
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except ValueError:
            form = None
    if not isinstance(form, list):
        raise HTTPException(409, '付款原单缺少可核验的表单')
    rows = _field(form, DETAIL_ID, 'fieldList').get('value')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise HTTPException(409, '付款原单缺少支持的业务明细')
    return rows


def _amount_text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise HTTPException(409, '付款明细金额无效，请核对原单')
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise HTTPException(409, '付款明细金额无效，请核对原单') from None
    if not amount.is_finite() or not 0 < amount < 10**16 or amount.as_tuple().exponent < -4:
        raise HTTPException(409, '付款明细金额或精度不受支持，请核对原单')
    if amount == amount.quantize(Decimal('0.01')):
        return format(amount, '.2f')
    return format(amount.normalize(), 'f')


def _belongs_to(label, site):
    
    
    if not isinstance(label, str):
        return False
    parts = label.strip().split(maxsplit=1)
    if not parts or parts[0].casefold() != site.casefold():
        return False
    return len(parts) == 1 or bool(re.fullmatch(r'[\w\s·（）()]+', parts[1]))


def matching_rows(data, site):
    result = visible_rows(data, {site.casefold(): site})
    if not result:
        raise HTTPException(409, '业务归属部门中没有明确归属本店的付款明细，请到飞书核对原单')
    return result


def visible_rows(data, names):
    result = []
    for index, raw in enumerate(_form_rows(data), 1):
        if not isinstance(raw, list):
            raise HTTPException(409, '付款业务明细结构无效')
        owner = _field(raw, OWNER_ID, OWNER_TYPE).get('value')
        first = owner.split(maxsplit=1) if isinstance(owner, str) else []
        site = names.get(first[0].casefold()) if first else None
        if not site or not _belongs_to(owner, site):
            continue
        purpose = _field(raw, PURPOSE_ID, PURPOSE_TYPE).get('value')
        money = _field(raw, AMOUNT_ID, 'amount')
        ext = money.get('ext')
        currency = ext.get('currency') if isinstance(ext, dict) else None
        if not isinstance(purpose, str) or not 1 <= len(purpose.strip()) <= 200:
            raise HTTPException(409, '付款明细缺少可核验的业务用途')
        if not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency):
            raise HTTPException(409, '付款明细缺少可核验的币种')
        result.append({'row_number': index, 'site_text': site, 'purpose': purpose.strip(),
                       'amount': _amount_text(money.get('value')), 'currency': currency})
    return result


def own_public_rows(data, submission):
    """Only the applicant's frozen non-shop lines may supplement their personal detail view."""
    context = (submission.context or {}) if submission else {}
    if data.get('approval_code') != OPS_APPROVAL_CODE or context.get('approval_code') != OPS_APPROVAL_CODE:
        return []
    raw_rows = _form_rows(data)
    result = []
    for frozen in context.get('rows', []):
        if frozen.get('profile_id') is not None:
            continue
        number = frozen.get('row_number')
        if not isinstance(number, int) or not 1 <= number <= len(raw_rows):
            raise HTTPException(409, '原单付款明细发生变化，请到飞书核对')
        raw = raw_rows[number - 1]
        money = _field(raw, AMOUNT_ID, 'amount')
        ext = money.get('ext')
        row = {'row_number': number, 'site_text': _field(raw, OWNER_ID, OWNER_TYPE).get('value'),
               'purpose': _field(raw, PURPOSE_ID, PURPOSE_TYPE).get('value'),
               'amount': _amount_text(money.get('value')), 'currency': ext.get('currency') if isinstance(ext, dict) else None}
        if any(row[key] != (_amount_text(frozen.get(key)) if key == 'amount' else frozen.get(key)) for key in row):
            raise HTTPException(409, '原单付款明细发生变化，请到飞书核对')
        result.append(row)
    return result


def output(link):
    return [{'row_number': row.row_number, 'site_text': row.site_text, 'purpose': row.purpose,
             'amount': _amount_text(row.amount), 'currency': row.currency} for row in link.payment_rows]


def _token(profile, user, data, rows, expires):
    signature = _hmac(_secret(), 'payment-shop-rows-v1',
        [profile.id, profile.version, user.id, data['instance_code'], data['approval_code'], rows, expires])
    return f"{rows[0]['row_number']}.{expires}.{signature}"


def preview(profile, user, data, rows):
    expires = int(time.time()) + TOKEN_SECONDS
    return {'instance_code': data['instance_code'], 'rows': rows, 'expires_in': TOKEN_SECONDS,
            'selection_token': _token(profile, user, data, rows, expires)}


def verify(profile, user, data, rows, token):
    if not token:
        raise HTTPException(422, '请先核对本店付款明细，再确认关联')
    parts = token.split('.')
    if len(parts) == 3 and parts[1].isdigit():
        expires = int(parts[1])
        if int(time.time()) <= expires and hmac.compare_digest(token, _token(profile, user, data, rows, expires)):
            return
    raise HTTPException(409, '付款明细、店铺档案或核对凭据已变化，请重新核对')


def still_matches(link, data):
    if data.get('approval_code') != link.approval_code or data.get('instance_code') != link.instance_code:
        return False
    frozen = output(link)
    if not frozen:
        return False
    try:
        return matching_rows(data, frozen[0]['site_text']) == frozen
    except HTTPException:
        return False
