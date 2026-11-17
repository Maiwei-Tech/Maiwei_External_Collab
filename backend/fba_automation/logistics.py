"""自动入口渠道来源与快照；不修改普通页面的解析规则。"""

from fba_inbound.logistics_carrier import MODE_WORDS, resolve_payload
from fba_inbound.plan_parser import TransportKind, _filename_logistics_channel
from fba_invoice.engine import read_channel_raw

from . import live_feishu
from .errors import AutomationError


def _kind(text, source):
    
    if any(word in text for word in ("空派", "空运", "海派", "海运")):
        text = text.replace("卡派", "")
    modes = {mode for word, mode in MODE_WORDS.items() if word in text}
    modes.update(mode for word, mode in (("空", "air"), ("海", "sea"), ("卡", "land")) if word in text)
    if len(modes) > 1:
        raise AutomationError("CHANNEL_AMBIGUOUS", source + "包含多种运输方式，不能自动确定物流渠道")
    if modes == {"rail"}:
        raise AutomationError("CHANNEL_UNSUPPORTED", source + "为铁路渠道，当前货件流程不支持")
    return {"air": TransportKind.AIR, "sea": TransportKind.SEA,
            "land": TransportKind.TRUCK}.get(next(iter(modes), ""))


def resolve(content, filename, approval_loader):
    raw = str(read_channel_raw(content, filename) or "").strip()
    ambiguous_source = None
    for source, channel in (("sheet", raw), ("filename", _filename_logistics_channel(filename))):
        try:
            kind = _kind(channel, "表格物流渠道" if source == "sheet" else "文件名")
        except AutomationError as error:
            if error.code != "CHANNEL_AMBIGUOUS":
                raise
            
            ambiguous_source = source
            break
        if kind:
            return {"source": source, "channel": channel, "transportKind": kind.value,
                    "invoiceChannel": raw or channel}

    approval = approval_loader()
    try:
        decision = resolve_payload({
            "comment_list": live_feishu.list_comments(approval.instance_code),
            "form": [{"name": "发货国家", "value": approval.delivery_country},
                     {"name": "运输方式", "value": approval.transport_mode}],
        })
    except Exception as error:
        raise AutomationError("CHANNEL_UNRESOLVED", "审批评论读取或解析失败，无法确定物流渠道，请修复后重试") from error
    if decision["status"] in {"OK", "HUMAN_OVERRIDE"}:
        channel, source = str(decision.get("channel") or ""), "approval_comment"
    elif decision["status"] == "NONE":
        if ambiguous_source:
            raise AutomationError("CHANNEL_UNRESOLVED",
                                  "原件物流渠道不明确，审批评论中也没有明确的物流决定，请在审批评论中确认渠道后重试")
        channel, source = str(approval.transport_mode or "").strip(), "approval_form"
    else:
        raise AutomationError("CHANNEL_UNRESOLVED", "审批物流决定存在歧义或待核实的改派，不能自动确定物流渠道")
    kind = _kind(channel, "审批物流渠道")
    if kind is None:
        raise AutomationError("CHANNEL_UNRESOLVED", "表格物流渠道、文件名和审批均未能确定物流渠道")
    return {"source": source, "channel": channel, "transportKind": kind.value,
            "invoiceChannel": channel if ambiguous_source == "sheet" else raw or channel}
