"""Persisted run intent and short transactions; no worker threads or DDL in HTTP requests."""
from datetime import datetime, timedelta
import json
from uuid import uuid4

from sqlalchemy import text
from . import store

LEASE_SECONDS = 120
MAX_RECOVERIES = 3
MAX_RECHECKS = 3


class QueueConflict(ValueError):
    pass


class QueueUnavailable(RuntimeError):
    pass


def _date(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def _write(conn, batch_id, **fields):
    conn.execute(text(f"UPDATE {store.BATCH_TABLE} SET " +
                      ', '.join(f'{key}=:{key}' for key in fields) +
                      ', updated_at=CURRENT_TIMESTAMP WHERE id=:bid'),
                 {**fields, 'bid': batch_id})


def _rows(conn, batch_id):
    return [dict(r) for r in conn.execute(text(
        f'SELECT id,excel_row,status,stage,result_json,updated_at,recheck_attempts, '
        f'source_sku,msku,shop_id,variation_group,parent_msku '
        f'FROM {store.ROW_TABLE} WHERE batch_id=:b ORDER BY excel_row'),
        {'b': batch_id}).mappings()]


def _require_ready(batch):
    if batch is None:
        raise LookupError('批次不存在')
    if not {'run_token', 'run_row_id'}.issubset(batch):
        raise QueueUnavailable('批量任务队列尚未升级，请运维执行 Listing 业务库 20260908_01 迁移')


def _busy(batch, now):
    expiry = _date(batch.get('lease_expires_at'))
    return batch['status'] == 'queued' or bool(batch.get('run_token') and expiry and expiry > now)


def _recover_rows(conn, rows, now, *, owned=False, legacy=False):
    for row in rows:
        if row['status'] != 'running':
            continue
        if not owned and _date(row.get('updated_at') or now) > now - timedelta(minutes=15):
            raise QueueConflict('这一批仍有正在推进的行，请稍后刷新')
        
        group = str(row.get('variation_group') or '').strip()
        legacy_parent = legacy and group and row['stage'] in ('images','preview')
        if legacy_parent:
            from .variation import parent_sku
            members = [r for r in rows if str(r.get('variation_group') or '').strip() == group
                       and r.get('shop_id') == row.get('shop_id')]
            parent = parent_sku(group,members)
            result = store._load(row.get('result_json'), {})
            result.update(submissionTarget='parent',legacyParentUncertain=True)
            conn.execute(text(f"UPDATE {store.ROW_TABLE} SET stage='variation', "
                              "parent_msku=:p,result_json=:r WHERE id=:i"),
                         {'p':parent,'r':json.dumps(result,ensure_ascii=False),'i':row['id']})
        uncertain = row['stage'] in ('submit', 'variation') or legacy_parent
        status = 'checking' if uncertain else 'pending'
        conn.execute(text(f'''UPDATE {store.ROW_TABLE} SET status=:s,
            note=:n, updated_at=CURRENT_TIMESTAMP WHERE id=:i'''),
            {'s': status, 'i': row['id'], 'n': ('上次提交结果未确定，只回查 Amazon，不重复提交'
             if uncertain else '上次执行中断，等待继续处理')})


def _account_finished_row(conn, batch):
    rid = batch.get('run_row_id')
    if rid is None:
        return
    status = conn.execute(text(f'SELECT status FROM {store.ROW_TABLE} WHERE id=:i AND batch_id=:b'),
                          {'i': rid, 'b': batch['id']}).scalar()
    if status not in (None, 'pending', 'running'):
        batch['run_processed'] = int(batch.get('run_processed') or 0) + 1
        batch['run_row_id'] = None
        _write(conn, batch['id'],run_processed=batch['run_processed'],run_row_id=None)


def enqueue(engine, batch_id, *, submit=False, limit=0, requested_by=''):
    with engine.begin() as conn:
        batch = store.lock_batch(conn, batch_id)
        _require_ready(batch)
        now = store.db_now(conn)
        if _busy(batch, now):
            raise QueueConflict('这一批已排队或正在执行，请勿重复启动')
        rows = _rows(conn, batch_id)
        _recover_rows(conn, rows, now, owned=bool(batch.get('run_token')),
                      legacy=not batch.get('run_requested_at'))
        for row in rows:
            
            if submit and store.effective_status(row) == 'previewed':
                conn.execute(text(f"UPDATE {store.ROW_TABLE} SET status='pending', "
                    "note='预检已通过，等待真提交', updated_at=CURRENT_TIMESTAMP WHERE id=:i"),
                    {'i': row['id']})
        rows = _rows(conn, batch_id)
        runnable = sum(r['status'] in ('pending', 'checking', 'accepted') for r in rows)
        if not runnable:
            raise ValueError('没有待跑行：试跑通过后请勾选真提交；失败行请先重试；已提交行不会重复上架')
        
        conn.execute(text(f"UPDATE {store.ROW_TABLE} SET recheck_attempts=0 "
                          "WHERE batch_id=:b AND status IN ('checking','accepted')"), {'b': batch_id})
        _write(conn, batch_id, status='queued', run_submit=int(submit), run_limit=int(limit),
               run_processed=0, run_row_id=None, run_attempts=0, recheck_attempts=0, run_requested_at=now,
               run_available_at=now, run_requested_by=requested_by[:80], run_token=None,
               lease_expires_at=None, heartbeat_at=None,
               note='已持久化排队，等待调度器执行' + ('（真提交）' if submit else '（仅预检；不确定提交只回查）'))
    return {'queued': runnable}


def claim(engine):
    with engine.begin() as conn:
        now = store.db_now(conn)
        
        ids = conn.execute(text(f'''SELECT id FROM {store.BATCH_TABLE}
            WHERE run_requested_at IS NOT NULL
              AND status IN ('queued','running','checking')
              AND (run_available_at IS NULL OR run_available_at<=:now)
              AND (lease_expires_at IS NULL OR lease_expires_at<=:now)
            ORDER BY run_available_at, id LIMIT 20'''), {'now': now}).scalars().all()
        for bid in ids:
            batch = store.lock_batch(conn, bid)
            if batch['status'] not in ('queued','running','checking') or \
                    (_date(batch.get('lease_expires_at')) or now) > now:
                continue
            attempts = int(batch.get('run_attempts') or 0)
            if batch.get('run_token'):
                _account_finished_row(conn, batch)
                attempts += 1
                _recover_rows(conn, _rows(conn, bid), now, owned=True)
                if attempts >= MAX_RECOVERIES:
                    _write(conn, bid, status='paused', run_token=None, lease_expires_at=None,
                           run_attempts=attempts, note='连续执行中断，已暂停；请检查错误后手动继续')
                    continue
            token = uuid4().hex
            fields = dict(status='running', run_token=token, heartbeat_at=now,
                          lease_expires_at=now + timedelta(seconds=LEASE_SECONDS), run_attempts=attempts)
            _write(conn, bid, **fields)
            return {**batch, **fields}
    return None


def heartbeat(engine, batch_id, token):
    with store.run_owner(batch_id, token), engine.begin() as conn:
        store._assert_owner(conn, batch_id)
        now = store.db_now(conn)
        _write(conn, batch_id, heartbeat_at=now,
               lease_expires_at=now + timedelta(seconds=LEASE_SECONDS))


def finish_quantum(engine, batch, *, processed=0):
    bid = batch['id']
    with engine.begin() as conn:
        store._assert_owner(conn, bid)
        current = store.lock_batch(conn, bid)
        rows = _rows(conn, bid)
        statuses = [store.effective_status(r) for r in rows]
        completed = int(current.get('run_processed') or 0) + processed
        if 'running' in statuses:
            raise RuntimeError('执行片段返回时仍有 running 行')
        if 'pending' in statuses:
            limited = current['run_limit'] and completed >= current['run_limit']
            status = 'paused' if limited else 'queued'
            note = '已达到本次处理上限，剩余行等待手动继续' if limited else '等待处理下一行'
        elif any(s in ('checking','accepted') for s in statuses):
            can_check = any(r['status'] in ('checking','accepted') and
                            int(r.get('recheck_attempts') or 0) < MAX_RECHECKS for r in rows)
            status = 'checking' if can_check else 'paused'
            note = ('提交结果待回查，不会重复提交' if can_check else
                    '回查达到上限，提交结果仍待核实；请在卖家后台核对或手动继续回查')
        elif 'previewed' in statuses:
            status, note = 'previewed', '预检处理结束，预检通过行尚未提交 Amazon'
        elif 'failed' in statuses or 'blocked' in statuses:
            status, note = 'failed', '本次处理结束，仍有失败或被拦截行'
        else:
            status, note = 'done', '本次处理结束；可售状态以 Amazon 后台为准'
        _write(conn, bid, status=status, note=note, run_processed=completed, run_attempts=0,
               done_rows=sum(s in ('done','need_image') for s in statuses),
               failed_rows=statuses.count('failed'), ok_rows=sum(s != 'blocked' for s in statuses),
               run_available_at=store.db_now(conn) + timedelta(seconds=60 if status == 'checking' else 0),
               run_token=None, lease_expires_at=None, run_row_id=None)
    return status


def fail_quantum(engine, batch, note):
    with engine.begin() as conn:
        current = store.lock_batch(conn, batch['id'])
        if not current or current.get('run_token') != batch['run_token']:
            return
        attempts = int(current.get('run_attempts') or 0) + 1
        _account_finished_row(conn, current)
        _recover_rows(conn, _rows(conn, batch['id']), store.db_now(conn), owned=True)
        _write(conn, batch['id'], status='paused' if attempts >= MAX_RECOVERIES else 'queued',
               run_attempts=attempts, run_token=None, lease_expires_at=None,
               run_available_at=store.db_now(conn) + timedelta(seconds=60 * attempts),
               note=('执行中断，已暂停：' if attempts >= MAX_RECOVERIES else '执行中断，等待恢复：') + note[:350])


def _record_manual_retry(engine, conn, row, *, requested_by=''):
    """Append before clearing failure fields, using the exact persisted Listing identity."""
    from listing.constants import LISTING_RECORDS_TABLE
    from listing.services.listing_records import append_listing_lifecycle_event

    result = store._load(row.get('result_json'), {})
    parent = result.get('parentSubmission') or {}
    sku = ((parent.get('msku') or row.get('parent_msku'))
           if result.get('submissionTarget') == 'parent' else row.get('msku'))
    if not sku or not row.get('shop_id') or not row.get('marketplace_id'):
        return  
    binary = 'BLOB' if conn.dialect.name == 'sqlite' else 'BINARY'
    record = conn.execute(text(f'''SELECT seller_id, sid, shop_name, product_type
        FROM {LISTING_RECORDS_TABLE}
        WHERE shop_id=:shop AND marketplace_id=:mp AND sku=:sku
          AND CAST(marketplace_id AS {binary})=CAST(:mp AS {binary})
          AND CAST(sku AS {binary})=CAST(:sku AS {binary})
        LIMIT 1'''), {'shop': row['shop_id'], 'mp': row['marketplace_id'], 'sku': sku}).mappings().first()
    if not record:
        return
    append_listing_lifecycle_event(
        engine, connection=conn,
        shop={'id': row['shop_id'], 'sid': record['sid'], 'shopName': record['shop_name']},
        auth={'seller_id': record['seller_id']}, sku=sku, marketplace_id=row['marketplace_id'],
        product_type=record['product_type'], operation='LOCAL_VALIDATION', status='RETRY', stage='retry',
        actor_name=requested_by or None, issues=store._load(row.get('issues_json'), []),
        label='已手动重置失败行，等待重新选择预检或正式提交',
        snapshot={'previousStage': row.get('stage'), 'previousStatus': row.get('status'),
                  'batchId': row.get('batch_id'), 'bulkRowId': row['id']})


def retry_failed(engine, batch_id, *, include_need_image=False, requested_by='',
                 row_ids=None, acknowledge_manual=False):
    from . import retry_policy

    selected = None if row_ids is None else set(row_ids)
    if selected is not None and (not selected or len(row_ids) > 2000
                                 or any(type(rid) is not int or rid <= 0 for rid in row_ids)):
        raise ValueError('请选择有效的行 ID（单次最多 2000 行）')
    if acknowledge_manual and selected is None:
        raise ValueError('请明确选择已修正资料的失败行')
    with engine.begin() as conn:
        batch = store.lock_batch(conn, batch_id)
        _require_ready(batch)
        now = store.db_now(conn)
        if _busy(batch, now):
            raise QueueConflict('批次仍在执行，不能同时重置行')
        lock = '' if conn.dialect.name == 'sqlite' else ' FOR UPDATE'
        rows = [dict(r) for r in conn.execute(text(
            f'SELECT * FROM {store.ROW_TABLE} WHERE batch_id=:b ORDER BY excel_row{lock}'),
            {'b': batch_id}).mappings()]
        if selected is not None and not selected.issubset({r['id'] for r in rows}):
            raise ValueError('所选行不存在于当前批次，请刷新后重新选择')
        retry_rows = []
        for original in rows:
            if selected is not None and original['id'] not in selected:
                continue
            decision = retry_policy.classify(original)
            image = decision['category'] == 'need_image'
            allowed = decision['eligible'] and (
                include_need_image if image else
                not decision['requires_confirmation'] or (selected is not None and acknowledge_manual))
            if not allowed:
                if selected is not None:
                    raise QueueConflict(f"第 {original['excel_row']} 行不能重置：{decision['action']}")
                continue
            retry_rows.append(original)
        for original in retry_rows:
            rid = original['id']
            previous = store._load(original.get('result_json'), {})
            history = list(previous.pop('retryHistory', []) or [])
            issues = store._load(original.get('issues_json'), [])
            history.append({
                'at': now.isoformat(timespec='seconds'), 'by': requested_by[:80],
                'status': original['status'], 'stage': original['stage'],
                'note': str(original.get('note') or '')[:500],
                'issues': retry_policy.issue_summary(issues), 'issues_count': len(issues),
                'result': retry_policy.receipt_summary(previous),
            })
            
            if len(json.dumps(history, ensure_ascii=False).encode('utf-8')) > retry_policy.RETRY_HISTORY_MAX_BYTES:
                raise QueueConflict('该行重试历史已较长，请转单条工作台核对；原失败记录已保留')
            active = {'retryHistory': history}
            parent = previous.get('parentSubmission')
            if isinstance(parent, dict) and parent:
                
                active['parentSubmission'] = retry_policy.receipt_summary({'parentSubmission': parent})['parentSubmission']
            result = json.dumps(active, ensure_ascii=False)
            _record_manual_retry(engine, conn, original, requested_by=requested_by)
            conn.execute(text(f"UPDATE {store.ROW_TABLE} SET status='pending',stage='pending',"
                "note=NULL,issues_json=NULL,payload_json=NULL,result_json=:result,"
                "updated_at=CURRENT_TIMESTAMP WHERE id=:i"), {'i': rid, 'result': result})
        
        if retry_rows:
            statuses = [store.effective_status(r) for r in _rows(conn,batch_id)]
            _write(conn, batch_id, status='paused', run_token=None, lease_expires_at=None,
                   done_rows=sum(s in ('done','need_image') for s in statuses),
                   failed_rows=statuses.count('failed'), ok_rows=sum(s != 'blocked' for s in statuses),
                   note='所选行已回到待跑，将重新读取资料；请选择预检或真提交后继续')
    return len(retry_rows)
