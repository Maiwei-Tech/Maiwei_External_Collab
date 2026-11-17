"""Show a scoped projection of an authorized native approval inside the portal."""
import json
import re
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_menu
from stores.models import Store
from . import acl, approval_hub, approval_sync, expense_feishu, payment_link, stop_link
from .approval_reference import NATIVE_CODE
from .expense_models import ApprovalLink, ExpenseRequest
from .identity_reconciliation import AMAZON_PLATFORMS
from .topup_policy import mapped_uid
from .archive_models import ApprovalArchive
from . import approval_archive

router = APIRouter()
can_use_module = require_menu('store_lifecycle')


def _unavailable():
    raise HTTPException(404, '该审批不存在或不在当前可查看范围')


def _context(db, user, flow, instance, shop_id):
    profile = acl.get_profile(db, user, shop_id)
    if flow == 'EXPENSE':
        expense = db.query(ExpenseRequest).filter_by(profile_id=shop_id, instance_code=instance, deleted=False).first()
        if expense and (expense.applicant_id == user.id or acl.has_capability(user, 'finance')):
            return profile, None, expense
    own_payment = flow == 'PAYMENT' and payment_link.own_submission(db, user, instance)
    if flow in ('PAYMENT', 'EXPENSE') and not (acl.has_capability(user, 'finance') or own_payment):
        _unavailable()
    link = db.query(ApprovalLink).filter_by(profile_id=shop_id, instance_code=instance, flow_type=flow).first()
    if link is None:
        _unavailable()
    return profile, link, None


def _read_form(data):
    form = data.get('form')
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except ValueError:
            form = None
    if not isinstance(form, list):
        raise HTTPException(409, '原单表单结构尚未识别')
    return form


def _field(form, key, kind):
    fields = [item for item in form if isinstance(item, dict) and item.get('id') == key]
    return fields[0] if len(fields) == 1 and fields[0].get('type') == kind else {}


def _safe(value, limit=160):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    value = str(value).strip()
    if not value or len(value) > limit or re.search(r'https?://|\d(?:[ -]?\d){7,}|[\r\n]', value, flags=re.I):
        return None
    return value


def _nodes(data):
    nodes = []
    for task in data.get('task_list') or ():
        if not isinstance(task, dict):
            continue
        status = str(task.get('status', '')).upper()
        name = _safe(task.get('node_name'), 80)
        nodes.append({'name': name or '审批节点', 'status': status if status in
                      {'PENDING', 'APPROVED', 'REJECTED', 'DONE', 'TRANSFERRED', 'CANCELED', 'AUTO_PASS', 'AUTO_REJECT'} else 'UNKNOWN'})
    return nodes


def _application_fields(data, *, own):
    form = _read_form(data)
    result = []
    for key, kind, label in (
        ('widget17615560202000001', 'input', '所需店铺平台'),
        ('widget17617030110280001', 'checkboxV2', '所需店铺类型（站点）'),
        ('widget17615562639260001', 'number', '数量'), ('widget17733715218220001', 'input', '所需时间')):
        value = _field(form, key, kind).get('value')
        if kind == 'checkboxV2' and isinstance(value, list):
            value = '、'.join(text for item in value if (text := _safe(item)))
        if text := _safe(value):
            result.append({'label': label, 'value': text})
    if own and (remark := _safe(_field(form, 'widget17617030732430001', 'input').get('value'))):
        result.append({'label': '备注', 'value': remark})
    return result


def _topup_fields(data, profile, expense):
    form = _read_form(data)
    shop = _safe(_field(form, 'widget17657646231480001', 'input').get('value'))
    if profile is not None and (not shop or shop not in [profile.name, *(profile.aliases or []),
            (expense.form_snapshot or {}).get('shop_name') if expense else '']):
        raise HTTPException(409, '充值原单的店铺与档案不一致')
    fields = [{'label': '店铺', 'value': shop}] if shop else []
    money = _field(form, 'widget17657646590180001', 'amount')
    ext = money.get('ext')
    currency = ext.get('currency') if isinstance(ext, dict) else money.get('currency')
    if currency and isinstance(currency, str) and re.fullmatch(r'[A-Z]{3}', currency):
        fields.append({'label': '申请充值额度', 'value': f"{payment_link._amount_text(money.get('value'))} {currency}"})
    raw_date = _field(form, 'widget17657646783860001', 'date').get('value')
    if isinstance(raw_date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T[\d:+.-]+Z?)?', raw_date):
        fields.append({'label': '预计充值日期', 'value': raw_date[:10]})
    return fields


def _payment_fields(data, rows):
    
    if not rows or len(rows) != len(payment_link._form_rows(data)):
        return []
    form = _read_form(data)
    fields = []
    
    if data.get('approval_code') == payment_link.OPS_APPROVAL_CODE:
        reason = _field(form, 'widget16510492382000001', 'textarea').get('value')
        if isinstance(reason, str) and 0 < len(reason.strip()) <= 4000:
            fields.append({'label': '付款事由', 'value': reason.strip()})
        from decimal import Decimal
        for currency in sorted({row['currency'] for row in rows}):
            total = sum((Decimal(row['amount']) for row in rows if row['currency'] == currency), Decimal(0))
            fields.append({'label': '申请付款金额汇总', 'value': f'{total:.2f} {currency}'})
    method = _field(form, 'widget16510492719570001', 'radioV2').get('value')
    if isinstance(method, str) and method in {'现金', '银行卡', '支票', '电汇', '汇票', '贷记', '其他'}:
        fields.append({'label': '付款方式', 'value': method})
    date = _field(form, 'widget16510493109960001', 'date').get('value')
    if isinstance(date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T[\d:+.-]+Z?)?', date):
        fields.append({'label': '申请填报的付款日期', 'value': date[:10]})
    return fields


def _visible_names(db, user):
    
    ids = set(acl.visible_store_ids(db, user))
    names = {}
    for sid, name, platform in db.query(Store.id, Store.name, Store.platform):
        key = (name or '').strip().casefold()
        if key in names or sid not in ids or (platform or '').lower() not in AMAZON_PLATFORMS:
            names[key] = None
        else:
            names[key] = name.strip()
    return names


@router.get('/approval-forms/{flow}/instances/{instance_code}')
def instance_detail(flow: approval_hub.Flow, instance_code: str, shop_id: str | None = Query(None, min_length=1, max_length=36),
                    user=Depends(get_current_active_user), db=Depends(get_db)):
    if flow not in approval_hub.FORMS or not NATIVE_CODE.fullmatch(instance_code) or instance_code.isdigit():
        _unavailable()
    if shop_id:
        _context(db, user, flow, instance_code, shop_id)
    operator = SimpleNamespace(username=user.username)
    archive = db.query(ApprovalArchive).filter_by(instance_code=instance_code, flow=flow).first()
    local = archive is not None and bool(archive.raw_data or (archive.form_snapshot or {}).get('controls'))
    if local:
        if not shop_id and archive.owner_id != user.id:
            _unavailable()
        data = approval_archive.source_data(archive)
        uid = archive.feishu_user_id
    else:
        db.rollback()
        uid = None if shop_id else mapped_uid(operator)
        data = expense_feishu.detail(expense_feishu.transport.token(), instance_code)
    allowed_codes = payment_link.APPROVAL_CODES if flow == 'PAYMENT' else (approval_hub.FORMS[flow][1],)
    if (not isinstance(data, dict) or data.get('instance_code') != instance_code or
            data.get('approval_code') not in allowed_codes or (not shop_id and data.get('user_id') != uid)):
        _unavailable()
    can_use_module(user, db)
    if not user.is_active or user.username != operator.username:
        _unavailable()
    acl.load_request_duties(user, db)
    profile, link, expense = _context(db, user, flow, instance_code, shop_id) if shop_id else (None, None, None)
    fields = []
    rows = []
    if flow == 'SHOP_APPLICATION':
        fields = _application_fields(data, own=not shop_id)
    elif flow == 'EXPENSE':
        fields = _topup_fields(data, profile, expense)
    elif flow == 'SHOP_DISABLE':
        raw_rows = stop_link._form(data)
        names = {} if link else _visible_names(db, user)
        if link and not (link.stop_row_number and stop_link.still_matches(link, data)):
            raise HTTPException(409, '所选停用行与原单尚未核对，不能展示相关内容')
        visible = 0
        for index, raw in enumerate(raw_rows, 1):
            label = stop_link._site_text(raw)
            if not (index == link.stop_row_number if link else names.get(label.casefold())):
                continue
            visible += 1
            fields.append({'label': f'停用明细第{index}行', 'value': label})
            for key, kind, title in (('widget17689757139640001','radioV2','小组'),
                    ('widget17657657447440001','input','库存情况'), ('widget17689778725830001','checkboxV2','后续打算')):
                value = _field(raw,key,kind).get('value')
                if kind == 'checkboxV2' and isinstance(value, list):
                    value = '、'.join(text for x in value if (text := _safe(x)))
                if text := _safe(value):
                    fields.append({'label': title, 'value': text})
        if visible == len(raw_rows):
            form = _read_form(data)
            date = _field(form,'widget17624942837360001','date').get('value')
            if isinstance(date,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T[\d:+.\-]+Z?)?', date):
                fields.append({'label':'停用日期','value':date[:10]})
            if reason := _safe(_field(form,'widget17624933502930001','input').get('value')):
                fields.append({'label':'停用原因','value':reason})
    elif link:
        if not payment_link.still_matches(link, data):
            raise HTTPException(409, '原单付款明细发生变化，请核对已保存的店铺归属')
        rows = payment_link.output(link)
    else:
        names = _visible_names(db, user)
        rows = payment_link.visible_rows(data, names)
        rows.extend(payment_link.own_public_rows(data, payment_link.own_submission(db, user, instance_code)))
        rows.sort(key=lambda row: row['row_number'])
    if flow == 'PAYMENT':
        fields = _payment_fields(data, rows)
    saved = {}
    if local:
        saved = {'archive_id': archive.id, **approval_sync.metadata(archive)}
        if archive.owner_id == user.id:
            try:
                approval_archive.require_full_access(db, user, archive)
            except HTTPException:
                pass  
            else:
                from .approval_archive_projection import submitted_fields
                if not shop_id:
                    fields = submitted_fields(db, archive) or fields
                saved.update(attachments=approval_archive.attachment_metadata(db, archive),
                    attachment_sync_status=archive.attachment_sync_status, attachment_error=archive.attachment_error)
    status = str(data.get('status', '')).upper()
    return {'flow_type': flow, 'instance_code': instance_code, 'fields': fields, 'nodes': _nodes(data),
            'approval_name': ('付款申请（旧流程）' if data.get('approval_code') == payment_link.APPROVAL_CODE
                              else approval_hub.FORMS[flow][0]),
            'status': status if status in approval_sync.TERMINAL | {'PENDING'} else 'UNKNOWN',
            'source_started_at': approval_sync.source_time(data.get('start_time')),
            'source_finished_at': approval_sync.source_time(data.get('end_time')),
            **saved,
            **({'payment_rows': rows} if flow == 'PAYMENT' else {})}
