"""Opt-in read-only queue timing: python benchmark_ops_queue.py --user NAME."""
import argparse
import cProfile
import json
import pstats
from time import perf_counter

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from auth.models import User
from db_url import build_main_db_url
from mwkj2_api.inventory_router import _get_engine, restock_suggestions_queue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', required=True)
    parser.add_argument('--shop', default='all')
    parser.add_argument('--bundle', action='store_true')
    parser.add_argument('--budget', type=float, default=5)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--verify-launch', action='store_true',
                        help='Compare full payload with the previous eager launch-date read')
    args = parser.parse_args()
    portal = create_engine(build_main_db_url(charset=False), connect_args={
        'options': '-c default_transaction_read_only=on -c statement_timeout=30000'})
    business = _get_engine()

    @event.listens_for(business, 'begin')
    def readonly(conn):
        conn.exec_driver_sql('SET TRANSACTION READ ONLY')

    profile = cProfile.Profile()
    with Session(portal) as db:
        user = db.query(User).filter(User.full_name == args.user, User.is_active.is_(True)).one()
        for _ in range(args.repeat):
            started = perf_counter()
            call = profile.runcall if args.profile else lambda fn, **kwargs: fn(**kwargs)
            result = call(restock_suggestions_queue,
                shop=args.shop, operator='all', team='all', grade='all', search=None,
                state='pending', diagnosis_action='all', page=1, size=25, compact=True,
                include_state_pages=args.bundle, include_weekly_execution=False,
                tag=None, current_user=user, db=db)
            elapsed = perf_counter() - started
            print(json.dumps({'seconds': round(elapsed, 3), 'counts': result['stateCounts'],
                'items': len(result['items']), 'bundle': args.bundle}, ensure_ascii=False), flush=True)
        if args.verify_launch:
            from unittest.mock import patch
            from mwkj2_api import inventory_router
            original = inventory_router._fetch_ops_terminal_restock_candidates

            def eager(*positional, **kwargs):
                kwargs['include_launch_dates'] = True
                return original(*positional, **kwargs)

            with patch.object(inventory_router, '_fetch_ops_terminal_restock_candidates', eager):
                previous = restock_suggestions_queue(
                    shop=args.shop, operator='all', team='all', grade='all', search=None,
                    state='pending', diagnosis_action='all', page=1, size=25, compact=True,
                    include_state_pages=args.bundle, include_weekly_execution=False,
                    tag=None, current_user=user, db=db)
            assert previous == result, 'Queue payload changed when launch-date reads were deferred'
            print('Full payload matches eager launch-date query', flush=True)
    if args.profile:
        pstats.Stats(profile).strip_dirs().sort_stats('cumulative').print_stats('inventory_router|jingpu|queue|listing', 25)
    raise SystemExit(0 if elapsed <= args.budget else 1)


if __name__ == '__main__':
    main()
