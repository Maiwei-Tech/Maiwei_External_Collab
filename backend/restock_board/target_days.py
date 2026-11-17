"""Shared exact-offer target settings, journaled separately from operational feedback.

Only the next generator consumes these settings. Never mutate frozen suggestions.
"""
import hashlib
import json
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

ACTION = 'restock_target_days'


class DaysIdentity(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sid: str = Field(min_length=1, max_length=32, pattern=r'^\d+$')
    asin: str = Field(min_length=1, max_length=16)
    sellerSku: str = Field(min_length=1, max_length=128)
    localSku: str = Field(min_length=1, max_length=120)


class DaysWrite(DaysIdentity):
    days: StrictInt | None = Field(ge=1, le=180)
    revision: StrictInt = Field(ge=0)


def identity(row):
    return dict(sid=str(row.get('sid') or '').strip(),
        asin=str(row.get('asin') or '').strip().upper(),
        sellerSku=str(row.get('sellerSku') or row.get('sku') or '').strip(),
        localSku=str(row.get('localSku') or '').strip())


def setting_key(row):
    row = identity(row)
    parts = [ACTION, row['sid'], row['asin'], row['sellerSku'].lower(), row['localSku'].lower()]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def record(log, target):
    payload = log['request_json']
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict) or not isinstance(payload.get('identity'), dict):
        raise ValueError('Invalid target settings payload')
    if setting_key(payload.get('identity') or {}) != setting_key(target):
        raise ValueError('Target settings identity mismatch')
    value = payload['days']
    if value is not None and (type(value) is not int or not 1 <= value <= 180):
        raise ValueError('Invalid saved target days')
    return dict(status='available', days=value, revision=log['id'],
        previousDays=payload.get('previousDays'), createdBy=log['actor'], createdAt=str(log['created_at']))


def read(conn, target, *, history=False, locking=False):
    suffix = ' FOR UPDATE' if locking and conn.dialect.name == 'mysql' else ''
    logs = conn.execute(text('''SELECT id, actor, request_json, created_at
        FROM ops_action_log WHERE proposal_id=:key AND action=:action AND status='recorded'
        ORDER BY id DESC LIMIT ''' + ('30' if history else '1') + suffix),
        dict(key=setting_key(target), action=ACTION)).mappings().all()
    records = [record(log, target) for log in logs]
    return dict(setting=records[0] if records else dict(status='available', days=None, revision=0),
        history=records if history else [])


def append(conn, target, days, revision, actor):
    current = read(conn, target, locking=True)['setting']
    if revision != current['revision']:
        raise HTTPException(409, '备货天数已被其他人修改，请重新打开核对后保存')
    if current['days'] == days:
        return read(conn, target, history=True)
    payload = dict(identity=identity(target), days=days, previousDays=current['days'],
        effect='next_generation')
    conn.execute(text('''INSERT INTO ops_action_log
        (proposal_id, action, actor, request_json, status)
        VALUES (:key, :action, :actor, :payload, 'recorded')'''),
        dict(key=setting_key(target), action=ACTION, actor=actor,
            payload=json.dumps(payload, ensure_ascii=False)))
    return read(conn, target, history=True)


def attach(conn, rows):
    targets = {setting_key(row): identity(row) for row in rows
        if all(identity(row).values())}
    for row in rows:
        row['restockDaysSetting'] = dict(status='available', days=None, revision=0)
    if not targets:
        return
    query = text('''SELECT l.id, l.proposal_id, l.actor, l.request_json, l.created_at
        FROM ops_action_log l JOIN (
            SELECT proposal_id, MAX(id) id FROM ops_action_log
            WHERE action=:action AND status='recorded' AND proposal_id IN :keys
            GROUP BY proposal_id
        ) latest ON latest.id=l.id''').bindparams(bindparam('keys', expanding=True))
    try:
        settings = {}
        keys = list(targets)
        for offset in range(0, len(keys), 250):
            for log in conn.execute(query, dict(action=ACTION, keys=keys[offset:offset+250])).mappings():
                settings[log['proposal_id']] = record(log, targets[log['proposal_id']])
        for row in rows:
            if setting_key(row) in settings:
                row['restockDaysSetting'] = settings[setting_key(row)]
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        for row in rows:
            row['restockDaysSetting'] = dict(status='unavailable', days=None, revision=None)
