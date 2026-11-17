"""Stable source-column dictionary; indexes are zero based in payload.values."""
SUMMARY = ['原组别', '质检单品数量', '质检单品费用', '质检组合品数量', '质检组合品费用', '拆货费用',
           '借货费用', '延长在仓费用', '来货异常费用', '入库打包费总计', 'FBA出库数量', 'FBA出库费用',
           '寄样出库费用', '弃置出库费用', '出库打包费总计', '分组总计', '项目总计']
SKU = ['SKU', '质检入库量', '质检费用', '质检单个费用', '拆货入库量', '拆货费用', '拆货单个费用',
       '借货入库量', '借货费用', '借货单个费用', '延长在仓数量', '延长在仓费用', '延长在仓单个费用',
       '不良数量', '来货异常费用', '异常单个费用', '单个产品入库费', '出库量', '出货费用（元）',
       '出货单个费用', '寄样数量', '寄样费用（元）', '寄样单个费用', '弃置数量', '弃置费用（元）',
       '弃置单个费用', '单个产品出库费', '单个产品打包费']
APPENDIX = ['原组别', '质检入库数量', '拆货数量', '借货数量', '延长在仓数量', '异常数量', '出货数量', '寄样数量', '弃置数量']


def columns(section):
    labels, offset = (SUMMARY, 0) if section == '汇总' else ((APPENDIX, 18) if section == '附件一' else (SKU, 0))
    result = [{'key': str(i + offset), 'label': label,
               'description': f'原工作表第{i + offset + 1}列缓存值；空白保留为空，原单价不重算。'} for i, label in enumerate(labels)]
    
    result[1:1] = [{'key': 'group', 'label': '组别', 'description': '原组别分隔符前的内容；SKU页未提供则为空。'},
                   {'key': 'owner', 'label': '负责人', 'description': '原组别第一个连字符后的内容；未提供则为空。'}]
    return result
