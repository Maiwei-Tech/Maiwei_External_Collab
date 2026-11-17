"""Explicit, read-only APISpace lookup; never invoked by queue rendering.

Optional empty fields must be omitted (APISpace otherwise reports signature errors).
Only selected trace event fields are returned for authorized display;
credentials and unrelated response fields are never returned.
"""
from datetime import datetime, timedelta, timezone

import requests
import re

BASE_URL = "https://eolink.o.apispace.com/wlgj1/paidtobuy_api/"
CST = timezone(timedelta(hours=8))

ERROR_MESSAGES = {
    'phone_verification': '号码校验未通过，请填写该运单的收件手机号或后四位后重新查询。',
    'timeout': '物流服务响应超时，签收状态未知；未自动重试。',
    'network': '无法连接物流服务，签收状态未知；未自动重试。',
    'auth': '物流服务拒绝鉴权，请管理员检查令牌及接口授权。',
    'quota': '物流查询服务未开通或套餐调用次数已用完，请管理员检查 APISpace 订阅或流量包。',
    'rate_limit': '物流服务请求受限，请稍后由人工重新查询。',
    'http_error': '物流服务返回 HTTP 错误，请管理员核查服务状态。',
    'missing_trace': '物流服务本次未返回该运单的物流数据，签收状态未知；未自动重试，请联系数字化部门核查。',
    'invalid_response': '物流服务返回格式异常或缺少轨迹状态，无法判断签收。',
    'provider_error': '物流服务返回查询失败，未提供可识别的具体原因。',
    'no_data': '物流服务提示暂无轨迹，请核对运单号与承运商；不代表未签收。',
    'parameters': '物流查询参数不完整或被服务商拒绝，请核对承运商、运单及所需信息。',
    'internal': '物流查询处理异常，请联系数字化部门核查。',
    'identity_mismatch': '物流服务返回的运单或承运商与请求不一致或缺失，状态待核实。',
    'sign_evidence_incomplete': '物流服务标记已签收，但签收节点或时间不完整，暂不确认签收。',
    'sign_evidence_conflict': '物流签收主状态与后续轨迹存在冲突，签收状态待核实。',
    'historical_unverified': '历史签收记录尚未通过完整校验，需重新核验。',
    'admin_recheck': '管理员已撤销此物流缓存的确认状态，待重新核验。',
}


def trace_failure(kind, *, http_status=None, provider_code=None):
    result = {'status': 'unavailable', 'signed_at': None,
              'error_kind': kind, 'error_message': ERROR_MESSAGES[kind]}
    if isinstance(http_status, int) and 100 <= http_status <= 599:
        result['http_status'] = http_status
    
    if provider_code is not None and re.fullmatch(r'[0-9]{1,6}', str(provider_code)):
        result['provider_code'] = str(provider_code)
    return result


def trace_body(tracking, carrier, tel=None):
    body = {"cpCode": carrier, "mailNo": tracking}
    if tel and str(tel).strip():
        body["tel"] = str(tel).strip()
    return body


def parse_trace(payload, *, tracking=None, carrier=None):
    if not isinstance(payload, dict):
        return trace_failure('invalid_response')
    if payload.get("success") is not True:
        if str(payload.get('code')) == '602':
            return trace_failure('phone_verification', provider_code='602')
        message = str(payload.get('message') or payload.get('msg') or payload.get('error_msg') or payload.get('errorMessage') or '').lower()
        kind = 'provider_error'
        for category, words in [('quota', ('余额不足', '次数不足', '额度不足', '套餐已用完')),
                                ('auth', ('鉴权', '签名', 'token', '未授权')),
                                ('rate_limit', ('频率', '限流', '频繁')),
                                ('no_data', ('暂无轨迹', '暂无物流', '无物流信息', '单号不存在')),
                                ('parameters', ('参数', '手机号', '手机尾号'))]:
            if any(word in message for word in words):
                kind = category
                break
        return trace_failure(kind, provider_code=payload.get('code', payload.get('error_code')))
    trace = payload.get("logisticsTrace")
    if trace is None or trace == {}:
        return trace_failure('missing_trace')
    if not isinstance(trace, dict) or not isinstance(trace.get('logisticsStatus'), str) or not trace['logisticsStatus']:
        return trace_failure('invalid_response')
    if tracking is not None or carrier is not None:
        if (str(trace.get('mailNo') or '').strip().upper() != str(tracking or '').strip().upper()
                or str(trace.get('cpCode') or '').strip().upper() != str(carrier or '').strip().upper()):
            return trace_failure('identity_mismatch')
    history = []
    events = trace.get("logisticsTraceDetailList")
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        description = event.get('desc')
        if not isinstance(description, str) or not description.strip():
            continue
        at = None
        try:
            timestamp = float(event['time'])
            if timestamp > 0:
                value = datetime.fromtimestamp(timestamp / 1000, CST)
                if value <= datetime.now(CST):
                    at = value.isoformat()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            pass
        history.append({'time': at, 'description': description.strip()})
    history.sort(key=lambda item: item['time'] or '', reverse=True)
    extra = {'history': history} if history else {}
    
    if trace.get("logisticsStatus") != "SIGN":
        return {"status": "not_confirmed", "signed_at": None, **extra}
    dates, stages = [], []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        try:
            timestamp = float(event["time"])
            if timestamp <= 0:
                continue
            at = datetime.fromtimestamp(timestamp / 1000, CST)
            if at <= datetime.now(CST):
                stage = event.get('logisticsStatus')
                if stage:
                    stages.append((at, stage))
                if stage == 'SIGN':
                    dates.append((at, event.get('desc')))
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
    if not dates:
        return {**trace_failure('sign_evidence_incomplete'), **extra}
    latest = max(at for at, _ in dates)
    if any(at > latest and stage != 'SIGN' for at, stage in stages):
        return {**trace_failure('sign_evidence_conflict'), **extra}
    first = min(dates, key=lambda item: item[0])
    result = {"status": "signed", "signed_at": first[0].isoformat(), **extra}
    if tracking is not None and carrier is not None:
        result['sign_verified'] = True
    if first and isinstance(first[1], str) and first[1].strip():
        result['signed_detail'] = first[1].strip()
    return result


def query_trace(*, tracking, carrier, token, tel=None, session=requests):
    """One explicitly requested paid lookup; no retries, writes or scheduling."""
    if not token or not tracking or not carrier:
        return trace_failure('parameters')
    try:
        response = session.post(
            BASE_URL + "trace_search",
            headers={"X-APISpace-Token": token, "Content-Type": "application/json"},
            json=trace_body(tracking, carrier, tel), timeout=15,
        )
        response.raise_for_status()
        return parse_trace(response.json(), tracking=tracking, carrier=carrier)
    except requests.Timeout:
        return trace_failure('timeout')
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        kind = ('auth' if status in (401, 403)
                else 'quota' if status == 416
                else 'rate_limit' if status == 429
                else 'http_error')
        return trace_failure(kind, http_status=status)
    except requests.RequestException:
        return trace_failure('network')
    except (ValueError, TypeError, AttributeError):
        return trace_failure('invalid_response')
