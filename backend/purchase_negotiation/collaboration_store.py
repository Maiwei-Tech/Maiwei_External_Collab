"""Explicitly provisioned private collaboration DB. No DDL in web requests.

Provision: python -m purchase_negotiation.collaboration_store --init
All portal web instances must use the same configured durable local volume.
"""
from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from fastapi import HTTPException


def path():
    from fba_inbound.datadir import data_root
    value = os.getenv('PURCHASE_NEGOTIATION_TASK_DB')
    return Path(value).expanduser().resolve() if value else data_root('data/purchase_collaboration') / 'tasks.sqlite'


def now():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')


def initialize():
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with sqlite3.connect(target) as c:
        version = c.execute('PRAGMA user_version').fetchone()[0]
        if version == 2:
            return
        if version == 1:
            
            c.executescript('''
              BEGIN IMMEDIATE;
              DROP INDEX uq_active_negotiation;
              CREATE UNIQUE INDEX uq_active_negotiation ON tasks(group_key,sku,currency,supplier_key)
                WHERE status NOT IN ('closed','unassigned');
              CREATE UNIQUE INDEX uq_personal_attention ON tasks(manager_id,group_key,sku,currency,supplier_key)
                WHERE status='unassigned';
              PRAGMA user_version=2;
              COMMIT;
            ''')
            return
        if version != 0:
            raise RuntimeError('Unsupported negotiation task database version')
        c.executescript('''
          PRAGMA journal_mode=WAL;
          CREATE TABLE tasks (
            id TEXT PRIMARY KEY, group_key TEXT NOT NULL, sku TEXT NOT NULL,
            currency TEXT NOT NULL, supplier_key TEXT NOT NULL,
            manager_id INTEGER NOT NULL, assignee_id INTEGER,
            status TEXT NOT NULL, priority TEXT NOT NULL,
            reason TEXT NOT NULL, goal TEXT NOT NULL, follow_date TEXT,
            needs_help INTEGER NOT NULL DEFAULT 0, outcome TEXT NOT NULL DEFAULT '',
            snapshot TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            create_key TEXT UNIQUE NOT NULL
          );
          CREATE UNIQUE INDEX uq_active_negotiation ON tasks(group_key,sku,currency,supplier_key)
            WHERE status NOT IN ('closed','unassigned');
          CREATE UNIQUE INDEX uq_personal_attention ON tasks(manager_id,group_key,sku,currency,supplier_key)
            WHERE status='unassigned';
          CREATE INDEX ix_negotiation_owner ON tasks(assignee_id,status,updated_at);
          CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id),
            actor_id INTEGER NOT NULL, actor_name TEXT NOT NULL,
            action TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
            event_key TEXT UNIQUE NOT NULL
          );
          PRAGMA user_version=2;
        ''')
    target.chmod(0o600)


@contextmanager
def connect(write=False):
    target = path()
    if not target.is_file():
        raise HTTPException(503, '议价协作数据库尚未准备，请执行独立初始化；原采购数据仍可查看')
    c = sqlite3.connect(target.as_uri() + ('?mode=rw' if write else '?mode=ro'), uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA foreign_keys=ON')
        if c.execute('PRAGMA user_version').fetchone()[0] != 2:
            raise HTTPException(503, '议价协作数据库版本不匹配，请核对部署')
        c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield c
        if write:
            c.commit()
    except sqlite3.OperationalError as exc:
        if write:
            c.rollback()
        raise HTTPException(503, '议价记录暂时不可用，请稍后重试；已保存记录保留') from exc
    finally:
        c.close()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--init', action='store_true', required=True)
    parser.parse_args()
    initialize()
    from .negotiation_scripts import initialize as initialize_scripts
    initialize_scripts()
    print('Negotiation collaboration database ready')
