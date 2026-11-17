"""Explicit product selection dates, independent of upload and ERP creation times."""
from datetime import date, datetime, timedelta
import math
import re
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
INVALID = "选品时间须为有效日期（YYYY-MM-DD）"
FORMULA = "选品时间不能使用公式，请填写实际日期"
FUTURE = "选品时间不能晚于今天"
_TEXT = re.compile(
    r"^(\d{4})([-/])(\d{1,2})\2(\d{1,2})"
    r"((?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?)?)$"
)


def normalize(value, *, excel=False, date1904=False, today=None):
    """Only a workbook parser may interpret serials or native date objects."""
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, str) and value.strip().startswith("="):
        raise ValueError(FORMULA)
    try:
        if isinstance(value, bool):
            raise ValueError(INVALID)
        if excel and isinstance(value, (date, datetime)):
            parsed = value
        elif excel and isinstance(value, (int, float)):
            if not math.isfinite(value) or value < (0 if date1904 else 1):
                raise ValueError(INVALID)
            
            if not date1904 and 60 <= value < 61:
                raise ValueError(INVALID)
            epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
            parsed = epoch + timedelta(days=value + (1 if not date1904 and value < 60 else 0))
        elif isinstance(value, str):
            match = _TEXT.fullmatch(value.strip())
            if not match:
                raise ValueError(INVALID)
            text = f"{match[1]}-{int(match[3]):02}-{int(match[4]):02}{match[5]}"
            parsed = datetime.fromisoformat(text) if match[5] else date.fromisoformat(text)
        else:
            raise ValueError(INVALID)
        if isinstance(parsed, datetime):
            parsed = (parsed.astimezone(ZONE) if parsed.tzinfo else parsed).date()
    except (ValueError, OverflowError, TypeError):
        raise ValueError(INVALID) from None
    if parsed > (today or datetime.now(ZONE).date()):
        raise ValueError(FUTURE)
    return parsed.isoformat()
