"""Read-only, explicitly scoped Listing evidence; never expose raw request/result JSON."""
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, unquote, urlsplit

from sqlalchemy import text

from .queries import normalize_offer_key


COPY_FIELDS = {
    "item_name": ("title", "标题"),
    "title_differentiation": ("itemHighlights", "商品亮点"),
    "bullet_point": ("bullets", "五点描述"),
    "product_description": ("description", "产品描述"),
    "generic_keyword": ("searchTerms", "后台搜索词"),
}
ACTION_LABELS = {
    "listing_copy_update": "优化 Listing 文案",
    "listing_local_sku_pairing": "修正本地 SKU 配对",
    "product_mapping_workbook_update": "更新商品映射工作簿",
}
_LOCAL_TZ = timezone(timedelta(hours=8))


def json_object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def local_time(value):
    """Business DATETIME is UTC+8; ISO timestamps retain and convert their offset."""
    if not value:
        return ""
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_LOCAL_TZ)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def text_items(value):
    if isinstance(value, list):
        return [str(item["value"]) for item in value
                if isinstance(item, dict) and isinstance(item.get("value"), str)]
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    return []


def _identity_matches(identity, offer):
    return isinstance(identity, dict) and all(identity.get(k) is not None for k in ("sid", "asin", "seller_sku")) and normalize_offer_key(
        identity["sid"], identity["asin"], identity["seller_sku"]
    ) == normalize_offer_key(offer["sid"], offer["asin"], offer["seller_sku"])


def action_matches(row, offer):
    request = json_object(row.get("request_json"))
    result = json_object(row.get("result_json"))
    request_id = request.get("product_identity")
    result_id = result.get("product_identity")
    if not (_identity_matches(request_id, offer) and _identity_matches(result_id, offer)):
        return False
    return all(str(request_id.get(key) or "").strip().casefold() == str(result_id.get(key) or "").strip().casefold()
               for key in ("local_sku", "fnsku", "seller_id", "shop_name", "marketplace_id"))


def fetch_offer_actions(conn, offer):
    
    return [dict(row) for row in conn.execute(text("""
        SELECT id, action, actor, status, executed_at, created_at, request_json, result_json
        FROM ops_action_log
        WHERE action IN ('listing_copy_update', 'listing_local_sku_pairing', 'product_mapping_workbook_update')
          AND JSON_UNQUOTE(JSON_EXTRACT(request_json, '$.product_identity.sid')) = :sid
          AND UPPER(TRIM(JSON_UNQUOTE(JSON_EXTRACT(request_json, '$.product_identity.asin')))) = :asin
          AND LOWER(TRIM(JSON_UNQUOTE(JSON_EXTRACT(request_json, '$.product_identity.seller_sku')))) = :sku
          AND COALESCE(executed_at, created_at) >= DATE_SUB(NOW(), INTERVAL 90 DAY)
        ORDER BY COALESCE(executed_at, created_at) DESC, id DESC LIMIT 100
    """), {"sid": str(offer["sid"]), "asin": str(offer["asin"]).strip().upper(),
             "sku": str(offer["seller_sku"]).strip().lower()}).mappings().all()]


def _patch_values(row):
    request = json_object(row.get("request_json"))
    patches = json_object(request.get("body")).get("patches", [])
    values = {}
    for patch in patches if isinstance(patches, list) else []:
        if not isinstance(patch, dict) or patch.get("op") != "replace":
            continue
        field = str(patch.get("path") or "").removeprefix("/attributes/")
        if patch.get("path") == f"/attributes/{field}" and field in COPY_FIELDS:
            values[field] = text_items(patch.get("value"))
    return values


def verified_copy(rows, offer):
    latest = next((r for r in rows if r.get("action") == "listing_copy_update"), None)
    if latest is None:
        return None, "近 90 天没有匹配当前店铺、ASIN 与 Seller SKU 的文案执行记录；工作台稿件不代表在线内容。"
    result = json_object(latest.get("result_json"))
    verification = json_object(result.get("verification"))
    if not (action_matches(latest, offer) and latest.get("status") == "success"
            and verification.get("status") == "verified"
            and verification.get("source") == "amazon_sp_api_readback"
            and verification.get("identity_matches") is True
            and local_time(verification.get("verified_at"))):
        return None, "最近一次文案动作缺少完整的 Amazon 身份与回读核验，不能将提交成功或较早的稿件当作当前已核验文案。"
    values = _patch_values(latest)
    checks = json_object(verification.get("copy_checks"))
    verified_fields = {field: value for field, value in values.items() if checks.get(field) is True}
    if not verified_fields:
        return None, "最近一次文案动作没有通过字段级回读核验的内容。"
    output = {"title": "", "itemHighlights": [], "bullets": [], "description": "", "searchTerms": ""}
    for field, items in verified_fields.items():
        name = COPY_FIELDS[field][0]
        output[name] = items if name in ("itemHighlights", "bullets") else "\n".join(items)
    missing = [label for field, (_, label) in COPY_FIELDS.items() if field not in verified_fields]
    note = "来自最近一次文案动作的 Amazon 历史回读核验，仅覆盖该次通过核验的字段；非实时在线查询，不能证明搜索词已被收录。"
    if missing:
        note += "未核验或未提供：" + "、".join(missing) + "，对应内容留空。"
    output.update(actionId=str(latest["id"]), executedAt=local_time(latest.get("executed_at")),
                  verifiedAt=local_time(verification.get("verified_at")), actor=str(latest.get("actor") or ""), sourceNote=note)
    return output, "领星快照、工作台稿件与历史核验文案来自不同来源和时间；内容不一致时请对照各自时间，不代表实时在线状态。"


def action_event(row, offer):
    if row.get("action") not in ACTION_LABELS or not action_matches(row, offer):
        return None
    request = json_object(row.get("request_json"))
    result = json_object(row.get("result_json"))
    body = json_object(request.get("body"))
    verification = json_object(result.get("verification"))
    action = row["action"]
    fields = []
    execution_status = {
        "failed": "执行失败", "error": "执行失败", "pending": "待执行", "queued": "待执行",
        "running": "执行中", "executing": "执行中", "cancelled": "已取消",
        "success": "执行成功，待核验",
    }.get(str(row.get("status") or "").lower(), "执行状态未确认")
    note = "当前店铺、ASIN 与 Seller SKU 精确匹配；执行时间与补记时间分别展示。"
    if action == "listing_copy_update":
        before = json_object(result.get("before_values"))
        fields = [{"label": COPY_FIELDS[field][1], "before": "\n".join(text_items(before.get(field))),
                   "after": "\n".join(items)} for field, items in _patch_values(row).items()]
        copy, _ = verified_copy([row], offer)
        status = ("Amazon 回读核验通过" if len(fields) == len(COPY_FIELDS)
                  and all(json_object(verification.get("copy_checks")).get(f) is True for f in COPY_FIELDS)
                  else "部分字段回读核验通过") if copy else (
                      "提交成功，待回读核验" if row.get("status") == "success" else execution_status)
        unverified = [COPY_FIELDS[field][1] for field in _patch_values(row)
                      if not copy or json_object(verification.get("copy_checks")).get(field) is not True]
        if unverified:
            note += "以下字段仅展示提交内容，未确认生效：" + "、".join(unverified) + "。"
    elif action == "listing_local_sku_pairing":
        fields = [{"label": "本地 SKU", "before": str(body.get("before_local_sku") or ""),
                   "after": str(body.get("after_local_sku") or "")}]
        status = "日志记载已核验" if row.get("status") == "success" and verification.get("status") == "verified" else execution_status
    else:
        for edit in body.get("edits", []) if isinstance(body.get("edits"), list) else []:
            if not isinstance(edit, dict) or not re.fullmatch(r"[A-Z]+[0-9]+", str(edit.get("cell") or "")):
                continue
            sheet = re.search(r"sheet[0-9]+", str(edit.get("part") or ""))
            fields.append({"label": f"{sheet.group() if sheet else '工作表'} · {edit['cell']}",
                           "before": str(edit.get("before") or ""), "after": str(edit.get("after") or "")})
        status = "日志记载已核验" if row.get("status") == "success" and verification.get("status") == "verified" else execution_status
    return {"id": f"ops_action_log:{row['id']}", "date": local_time(row.get("executed_at") or row.get("created_at")),
            "kind": "copy" if action == "listing_copy_update" else "operation", "title": ACTION_LABELS[action],
            "actor": str(row.get("actor") or ""), "sourceLabel": "运营执行日志", "scope": "offer",
            "statusLabel": status, "verifiedAt": local_time(verification.get("verified_at")),
            "recordedAt": local_time(row.get("created_at")), "fields": fields,
            "before": "", "after": "", "note": note}


def safe_image_url(value):
    value = str(value or "").strip()
    if not value or any(ord(char) < 32 for char in value) or "\\" in value:
        return ""
    try:
        parts = urlsplit(value)
        if parts.username or parts.password or any(
            key.lower() == "key" or any(marker in key.lower() for marker in (
                "token", "signature", "credential", "secret", "authorization", "accesskey", "api_key", "api-key", "auth_key"
            )) for key, _ in parse_qsl(parts.query)
        ):
            return ""
        if parts.scheme in ("https", "http") and parts.hostname:
            return value
        
        
        if not parts.scheme and not parts.netloc and value.startswith("/static/listing-image-cache/"):
            if ".." not in unquote(parts.path).split("/"):
                return value
    except ValueError:
        pass
    return ""


def workspace_copy(rows):
    if not rows:
        return None
    first = rows[0]
    def content(field):
        return next((str(row[field]) for row in rows if row.get(field) is not None), "")
    bullets = text_items(content("bullets"))
    return {"versionNo": str(first.get("version_no") or ""), "status": str(first.get("copy_status") or ""),
            "isCurrent": bool(first.get("is_current")), "title": content("title"),
            "itemHighlights": text_items(content("item_highlights")), "bullets": bullets,
            "description": content("description"), "searchTerms": content("keywords"),
            "titlePreview": content("title")[:120], "bulletCount": len(bullets),
            "hasSearchTerms": bool(content("keywords").strip()), "searchTermsPreview": content("keywords")[:120],
            "updatedBy": str(first.get("created_by") or ""), "updatedAt": local_time(first.get("updated_at"))}
