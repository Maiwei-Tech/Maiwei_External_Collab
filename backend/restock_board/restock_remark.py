"""Read explicit operator decisions from the existing append-only feedback logs."""
import re


REMARK_PREFIX = '[备货备注] 是否继续备货：'


def remark_from_log(log, source='restock_stage_action_log'):
    if not log:
        return None
    match = re.fullmatch(r'\[备货备注\] 是否继续备货：(是|否)；原因：(.+)',
                         str(log.get('note') or ''), re.DOTALL)
    if not match or not match[2].strip():
        return None
    return dict(choice='yes' if match[1] == '是' else 'no',
                label='继续备货' if match[1] == '是' else '不备货／不采购',
                reason=match[2], createdBy=log.get('createdBy') or '',
                createdAt=log.get('createdAt') or '', id=log.get('id'), source=source)


def apply_restock_remark(row, remark):
    if not remark:
        return
    current = row.get('restockRemark')
    if current:
        old_time = str(current['createdAt']).replace('T', ' ')
        new_time = str(remark['createdAt']).replace('T', ' ')
        if old_time > new_time:
            return
        if old_time == new_time:
            if current['source'] == remark['source']:
                if (current.get('id') or 0) > (remark.get('id') or 0):
                    return
            elif current['choice'] == 'no':
                
                return
    row['restockRemark'] = remark
    if remark['choice'] == 'no' and (not row.get('executionStop')
            or row['executionStop'].get('action') == '不备货／不采购'):
        row['executionStop'] = dict(label=remark['label'], note=remark['reason'],
            recordId=remark['id'], recordedAt=remark['createdAt'],
            action='不备货／不采购', source=remark['source'])
    elif (row.get('executionStop') or {}).get('action') == '不备货／不采购':
        row.pop('executionStop', None)
