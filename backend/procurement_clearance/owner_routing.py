"""Versioned five-warehouse ownership; pure decisions, never edits approval snapshots."""
VERSION = 'five_warehouse_owners_v3_single_amazon'
SUPPORTED_VERSIONS = {VERSION, 'five_warehouse_owners_v2'}
TEAMS = {'演示人员046': ('演示人员018', '演示人员016', '演示人员050', '演示人员053'),
         '演示人员005': ('演示人员004', '演示人员037'), '演示人员015': ('演示人员013', '演示人员021')}
FIXED = {'演示业务组09': '演示人员036', 'Temu本地仓': '演示人员041', 'Shein本地仓': '演示人员029'}
ALLOWED = {n for names in TEAMS.values() for n in names}


def people(plan):
    from procurement_clearance.source import remark_people
    name = str(plan.get('creator_real_name') or '').strip()
    return remark_people(plan.get('plan_remark'), plan.get('remark')) if name == '超级管理员' else ([name] if name else [])


def history(plan):
    
    return plan.get('owner_history', [])


def merge_history(*plans):
    evidence = {}
    for plan in plans:
        for row in history(plan):
            for name in people(row):
                old = evidence.get(name)
                if old is None or (str(row.get('create_time')), str(row.get('plan_sn'))) > (str(old.get('create_time')), str(old.get('plan_sn'))):
                    evidence[name] = {k: v for k, v in row.items() if k != "owner_history"}
    unique = {r['plan_sn']: r for r in evidence.values()}
    return sorted(unique.values(), key=lambda r: (str(r.get('create_time')), r['plan_sn']))


def person_group(name, context):
    person = context.get(name, {})
    groups = person.get('shops') or person.get('structure') or person.get('departments') or []
    return list(groups) if len(groups) == 1 else []


def newest_plans(info):
    """Current and historical valid evidence, newest first across warehouses."""
    records = {}
    for current in info.get('plans', {}).values():
        for plan in [current, *history(current)]:
            if str(plan.get('status', '-2')) not in {'2', '-2'}:
                continue
            key = (str(plan.get('create_time') or ''), str(plan.get('plan_sn') or ''),
                   str(plan.get('warehouse_name') or ''))
            records[key] = {k: v for k, v in plan.items() if k != 'owner_history'}
    return [records[key] for key in sorted(records, reverse=True)]


def ordered_people(plan):
    names = people(plan)
    if str(plan.get('creator_real_name') or '').strip() != '超级管理员':
        return names
    remark = str(plan.get('plan_remark') or '') + '\n' + str(plan.get('remark') or '')
    return sorted(names, key=lambda name: remark.find(name) if name in remark else len(remark))


def first_amazon_owner(sku, info, group, names, context):
    from procurement_clearance.assignment_rules import amazon_rule
    prefix = amazon_rule('amazon', sku)
    target = prefix[0] if prefix else group
    plans = newest_plans(info)
    allowed = set(TEAMS[target]) if target in TEAMS else ALLOWED
    for plan in plans:
        for name in ordered_people(plan):
            if name in allowed:
                team = next(g for g, members in TEAMS.items() if name in members)
                return [name], team, '有效采购计划由新到旧首次命中组内指定负责人', [plan], ''
    if target in TEAMS:
        basis = 'SKU前缀归组' if prefix else '最新计划组别'
        return [TEAMS[target][0]], target, basis + '；无直接命中，取组内名单第一位', [], ''
    for plan in plans:
        for name in ordered_people(plan):
            person = context.get(name, {})
            matches = set(person.get('shops', [])) | set(person.get('structure', [])) | set(person.get('departments', []))
            team = next((g for g in TEAMS if g in matches), None)
            if team:
                evidence = {'planSn': plan.get('plan_sn'), 'person': name, 'groups': [team],
                            'shops': person.get('shops', []), 'structure': person.get('structure', []),
                            'departments': person.get('departments', [])}
                return [TEAMS[team][0]], team, '历史创建人由新到旧首次关联目标组；取组内名单第一位', [evidence], ''
    if names == ['演示人员017'] and group == '演示业务组05':
        return names, group, '演示业务组05演示人员017商品保留演示人员017', [], ''
    return [], group, '历史负责人待确认', [], '未匹配指定组别或历史负责人，请确认归属'


def resolve(sku, warehouse, info, context, heads):
    from procurement_clearance import service
    plan, _, _ = service.select_plan(info, warehouse)
    names = people(plan)
    group = plan.get('team', '')
    evidence = []
    error = ''
    basis = ''
    owners = []
    if warehouse in FIXED:
        owners = [FIXED[warehouse]]
        groups = person_group(owners[0], context)
        group = '、'.join(groups) or group
        basis = '仓库固定负责人'
    elif warehouse == '演示业务组07':
        if not names: error = '最新有效采购计划未识别到创建人'
        for name in names:
            person = context.get(name, {})
            if person.get('statuses') == ['正常']:
                owners.append(name)
                evidence.append({'person': name, 'basis': '通讯录正常'})
                continue
            groups = person_group(name, context)
            candidates = sorted({n for g in groups for n in heads.get(g, [])
                                 if context.get(n, {}).get('statuses') == ['正常']})
            if not candidates:
                error = '创建人缺失或非正常在职，部门负责人待确认'
            else:
                owners.extend(candidates)
                if groups: group = '、'.join(groups)
            evidence.append({'person': name, 'groups': groups, 'owners': candidates,
                             'basis': '创建人缺失或离职，转部门负责人'})
        basis = '最新有效计划创建人；通讯录缺失或离职转部门负责人'
    elif warehouse == '演示业务组08':
        owners, group, basis, evidence, error = first_amazon_owner(sku, info, group, names, context)
    else:
        return {}
    if error: owners = []  
    return {'ownerRoutingVersion': VERSION, 'resolvedOwners': sorted(set(owners)),
            'resolvedGroup': group, 'ownerRoutingBasis': basis, 'ownerRoutingError': error,
            'ownerRoutingEvidence': evidence}


def load_heads():
    from procurement_clearance import records
    from auth.models import User, Department
    with records.SessionLocal() as db:
        users = {p.id: p.full_name for p in db.query(User).filter(User.is_active.is_(True))}
        return {d.name: sorted({users[i] for i in (d.head_user_ids or []) if i in users})
                for d in db.query(Department)}


def account_ids(names, by_name):
    """Keep established same-name account handling and the confirmed Peng account."""
    from procurement_clearance.assignment_rules import PREFIX_ACCOUNT_IDS
    ids = set()
    for name in names:
        users = [u for u in by_name.get(name, []) if u.is_active]
        if name in PREFIX_ACCOUNT_IDS:
            users = [u for u in users if u.id == PREFIX_ACCOUNT_IDS[name]]
        if not users:
            return set(), name + '未找到可用门户账号'
        ids.update(u.id for u in users)
    return ids, ''


def routed_members(db, payload):
    from auth.models import User
    from collections import defaultdict
    by_name = defaultdict(list)
    for u in db.query(User).filter(User.is_active.is_(True)):
        by_name[u.full_name or u.username].append(u)
    buckets = {}
    for rows in payload['sheets'].values():
        for row in rows:
            names = row.get('resolvedOwners', [])
            ids, account_error = account_ids(names, by_name)
            error = row.get('ownerRoutingError') or account_error
            expected = payload.get('assignmentRule', VERSION)
            if expected not in SUPPORTED_VERSIONS or row.get('ownerRoutingVersion') != expected:
                error = '缺少本版本负责人依据，请重新生成批次'
            if not names and not error: error = '负责人待确认'
            manual_id = payload.get('manualRecipients', {}).get(row['rowId'])
            if manual_id is not None and error:
                person = db.get(User, manual_id)
                valid = person is not None and person.is_active
                names = [person.full_name or person.username] if valid else []
                ids = {manual_id} if valid else set()
                error = '' if valid else '采购指定的填写人账号已失效，请重新选择'
            group = row.get('resolvedGroup') or row.get('组别') or '组别待确认'
            label = group + ' / ' + ('、'.join(names) or '负责人待确认')
            bucket = buckets.setdefault(label, {'group': label, 'rows': 0, 'rowIds': [],
                'userIds': sorted(ids), 'name': '、'.join(names), 'error': '', 'skus': [], 'items': []})
            if error:
                bucket['error'] = error; bucket['userIds'] = []
            bucket['rows'] += 1
            bucket['rowIds'].append(row['rowId'])
            bucket['skus'].append(row['SKU'])
            bucket['items'].append({'rowId': row['rowId'], 'sku': row['SKU'],
                                    'product': row.get('品名', ''), 'warehouse': row.get('仓库', '')})
    return [buckets[k] for k in sorted(buckets)]
