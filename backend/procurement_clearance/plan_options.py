"""Structured clearance choices, with readable text for existing Excel consumers.

Legacy snapshots are read unchanged. New UI writes use the explicit prefixes;
month-end is computed on the server rather than trusting a supplied deadline.
"""
import calendar
import re
from fastapi import HTTPException

PREFIXES = {"disposal": "弃置｜店铺：", "ship": "发走｜月份：", "exception": "异常｜原因："}
OWNER_SUGGESTION = '\n建议负责人：'


def file_text(text):
    """Business-facing Excel wording; never discard the stored shipping year."""
    value = str(text or "")
    if value.startswith(PREFIXES['disposal']):
        return '弃置' + value[len(PREFIXES['disposal']):].strip()
    if value.startswith(PREFIXES['ship']):
        month = value[len(PREFIXES['ship']):].strip()
        if re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])', month):
            return f'{int(month[-2:])}月发走'
    return value


def parse(text, deadline="", *, strict=False):
    text = str(text or "").strip()
    for kind, prefix in PREFIXES.items():
        if not text.startswith(prefix):
            continue
        value = text[len(prefix):].strip()
        result = {"kind": kind, "text": prefix + value, "deadline": ""}
        if kind == "disposal":
            if not value or len(value) > 200:
                raise HTTPException(422, "选择弃置必须填写店铺名（最多200字）")
            result["shopName"] = value
        elif kind == "ship":
            if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", value):
                raise HTTPException(422, "选择发走必须选择月份（YYYY-MM）")
            year, month = map(int, value.split("-"))
            result.update(shipMonth=value, deadline=f"{value}-{calendar.monthrange(year, month)[1]:02d}")
        else:
            reason, separator, suggested = text[len(prefix):].rpartition(OWNER_SUGGESTION)
            if separator:
                value = reason.strip()
                suggested = suggested.strip()
                if len(suggested) > 80 or '\n' in suggested or '\r' in suggested:
                    raise HTTPException(422, '建议负责人最多80字，请填写姓名')
                result['suggestedOwner'] = suggested
            if not value or len(value) > 1800:
                raise HTTPException(422, "选择异常必须填写原因（最多1800字）")
            result["reason"] = value
        return result
    if strict and text:
        raise HTTPException(422, "请选择弃置并填写店铺、发走月份，或异常原因")
    return {"kind": "legacy" if text else "", "text": text, "deadline": deadline or ""}


def apply_row(row, *, strict=False):
    plan = parse(row.get("运营方案"), row.get("extensionDeadline", ""), strict=strict)
    row.update(运营方案=plan["text"], extensionDeadline=plan["deadline"], planChoice=plan)
    return plan


def is_open_exception(text, exception=None):
    """One predicate for paginated previews, daily lists and filtered exports."""
    return str(text or '').strip().startswith(PREFIXES['exception']) and (exception or {}).get('status', 'open') == 'open'


def is_exception(text):
    """Daily browsing includes both pending and already handled exception plans."""
    return str(text or '').strip().startswith(PREFIXES['exception'])
