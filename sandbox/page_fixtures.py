"""Add synthetic page records to an initialized Portal collaboration database."""
from datetime import datetime, timedelta, timezone
import hashlib
import os

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from guard import DATA, PG

PAGE_FIXTURE = 'synthetic-pages-v1'
DEMO_USERS = ('demo_admin', 'demo_manager', 'demo_ops_a', 'demo_ops_b', 'demo_buyer')


def seed_office(db, users, now):
    from company_calendar.models import CalendarEvent, CompanyCalendarDay
    from digital_work.models import Demand, DevelopmentMember, Entry
    from employee_accounts.models import EmployeeAccount
    from exam.assignments import capture_policy_snapshot
    from exam.models import ExamAssignment, ExamAssignmentBatch, ExamPaper, ExamQuestion, ExamSection

    admin, manager, ops_a, ops_b, buyer = users
    today = now.date()
    db.execute(insert(CompanyCalendarDay).values(
        day=today, day_type='workday', note='DEMO：测试排班说明',
        updated_by=admin.id, updated_by_name=admin.full_name
    ).on_conflict_do_nothing(index_elements=['day']))
    for country, label in [('AU', '澳洲'), ('UK', '英国'), ('FR', '法国'), ('DE', '德国')]:
        db.add(CalendarEvent(seed_key=f'collab-page-{country}', country=country, year=today.year,
                             title=f'DEMO：{label}运营活动', kind='promotion', date_status='confirmed',
                             start_date=today, end_date=today + timedelta(days=2),
                             description='虚构运营活动，仅用于测试日历。', updated_by=admin.id))
    for user in users:
        db.add(EmployeeAccount(owner_user_id=user.id, name='DEMO：演示平台账号',
                               login_url='https://example.invalid/demo', username=user.username,
                               password='DEMO_PLACEHOLDER_DOES_NOT_LOG_IN',
                               notes='虚构账号，用于验证分发、可见范围和密码查看。', created_by=admin.id))

    latest = Demand(title='DEMO：整理模拟库存表', description='给虚构商品建立库存查询示例。',
                    requester_id=buyer.id, created_by=buyer.id, coordinator_id=admin.id,
                    status='submitted', acceptance='能按演示 SKU 筛选并核对库存数量。')
    developing = Demand(title='DEMO：增加待办筛选', description='为个人待办增加状态筛选。',
                        requester_id=admin.id, created_by=admin.id, coordinator_id=admin.id,
                        owner_id=manager.id, status='developing', progress=40,
                        assigned_at=now-timedelta(days=2), started_at=now-timedelta(days=1),
                        due_date=today+timedelta(days=7), acceptance='能分别查看待处理和已完成的模拟待办。',
                        developers=[DevelopmentMember(user_id=manager.id, responsibility='验证列表和筛选')])
    db.add_all([latest, developing])
    db.flush()
    db.add(Entry(demand_id=developing.id, kind='communication', content='模拟记录：已核对两种状态。',
                 author_id=manager.id, author_name=manager.full_name))

    section = 'collab-intro'
    paper = ExamPaper(name='DEMO：外部协作环境练习', code='collab-demo-intro', audience='employee',
                      duration_minutes=10, total_score=100, pass_score=60, max_attempts=5,
                      per_section_count={section: 2}, anti_cheat_level='off')
    db.add(paper)
    db.flush()
    db.add(ExamSection(paper_id=paper.id, key=section, label='本地开发'))
    for index, (title, choices, key) in enumerate([
        ('协作环境应该使用哪种数据？', ('真实业务数据', '虚构测试数据'), 'B'),
        ('在哪一步检查测试数据库是否可用？', ('运行 dev.py verify', '修改线上配置'), 'A'),
    ], 1):
        options = [{'key': label, 'text': value} for label, value in zip('AB', choices)]
        db.add(ExamQuestion(paper_id=paper.id, section=section, section_no=index, type='single_choice',
                            title='DEMO：' + title, options=options, correct_key=key, score=50))
    batch = ExamAssignmentBatch(paper_id=paper.id, assigned_by=admin.id,
                                target_snapshot={'user_ids': [user.id for user in users]},
                                policy_snapshot=capture_policy_snapshot(paper))
    db.add(batch)
    db.flush()
    db.add_all([ExamAssignment(batch_id=batch.id, user_id=u.id) for u in users])


def seed_warehouse(db, users, now):
    from purchase_warehouse.exception_center.models import WarehouseException, WarehouseExceptionResolution
    from purchase_warehouse.qc.models import WarehouseQcItem, WarehouseQcUnit
    from purchase_warehouse.receiving.models import WarehousePackage, WarehouseStagingLocation

    admin, _, ops_a, _, buyer = users
    db.execute(insert(WarehouseStagingLocation).values(name='DEMO-A01')
               .on_conflict_do_nothing(index_elements=['name']))
    for i, status in enumerate(('质检中', '已签收', '质检完成'), 1):
        started = now - timedelta(hours=2*i)
        sku, name = f'DEMO-SKU-{i:03}', f'演示商品{i}'
        order = f'DEMO-PO-{i:03}'
        checked = status != '已签收'
        package = WarehousePackage(
            logistics_no=f'DEMO-BOX-{i:03}', no_source='manual',
            match_status='matched', matched_orders_json=[{'order_sn': order}],
            staging_location='质检台' if checked else 'DEMO-A01', status=status,
            company='DEMO 云仓', received_by=admin.id, received_by_name=admin.full_name,
            received_at=started-timedelta(hours=1), remark='模拟收货记录，可用于核对或更正。')
        unit = WarehouseQcUnit(
            target_sku=sku, target_product_name=name,
            status='待质检' if not checked else status, plan_sn=None,
            plan_creator=ops_a.full_name, plan_purchaser=buyer.full_name,
            qc_started_at=started if checked else None,
            qc_started_by=admin.id if checked else None,
            qc_started_by_name=admin.full_name if checked else None,
            qc_at=now-timedelta(minutes=30) if status == '质检完成' else None)
        db.add_all([package, unit])
        db.flush()
        item = WarehouseQcItem(
            package_id=package.id, logistics_no=package.logistics_no,
            unit_id=unit.id, order_sn=order, item_id=92000+i, sku=sku, product_name=name,
            supplier_name='DEMO 供应商', quantity_expected=8+i,
            quantity_actual=6+i if checked else None,
            status=unit.status, picked_by=admin.id if checked else None,
            picked_by_name=admin.full_name if checked else None,
            picked_at=started if checked else None)
        db.add(item)
        db.flush()
        if checked:
            decided = status == '质检完成'
            record = WarehouseException(
                source_type='qc', source_ref=item.id, sku=sku, product_name=name,
                order_sn=order, item_id=item.item_id, quantity_exception=2,
                exception_type='短缺', exception_detail='DEMO：实点少 2 件，待采购确认是否补发。',
                reported_by=admin.id, reported_at=started, owner_role='purchase',
                owner_user_id=buyer.id, owner_name=buyer.full_name,
                status='处理中' if decided else '待决策')
            db.add(record)
            db.flush()
            item.exception_id = record.id
            item.exception_quantity = record.quantity_exception
            if decided:
                db.add(WarehouseExceptionResolution(
                    exception_id=record.id, quantity=2, resupply_decision=True,
                    status='待执行', decided_by=buyer.id, decided_at=started))


def seed_clearance(db, users, now):
    from procurement_clearance import ledger_intake, retention, service, storage, workflow
    from procurement_clearance.models import (
        ClearanceAssignment, ClearanceConversion, ClearanceLiveItem, ClearanceLiveSync, ClearanceReview,
    )
    from procurement_clearance.plan_options import parse
    from uuid import uuid4

    admin, _, ops_a, ops_b, _ = users
    stamp = now.astimezone(timezone.utc)
    add_ledger = db.get(ClearanceLiveSync, 1) is None and db.scalar(select(ClearanceLiveItem.id).limit(1)) is None
    queried = stamp.isoformat()
    source_rows, ledger, identities, plans = [], [], {}, {}
    next_month = (now.date().replace(day=1) + timedelta(days=32)).strftime('%Y-%m')
    warehouses = {key: name for name, (key, _) in service.WAREHOUSES.items()}
    for i, (kind, owner, stock, near, aged) in enumerate([
        ('amazon', ops_a, 32, 8, 16), ('amazon', ops_a, 18, 4, 8),
        ('amazon', ops_a, 9, 6, 0), ('distribution', ops_b, 27, 9, 12),
        ('australia', ops_b, 21, 4, 5), ('multi', ops_b, 11, 0, 7),
    ], 1):
        warehouse, sku, name = warehouses[kind], f'DEMO-SKU-{i:03}', f'演示商品{i}'
        ages = dict(zip(service.AGES, (stock-near-aged, 0, 0, near, aged, 0, 0)))
        row = {'SKU': sku, '品名': name, '仓库': warehouse, '组别': owner.department.name,
               '可用量': stock, '可用锁定量': 0, '待到货量': 0, '期望待到货量': 0,
               '在仓库存': stock, '在途库存': 0, '总库存': stock, '120天以上库存': aged,
               'sourceSheet': 'DEMO 库存快照', 'sourceRow': i+1, **ages}
        identity = retention.key(warehouse, sku)
        inventory = {'sku': sku, 'warehouse': warehouse, 'name': name,
                     'stock': stock, 'available': stock, 'totalStock': stock, 'aged120': aged,
                     'locked': 0, 'pendingArrival': 0, 'expectedArrival': 0, 'transit': 0,
                     'isChild': False, 'ages': ages, 'sourceRows': [row], 'queriedAt': queried}
        choice = {2: f'发走｜月份：{next_month}', 5: '异常｜原因：DEMO 核对旧版包装'}.get(i, '')
        plan = {**parse(choice), 'status': 'draft', 'correction': {
            'fields': {'ownerIds': [owner.id]}, 'ownerNames': [owner.full_name],
            'note': 'DEMO 模拟归属', 'version': 1, 'userId': admin.id, 'updatedAt': queried,
        }}
        plans[sku] = plan
        if add_ledger:
            db.add(ClearanceLiveItem(id=identity, warehouse=warehouse, sku=sku, active=1 if aged else 2,
                                     inventory=inventory, plan=plan, version=1,
                                     fee=retention.forecast(aged, False, plan), updated_at=stamp))
        source_rows.append(row)
        ledger.append((warehouse, sku, inventory))
        identities[sku.casefold()] = {'plans': {warehouse: {
            'plan_sn': f'DEMO-PLAN-{i:03}', 'creator_real_name': owner.full_name,
            'team': owner.department.name, 'plan_source': 'synthetic',
        }}}
    if add_ledger:
        db.add(ClearanceLiveSync(id=1, payload={
            'status': 'succeeded', 'queriedAt': queried, 'source': 'synthetic',
            'fullInventorySnapshot': {'storage': 'database'},
            'databaseSnapshot': {'schema': 1, 'items': len(ledger), 'rows': len(source_rows)},
        }))
    else:
        print('KEEP: existing clearance ledger; adding only the independent demo batch.')

    workbook = ledger_intake.workbook(ledger)
    prices = {'shared': {row['SKU'].casefold(): 3.25 * i for i, row in enumerate(source_rows, 1)}}
    groups, issues = service.convert(source_rows, prices, identities)
    summary = {'fixture': 'DEMO：采购清仓', 'journeyStep': 3, 'inputRows': len(source_rows),
               'retainedRows': 5, 'filterRule': 'aged120_positive_v1',
               'assignmentRule': 'manual_test_override_v1', 'source': 'synthetic'}
    aged_groups = {key: {sheet: [row for row in rows if row['120天以上库存'] > 0]
                         for sheet, rows in sheets.items()} for key, sheets in groups.items()}
    data = storage.save(admin.id, aged_groups, issues, summary, inventory=workbook, analysis_groups=groups)
    run_id = data['id']
    db.add(ClearanceConversion(
        id=run_id, user_id=admin.id, created_at=stamp, completed_at=stamp, status='succeeded',
        inventory_name='DEMO-采购清仓库存.xlsx', prices_name='',
        inventory_sha256=hashlib.sha256(workbook).hexdigest(), prices_sha256=hashlib.sha256(b'').hexdigest(),
        overrides={}, summary=summary, files=data['files'], issues_count=len(issues), error=''))
    for key, owner in [('amazon', ops_a), ('distribution', ops_b)]:
        sheets = aged_groups[key]
        for index, values in enumerate((row for rows in sheets.values() for row in rows), 1):
            values.update(rowId=f'{key}-{index}', assignedOwnerIds=[owner.id],
                          运营方案=plans[values['SKU']]['text'], extensionDeadline=plans[values['SKU']]['deadline'])
            if add_ledger:
                values.update(ledgerId=retention.key(values['仓库'], values['SKU']), ledgerVersion=1,
                              correctionVersion=1)
            service.round_row_money(values, json_values=True)
        payload = {'sheets': sheets, 'assignmentRule': 'manual_test_override_v1', 'source': 'synthetic'}
        [assignee] = workflow.routed_members(db, key, payload)
        workflow.set_scopes(payload, [assignee])
        db.add(ClearanceReview(conversion_id=run_id, file_key=key, owner_id=admin.id,
                               version=1, status='assigned', payload=payload, updated_at=stamp))
        db.add(ClearanceAssignment(
            id=str(uuid4()), conversion_id=run_id, file_key=key, group_name=assignee['group'], user_id=owner.id,
            owner_id=admin.id, status='draft', version=1, notification='disabled',
            notification_note='DEMO：仅站内测试', created_at=stamp, updated_at=stamp))


def seed_weekly_focus(db, users, today):
    from business_fixtures import demo_offers
    from restock_board.weekly_focus import FocusPick, week_start
    from restock_board.weekly_focus_store import POLICY_VERSION, WeeklyFocusBatch, WeeklyFocusItem

    week = week_start(today)
    for owner, sid in [(users[2], 91001), (users[3], 91002)]:
        batch_key = (owner.id, week)
        if db.get(WeeklyFocusBatch, batch_key) is not None:
            continue
        db.add(WeeklyFocusBatch(owner_user_id=owner.id, week_start=week, selected_on=today,
                                source_as_of=today-timedelta(days=1), policy_version=POLICY_VERSION))
        db.flush()
        for offer in demo_offers():
            if offer['sid'] != sid or offer['number'] in (3, 6):
                continue
            pick = FocusPick(owner.full_name, str(sid), offer['asin'], week, today)
            evidence = {'band': 'top', 'priority': {
                'kind': 'supply', 'action': 'DEMO：核对模拟补货建议',
                'offer': {'sid': str(sid), 'asin': offer['asin'], 'sellerSku': offer['seller']},
            }}
            db.add(WeeklyFocusItem(owner_user_id=owner.id, week_start=week, sid=str(sid),
                                   listing_asin=offer['asin'], selected_on=today,
                                   due_on=pick.due_on, evidence=evidence))
        db.flush()


def populate_portal_pages(engine):
    from auth.models import Department, User
    from portal.models import MenuDeptAcl

    target = (engine.url.host, engine.url.port, engine.url.database, engine.url.username)
    if target != PG or os.environ.get('PORTAL_DATA') != str(DATA):
        raise RuntimeError('Page fixtures require the isolated Portal database and file volume')
    with engine.begin() as connection:
        core = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=1 FOR UPDATE')).scalar_one()
        if core != 'synthetic-core-v1':
            raise RuntimeError('Unexpected Portal fixture base')
        applied = connection.execute(text('SELECT version FROM collab_fixture_manifest WHERE id=2')).scalar_one_or_none()
        access_applied = connection.execute(text('SELECT 1 FROM collab_fixture_manifest WHERE id=3')).scalar()
        focus_applied = connection.execute(text('SELECT 1 FROM collab_fixture_manifest WHERE id=4')).scalar()
        if applied == PAGE_FIXTURE and access_applied and focus_applied:
            return
        if applied not in (None, PAGE_FIXTURE):
            raise RuntimeError('Unknown Portal page fixture version')
        with Session(bind=connection) as db:
            accounts = {u.username: u for u in db.scalars(select(User).where(User.username.in_(DEMO_USERS)))}
            users = [accounts[name] for name in DEMO_USERS]
            if applied is None:
                populate_records(db, users)
                connection.execute(text('INSERT INTO collab_fixture_manifest VALUES (2, :version)'),
                                   {'version': PAGE_FIXTURE})
            # Keep the workflow assignable without changing the manager's primary department.
            if not access_applied:
                digital = db.scalars(select(Department).where(Department.name == '数字化')).first()
                if digital is None:
                    digital = Department(name='数字化')
                    db.add(digital)
                if digital not in users[1].departments:
                    users[1].departments.append(digital)
                db.flush()
                db.execute(insert(MenuDeptAcl).values(menu_key='digital_work', department_id=digital.id)
                           .on_conflict_do_nothing())
                connection.execute(text("INSERT INTO collab_fixture_manifest VALUES (3, 'synthetic-digital-work-v1')"))
            if not focus_applied:
                seed_weekly_focus(db, users, datetime.now().date())
                connection.execute(text("INSERT INTO collab_fixture_manifest VALUES (4, 'synthetic-weekly-focus-v1')"))


def populate_records(db, users):
    from portal.models import MenuDeptAcl, Tool, tool_dept_acl

    now = datetime.now()
    seed_office(db, users, now)
    seed_warehouse(db, users, now)
    seed_clearance(db, users, now)
    departments = {users[2].department_id, users[3].department_id}
    db.execute(insert(MenuDeptAcl).values([
        {'menu_key': key, 'department_id': dept} for dept in departments
        for key in ('procurement_clearance', 'warehouse_qc', 'amz_restock_workbench')
    ]).on_conflict_do_nothing())
    tool = Tool(name='DEMO 数字化需求', url='', route='/digital-requests/index',
                category='测试', description='本地需求和处理流程', open_mode='internal')
    db.add(tool)
    db.flush()
    db.execute(tool_dept_acl.insert(), [{'tool_id': tool.id, 'department_id': dept} for dept in departments])
