"""Purchaser-confirmed Amazon SKU prefix routing; other warehouses are unchanged."""
AMAZON_PREFIXES = (
    (('1AM', 'BJX'), '演示人员005', ('演示人员004', '演示人员037')),
    (('2AM', '4AM', 'CXX'), '演示人员046', ('演示人员050', '演示人员053')),
    (('3AM', 'XL'), '演示人员015', ('演示人员013', '演示人员021')),
)

PREFIX_ACCOUNT_IDS = {'演示人员013': 63}


def amazon_rule(key, sku):
    if key != 'amazon': return None
    value = str(sku or '').strip().upper()
    for prefixes, group, people in AMAZON_PREFIXES:
        if value.startswith(prefixes): return group, people
    return None


def apply_row(key, row):
    rule = amazon_rule(key, row.get('SKU'))
    if rule:
        row['组别'] = rule[0]
        row['groupPeople'] = list(rule[1])
        row['groupBasis'] = '亚马逊SKU前缀指定组别及填写人'
    return rule
