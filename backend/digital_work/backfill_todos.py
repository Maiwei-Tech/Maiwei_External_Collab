"""显式接入存量数字化待办，不发飞书、不启动服务；默认只读预览。"""
import argparse
import json

from digital_work.models import Demand
from digital_work.todo_bridge import pending_tasks, sync


def backfill(db, *, apply=False, demand_ids=None):
    query = db.query(Demand).filter(Demand.status.notin_(['done', 'cancelled'])).order_by(Demand.id)
    if demand_ids:
        query = query.filter(Demand.id.in_(demand_ids))
    
    rows = (query.with_for_update() if apply else query).all()
    preview = [{'demand_id': row.id, 'version': row.version,
                'recipient_ids': list(pending_tasks(row))} for row in rows]
    created = 0
    if apply:
        for row in rows:
            created += len(sync(row, db, silent=True))
        db.commit()
    return {'apply': apply, 'demands': preview, 'created': created, 'feishu_sent': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='显式保存存量待办，不补发飞书')
    parser.add_argument('--demand-id', type=int, action='append', help='限定需求 ID，可重复')
    args = parser.parse_args()
    from database import SessionLocal
    with SessionLocal() as db:
        print(json.dumps(backfill(db, apply=args.apply, demand_ids=args.demand_id), ensure_ascii=False))


if __name__ == '__main__':
    main()
