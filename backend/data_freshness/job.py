"""每日新鲜度巡检任务：停更/查询失败时告警,全绿只记日志。

alert_receive_id 留空 = 只写日志不发消息(默认安全态,收件人由负责人在 config 决定)。
"""
import logging

from config import config
from data_freshness.checker import load_checks, run_checks
from data_freshness.router import _business_engine

logger = logging.getLogger(__name__)


def _verified_ops_client():
    """核验 OPS 应用实际 bot 名称后再允许发送告警。"""
    import json
    import lark_oapi as lark
    from feishu.ops_client import EXPECTED_BOT_NAME, _build_ops_client

    client = _build_ops_client(timeout=8)
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
               .uri('/open-apis/bot/v3/info')
               .token_types({lark.AccessTokenType.TENANT}).build())
    response = client.request(request)
    info = json.loads(response.raw.content)
    if info.get('code') != 0 or (info.get('bot') or {}).get('app_name') != EXPECTED_BOT_NAME:
        raise RuntimeError('OPS 机器人实际名称核验失败，未发送数据新鲜度告警')
    return client


def _cfg():
    section = config.get("data_freshness")
    return section if isinstance(section, dict) else {}


def build_alert_text(results):
    """有问题才有正文;全绿返回 None(不发消息)。"""
    problems = [r for r in results if r["status"] != "ok"]
    if not problems:
        return None
    lines = ["【数据新鲜度告警】考核链路关键表停更/异常:"]
    for r in problems:
        if r["status"] == "stale":
            detail = f"最新 {r['latest']}(已 {r['age_hours']} 小时)" if r["latest"] else "查不到任何数据"
            lines.append(f"- {r['name']}({r['table']}.{r['time_column']}):停更,{detail},阈值 {r['max_age_hours']} 小时")
        else:
            lines.append(f"- {r['name']}({r['table']}):查询失败 {r['error']}")
    lines.append("考核判定前请先确认上游数据已恢复。来源:门户 data_freshness 每日巡检。")
    return "\n".join(lines)


def run_data_freshness_check_job():
    checks = load_checks(_cfg().get("checks"))
    results = run_checks(_business_engine(), checks)
    for r in results:
        logger.info("event=data_freshness.check name=%s table=%s status=%s latest=%s age_hours=%s error=%s",
                    r["name"], r["table"], r["status"], r["latest"], r["age_hours"], r["error"])
    body = build_alert_text(results)
    if body is None:
        return
    receive_id = str(_cfg().get("alert_receive_id") or "").strip()
    if not receive_id:
        logger.warning("event=data_freshness.alert.log_only detail=未配置 alert_receive_id,告警只落日志\n%s", body)
        return
    from feishu.ops_client import EXPECTED_BOT_NAME
    from feishu.service import send_text
    ops_client = _verified_ops_client()
    logger.info("event=data_freshness.alert.sender bot=%s", EXPECTED_BOT_NAME)
    outcome = send_text(
        receive_id,
        body,
        str(_cfg().get("alert_receive_type") or "email"),
        client=ops_client,
    )
    logger.info("event=data_freshness.alert.sent ok=%s detail=%s", outcome.get("ok"),
                outcome.get("message_id") or outcome.get("error"))
