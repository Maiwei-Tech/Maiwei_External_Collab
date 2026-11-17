"""One confirmed collection -> one ERP request and one recoverable action."""
from fastapi import HTTPException
from copy import deepcopy
from datetime import timedelta
from . import purchase_actions as service
from . import purchase_plan_check as checks


def checked_rows(api, body, user, db, exclude_id=None):
    targets = [api.PlanCheckTarget(**item.model_dump(exclude={'quantity', 'wid', 'expect_date', 'remark',
        'check_fingerprint', 'allow_existing'}), exclude_action_id=exclude_id) for item in body.items]
    with api._get_engine().connect() as conn:
        result = checks.selected(conn, db, user, targets, api.resolve_plan, api.plan_shops,
            api._resolve_user_sid_filter(user, db, conn, None), checks.stamp(service.now()))
    current = checks.check(db, result, api.post_lingxing, service.now())
    for item, row in zip(body.items, current['rows']):
        if row['status'] == 'unknown' or row['fingerprint'] != item.check_fingerprint:
            raise HTTPException(409, '采购信息已变化或待核，请重新核对整批。本次尚未创建采购计划。')
        if row['status'] == 'existing' and not item.allow_existing:
            raise HTTPException(409, '本批已有采购，请移除对应产品或明确确认追加后重新核对。')
    return current['rows']


def preview(api, body, user, db):
    if body.reuse_action_id:
        return preview_subset(api, body, user, db)
    rows = checked_rows(api, body, user, db)
    options = api.warehouses() if any(item.wid for item in body.items) else []
    request = {'remark': service.portal_plan_remark(body.remark, user), 'data': []}
    identities = []
    for item, row in zip(body.items, rows):
        if item.expect_date and item.expect_date < service.now().date():
            raise HTTPException(422, '期望到货日期不能早于今天')
        if item.wid and not any(warehouse['wid'] == item.wid for warehouse in options):
            raise HTTPException(422, '所选仓库不是当前有效本地仓')
        offer = {**row['identity'], 'sid': row['plan_sid'], 'local_sku': row['local_sku']}
        data = service.create_plan_body(offer, item.quantity, item.wid, item.expect_date, '')['data'][0]
        data['remark'] = item.remark.strip()
        request['data'].append(data)
        identities.append({**row['identity'], 'local_sku': row['local_sku']})
    return service.serialize(service.prepare(db, user.id, {'targets': identities}, 'plan', {
        'plan_batch': True, 'request': request, 'items': body.model_dump(mode='json')['items']}))


def preview_subset(api, body, user, db):
    """A deletion changes membership only; execute still performs the live checks."""
    action = service.authorized_action(db, body.reuse_action_id, user.id)
    service.guard(db)
    db.refresh(action)
    authorize(api, action, user, db, False)
    if action.status != 'prepared' or not timedelta(0) <= service.now() - action.created_at < timedelta(minutes=30):
        raise HTTPException(409, '原采购核对已过期或已提交，请重新核对剩余清单')
    original = action.payload.get('items', [])
    items = body.model_dump(mode='json')['items']
    if (not 0 < len(items) < len(original)
            or service.portal_plan_remark(body.remark, user) != action.payload['request'].get('remark')):
        raise HTTPException(409, '采购清单不仅删除了商品，请重新核对')
    indices = []
    for item in items:
        index = next((i for i, old in enumerate(original) if i not in indices and old == item), None)
        if index is None:
            raise HTTPException(409, '采购商品、数量或填写内容已变化，请重新核对')
        indices.append(index)
    request = deepcopy(action.payload['request'])
    request['data'] = [request['data'][i] for i in indices]
    identities = [action.identity['targets'][i] for i in indices]
    return service.serialize(service.prepare(db, user.id, {'targets': identities}, 'plan', {
        'plan_batch': True, 'request': request, 'items': items, 'reused_from_action_id': action.id},
        prepared_at=action.created_at))


def authorize(api, action, user, db, verify_link):
    if action.kind != 'plan' or action.payload.get('plan_batch') is not True or action.payload.get('catalog_batch') is True or action.identity.get('source_kind') == 'catalog':
        raise HTTPException(403, '请使用原采购操作入口')
    sources = action.identity.get('targets', [])
    data = action.payload.get('request', {}).get('data', [])
    if not sources or len(sources) != len(data) or len(sources) > 100:
        raise HTTPException(409, '采购批次范围异常，请核实原操作')
    with api._get_engine().connect() as conn:
        allowed = api._resolve_user_sid_filter(user, db, conn, None)
        for source, item in zip(sources, data):
            if verify_link and (type(item.get('wid')) is not int or item['wid'] <= 0):
                raise HTTPException(409, '原采购计划未指定有效收货仓库，请修改仓库并重新核对')
            offer = api.resolve_plan(conn, db, user, api.Identity(**source))
            if api.identity_of(offer) != source or item.get('sku') != offer['local_sku']:
                raise HTTPException(409, '本批商品映射已变化，请重新核对')
            sid = str(item.get('sid') or '').strip()
            if allowed is not None and sid not in {str(value) for value in allowed}:
                raise HTTPException(403, '无权访问采购批次中的店铺')
            if verify_link and not api.plan_shops(conn, offer['local_sku'], allowed, sid):
                raise HTTPException(409, '本批采购店铺或链接已变化，请重新核对')


def execute(api, action, user, db):
    authorize(api, action, user, db, action.status == 'prepared')
    service.guard(db)
    db.refresh(action)
    if action.status != 'prepared':
        db.commit()
        return service.serialize(action)
    action.status, action.updated_at = 'checking', service.now()
    db.commit()
    try:
        body = api.PlanBatchPreview(items=action.payload['items'], remark='')
        checked_rows(api, body, user, db, action.id)
        return service.execute_plan(db, action, api.post_lingxing, claimed=True)
    except Exception as error:
        
        db.rollback()
        service.guard(db)
        db.refresh(action)
        if action.status == 'checking':
            action.status, action.updated_at = 'failed', service.now()
            note = error.detail if isinstance(error, HTTPException) and isinstance(error.detail, str) else '提交前核查未完成'
            action.result = {**action.result, 'failure_reason': 'precheck_rejected', 'retry_allowed': True,
                'note': note + '；本次未向领星发起创建，原记录已保留，可重新核对后提交。'}
            db.commit()
        raise
