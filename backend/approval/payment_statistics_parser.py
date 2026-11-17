"""Conservative, side-effect-free parsing of historical Feishu payment forms.

Only text explicitly present in a form may establish ownership.  The source
snapshot remains in PaymentInstance.raw_data; derived rows never copy payment
reasons, bank details, passwords, or applicant details.
"""

import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation


OLD_PAYMENT_APPROVAL_CODE = "00000000-0000-4000-8000-d6904a3f8a16"
PARSER_VERSION = "1"
_SITE = "AU|US|CA|MX|BR|UK|GB|DE|FR|IT|ES|NL|SE|PL|BE|IE|JP|SG|AE|SA|IN|TR|ZA"
_SHOP = re.compile(
    rf"(?<![A-Za-z0-9_])(?:BT|AC|A|M)\d{{1,4}}(?:[-－](?:{_SITE}))?(?![A-Za-z0-9_]|-[A-Za-z0-9])",
    re.IGNORECASE,
)
_PLATFORM = re.compile(r"TEMU|SHEIN|EMAG|TIKTOK|WALMART|EBAY|ETSY|速卖通|希音|沃尔玛", re.I)
_PLATFORM_SHOP = re.compile(
    r"(?<![A-Za-z])(?:TEMU|SHEIN|EMAG|TIKTOK|WALMART|EBAY|ETSY)"
    r"(?:店铺)?[：: -]+(?=[A-Z0-9_-]*\d)(?:[A-Z][A-Z0-9_-]{1,30}|\d{1,6})(?![A-Za-z0-9_])",
    re.I,
)
_SENSITIVE = re.compile(
    r"密码|口令|验证码|账号|帐号|账户|开户|银行卡|收款码|支付宝|微信号|"
    r"https?://|www\.|[\w.+-]+@[\w.-]+|password|secret|token|api[ _-]?key|"
    r"\d{7,}", re.I,
)
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?![A-Za-z0-9_.])")
_MONEY_UNIT = re.compile(r"\s*(人民币|美元|美金|欧元|英镑|澳元|加元|日元|CNY|RMB|USD|EUR|GBP|AUD|CAD|JPY|元)(?![A-Za-z])", re.I)
_UNIT_CURRENCY = {
    "人民币": "CNY", "元": "CNY", "RMB": "CNY", "CNY": "CNY",
    "美元": "USD", "美金": "USD", "USD": "USD", "欧元": "EUR", "EUR": "EUR",
    "英镑": "GBP", "GBP": "GBP", "澳元": "AUD", "AUD": "AUD",
    "加元": "CAD", "CAD": "CAD", "日元": "JPY", "JPY": "JPY",
}
_QUANTITY = re.compile(r"\s*(?:个|条|件|天|月|年|张|家|套|次|小时|pcs(?![A-Za-z]))", re.I)
_FEE_SEMANTICS = re.compile(r"(?<![A-Za-z])VAT(?![A-Za-z])|包装法|续费|年费|服务费|注册费|税费|申报费|认证费|商标注册|品牌豁免", re.I)


def _text(value):
    return unicodedata.normalize("NFKC", value).strip() if isinstance(value, str) else ""


def _labels(values):
    if isinstance(values, dict):
        values = [v for entries in values.values() if isinstance(entries, (list, tuple, set)) for v in entries]
    return sorted({_text(v) for v in (values or []) if _text(v)}, key=lambda v: (-len(v), v))


def _shops(text):
    matches = list(_PLATFORM_SHOP.finditer(text))
    matches += [m for m in _SHOP.finditer(text) if not any(p.start() <= m.start() < p.end() for p in matches)]
    return sorted({m.group().upper().replace("－", "-") for m in matches})


def _groups(text, labels):
    remaining = text
    found = []
    for label in labels:
        if label not in remaining:
            continue
        
        if label in {"迈为", "数字化"} and not re.search(
            rf"(?:小组|组别|团队|部门)\s*[:：]?\s*{re.escape(label)}|{re.escape(label)}(?:小组|组|部)", remaining
        ):
            continue
        found.append(label)
        remaining = remaining.replace(label, " ")
    return sorted(found)


def _decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not amount.is_finite() or amount < 0 or amount >= Decimal("10000000000000000"):
        return None
    if amount.as_tuple().exponent < -4:
        return None
    return amount


def _native_amount(field):
    ext = field.get("ext") or {}
    if isinstance(ext, str):
        try:
            ext = json.loads(ext)
        except (ValueError, TypeError):
            ext = {}
    currency = _text(ext.get("currency")).upper() if isinstance(ext, dict) else ""
    return _decimal(field.get("value")), currency if re.fullmatch(r"[A-Z]{3}", currency) else None


def _one(fields, name, field_type=None):
    matches = [f for f in fields if f.get("name") == name and (not field_type or f.get("type") == field_type)]
    return matches[0] if len(matches) == 1 else {}


def _row(number, shops, groups, amount, currency, source, reason=None, purpose=None):
    if not reason:
        if not shops and not groups:
            reason = "MISSING_SHOP_AND_GROUP"
        elif not shops:
            reason = "MISSING_SHOP"
        elif len(shops) > 1:
            reason = "MULTI_SHOP_UNALLOCATED"
        elif not groups:
            reason = "MISSING_GROUP"
        elif len(groups) > 1:
            reason = "AMBIGUOUS_GROUP"
        elif amount is None:
            reason = "MISSING_OR_INVALID_AMOUNT"
        elif currency is None:
            reason = "MISSING_CURRENCY"
    return {
        "row_number": number,
        "shop_name": shops[0] if len(shops) == 1 else None,
        "group_name": groups[0] if len(groups) == 1 else None,
        "amount": amount,
        "currency": currency,
        "purpose": purpose,
        "ownership_text": " / ".join(shops + groups) or None,
        "ownership_source": source,
        "included": reason is None,
        "exclusion_reason": reason,
    }


def _result(lines, extra_issues=()):
    included = sum(line["included"] for line in lines)
    issues = [{"code": line["exclusion_reason"], "row_number": line["row_number"]} for line in lines if line["exclusion_reason"]]
    issues.extend({"code": code} for code in extra_issues)
    return {"parse_status": "INCLUDED" if included == len(lines) and included else "PARTIAL" if included else "EXCLUDED", "parse_issues": issues, "lines": lines}


def _exclude(line, code):
    line.update(included=False, exclusion_reason=code)


def _safe_purpose(value):
    text = _text(value)
    
    
    return text if text and len(text) <= 160 and "\n" not in text and not _SENSITIVE.search(text) else None


def _detail_rows(field, labels):
    rows = field.get("value")
    if not isinstance(rows, list) or not rows:
        return [_row(1, [], [], None, None, "DETAIL", "INVALID_DETAIL_ROWS")]
    result = []
    for number, fields in enumerate(rows, 1):
        if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
            result.append(_row(number, [], [], None, None, "DETAIL", "INVALID_DETAIL_ROW"))
            continue
        ownership = _text(_one(fields, "业务归属部门").get("value"))
        amount, currency = _native_amount(_one(fields, "金额", "amount"))
        if _SENSITIVE.search(ownership):
            result.append(_row(number, [], [], amount, currency, "DETAIL", "SENSITIVE_OWNERSHIP_CONTEXT"))
            continue
        result.append(_row(number, _shops(ownership), _groups(ownership, labels), amount, currency, "DETAIL", purpose=_safe_purpose(_one(fields, "业务用途").get("value"))))
    return result


def _line_amount(text, currency):
    if _SENSITIVE.search(text):
        return None, "SENSITIVE_LINE", False
    cleaned = _SHOP.sub(" ", _PLATFORM_SHOP.sub(" ", text))
    matches = []
    for match in _NUMBER.finditer(cleaned):
        if _QUANTITY.match(cleaned[match.end():]):
            continue
        
        if re.search(r"[*/×÷]\s*$", cleaned[:match.start()]) or re.match(r"\s*[*/×÷]", cleaned[match.end():]):
            continue
        amount = _decimal(match.group())
        unit = _MONEY_UNIT.match(cleaned[match.end():])
        unit_currency = _UNIT_CURRENCY.get(unit.group(1).upper()) if unit else None
        marked = bool(unit or re.search(r"(?:金额|合计|共计|费用|￥|¥|=)\s*[:：]?\s*$", cleaned[:match.start()]))
        matches.append((amount, marked, unit_currency))
    explicit = [m for m in matches if m[1]]
    candidates = explicit or matches
    if len(candidates) != 1 or candidates[0][0] is None:
        return None, "AMBIGUOUS_LINE_AMOUNT" if candidates else "MISSING_LINE_AMOUNT", False
    amount, marked, unit_currency = candidates[0]
    if unit_currency and currency and unit_currency != currency:
        return amount, "CURRENCY_CONFLICT", marked
    return amount, None, marked


def _legacy_rows(reason, total, currency, labels):
    all_segments = [s.strip() for s in re.split(r"[\r\n;；]+", reason) if s.strip()]
    sensitive_segments = [s for s in all_segments if _SENSITIVE.search(s)]
    segments = [s for s in all_segments if not _SENSITIVE.search(s)]
    safe_text = "\n".join(segments)
    shops, groups = _shops(safe_text), _groups(safe_text, labels)
    if any(_shops(s) or _groups(s, labels) for s in sensitive_segments):
        
        
        return [_row(1, shops, groups, None, currency, "REASON_LINE", "SENSITIVE_OWNERSHIP_CONTEXT")]
    platforms = {m.group().upper() for m in _PLATFORM.finditer(safe_text)}
    named_platforms = {_PLATFORM.search(m.group()).group().upper() for m in _PLATFORM_SHOP.finditer(safe_text)}
    mixed = bool(platforms - named_platforms)
    if len(shops) <= 1 and not mixed:
        return [_row(1, shops, groups, total, currency, "REASON_TOTAL")]

    
    
    result, explicit_flags, fee_flags = [], [], []
    amount_heading = any(
        len(s) <= 60 and re.search(r"店铺|店名", s) and re.search(r"小组|组别|部门", s)
        and re.search(r"金额|费用", s) and not re.search(r"数量|单量|个数|\d", s)
        for s in segments
    )
    for segment in segments:
        row_shops = _shops(segment)
        if not row_shops:
            continue
        amount, issue, marked = _line_amount(segment, currency)
        row_groups = _groups(segment, labels)
        result.append(_row(len(result) + 1, row_shops, row_groups, amount, currency, "REASON_LINE", reason=issue))
        explicit_flags.append(marked or amount_heading)
        fee_flags.append(bool(_FEE_SEMANTICS.search(segment)))
    if not result:
        return [_row(1, shops, groups, None, currency, "REASON_LINE", "MULTI_SHOP_UNALLOCATED")]

    
    
    signatures = Counter((r["shop_name"], r["group_name"], r["amount"], r["currency"]) for r in result if r["included"])
    for row in result:
        if row["included"] and signatures[(row["shop_name"], row["group_name"], row["amount"], row["currency"])] > 1:
            _exclude(row, "DUPLICATE_ALLOCATION")
    allocated = sum((r["amount"] for r in result if r["amount"] is not None), Decimal(0))
    if total is None:
        for row in result:
            if row["included"]:
                _exclude(row, "MISSING_TOTAL_FOR_ALLOCATION")
    elif allocated > total:
        for row in result:
            if row["included"]:
                _exclude(row, "ALLOCATIONS_EXCEED_TOTAL")
    else:
        reconciled_fees = (
            not mixed and allocated == total and all(row["included"] for row in result)
            and all(explicit or fee for explicit, fee in zip(explicit_flags, fee_flags))
        )
        for row, explicit, fee in zip(result, explicit_flags, fee_flags):
            
            
            
            
            if row["included"] and not explicit and not (fee and reconciled_fees):
                _exclude(row, "AMOUNT_NOT_EXPLICIT")
    if mixed:
        result.append(_row(len(result) + 1, [], [], None, currency, "REASON_LINE", "MULTI_SHOP_UNALLOCATED"))
    return result


def parse_payment_instance(raw_data, group_labels):
    """Return derived rows and non-sensitive issue codes; never mutate input.

    All source statuses use the same rules.  ``group_labels`` is a vocabulary
    only, never a mapping from shops/users to current organizational ownership.
    """
    if not isinstance(raw_data, dict) or raw_data.get("approval_code") != OLD_PAYMENT_APPROVAL_CODE:
        return _result([_row(1, [], [], None, None, "NONE", "WRONG_APPROVAL_CODE")])
    form = raw_data.get("form")
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except (ValueError, TypeError):
            form = None
    if not isinstance(form, list) or not all(isinstance(field, dict) for field in form):
        return _result([_row(1, [], [], None, None, "NONE", "INVALID_FORM")])
    labels = _labels(group_labels)
    details = [f for f in form if f.get("name") == "业务明细" and f.get("type") == "fieldList"]
    if len(details) > 1:
        return _result([_row(1, [], [], None, None, "DETAIL", "AMBIGUOUS_DETAIL_FIELDS")])
    if details:
        rows = _detail_rows(details[0], labels)
        signatures = Counter((r["shop_name"], r["group_name"], r["amount"], r["currency"], r["purpose"]) for r in rows if r["included"])
        for row in rows:
            if row["included"] and signatures[(row["shop_name"], row["group_name"], row["amount"], row["currency"], row["purpose"])] > 1:
                _exclude(row, "DUPLICATE_ALLOCATION")
        native = _one(form, "付款金额", "amount")
        total = _decimal(_one(form, "付款金额汇总", "formula").get("value"))
        if native:
            total, currency = _native_amount(native)
            for row in rows:
                if row["included"] and currency and row["currency"] != currency:
                    _exclude(row, "CURRENCY_CONFLICT")
        if total is not None and len({r["currency"] for r in rows if r["amount"] is not None}) == 1 and sum((r["amount"] for r in rows if r["amount"] is not None), Decimal(0)) > total:
            for row in rows:
                if row["included"]:
                    _exclude(row, "ALLOCATIONS_EXCEED_TOTAL")
        return _result(rows)
    total, currency = _native_amount(_one(form, "付款金额", "amount"))
    reason = _text(_one(form, "付款事由").get("value"))
    return _result(_legacy_rows(reason, total, currency, labels))
