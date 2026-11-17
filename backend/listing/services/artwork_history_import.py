"""Plan and archive reviewed NAS artwork without replaying the upload workflow.

This module never runs from lifespan or a scheduler. Unknown completion dates
and sets stay unknown; uploading an archive is not a performance approval.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import PureWindowsPath
import re
from urllib.parse import urlparse
from typing import Any

from listing.constants import is_puhuo_sku

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{4,}")
_MONTH_NAMES = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
                "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
_REFERENCE = re.compile(r"^(?:参考|素材|竞品|截图|原始照片|拍摄原图|草稿|未完成|备份|backup)", re.I)
_NEUTRAL_FOLDER = re.compile(r"^(?:主图|副图|主副图|详情图|成品|最终版|定稿|导出|jpg|png|a\+|普通a\+|高级a\+|英文|英语|en|德语|图片|产品图|套图|白底图|白底|修图|改图|优化图)$", re.I)
_COLOUR = re.compile(r"(?:香槟金|玫瑰金|咖啡|深蓝|浅蓝|深灰|浅灰|米|紫|红|蓝|绿|黑|白|粉|灰|黄|棕|橙|钢|金|银)色|彩虹")


def mapping_review_reason(folder: str, sku: str, catalog: dict, product_name: str) -> str:
    parts = PureWindowsPath(folder).parts
    indices = [i for i in range(1, len(parts)) if match_skus("Artist\\" + parts[i], catalog) == [sku]]
    if len(indices) != 1:
        return "目录重复使用同一SKU编号或仅文件名含SKU"
    if any(not _NEUTRAL_FOLDER.fullmatch(part) for part in parts[indices[0] + 1:]):
        return "SKU下存在未明确编号的变体子目录"
    named_colours = set(_COLOUR.findall(parts[indices[0]]))
    if named_colours - set(_COLOUR.findall(product_name or "")):
        return "目录色款与产品主档不一致或主档未注明色款"
    return ""


def match_skus(relative: str, catalog: dict[str, str]) -> list[str]:
    """Use the nearest explicit catalog SKU; never fuzzy-match product names."""
    path = PureWindowsPath(relative)
    is_image = path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
    parts = list(reversed(path.parts[1:-1])) if is_image else list(reversed(path.parts[1:]))
    if is_image and not path.stem.isdigit():
        parts.insert(0, path.stem)
    for part in parts:
        hits = set()
        for matched in _TOKEN.finditer(part):
            token = matched[0].strip("._-").upper()
            if token in catalog:
                hits.add(catalog[token])
            else:
                
                short = re.sub(r"[-_]+\d+(?:PCS|PC|CM|MM|G)$", "", token)
                tail = part[matched.end():]
                if re.match(r"(?:件|对|双|条|个|片|码)", tail):
                    short = re.sub(r"[-_]+\d+$", "", short)
                if short != token and short in catalog:
                    hits.add(catalog[short])
                    continue
                if re.match(r"码", tail) or short != token:
                    sized = re.sub(r"[-_]+(?:XXS|XS|S|M|L|XL|XXL|XXXL|[2-5]XL)$", "", short)
                    if sized != short and sized in catalog:
                        hits.add(catalog[sized])
        if hits:
            return sorted(hits)
    return []


def archive_period(relative: str, mtimes: list[str]) -> dict[str, Any]:
    parts = PureWindowsPath(relative).parts[1:]
    year = month = None
    for part in parts:
        direct = re.fullmatch(r"(20\d{2})[.年-](\d{1,2})月?", part)
        if direct:
            year, month = map(int, direct.groups())
            break
        if re.fullmatch(r"20\d{2}", part):
            year = int(part)
        numeric = re.fullmatch(r"(\d{1,2})月(?:份)?", part)
        chinese = re.fullmatch(r"([一二三四五六七八九十]+)月(?:份)?", part)
        if numeric or chinese:
            month = int(numeric[1]) if numeric else _MONTH_NAMES.get(chinese[1])
            break
    if month is None or not 1 <= month <= 12:
        return {"month": None, "completedAt": None, "dateEvidence": "unknown"}
    if year is None:
        return {"month": None, "completedAt": None, "dateEvidence": "year_missing"}
    key = f"{year:04}-{month:02}"
    matching = sorted(t for t in mtimes if t.startswith(key + "-"))
    
    return {"month": key, "completedAt": None, "dateEvidence": "folder_month",
            "fileDateCandidate": matching[-1][:10] if matching else None}


def plan_archives(files: list[dict], catalog_rows: list[dict]) -> dict:
    catalog = {r["sku"].strip().upper(): r["sku"] for r in catalog_rows
               if len(r["sku"].strip()) >= 5}
    products = {r["sku"]: r.get("product_name", "") for r in catalog_rows}
    grouped = defaultdict(list)
    for item in files:
        grouped[str(PureWindowsPath(item["relative"]).parent)].append(item)
    archives = []
    for folder, items in sorted(grouped.items()):
        sku_sets = [set(match_skus(it["relative"], catalog)) for it in items]
        candidates = sorted(set().union(*sku_sets))
        sku = candidates[0] if len(candidates) == 1 and all(s == {candidates[0]} for s in sku_sets) else None
        parts = PureWindowsPath(folder).parts
        mapping_reason = mapping_review_reason(folder, sku, catalog, products.get(sku, "")) if sku else ""
        kind = ("aplus" if re.search(r"a\s*\+", folder, re.I)
                else "revision" if re.search(r"改图|修图|优化", folder) else "artwork")
        reason = ("reference" if any(_REFERENCE.search(p) for p in parts[1:])
                  else "puhuo" if "铺货" in parts or (sku and is_puhuo_sku(sku))
                  else "variant_unverified" if mapping_reason
                  else "sku_ambiguous" if len(candidates) > 1
                  else "sku_unmatched" if not sku else "ready")
        archives.append({
            "archiveId": hashlib.sha256(folder.encode("utf-8")).hexdigest(),
            "designer": items[0]["designer"], "folder": folder, "sku": sku,
            "skuCandidates": candidates, "kind": kind, "status": reason,
            "mappingReason": mapping_reason,
            **archive_period(folder, [it["mtime"] for it in items]),
            "completedSets": None, "setsStatus": "unverified",
            "files": [{k: it[k] for k in ("relative", "bytes", "mtime")} for it in items],
        })
    return {"version": 1, "generatedAt": datetime.now().isoformat(),
            "statusCounts": dict(Counter(a["status"] for a in archives)),
            "archives": archives}


def archive_event(archive: dict, images: list[dict], operator: str, batch_id: str) -> dict:
    """History evidence is distinct from ARTWORK_UPLOAD and approval events."""
    if archive["status"] != "ready" or not archive.get("sku"):
        raise ValueError("Archive has no unique approved SKU mapping")
    if not images or len({i["sha256"] for i in images}) != len(images):
        raise ValueError("Archive images must be nonempty and content-deduplicated")
    detail = {"source": "design_nas_history", "batchId": batch_id,
              "folder": archive["folder"], "designer": archive["designer"],
              "archiveMonth": archive["month"], "dateEvidence": archive["dateEvidence"],
              "kind": archive["kind"], "completedSets": None, "setsStatus": "unverified",
              "images": images, "sheetEvidence": archive.get("sheetEvidence", []),
              "mappingStatus": "exact_sku", "archiveFingerprint": archive_fingerprint(archive)}
    return {"sku": archive["sku"], "event_type": "ARTWORK_HISTORY_IMPORT",
            "source_key": "design_nas_history:" + archive["archiveId"],
            "actor": operator, "event_title": "精铺历史图片归档（套数待核）",
            "event_detail": json.dumps(detail, ensure_ascii=False),
            "occurred_at": datetime.now()}


def archive_fingerprint(archive: dict) -> str:
    identity = {key: archive.get(key) for key in ("folder", "sku", "designer", "kind", "files")}
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def persist_archive(engine, archive: dict, images: list[dict], *, operator: str, batch_id: str):
    """Append history only. Never update current tasks, approvals or live images."""
    from sqlalchemy import text
    from listing.services.artwork_upload import _is_image_bed_url
    def valid_receipt(image):
        url = urlparse(image.get("url", ""))
        return (url.scheme in ("http", "https") and not url.username and not url.password
                and _is_image_bed_url(image.get("url", ""))
                and re.fullmatch(r"[0-9a-f]{64}", image.get("sha256", "")))
    if any(not valid_receipt(i) for i in images):
        raise ValueError("Invalid uploaded image receipt")
    event = archive_event(archive, images, operator, batch_id)
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT id, sku, event_detail FROM listing_product_events WHERE source_key = :key FOR UPDATE"),
                              {"key": event["source_key"]}).first()
        if exists:
            old = json.loads(exists[2]) if isinstance(exists[2], str) else exists[2]
            old_hashes = sorted(image["sha256"] for image in old.get("images", []))
            changed = (exists[1] != archive["sku"] or any(old.get(key) != archive.get(key)
                       for key in ("folder", "designer", "kind"))
                       or old_hashes != sorted(image["sha256"] for image in images)
                       or old.get("mappingStatus") == "needs_review"
                       or (old.get("archiveFingerprint") and old["archiveFingerprint"] != archive_fingerprint(archive)))
            if changed:
                raise ValueError("Existing archive identity/content differs or mapping requires review")
            return {"status": "existing", "eventId": exists[0]}
        for index, image in enumerate(images):
            conn.execute(text("""INSERT INTO listing_product_images
                (sku, image_type, image_url_hash, image_url, source_url, provider, image_md5,
                 file_name, file_size, content_type, status, sort_order, is_primary,
                 source_table, source_id, uploaded_by, uploaded_at)
                VALUES (:sku, :kind, :url_hash, :url, :url, 'superbed', :md5,
                        :name, :size, :mime, 'success', :sort, 0,
                        'design_nas_history', :source_id, :designer, :uploaded_at)
                ON DUPLICATE KEY UPDATE id = id"""), {
                    "sku": archive["sku"], "kind": "artwork_history_aplus" if archive["kind"] == "aplus" else "artwork_history",
                    "url_hash": hashlib.md5(image["url"].encode()).hexdigest(), "url": image["url"],
                    "md5": image["md5"], "name": image["fileName"][:200], "size": image["size"],
                    "mime": image["mime"], "sort": index, "source_id": image["sha256"],
                    "designer": archive["designer"], "uploaded_at": event["occurred_at"],
                })
        result = conn.execute(text("""INSERT INTO listing_product_events
            (sku, event_type, source_key, actor, event_title, event_detail, occurred_at)
            VALUES (:sku, :event_type, :source_key, :actor, :event_title, :event_detail, :occurred_at)"""), event)
        return {"status": "imported", "eventId": result.lastrowid}


def list_archives(engine, *, month: str, designer_names: list[str], page=1, page_size=20):
    from sqlalchemy import bindparam, text
    result = {"items": [], "total": 0, "page": page, "pageSize": page_size}
    if not designer_names:
        return result
    where = """event_type = 'ARTWORK_HISTORY_IMPORT'
        AND JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.designer')) IN :names"""
    if month == "unknown":
        where += " AND COALESCE(JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.archiveMonth')), 'null') = 'null'"
    elif month != "all":
        where += " AND JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.archiveMonth')) = :month"
    params = {"month": month, "names": designer_names,
              "limit": page_size, "offset": (page - 1) * page_size}
    def query(sql):
        return text(sql).bindparams(bindparam("names", expanding=True))
    with engine.connect() as conn:
        result["total"] = conn.execute(query("SELECT COUNT(*) FROM listing_product_events WHERE " + where), params).scalar_one()
        rows = conn.execute(query("SELECT id, sku, event_detail FROM listing_product_events WHERE " + where +
                                  " ORDER BY id DESC LIMIT :limit OFFSET :offset"), params).mappings()
        for row in rows:
            detail = row["event_detail"]
            if isinstance(detail, str):
                detail = json.loads(detail)
            result["items"].append({"id": row["id"], "sku": row["sku"], **{
                key: detail.get(key) for key in ("designer", "folder", "archiveMonth", "kind",
                                                "completedSets", "setsStatus", "images", "mappingStatus", "mappingReason", "sheetEvidence")}})
    return result


def summarize_sheet_evidence(details: list[dict], month: str, names: list[str]) -> dict:
    """Deduplicate source rows across copies/languages; never create approval credit."""
    rows = {name: defaultdict(set) for name in names}
    for detail in details:
        designer = detail.get("designer")
        if designer not in rows or detail.get("mappingStatus") != "exact_sku":
            continue
        for source in detail.get("sheetEvidence", []):
            if not str(source.get("completedDate", "")).startswith(month + "-"):
                continue
            key = tuple(source.get(field) for field in ("source", "sheetId", "row"))
            if not all(key):
                continue
            try:
                value = Decimal(str(source.get("sourceReportedSets")))
                if not value.is_finite() or value < 0:
                    value = None
            except InvalidOperation:
                value = None
            rows[designer][key].add(value)
    return {name: {"historyRecordedSets": float(sum((next(iter(values)) for values in sources.values()
                      if len(values) == 1 and None not in values), Decimal(0))),
                   "historySourceRows": len(sources),
                   "historyUnknownSetRows": sum(len(values) != 1 or None in values for values in sources.values())}
            for name, sources in rows.items()}


def history_reported_by_designer(conn, month: str, names: list[str]) -> dict:
    from sqlalchemy import bindparam, text
    if not names:
        return {}
    query = text("""SELECT event_detail FROM listing_product_events
        WHERE event_type = 'ARTWORK_HISTORY_IMPORT'
          AND JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.designer')) IN :names
          AND JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.archiveMonth')) = :month""").bindparams(bindparam("names", expanding=True))
    details = [json.loads(row[0]) if isinstance(row[0], str) else row[0]
               for row in conn.execute(query, {"names": names, "month": month})]
    return summarize_sheet_evidence(details, month, names)
