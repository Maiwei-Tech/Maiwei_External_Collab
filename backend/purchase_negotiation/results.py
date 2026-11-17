"""Compact agreement results with private screenshots in the existing task DB.

No DDL, public static files, external upload service or ERP price writes.
Screenshot payload events are excluded from detail/history/export responses;
their bytes are served only after the same task authorization as the result.
"""
import base64
import io
import json
import math
import warnings
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError

from . import collaboration_store as store

MAX_IMAGE = 5 * 1024 * 1024
MAX_TOTAL = 10 * 1024 * 1024
MAX_IMAGES = 3
IMAGE_ACTION = 'result_image'
FORMATS = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp'}
BENEFITS = {'unit_price': '单价优惠', 'freight': '运费优惠', 'other': '其他优惠'}


def agreement(before_price, after_price, price_scope, benefit_types, freight_terms, other_terms, quantity_scope,
              quantity_min=None, quantity_max=None):
    try:
        types = json.loads(benefit_types)
    except (ValueError, TypeError):
        raise HTTPException(422, '请选择优惠类型') from None
    if not isinstance(types, list) or not types or len(types) > 3 or any(not isinstance(t, str) or t not in BENEFITS for t in types):
        raise HTTPException(422, '请选择单价、运费或其他优惠，可多选')
    types = [kind for kind in BENEFITS if kind in types]
    if 'unit_price' in types and not all(p is not None and math.isfinite(p) and 0 < p <= 1e9 for p in (before_price, after_price)):
        raise HTTPException(422, '选择单价优惠后，请填写有效的议价前后单价')
    if 'freight' in types and not freight_terms.strip():
        raise HTTPException(422, '请填写运费优惠内容，例如包邮或运费减免条件')
    if 'other' in types and not other_terms.strip():
        raise HTTPException(422, '请填写其他优惠的具体情况')
    if any(value is not None and (type(value) is not int or not 0 <= value <= 1e9) for value in (quantity_min, quantity_max)):
        raise HTTPException(422, '数量边界请填写0至10亿的整数，也可留空')
    if quantity_min is not None and quantity_max is not None and quantity_min > quantity_max:
        raise HTTPException(422, '起始数量不能大于结束数量')
    if quantity_min is not None and quantity_max is not None:
        quantity_scope = f'{quantity_min:,}–{quantity_max:,}（含边界）'
    elif quantity_min is not None:
        quantity_scope = f'至少{quantity_min:,}'
    elif quantity_max is not None:
        quantity_scope = f'至多{quantity_max:,}'
    return {'benefit_types': types,
            'before_price': before_price if 'unit_price' in types else None,
            'quoted_price': after_price if 'unit_price' in types else None,
            'freight_terms': freight_terms.strip() if 'freight' in types else '',
            'other_terms': other_terms.strip() if 'other' in types else '',
            'quantity_min': quantity_min, 'quantity_max': quantity_max,
            'quantity_scope': quantity_scope.strip(), 'quote_terms': price_scope.strip()}


def read_images(files):
    if not 1 <= len(files) <= MAX_IMAGES:
        raise HTTPException(422, '请上传1至3张议价聊天截图')
    total, images = 0, []
    for file in files:
        content = file.file.read(MAX_IMAGE + 1)
        total += len(content)
        if not content or len(content) > MAX_IMAGE or total > MAX_TOTAL:
            raise HTTPException(422, '每张截图不得超过5MB，合计不得超过10MB')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as image:
                    kind = image.format
                    if kind not in FORMATS or image.width * image.height > 20_000_000 or getattr(image, 'n_frames', 1) != 1:
                        raise ValueError('unsupported image')
                    image.load()
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise HTTPException(422, '截图须为有效的PNG、JPG或WebP静态图片，最大2000万像素') from None
        name = str(file.filename or '聊天截图').replace('\\', '/').split('/')[-1]
        name = ''.join(c for c in name if c.isprintable())[:120] or '聊天截图'
        images.append({'id': uuid4().hex, 'name': name, 'content_type': FORMATS[kind],
                       'size': len(content), 'content': base64.b64encode(content).decode('ascii')})
    return images


def editable(c, identity, user, db, version):
    from . import collaboration as work
    task = work.task_row(c, identity, user, db)
    work.require_participant(user, db)
    if task['assignee_id'] is None or task['status'] == 'closed':
        raise HTTPException(409, '本轮已结束或尚未发起议价，不能登记结果')
    if task['version'] != version:
        raise HTTPException(409, '议价记录已更新，请刷新后再保存；本次未覆盖原记录')
    return task


def save(identity, before_price, after_price, price_scope, files, version, request_id, request, user, db,
         *, benefit_types='["unit_price"]', freight_terms='', other_terms='', quantity_scope='', quantity_min=None, quantity_max=None):
    from . import collaboration as work
    key = f'{user.id}:{request_id}:{identity}:result'
    
    with store.connect() as c:
        work.task_row(c, identity, user, db)
        work.require_participant(user, db)
        if c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            return {'saved': True, 'status': 'closed'}
        editable(c, identity, user, db, version)
    details = agreement(before_price, after_price, price_scope, benefit_types, freight_terms, other_terms, quantity_scope, quantity_min, quantity_max)
    images = read_images(files)
    with store.connect(True) as c:
        work.task_row(c, identity, user, db)
        if not c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            editable(c, identity, user, db, version)
            for image in images:
                work.audit(c, identity, user, IMAGE_ACTION, image, f'result-image:{image["id"]}')
            payload = {**details, 'status': 'closed', 'outcome': 'agreement',
                       'result_kind': 'supplier_agreement',
                       'note': '已登记' + '、'.join(BENEFITS[kind] for kind in details['benefit_types']),
                       'screenshots': [{k: v for k, v in image.items() if k != 'content'} for image in images]}
            work.audit(c, identity, user, 'follow', payload, key)
            c.execute("UPDATE tasks SET status='closed',outcome='agreement',follow_date=NULL,needs_help=0,updated_at=?,version=version+1 WHERE id=?",
                      [store.now(), identity])
    return {'saved': True, 'status': 'closed'}


def image(identity, image_id, user, db, deleted=False):
    from . import collaboration as work
    if deleted:
        work.require_team_manager(user, db)
    with store.connect() as c:
        work.task_row(c, identity, user, db, include_deleted=deleted)
        row = c.execute('SELECT payload FROM events WHERE task_id=? AND action=? AND event_key=?',
                        [identity, IMAGE_ACTION, f'result-image:{image_id}']).fetchone()
    if row is None:
        raise HTTPException(404, '议价截图不存在或无权查看')
    payload = json.loads(row['payload'])
    return base64.b64decode(payload['content'], validate=True), payload['content_type']
