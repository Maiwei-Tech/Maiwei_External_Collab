
"""从 RPA/iPaaS 的审批实例字符串中解析最终物流商。

RPA 入口：
    main(input_string) -> str

需要状态、渠道和诊断信息时：
    resolve_payload(input_string) -> dict

模块不使用 eval；只用 ast.literal_eval 读取 payload 中的字面量字段。
"""

import ast
import json
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple


SENTINEL = "物流决定|"



DEFAULT_BOT_OPEN_IDS = {
    "external_demo_identity",
    "external_demo_identity",
}

CARRIERS = [
    "17FEIA", "亨源顺", "袋你飞", "亨源", "袋数", "易达", "鼎宸",
    "八稳", "坤元", "迅捷", "壹壹", "美邦", "盈和", "续辉",
]

MODE_WORDS = {
    "空派": "air", "空运": "air", "海派": "sea", "海运": "sea",
    "卡航": "land", "卡派": "land", "陆运": "land",
    "铁路": "rail", "铁运": "rail",
}

COUNTRY_MODE_CHANNEL = {
    ("英国", "air"): ["英国空派"],
    ("英国", "sea"): ["英国海派"],
    ("英国", "land"): ["英国卡航"],
    ("英国", "rail"): ["英国铁路"],
    ("德国", "air"): ["德国空派"],
    ("德国", "sea"): ["德国海派"],
    ("德国", "land"): ["德国卡航"],
    ("德国", "rail"): ["德国铁路"],
    ("澳洲", "air"): ["澳洲空派"],
    ("澳洲", "sea"): ["澳洲海运"],
    ("加拿大", "air"): ["加拿大空运", "加拿大空派"],
    ("罗马尼亚", "air"): ["罗马尼亚空运"],
}

PAIRS = {
    ("易达", "英国空派"), ("易达", "德国空派"),
    ("易达", "英国海派"), ("易达", "德国海派"),
    ("鼎宸", "英国卡航"), ("鼎宸", "英国海派"),
    ("鼎宸", "德国海派"), ("鼎宸", "英国铁路"),
    ("鼎宸", "德国卡航"), ("八稳", "澳洲空派"),
    ("八稳", "加拿大空运"), ("八稳", "加拿大空派"),
    ("坤元", "德国卡航"), ("坤元", "德国海派"),
    ("迅捷", "德国空派"), ("迅捷", "德国铁路"),
    ("亨源顺", "英国空派"), ("亨源", "英国空派"),
    ("壹壹", "澳洲空派"), ("美邦", "英国空派"),
    ("美邦", "英国海派"), ("袋你飞", "澳洲海运"),
    ("袋数", "澳洲海运"), ("17FEIA", "罗马尼亚空运"),
    ("续辉", "罗马尼亚空运"), ("盈和", "德国卡航"),
}

COUNTRY_ALIAS = {
    "英国": "英国", "德国": "德国", "澳洲": "澳洲", "澳大利亚": "澳洲",
    "加拿大": "加拿大", "罗马尼亚": "罗马尼亚", "法国": "法国",
    "意大利": "意大利 西班牙", "西班牙": "意大利 西班牙",
    "意大利 西班牙": "意大利 西班牙",
}

TAX_WORDS = ["递延", "PVA", "包税", "DDP", "DDU", "双清"]
TRIGGER = re.compile(r"改发|改走")
CLAUSE_SPLIT = re.compile(r"[，,。;；!！?？\n\r]|@")
NEG = re.compile(r"(不用|不要|不需要|无需|不必|没有|没|别|勿|取消|是否|要不要|能不能|可不可以)")
PAST = re.compile(r"(改发|改走)[^，,。;；]{0,10}(过|了吗|吗|呢|没)$|^(上次|之前|昨天|刚才|上回|已经)")
QUOTE = re.compile(r"^[「『\"'“”]|[」』\"'“”]$|(说|问|提到|写的是|回复)\s*[:：]?\s*(改发|改走)")


class DecisionError(ValueError):
    """当前输入不能安全地产出可自动消费的物流商。"""

    def __init__(self, decision: Dict[str, Any]):
        self.decision = decision
        super().__init__(
            "物流决定不可自动消费: status=%s, reason=%s, blockers=%r"
            % (
                decision.get("status"),
                decision.get("review_reason"),
                decision.get("blockers"),
            )
        )


class Malformed(ValueError):
    pass


def _nz(value: Any) -> str:
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    return re.sub(r"[ \t]+", " ", text).strip()


def _extract_named_literal(source: str, name: str) -> Any:
    """从 ConnectorResult(...) 的 repr 中安全取出 name=<字面量>。"""
    match = re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"\s*=\s*", source)
    if not match:
        raise ValueError("输入中缺少字段: %s" % name)

    start = match.end()
    if start >= len(source):
        raise ValueError("字段 %s 没有值" % name)

    opening = source[start]
    pairs = {"[": "]", "{": "}", "(": ")"}
    if opening in pairs:
        stack: List[str] = []
        quote: Optional[str] = None
        escaped = False
        end = None
        for pos in range(start, len(source)):
            char = source[pos]
            if quote is not None:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in ("'", '"'):
                quote = char
            elif char in pairs:
                stack.append(pairs[char])
            elif char in ("]", "}", ")"):
                if not stack or char != stack.pop():
                    raise ValueError("字段 %s 的括号不匹配" % name)
                if not stack:
                    end = pos + 1
                    break
        if end is None:
            raise ValueError("字段 %s 的值不完整" % name)
        literal = source[start:end]
    elif opening in ("'", '"'):
        quote = opening
        escaped = False
        end = None
        for pos in range(start + 1, len(source)):
            char = source[pos]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                end = pos + 1
                break
        if end is None:
            raise ValueError("字段 %s 的字符串不完整" % name)
        literal = source[start:end]
    else:
        comma = source.find(",", start)
        literal = source[start:] if comma < 0 else source[start:comma]

    return ast.literal_eval(literal)


def _payload_parts(payload: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if isinstance(payload, dict):
        comments = payload.get("comment_list") or payload.get("comments") or []
        form_value = payload.get("form") or []
    elif isinstance(payload, str):
        comments = _extract_named_literal(payload, "comment_list")
        try:
            form_value = _extract_named_literal(payload, "form")
        except ValueError:
            form_value = []
    else:
        raise TypeError("payload 必须是字符串或字典")

    if isinstance(form_value, str):
        form_fields = json.loads(form_value)
    else:
        form_fields = form_value
    if not isinstance(comments, list) or not isinstance(form_fields, list):
        raise ValueError("comment_list/form 结构不正确")
    return comments, form_fields


def get_payload_field(payload: Any, name: str, default: Any = None) -> Any:
    """从字典或 ConnectorResult(...) 字符串中安全读取一个顶层字段。"""
    if isinstance(payload, dict):
        return payload.get(name, default)
    if isinstance(payload, str):
        try:
            return _extract_named_literal(payload, name)
        except ValueError:
            return default
    raise TypeError("payload 必须是字符串或字典")


def get_active_comments(payload: Any) -> List[Dict[str, Any]]:
    """读取并摊平 payload 中未撤回的 comment_list，供其他 RPA 模块复用。"""
    comments, _ = _payload_parts(payload)
    return _flatten(comments)


def _form_value(form_fields: List[Dict[str, Any]], name: str) -> Optional[str]:
    for field in form_fields:
        if field.get("name") == name:
            value = field.get("value")
            return None if value is None else str(value)
    return None


def _normalize_transport(raw: Optional[str]) -> Optional[str]:
    value = _nz(raw)
    if value in ("air", "sea", "land", "rail"):
        return value
    return MODE_WORDS.get(value)


def _flatten(comments: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    for comment in comments or []:
        if int(comment.get("is_delete") or 0) == 0:
            output.append(comment)
        output.extend(_flatten(comment.get("replies") or []))
    return output


def _comment_text(comment: Dict[str, Any]) -> str:
    if "comment" in comment:
        return comment.get("comment") or ""
    content = comment.get("content")
    if isinstance(content, dict):
        return content.get("text") or ""
    try:
        return json.loads(content or "{}").get("text") or ""
    except (TypeError, ValueError):
        return ""


def _comment_author(comment: Dict[str, Any]) -> Optional[str]:
    return comment.get("commentator") or comment.get("open_id")


def _comment_time(comment: Dict[str, Any]) -> int:
    return int(comment.get("create_time") or 0)


def _parse_machine(text: str) -> Optional[Dict[str, str]]:
    raw = text or ""
    lines = [line for line in raw.split("\n") if line.strip()]
    hits = [line for line in lines if SENTINEL in line]
    if not hits:
        return None
    if len(lines) != 1 or len(hits) != 1 or hits[0].count(SENTINEL) != 1:
        raise Malformed("机器决定必须恰好一行且只含一个哨兵")
    segments = hits[0][hits[0].find(SENTINEL):].split("|")
    if len(segments) != 3:
        raise Malformed("哨兵后必须恰好三段")
    carrier, channel = segments[1].strip(), segments[2].strip()
    if not carrier or not channel:
        raise Malformed("承运商或渠道为空")
    return {"carrier": carrier, "channel": channel}


def _find_all(text: str, words: List[str]) -> List[str]:
    found: List[str] = []
    remaining = text.upper()
    for word in sorted(words, key=len, reverse=True):
        if word.upper() in remaining and word not in found:
            found.append(word)
            remaining = remaining.replace(word.upper(), "\0" * len(word))
    return found


def _extract_override(
    text: str,
    country: Optional[str],
    form_transport: Optional[str],
) -> Dict[str, Any]:
    body = "\n".join(line for line in (text or "").split("\n") if SENTINEL not in line)
    body = _nz(body)
    body = re.sub(r"(改发|改走)[ 　:：,，、\-—·]+", r"\1", body)
    clauses = [part for part in CLAUSE_SPLIT.split(body) if TRIGGER.search(part)]
    result: Dict[str, Any] = {
        "status": "REVIEW", "review_reason": None, "carrier": None,
        "channel": None, "tax_attr": None, "raw_clause": None,
        "mode_source": None,
    }
    if not clauses:
        result["review_reason"] = "no_trigger"
        return result

    clause = clauses[-1].strip()
    result["raw_clause"] = clause
    if len(clauses) > 1 and len({item.strip() for item in clauses}) > 1:
        result["review_reason"] = "multi_clause"
        return result
    if NEG.search(clause) or PAST.search(clause) or QUOTE.search(clause):
        result["review_reason"] = "suspect_context"
        return result

    tail = TRIGGER.split(clause, maxsplit=1)[-1].lstrip(" 　:：,，、-—·")
    carriers = _find_all(clause, CARRIERS)
    if len(carriers) != 1:
        result["review_reason"] = "no_carrier" if not carriers else "multi_carrier"
        return result
    carrier = carriers[0]
    result["carrier"] = carrier
    match_kind = "prefix" if tail.upper().startswith(carrier.upper()) else "loose"

    modes = sorted({MODE_WORDS[word] for word in MODE_WORDS if word in clause})
    if len(modes) > 1:
        result["review_reason"] = "multi_mode"
        return result
    if modes:
        mode = modes[0]
        result["mode_source"] = "text"
    elif form_transport:
        mode = form_transport
        result["mode_source"] = "form_fallback"
    else:
        mode = None

    tax = [word for word in TAX_WORDS if word.upper() in clause.upper()]
    if tax:
        result["tax_attr"] = "/".join(tax)
    if not country:
        result["review_reason"] = "no_country"
        return result
    if mode is None:
        result["review_reason"] = "no_mode"
        return result

    channels = COUNTRY_MODE_CHANNEL.get((country, mode), [])
    if not channels:
        result["review_reason"] = "pair_not_exist"
        return result
    if len(channels) > 1:
        result["review_reason"] = "pair_ambiguous"
        return result
    if (carrier, channels[0]) not in PAIRS:
        result["review_reason"] = "pair_not_exist"
        return result
    result["channel"] = channels[0]

    if result["tax_attr"]:
        result["review_reason"] = "tax_attr"
    elif result["mode_source"] == "form_fallback":
        result["review_reason"] = "mode_inferred"
    elif match_kind == "loose":
        result["review_reason"] = "loose_match"
    else:
        result["status"] = "HUMAN_OVERRIDE"
    return result


def resolve_payload(
    payload: Any,
    bot_open_ids: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """返回完整决定；人工改派恒优先于机器推荐。"""
    comments, form_fields = _payload_parts(payload)
    bot_ids = set(bot_open_ids or DEFAULT_BOT_OPEN_IDS)
    country = COUNTRY_ALIAS.get(_nz(_form_value(form_fields, "发货国家")))
    transport = _normalize_transport(_form_value(form_fields, "运输方式"))

    ordered = sorted(_flatten(comments), key=_comment_time)
    output: Dict[str, Any] = {
        "status": "NONE", "source": "none", "carrier": None,
        "channel": None, "country": country, "transport": transport,
        "tax_attr": None, "comment_id": None, "decided_at": None,
        "raw_clause": None, "review_reason": None, "blockers": [],
    }
    machines: List[Tuple[Dict[str, Any], Dict[str, str]]] = []
    humans: List[Dict[str, Any]] = []

    for comment in ordered:
        text = _comment_text(comment)
        if _comment_author(comment) in bot_ids:
            try:
                machine = _parse_machine(text)
            except Malformed as exc:
                output.update(status="MALFORMED", blockers=[str(exc)])
                return output
            if machine:
                machines.append((comment, machine))
        elif TRIGGER.search(_nz(text)):
            humans.append(comment)

    if len(machines) > 1:
        output.update(
            status="MALFORMED",
            blockers=["一个实例里出现 %d 条机器决定" % len(machines)],
        )
        return output

    if humans:
        latest_time = _comment_time(humans[-1])
        tied = [comment for comment in humans if _comment_time(comment) == latest_time]
        results = [
            _extract_override(_comment_text(comment), country, transport)
            for comment in tied
        ]
        signatures = {
            (item["carrier"], item["channel"], item["tax_attr"])
            for item in results
        }
        if len(signatures) > 1:
            output.update(
                status="AMBIGUOUS",
                blockers=[
                    item["raw_clause"] or _comment_text(comment)
                    for item, comment in zip(results, tied)
                ],
            )
            return output
        result, comment = results[-1], tied[-1]
        output.update(
            status=result["status"], source="human",
            carrier=result["carrier"], channel=result["channel"],
            tax_attr=result["tax_attr"], comment_id=comment.get("id"),
            decided_at=latest_time, raw_clause=result["raw_clause"],
            review_reason=result["review_reason"],
        )
        if result["status"] != "HUMAN_OVERRIDE":
            output["blockers"] = [_comment_text(comment)]
        return output

    if machines:
        comment, machine = machines[0]
        output.update(
            status="OK", source="machine", carrier=machine["carrier"],
            channel=machine["channel"], comment_id=comment.get("id"),
            decided_at=_comment_time(comment),
        )
    return output


def get_recommended_carrier(
    payload: Any,
    bot_open_ids: Optional[Iterable[str]] = None,
) -> str:
    """返回最终物流商字符串；非安全状态抛 DecisionError，让 RPA 停下来。"""
    decision = resolve_payload(payload, bot_open_ids=bot_open_ids)
    if decision["status"] not in ("OK", "HUMAN_OVERRIDE") or not decision["carrier"]:
        raise DecisionError(decision)
    return str(decision["carrier"])


def main(input_string: str) -> str:
    """RPA 自定义 Python 模块入口。"""
    return get_recommended_carrier(input_string)
