"""运单内容识别与采购关联；包裹身份始终保留本箱号码。"""
from __future__ import annotations

import re
import os
from hashlib import sha256
from typing import Any, Optional


_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_MMM_FIELD = re.compile(
    r"\s*(['\"])(k[1235])\1\s*:\s*(['\"])([A-Za-z0-9]*)\3\s*(,|$)"
)
INVALID_CODE = "未识别出快递单号，请对准面单上的运单条码重扫，或手动输入快递单号"


def parse_waybill(raw: Any) -> dict:
    value = str(raw or "").strip()
    if value.startswith("MMM="):
        
        if len(value) > 512 or not value.startswith("MMM={") or not value.endswith("}"):
            raise ValueError(INVALID_CODE)
        body = value[5:-1]
        fields = {}
        position = 0
        while position < len(body):
            match = _MMM_FIELD.match(body, position)
            if not match or match[2] in fields:
                raise ValueError(INVALID_CODE)
            fields[match[2]] = match[4]
            position = match.end()
            if match[5] == ',' and position == len(body):
                raise ValueError(INVALID_CODE)
        if (set(fields) != {'k1', 'k2', 'k3', 'k5'}
                or not re.fullmatch(r'S[A-Za-z0-9]+', fields['k1'])
                or not re.fullmatch(r'S[A-Za-z0-9]+', fields['k2'])
                or not re.fullmatch(r'S[0-9]{11,17}', fields['k5'])):
            raise ValueError(INVALID_CODE)
        return {'number': fields['k5'], 'kind': 'child', 'format': 'sxjd_mmm'}
    if not _NUMBER.fullmatch(value) or value.upper() in {'NULL', 'NONE'}:
        raise ValueError(INVALID_CODE)
    return {'number': value, 'kind': 'plain', 'format': 'plain'}


def normalize_waybill(raw: Any) -> str:
    return parse_waybill(raw)['number']


def validated_parent(req: Any) -> Optional[str]:
    value = getattr(req, 'parent_logistics_no', None)
    if not value or not str(value).strip():
        return None
    if os.getenv('WAREHOUSE_PARENT_LINK_WRITES_ENABLED', '1').strip().lower() in {'0', 'false', 'off'}:
        raise ValueError('母子单关联当前处于只读兼容阶段，请联系主管核对')
    parent = parse_waybill(value)
    if parent['kind'] != 'plain':
        raise ValueError('请扫描或输入面单上的母单号，不要把子单号作为母单')
    if re.fullmatch(r'PO[0-9]+', parent['number'], re.I):
        raise ValueError('这里填写母单号，采购单请在原输入框查询')
    if not getattr(req, 'parent_confirmed', False):
        raise ValueError('请先核对面单，确认本箱与母单的对应关系')
    child = getattr(req, 'logistics_no', None) or getattr(req, 'manual_no', None)
    if child and normalize_waybill(child) == parent['number']:
        raise ValueError('本箱单号和母单号不能相同')
    return parent['number']


def package_lookup_numbers(package: Any) -> list[str]:
    """母号仅在关系已明确确认时参与采购查询，旧行继续使用原号码。"""
    own = getattr(package, 'logistics_no', None)
    numbers = [own] if own else []
    parent = getattr(package, 'parent_logistics_no', None)
    evidence = getattr(package, 'parent_relation_json', None)
    if parent and isinstance(evidence, dict) and evidence.get('confirmed') is True:
        try:
            normalized = parse_waybill(parent)
        except ValueError:
            return numbers
        if normalized['kind'] == 'plain' and normalized['number'] not in numbers:
            numbers.append(normalized['number'])
    return numbers


def confirmed_parent_clause(db, model):
    """SQL与Python均只认可JSON布尔true，不将字符串转布尔或触发PG转换错误。"""
    from sqlalchemy import and_, false, func

    dialect = db.get_bind().dialect.name
    column = model.parent_relation_json
    if dialect == 'sqlite':
        return func.json_type(column, '$.confirmed') == 'true'
    value = column['confirmed']
    if dialect == 'postgresql':
        return and_(func.jsonb_typeof(value) == 'boolean', value.as_string() == 'true')
    if dialect == 'mysql':
        return and_(func.json_type(value) == 'BOOLEAN', value.as_string() == 'true')
    return false()


def lock_waybill_family(db, number: str, parent: Optional[str] = None) -> None:
    """PG事务内串行化同票登记；不同子号的唯一索引不足以防母号与子号竞态。"""
    from sqlalchemy import text

    if db.get_bind().dialect.name != 'postgresql':
        return
    for value in sorted({number, parent} - {None, ''}):
        key = int.from_bytes(sha256(('warehouse-waybill:' + value).encode()).digest()[:8],
                             'big', signed=True)
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})
