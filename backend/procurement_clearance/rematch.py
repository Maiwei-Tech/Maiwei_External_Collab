"""Explicit repair of unassigned review batches. No approval/task/ERP mutations."""
import copy
from sqlalchemy import select
from procurement_clearance import records, workflow as w, service, source, native_plans
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review, ClearanceAssignment as Assignment
from procurement_clearance.owner_routing import VERSION


def check(db, run, reviews):
    if run.status != 'succeeded' or run.summary.get('journeyStep', 2) != 2:
        w.fail('仅核对阶段的批次可以重新匹配负责人')
    if any(a.get('instanceCode') or a.get('status') in {'uploading', 'sending', 'unknown'}
           for a in run.summary.get('approvals', {}).values()):
        w.fail('已发起审批或结果待核实，不能重新匹配负责人')
    if any(r.status in {'assigned', 'finalized'} for r in reviews) or db.query(Assignment).filter_by(conversion_id=run.id).first():
        w.fail('已生成运营待办的批次保留原分配，请先按流程撤回')


def repair(uid, run_id):
    w.initialize(uid, run_id)
    with records.SessionLocal() as db:
        run = records.own(db, uid, run_id)
        reviews = db.query(Review).filter_by(conversion_id=run_id, owner_id=uid).all()
        check(db, run, reviews)
        versions = {r.file_key: r.version for r in reviews}
        skus = {r['SKU'] for review in reviews for rows in review.payload['sheets'].values() for r in rows}
    
    
    _, meta = native_plans.latest()
    if not meta.get('historyComplete'):
        w.fail('采购计划历史尚未完整读取，未修改批次')
    identities = source.resolve_identities(skus, cached_only=True)
    if any(not identities.get(s.casefold(), {}).get('planLookup', {}).get('historyComplete') for s in skus):
        w.fail('采购计划历史读取失败，原负责人和方案保持不变')
    count = 0
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one()
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid).order_by(Review.file_key).with_for_update()).scalars().all()
        check(db, run, reviews)
        if {r.file_key: r.version for r in reviews} != versions:
            w.fail('补齐历史期间明细发生变化，请刷新后重新匹配；未覆盖修改')
        for review in reviews:
            payload = copy.deepcopy(review.payload)
            for rows in payload['sheets'].values():
                for row in rows:
                    info = identities.get(row['SKU'].casefold(), {})
                    routing = info.get('ownerRouting', {}).get(row['仓库'])
                    if not routing: w.fail('负责人匹配结果不完整，未修改批次')
                    row.update(routing)
                    row['组别'] = routing.get('resolvedGroup') or row.get('组别', '')
                    row['planLookup'] = info['planLookup']
                    row['planQueriedAt'] = info['planLookup'].get('queriedAt', '')
                    row['planLookupError'] = ''
                    plan, warehouse, match = service.select_plan(info, row['仓库'])
                    if plan:
                        row.update(planCreator=plan.get('creator_real_name', ''), planSn=plan.get('plan_sn', ''),
                                   planCreatedAt=str(plan.get('create_time') or ''), planWarehouse=warehouse, planMatch=match,
                                   planSource=info['planLookup'].get('source', ''), groupPeople=plan.get('group_people', []),
                                   groupBasis=plan.get('group_basis', ''))
                    row['issues'] = [m for m in row.get('issues', []) if not m.startswith(('负责人待确认', '组别待确认'))]
                    if routing.get('ownerRoutingError'): row['issues'].append('负责人待确认：' + routing['ownerRoutingError'])
                    if not row.get('组别'): row['issues'].append('组别待确认')
                    row['displayCreator'] = service.display_creator(row)
                    count += 1
            payload['assignmentRule'] = VERSION
            review.status = 'review'
            w.audit(payload, uid, '补齐完整采购计划历史并重新匹配负责人；库存、价格、运营方案保留，需重新核对')
            w.touch(review, payload)
        run.summary = {**run.summary, 'assignmentRule': VERSION, 'purchasePlanLookup': meta,
                       'ownerRematch': {'at': records.now().isoformat(), 'userId': uid, 'rows': count}}
        db.commit()
    return {'matchedRows': count, 'historyComplete': True, 'queriedAt': meta.get('queriedAt')}
