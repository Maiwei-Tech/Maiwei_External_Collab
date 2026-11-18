"""Smoke checks for the screens using the synthetic page fixtures."""
from datetime import date, timedelta


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(request, admin, ops_a, ops_b):
    def demo_skus(rows):
        return {r['sku'] for r in rows if r.get('sku', '').startswith('DEMO-SKU-')}

    clearance = '/api/procurement-clearance'
    aged = request(f'{clearance}/daily-inventory?q=DEMO-SKU-', token=admin)
    expect(len(demo_skus(aged['items'])) >= 5, 'Missing demo aged inventory')
    a = demo_skus(request(f'{clearance}/daily-inventory?q=DEMO-SKU-', token=ops_a)['items'])
    b = demo_skus(request(f'{clearance}/daily-inventory?q=DEMO-SKU-', token=ops_b)['items'])
    expect(a and b and a.isdisjoint(b), 'Clearance daily inventory ownership differs from fixture')
    runs = request(f'{clearance}/my-records', token=admin)['items']
    run = next(r for r in runs if r.get('inventoryName', '').startswith('DEMO-'))
    flow = request(f"{clearance}/conversions/{run['id']}/workflow", token=admin)
    expect(any(file['tasks'] for file in flow['files']), 'Clearance sample workflow has no assigned file')
    tasks = request(f'{clearance}/plan-tasks', token=ops_a)['items']
    for task in [t for t in tasks if t['conversionId'] == run['id']]:
        detail = f"{clearance}/plan-tasks/{task['id']}"
        expect(request(detail, token=ops_a)['rows'], 'No items in demo clearance assignment')
        request(detail, token=ops_b, expected=404)
        break
    else:
        raise RuntimeError('No demo clearance assignment')

    warehouse = '/api/purchase-warehouse'
    arrivals = request(f'{warehouse}/receiving/packages', token=admin)['items']
    expect(sum(r['logistics_no'].startswith('DEMO-BOX-') for r in arrivals) >= 3, 'Missing demo receiving rows')
    qc = request(f'{warehouse}/qc/home', token=admin)
    expect(qc['mine'] and qc['to_board'], 'Missing demo quality inspection states')
    search = request(f'{warehouse}/qc/entry/search?q=DEMO-BOX-002', token=admin)
    expect(any(row['logistics_no'] == 'DEMO-BOX-002' for row in search['rows']), 'Demo waiting box not found')
    errors = request(f'{warehouse}/exception-center/list?sku=DEMO-SKU-001', token=admin)['records']
    expect(errors, 'Missing demo warehouse exception')
    exception = request(f"{warehouse}/exception-center/{errors[0]['id']}", token=admin)
    expect(exception['exception']['sku'] == 'DEMO-SKU-001', 'Demo warehouse exception detail did not load')

    home = request('/api/portal/ops-home-summary', token=admin)
    expect(home['enabled'] and len(home['trend']) == 7 and home['kpis']['restock_available'],
           'Home sales trend or restock metrics missing')
    queue = request('/api/restock-suggestions/queue?state=all', token=admin)
    expect(any(r.get('localSku', '').startswith('DEMO-SKU-') for r in queue['items']),
           'Demo product operations queue is empty')
    restock = request('/api/restock-snapshot-workbench', token=admin)
    expect(restock['items'], 'Demo restock snapshot is empty')
    shipped = request('/api/restock-suggestions/shipping-launch', token=admin)
    states = {r['launchStatus'] for r in shipped['items'] if r['localSku'].startswith('DEMO-SKU-')}
    expect({'pending', 'launched'} <= states, 'Shipment and first-available scenarios are missing')
    expect(not request('/api/feishu/my-avatar', token=admin)['ok'], 'Demo account resolved an external avatar')

    metadata = request('/api/digital-work/meta', token=admin)
    expect(metadata['coordinator_id'] == 10001 and metadata['developers'], 'Demo intake and developer roles are missing')
    demands = request('/api/digital-work/demands?q=DEMO', token=admin)['items']
    expect({'submitted', 'developing'} <= {d['status'] for d in demands}, 'Digital-work scenarios are missing')
    exam = request('/api/exam/my/assignments', token=admin)
    expect(any('外部协作环境练习' in a['paper_name'] for a in exam), 'Demo exam assignment is missing')
    accounts = request('/api/my-accounts', token=ops_a)
    expect(any(a['name'].startswith('DEMO：') and a['username'] == 'demo_ops_a' for a in accounts),
           'Demo employee account is missing')
    expect(all(a['username'] != 'demo_ops_b' for a in accounts), 'An unrelated demo account is visible')
    today = date.today()
    dates = f'start={today-timedelta(days=365)}&end={today+timedelta(days=7)}'
    events = request('/api/company-calendar/events?' + dates, token=admin)['events']
    expect(any(e['title'].startswith('DEMO：') for e in events), 'Demo calendar events are missing')
    print('PASS: clearance, receiving/QC/exception, home KPIs, restock/shipping, digital work, exam, accounts and calendar')
