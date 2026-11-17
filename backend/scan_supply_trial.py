"""Explicit tester-only scan. No main import, scheduler, ERP or notifications.

Default is a read-only preview; --generate saves ONLY supply_test audit records.
"""
import argparse
import json
from pathlib import Path
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import joinedload

from config import config
from db_url import build_main_db_url
import database
from auth.models import User
from mwkj2_api import inventory_router as inv
from restock_board import supply_trial as service
from restock_board.supply_trial_router import Scope, current_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', type=int, required=True)
    parser.add_argument('--operator')
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    service.require_tester(args.user_id)
    database.init_db(build_main_db_url(config['database'], charset=False))
    report = dict(testOnly=True, externalWrites=False, generated=args.generate,
                  scannedAt=datetime.now(inv.CN_TZ).isoformat(), operatorResults=[], rows=[])
    with database._SessionLocal() as db:
        user = db.query(User).options(joinedload(User.role)).filter_by(id=args.user_id,is_active=True).one()
        
        from portal.menu_access import require_any_menu
        require_any_menu('amz_merchandising','amz')(user,db)
        with inv.connect_with_retry(inv._get_engine()) as conn:
            sids=inv._resolve_sid_filter(user,db,conn)
            allowed=inv._resolve_restock_operator_scope(user,db)
            p={}
            scope=inv._sid_in_clause(sids,p,'s.sid','scan_sid')
            teams=inv._in_clause(inv.PH_GROUPS,p,'scan_team')
            operators=list(conn.execute(text(f"""
                SELECT DISTINCT s.Merchandising FROM amz_shop_list s
                WHERE s.Marketing_Team IN ({teams}) {scope}
                ORDER BY s.Merchandising
            """),p).scalars())
        operators=[op for op in operators if op and (allowed is None or op in allowed)
                   and (not args.operator or args.operator==op)]
        for operator in operators:
            try:
                rows=current_rows(Scope(operator=operator),user,db)
                candidates=[r for r in rows if r['kind'] in ('urgent','second')]
                report['rows'].extend(candidates)
                result=service.generate(db,user.id,rows) if args.generate else dict(candidates=len(candidates))
                report['operatorResults'].append(dict(operator=operator,ok=True,**result))
                print(json.dumps(dict(operator=operator,**result),ensure_ascii=True),flush=True)
            except Exception as exc:
                db.rollback()
                report['operatorResults'].append(dict(operator=operator,ok=False,error=type(exc).__name__))
                print(json.dumps(dict(operator=operator,error=type(exc).__name__),ensure_ascii=True),flush=True)
    report['complete']=bool(operators) and all(r['ok'] for r in report['operatorResults'])
    report['rows'].sort(key=lambda r:(not r['costumePriority'],r['kind'],r['operator'],r['sku']))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(complete=report['complete'],operators=len(operators),candidates=len(report['rows']))))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
